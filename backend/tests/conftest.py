from pathlib import Path

import pytest

from api.cnpj import check_digits
from config import Settings
from etl.builder import COLUMN_MAPPINGS, build

CODES = {
    "CNAECSV": [("4711302", "Comércio varejista"), ("4729601", "Comércio de bebidas")],
    "MOTICSV": [("00", "SEM MOTIVO"), ("01", "EXTINCAO")],
    "MUNICCSV": [("7107", "SAO PAULO")],
    "NATJUCSV": [("2062", "Sociedade Empresária Limitada")],
    "PAISCSV": [("105", "BRASIL"), ("249", "ESTADOS UNIDOS")],
    "QUALSCSV": [("05", "Administrador"), ("22", "Sócio"), ("49", "Sócio-Administrador")],
}


def make_cnpj(basico: str, ordem: str = "0001") -> str:
    return basico + ordem + check_digits(basico + ordem)


def row(table: str, **values: str) -> str:
    columns = COLUMN_MAPPINGS[table]
    assert set(values) <= set(columns)
    cells = (values.get(c, "").replace('"', '""') for c in columns)
    return ";".join(f'"{c}"' for c in cells)


def establishment(basico: str, ordem: str = "0001", **values: str) -> str:
    cnpj = make_cnpj(basico, ordem)
    return row(
        "estabelecimentos",
        **{
            "cnpj_basico": basico,
            "cnpj_ordem": ordem,
            "cnpj_dv": cnpj[12:],
            "identificador_matriz_filial": "1",
            "situacao_cadastral": "02",
            "data_situacao_cadastral": "20000101",
            "motivo_situacao_cadastral": "00",
            "data_inicio_atividade": "20000101",
            "cnae_fiscal_principal": "4711302",
            "uf": "SP",
            "municipio": "7107",
            **values,
        },
    )


def write_csv(path: Path, lines: list[str]) -> None:
    path.write_bytes(("\n".join(lines) + "\n").encode("cp1252"))


def write_sources(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for suffix, rows in CODES.items():
        write_csv(folder / f"F.K03200$Z.D51011.{suffix}", [f'"{c}";"{d}"' for c, d in rows])
    write_csv(
        folder / "K3241.K03200Y0.D51011.EMPRECSV",
        [
            row(
                "empresas",
                cnpj_basico="22222222",
                razao_social="MARIA DA SILVA 12345678901",
                porte_empresa="01",
            ),
            row(
                "empresas",
                cnpj_basico="11111111",
                razao_social='PADARIA "AÇÚCAR" LTDA',
                natureza_juridica="2062",
                qualificacao_responsavel="49",
                capital_social="1000,00",
                porte_empresa="05",
            ),
            row("empresas", cnpj_basico="12ABC345", razao_social="ALFA NUMERICA SA"),
        ],
    )
    write_csv(
        folder / "K3241.K03200Y0.D51011.ESTABELE",
        [
            establishment("22222222", situacao_cadastral="08", motivo_situacao_cadastral="01"),
            establishment(
                "11111111",
                nome_fantasia="PÃO — QUENTE",
                cnae_fiscal_secundaria="4729601,4711302",
                tipo_logradouro="RUA",
                logradouro="EXEMPLO",
                numero="S\\N",
                cep="01001000",
                ddd_1="11",
                telefone_1="900000000",
                ddd_fax="11",
                fax="30000000",
                correio_eletronico="contato@exemplo.com",
                data_situacao_especial="00000000",
            ),
            establishment("11111111", "0002", identificador_matriz_filial="2"),
            establishment("12ABC345", "01DE", uf="EX", nome_cidade_exterior="MIAMI", pais="249"),
        ],
    )
    write_csv(
        folder / "K3241.K03200Y0.D51011.SOCIOCSV",
        [
            row(
                "socios",
                cnpj_basico="11111111",
                identificador_socio="2",
                nome_socio="JOSÉ",
                cnpj_cpf_socio="***456789**",
                qualificacao_socio="49",
                data_entrada_sociedade="20000101",
                representante_legal="***000000**",
                qualificacao_representante_legal="00",
                faixa_etaria="5",
            )
        ],
    )
    write_csv(
        folder / "F.K03200$W.SIMPLES.CSV.D51011",
        [
            row(
                "simples",
                cnpj_basico="11111111",
                opcao_simples="S",
                data_opcao_simples="20110101",
                data_exclusao_simples="00000000",
                opcao_mei="N",
            )
        ],
    )
    return folder


@pytest.fixture
def sources(tmp_path: Path) -> Path:
    return write_sources(tmp_path / "csv")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", etl_memory_limit="512MB", etl_threads=2)


@pytest.fixture(scope="session")
def built_settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    root = tmp_path_factory.mktemp("base")
    settings = Settings(data_dir=root / "data", etl_memory_limit="512MB", etl_threads=2)
    build(write_sources(root / "csv"), settings)
    return settings
