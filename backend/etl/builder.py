"""Carrega os CSVs da Receita em uma base DuckDB ordenada e a publica."""

import logging
import os
import re
import shutil
import time
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb

from config import Settings
from dataset import DATASET_RE, read_total, write_pointer

logger = logging.getLogger("buscacnpj.etl")

CODE_COLUMNS = ["codigo", "descricao"]

COLUMN_MAPPINGS = {
    "estabelecimentos": [
        "cnpj_basico", "cnpj_ordem", "cnpj_dv", "identificador_matriz_filial",
        "nome_fantasia", "situacao_cadastral", "data_situacao_cadastral",
        "motivo_situacao_cadastral", "nome_cidade_exterior", "pais",
        "data_inicio_atividade", "cnae_fiscal_principal", "cnae_fiscal_secundaria",
        "tipo_logradouro", "logradouro", "numero", "complemento", "bairro",
        "cep", "uf", "municipio", "ddd_1", "telefone_1", "ddd_2", "telefone_2",
        "ddd_fax", "fax", "correio_eletronico", "situacao_especial",
        "data_situacao_especial",
    ],
    "empresas": [
        "cnpj_basico", "razao_social", "natureza_juridica", "qualificacao_responsavel",
        "capital_social", "porte_empresa", "ente_federativo_responsavel",
    ],
    "socios": [
        "cnpj_basico", "identificador_socio", "nome_socio", "cnpj_cpf_socio",
        "qualificacao_socio", "data_entrada_sociedade", "pais", "representante_legal",
        "nome_representante", "qualificacao_representante_legal", "faixa_etaria",
    ],
    "simples": [
        "cnpj_basico", "opcao_simples", "data_opcao_simples", "data_exclusao_simples",
        "opcao_mei", "data_opcao_mei", "data_exclusao_mei",
    ],
    "cnaes": CODE_COLUMNS,
    "motivos": CODE_COLUMNS,
    "municipios": CODE_COLUMNS,
    "naturezas": CODE_COLUMNS,
    "paises": CODE_COLUMNS,
    "qualificacoes": CODE_COLUMNS,
}  # fmt: skip

# Trecho do nome do arquivo original -> tabela.
FILE_KEYWORDS = {
    "SIMPLES": "simples",
    "EMPRE": "empresas",
    "SOCIO": "socios",
    "ESTABELE": "estabelecimentos",
    "CNAE": "cnaes",
    "MOTI": "motivos",
    "MUNIC": "municipios",
    "NATJU": "naturezas",
    "PAIS": "paises",
    "QUALS": "qualificacoes",
}
PARTITIONED = ("empresas", "estabelecimentos", "socios")

# Ordenar por CNPJ permite ao DuckDB ler só o bloco certo em cada consulta.
SORT_KEYS = {
    "estabelecimentos": "cnpj_basico, cnpj_ordem",
    "empresas": "cnpj_basico",
    "socios": "cnpj_basico",
    "simples": "cnpj_basico",
}
NAME_COLUMNS = {"razao_social", "nome_fantasia", "nome_socio", "nome_representante"}

MAX_REJECTED_RATIO = 0.0001
MIN_SIZE_VS_PREVIOUS = 0.9
MAX_ORPHAN_RATIO = 0.01


class BuildError(Exception):
    """A base não pôde ser gerada com segurança."""


