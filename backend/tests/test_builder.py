import os
from datetime import date

import duckdb
import pytest

from dataset import read_pointer
from etl import builder
from etl.builder import BuildError, build, classify, extraction_date, find_sources, mask_cpf_sql

ESTAB = "K3241.K03200Y0.D51011.ESTABELE"
EMPRE = "K3241.K03200Y0.D51011.EMPRECSV"


def rows(path, sql):
    with duckdb.connect(str(path), read_only=True) as conn:
        return conn.execute(sql).fetchall()


def test_build_converts_and_publishes(sources, settings):
    path = build(sources, settings)
    assert read_pointer(settings.data_dir) == path
    assert sorted(p.name for p in settings.data_dir.iterdir()) == [path.name, "current.json"]
    assert rows(path, "SELECT referencia, data_extracao, total_cnpjs FROM metadados") == [
        ("2025-10", date(2025, 10, 11), 4)
    ]
    # Ordenado, com acentos do CP1252, aspas duplicadas e CPF mascarado.
    assert rows(path, "SELECT cnpj_basico, razao_social FROM empresas") == [
        ("11111111", 'PADARIA "AÇÚCAR" LTDA'),
        ("12ABC345", "ALFA NUMERICA SA"),
        ("22222222", "MARIA DA SILVA ***456789**"),
    ]
    assert rows(
        path,
        "SELECT nome_fantasia, numero, data_inicio_atividade, data_situacao_especial, ddd_2 "
        "FROM estabelecimentos WHERE cnpj_basico = '11111111' AND cnpj_ordem = '0001'",
    ) == [("PÃO — QUENTE", "S\\N", date(2000, 1, 1), None, None)]


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("JOAO 12345678901", "JOAO ***456789**"),
        ("12345678901 JOAO", "***456789** JOAO"),
        ("JOAO12345678901", "JOAO***456789**"),
        ("JOAO 123.456.789-01", "JOAO ***456789**"),
        ("12.345.678 JOAO", "12.345.678 JOAO"),
        ("GRUPO 12345678000195", "GRUPO 12345678000195"),
        ("LOJA 24", "LOJA 24"),
    ],
)
def test_mask_cpf(raw, masked):
    sql = f"SELECT {mask_cpf_sql('v')} FROM (SELECT ? AS v)"
    assert duckdb.execute(sql, [raw]).fetchone() == (masked,)


def test_failed_build_keeps_live_dataset(sources, settings):
    live = build(sources, settings)
    with (sources / ESTAB).open("ab") as file:
        file.write(b'"linha";"quebrada"\n' * 5)
    with pytest.raises(BuildError, match="rejeitadas"):
        build(sources, settings)
    assert read_pointer(settings.data_dir) == live
    assert sorted(p.name for p in settings.data_dir.iterdir()) == [live.name, "current.json"]


def test_tolerates_few_rejected_rows(sources, settings, monkeypatch):
    monkeypatch.setattr(builder, "MAX_REJECTED_RATIO", 0.5)
    with (sources / ESTAB).open("ab") as file:
        file.write(b'"linha";"quebrada"\n')
    path = build(sources, settings)
    assert rows(path, "SELECT count(*) FROM estabelecimentos") == [(4,)]


def test_rejects_shrunken_dataset(sources, settings):
    build(sources, settings)
    lines = (sources / ESTAB).read_bytes().splitlines(keepends=True)
    (sources / ESTAB).write_bytes(b"".join(lines[:2]))
    with pytest.raises(BuildError, match="encolheu"):
        build(sources, settings)


def test_rejects_orphans(sources, settings):
    lines = (sources / EMPRE).read_bytes().splitlines(keepends=True)
    (sources / EMPRE).write_bytes(lines[0])
    with pytest.raises(BuildError, match="sem empresa"):
        build(sources, settings)


def test_prunes_old_datasets_only(sources, settings):
    settings.data_dir.mkdir()
    old = [settings.data_dir / f"cnpj-2025-0{i}-2025010{i}000000.duckdb" for i in (1, 2, 3)]
    other = settings.data_dir / "outro.duckdb"
    for path in [*old, other]:
        path.touch()
    new = build(sources, settings, keep=2)
    assert {p.name for p in settings.data_dir.glob("*.duckdb")} == {
        new.name,
        old[2].name,
        other.name,
    }


def test_removes_only_old_leftovers(sources, settings):
    settings.data_dir.mkdir()
    stale = settings.data_dir / "cnpj-2025-09-20250901000000.building"
    recent = settings.data_dir / "cnpj-2025-09-20250902000000.building"
    for path in (stale, recent):
        path.touch()
    os.utime(stale, (0, 0))
    build(sources, settings)
    assert (stale.exists(), recent.exists()) == (False, True)


def test_requires_all_files(sources):
    (sources / ESTAB).unlink()
    with pytest.raises(BuildError, match="estabelecimentos"):
        find_sources(sources)


def test_requires_matching_partitions(sources):
    (sources / "K3241.K03200Y1.D51011.ESTABELE").touch()
    with pytest.raises(BuildError, match="diverge"):
        find_sources(sources)
    (sources / "K3241.K03200Y1.D51011.ESTABELE").rename(sources / ESTAB.replace("Y0", "Y2"))
    with pytest.raises(BuildError, match="incompletas"):
        find_sources(sources)


def test_classify_and_date(sources):
    assert classify("F.K03200$W.SIMPLES.CSV.D51011") == "simples"
    assert classify("leia-me.txt") is None
    found = find_sources(sources)
    assert extraction_date(found, date(2027, 1, 1)) == date(2025, 10, 11)
