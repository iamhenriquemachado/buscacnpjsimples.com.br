import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from api import repository
from api.main import create_app
from config import Settings
from etl.builder import build
from tests.conftest import make_cnpj, write_sources

CNPJ = make_cnpj("11111111")
SAMPLE = json.loads((Path(__file__).parents[1] / "database" / "sample.json").read_text("utf-8"))


@pytest.fixture(scope="module")
def client(built_settings):
    with TestClient(create_app(built_settings)) as client:
        yield client


def test_returns_company_in_sample_format(client):
    response = client.get(f"/cnpj/{CNPJ}")
    assert response.status_code == 200
    data = response.json()
    assert list(data) == list(SAMPLE)
    assert list(data["QSA"][0]) == list(SAMPLE["QSA"][0])
    assert data["cnpj"] == CNPJ
    assert data["razao_social"] == 'PADARIA "AÇÚCAR" LTDA'
    assert data["matriz_filial"] == "Matriz"
    assert data["situacao_cadastral"] == "Ativa"
    assert data["motivo_situacao_cadastral"] is None
    assert data["data_inicio_atividade"] == "2000-01-01"
    assert data["cnae_principal"] == "4711302 - Comércio varejista"
    assert data["cnaes_secundarios"] == [
        "4729601 - Comércio de bebidas",
        "4711302 - Comércio varejista",
    ]
    assert data["qualificacao_responsavel"] == "49 - Sócio-Administrador"
    assert data["logradouro"] == "RUA EXEMPLO"
    assert (data["municipio"], data["uf"], data["pais"]) == ("SAO PAULO", "SP", "BRASIL")
    assert data["telefones"] == [
        {"ddd": "11", "numero": "900000000", "is_fax": False},
        {"ddd": "11", "numero": "30000000", "is_fax": True},
    ]
    assert (data["opcao_simples"], data["opcao_mei"]) == (True, False)
    assert data["data_exclusao_simples"] is None
    assert data["QSA"][0]["faixa_etaria"] == "41 a 50 anos"
    assert data["QSA"][0]["representante_legal"] is None


def test_branch_and_company_without_simples(client):
    branch = client.get(f"/cnpj/{make_cnpj('11111111', '0002')}").json()
    assert branch["matriz_filial"] == "Filial"
    closed = client.get(f"/cnpj/{make_cnpj('22222222')}").json()
    assert closed["razao_social"] == "MARIA DA SILVA ***456789**"
    assert closed["motivo_situacao_cadastral"] == "EXTINCAO"
    assert (closed["opcao_simples"], closed["QSA"]) == (False, [])


@pytest.mark.parametrize("raw", ["12ABC34501DE35", "12.ABC.345/01DE-35", "12.abc.345%2F01de-35"])
def test_alphanumeric_and_punctuated(client, raw):
    data = client.get(f"/cnpj/{raw}").json()
    assert data["cnpj"] == "12ABC34501DE35"
    assert (data["municipio"], data["pais"]) == ("MIAMI", "ESTADOS UNIDOS")


@pytest.mark.parametrize("raw", ["1", "11111111000100", "' OR '1'='1", "x; DROP TABLE empresas"])
def test_invalid_cnpj(client, raw):
    response = client.get(f"/cnpj/{raw}")
    assert response.status_code == 400
    assert response.json()["erro"] == "cnpj_invalido"


def test_not_found_is_cached(client):
    for _ in range(2):
        response = client.get(f"/cnpj/{make_cnpj('99999999')}")
        assert response.status_code == 404
        assert response.json()["erro"] == "cnpj_nao_encontrado"


def test_unknown_route_and_method(client):
    assert client.get("/outra").json()["erro"] == "erro_http"
    assert client.post(f"/cnpj/{CNPJ}").status_code == 405


def test_headers_and_etag(client):
    response = client.get(f"/cnpj/{CNPJ}", headers={"Origin": "https://site.test"})
    assert response.headers["access-control-allow-origin"] == "*"
    assert response.headers["x-content-type-options"] == "nosniff"
    etag = response.headers["etag"]
    again = client.get(f"/cnpj/{CNPJ}", headers={"If-None-Match": f"W/{etag}"})
    assert (again.status_code, again.content) == (304, b"")


def test_status_and_health(client):
    status = client.get("/status").json()
    assert (status["referencia"], status["total_cnpjs"]) == ("2025-10", 4)
    assert status["data_extracao"] == "2025-10-11"
    assert client.get("/health").json() == {"status": "ok"}


def test_unavailable_without_dataset(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        for path in (f"/cnpj/{CNPJ}", "/status", "/health"):
            response = client.get(path)
            assert response.status_code == 503
            assert str(tmp_path) not in response.text


def test_internal_error_hides_details(built_settings, monkeypatch):
    def explode(*_):
        raise RuntimeError("segredo")

    monkeypatch.setattr(repository.Dataset, "find", explode)
    with TestClient(create_app(built_settings), raise_server_exceptions=False) as client:
        response = client.get(f"/cnpj/{CNPJ}")
    assert response.status_code == 500
    assert "segredo" not in response.text


def test_new_dataset_is_loaded_without_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(repository, "POINTER_CHECK_SECONDS", 0)
    settings = Settings(data_dir=tmp_path / "data", etl_memory_limit="512MB", etl_threads=2)
    sources = write_sources(tmp_path / "csv")
    with TestClient(create_app(settings)) as client:
        assert client.get("/status").status_code == 503
        build(sources, settings, "2025-10")
        assert client.get("/status").json()["referencia"] == "2025-10"
        build(sources, settings, "2025-11")
        assert client.get("/status").json()["referencia"] == "2025-11"


def test_broken_pointer_keeps_current_dataset(built_settings, tmp_path, monkeypatch):
    monkeypatch.setattr(repository, "POINTER_CHECK_SECONDS", 0)
    shutil.copytree(built_settings.data_dir, tmp_path / "data")
    with TestClient(create_app(Settings(data_dir=tmp_path / "data"))) as client:
        assert client.get("/status").status_code == 200
        (tmp_path / "data/current.json").write_text('{"file": "../../etc/passwd"}')
        assert client.get("/status").status_code == 200


def limited_client(settings, trusted):
    settings = Settings(data_dir=settings.data_dir, rate_limit_per_second=3)
    return TestClient(ProxyHeadersMiddleware(create_app(settings), trusted_hosts=trusted))


def test_rate_limit_response(built_settings):
    with limited_client(built_settings, "127.0.0.1") as client:
        # IP falsificado por um cliente que não é o proxy: não muda nada.
        codes = [
            client.get(f"/cnpj/{CNPJ}", headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code
            for i in range(20)
        ]
        response = client.get(f"/cnpj/{CNPJ}", headers={"Origin": "https://site.test"})
        assert codes[-1] == response.status_code == 429
        assert int(response.headers["retry-after"]) > 0
        assert response.headers["access-control-allow-origin"] == "*"
        assert client.get("/health").status_code == 200


def test_rate_limit_uses_ip_from_trusted_proxy(built_settings):
    with limited_client(built_settings, "testclient") as client:
        for i in range(20):
            headers = {"X-Forwarded-For": f"9.9.9.{i}"}
            assert client.get(f"/cnpj/{CNPJ}", headers=headers).status_code == 200