def quote(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def classify(filename: str) -> str | None:
    upper = filename.upper()
    return next((table for key, table in FILE_KEYWORDS.items() if key in upper), None)


def find_sources(source_dir: Path) -> dict[str, list[Path]]:
    """Agrupa os arquivos por tabela e exige o conjunto completo."""
    sources: dict[str, list[Path]] = {table: [] for table in COLUMN_MAPPINGS}
    for path in sorted(source_dir.iterdir()):
        table = classify(path.name) if path.is_file() and path.suffix != ".part" else None
        if table:
            sources[table].append(path)

    missing = [table for table, files in sources.items() if not files]
    if missing:
        raise BuildError(f"Arquivos ausentes em {source_dir}: {', '.join(missing)}")

    partitions = {}
    for table in PARTITIONED:
        numbers = [re.search(r"Y(\d+)", p.name.upper()) for p in sources[table]]
        partitions[table] = sorted(int(m.group(1)) for m in numbers if m)
        if partitions[table] != list(range(len(sources[table]))):
            raise BuildError(f"Partições incompletas ou repetidas de {table}: {partitions[table]}")
    if len({len(p) for p in partitions.values()}) != 1:
        raise BuildError(f"Número de partições diverge entre as tabelas: {partitions}")
    for table, files in sources.items():
        if table not in PARTITIONED and len(files) != 1:
            raise BuildError(f"Esperado um único arquivo de {table}, encontrados {len(files)}")
    return sources


def extraction_date(sources: dict[str, list[Path]], today: date | None = None) -> date:
    """Lê a data no nome do arquivo: `D51011` é 11/10 do ano terminado em 5."""
    match = re.search(r"\.D(\d)(\d{2})(\d{2})", sources["estabelecimentos"][0].name.upper())
    if not match:
        raise BuildError("Data de extração não encontrada no nome dos arquivos")
    digit, month, day = (int(g) for g in match.groups())
    today = today or date.today()
    year = next(y for y in range(today.year, today.year - 10, -1) if y % 10 == digit)
    return date(year, month, day)


def mask_cpf_sql(expression: str) -> str:
    """Mascara CPFs no padrão da Receita: ***456789**."""
    plain = f"regexp_replace({expression}, '(^|[^0-9])[0-9]{{3}}([0-9]{{6}})[0-9]{{2}}($|[^0-9])', '\\1***\\2**\\3', 'g')"  # noqa: E501
    return f"regexp_replace({plain}, '[0-9]{{3}}[.]([0-9]{{3}})[.]([0-9]{{3}})-[0-9]{{2}}', '***\\1\\2**', 'g')"  # noqa: E501


def column_sql(column: str) -> str:
    value = f"nullif(trim(replace({column}, chr(0), '')), '')"
    if column.startswith("data_"):
        return f"try_strptime({value}, '%Y%m%d')::DATE AS {column}"
    if column in NAME_COLUMNS:
        return f"{mask_cpf_sql(value)} AS {column}"
    return f"{value} AS {column}"


def load_encodings(conn: duckdb.DuckDBPyConnection) -> None:
    """Carrega a extensão que lê CP1252, instalando-a só se ainda não existir."""
    try:
        conn.execute("LOAD encodings")
    except duckdb.Error:
        conn.execute("INSTALL encodings")
        conn.execute("LOAD encodings")


def load_table(conn: duckdb.DuckDBPyConnection, table: str, files: list[Path]) -> None:
    columns = COLUMN_MAPPINGS[table]
    types = ", ".join(f"{quote(c)}: 'VARCHAR'" for c in columns)
    order = f"ORDER BY {SORT_KEYS[table]}" if table in SORT_KEYS else ""
    conn.execute(f"""
        CREATE TABLE {table} AS
        SELECT {", ".join(column_sql(c) for c in columns)}
        FROM read_csv(
            [{", ".join(quote(f) for f in files)}],
            columns = {{{types}}},
            auto_detect = false, header = false,
            delim = ';', quote = '"', escape = '"', new_line = '\\n',
            encoding = 'CP1252',
            store_rejects = true,
            rejects_table = 'rejects_{table}', rejects_scan = 'rejects_scan_{table}',
            rejects_limit = 0
        )
        {order}
    """)
    loaded = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    rejected = conn.execute(
        f"SELECT count(*) FROM (SELECT DISTINCT file_id, line FROM rejects_{table})"
    ).fetchone()[0]
    logger.info("%s: %d linhas carregadas, %d rejeitadas", table, loaded, rejected)
    if rejected:
        for line, kind in conn.execute(
            f"SELECT line, error_type FROM rejects_{table} LIMIT 5"
        ).fetchall():
            logger.warning("%s: linha %s rejeitada (%s)", table, line, kind)
    if loaded == 0:
        raise BuildError(f"Tabela {table} ficou vazia")
    if rejected > (loaded + rejected) * MAX_REJECTED_RATIO:
        raise BuildError(f"Linhas rejeitadas demais em {table}: {rejected}")


def validate(conn: duckdb.DuckDBPyConnection, previous_total: int) -> int:
    """Confere a consistência da base antes de publicar. Devolve o total de CNPJs."""
    total, orphans = conn.execute("""
        SELECT count(*), count(*) FILTER (
            WHERE NOT EXISTS (FROM empresas e WHERE e.cnpj_basico = est.cnpj_basico)
        ) FROM estabelecimentos est
    """).fetchone()
    if orphans > total * MAX_ORPHAN_RATIO:
        raise BuildError(f"{orphans} de {total} estabelecimentos sem empresa correspondente")

    if total < previous_total * MIN_SIZE_VS_PREVIOUS:
        raise BuildError(f"Base encolheu de {previous_total} para {total} CNPJs")
    return total


def prune(data_dir: Path, current: Path, keep: int) -> None:
    """Apaga bases antigas geradas por este ETL, mantendo as `keep` mais recentes."""
    generated = sorted(
        (p for p in data_dir.iterdir() if DATASET_RE.match(p.name)),
        key=lambda p: p.stem.rsplit("-", 1)[1],
        reverse=True,
    )
    for path in generated[max(keep, 1) :]:
        if path == current:
            continue
        try:
            path.unlink()
            logger.info("Base antiga removida: %s", path.name)
        except OSError as exc:  # No Windows, o arquivo pode estar em uso pela API.
            logger.warning("Não foi possível remover %s: %s", path.name, exc)


def remove_stale(data_dir: Path) -> None:
    """Remove restos de execuções interrompidas há mais de um dia."""
    limit = time.time() - 24 * 3600
    for path in data_dir.glob("cnpj-*"):
        if path.suffix not in {".building", ".tmp", ".wal"} or path.stat().st_mtime > limit:
            continue
        logger.info("Removendo sobra de execução interrompida: %s", path.name)
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)


def build(source_dir: Path, settings: Settings, month: str | None = None, keep: int = 2) -> Path:
    """Gera, valida e publica uma base. Em caso de erro, a base atual não muda."""
    sources = find_sources(source_dir)
    extracted = extraction_date(sources)
    month = month or f"{extracted:%Y-%m}"
    data_dir = settings.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    remove_stale(data_dir)

    needed = sum(f.stat().st_size for files in sources.values() for f in files)
    free = shutil.disk_usage(data_dir).free
    if free < needed:
        raise BuildError(f"Espaço insuficiente: {needed / 1e9:.0f} GB necessários")

    now = datetime.now(UTC).replace(tzinfo=None)
    final = data_dir / f"cnpj-{month}-{now:%Y%m%d%H%M%S}.duckdb"
    building = final.with_suffix(".building")
    spill = data_dir / f"{final.stem}.tmp"
    previous_total = read_total(data_dir)

    try:
        with duckdb.connect(
            str(building),
            config={
                "memory_limit": settings.etl_memory_limit,
                "threads": settings.etl_threads,
                "temp_directory": str(spill),
            },
        ) as conn:
            load_encodings(conn)
            for table, files in sources.items():
                logger.info("Carregando %s (%d arquivo(s))", table, len(files))
                load_table(conn, table, files)
            total = validate(conn, previous_total)
            conn.execute(
                "CREATE TABLE metadados AS SELECT ?::VARCHAR AS referencia, "
                "?::DATE AS data_extracao, ?::TIMESTAMP AS gerado_em, ?::BIGINT AS total_cnpjs",
                [month, extracted, now, total],
            )
            conn.execute("CHECKPOINT")
        os.replace(building, final)
    finally:
        building.unlink(missing_ok=True)
        building.with_name(building.name + ".wal").unlink(missing_ok=True)
        shutil.rmtree(spill, ignore_errors=True)

    write_pointer(data_dir, final, total)
    logger.info("Base publicada: %s (%d CNPJs)", final.name, total)
    prune(data_dir, final, keep)
    return final
