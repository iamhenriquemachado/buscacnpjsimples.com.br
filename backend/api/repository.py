"""Consulta de um CNPJ na base DuckDB somente leitura."""

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb

from config import Settings
from dataset import read_pointer

logger = logging.getLogger("buscacnpj.api")

POINTER_CHECK_SECONDS = 30
LOOKUP_TABLES = ("cnaes", "motivos", "municipios", "naturezas", "paises", "qualificacoes")

MATRIZ_FILIAL = {"1": "Matriz", "2": "Filial"}
SITUACAO = {"1": "Nula", "2": "Ativa", "3": "Suspensa", "4": "Inapta", "8": "Baixada"}
PORTE = {
    "0": "Não informado",
    "1": "Microempresa (ME)",
    "3": "Empresa de Pequeno Porte (EPP)",
    "5": "Demais",
}
TIPO_SOCIO = {"1": "Pessoa Jurídica", "2": "Pessoa Física", "3": "Estrangeiro"}
FAIXA_ETARIA = {
    "0": "Não se aplica",
    "1": "0 a 12 anos",
    "2": "13 a 20 anos",
    "3": "21 a 30 anos",
    "4": "31 a 40 anos",
    "5": "41 a 50 anos",
    "6": "51 a 60 anos",
    "7": "61 a 70 anos",
    "8": "71 a 80 anos",
    "9": "Mais de 80 anos",
}
SIM_NAO = {"S": True, "N": False}


class DatasetUnavailable(Exception):
    """Nenhuma base publicada ou a base não pôde ser aberta."""


@dataclass(frozen=True, slots=True)
class CachedResponse:
    body: bytes
    etag: str


def _key(code: str) -> str:
    """Códigos aparecem com e sem zeros à esquerda ("08" e "8")."""
    return code.lstrip("0") or "0"


def _describe(table: dict[str, str], code: str | None) -> str | None:
    return None if code is None else table.get(_key(code), code)


def _labelled(table: dict[str, str], code: str | None) -> str | None:
    if code is None:
        return None
    description = table.get(_key(code))
    return f"{code} - {description}" if description else code


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


class Dataset:
    """Uma versão da base: conexão, tabelas de códigos e cache próprios."""

    def __init__(self, path: Path, settings: Settings):
        self.path = path
        self._conn = duckdb.connect(
            str(path),
            read_only=True,
            config={
                "memory_limit": settings.api_memory_limit,
                "threads": settings.api_threads,
                "enable_external_access": False,
            },
        )
        self._local = threading.local()
        self._cache: OrderedDict[str, CachedResponse | None] = OrderedDict()
        self._cache_size = settings.cache_size
        self._lock = threading.Lock()
        self.lookups = {
            table: {
                _key(code): description
                for code, description in self._conn.execute(
                    f"SELECT codigo, descricao FROM {table}"
                ).fetchall()
            }
            for table in LOOKUP_TABLES
        }
        self.info = self._one("SELECT * FROM metadados", [])

    def _cursor(self) -> duckdb.DuckDBPyConnection:
        # Conexões DuckDB não são compartilháveis entre threads; cursores são por thread.
        cursor = getattr(self._local, "cursor", None)
        if cursor is None:
            cursor = self._local.cursor = self._conn.cursor()
        return cursor

    def _all(self, sql: str, params: list[str]) -> list[dict]:
        result = self._cursor().execute(sql, params)
        names = [column[0] for column in result.description]
        return [dict(zip(names, row, strict=True)) for row in result.fetchall()]

    def _one(self, sql: str, params: list[str]) -> dict | None:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    def cached(self, cnpj: str) -> tuple[bool, CachedResponse | None]:
        with self._lock:
            if cnpj not in self._cache:
                return False, None
            self._cache.move_to_end(cnpj)
            return True, self._cache[cnpj]

    def fetch(self, cnpj: str) -> CachedResponse | None:
        """Consulta a base e guarda o JSON pronto (ou a ausência) no cache."""
        company = self.find(cnpj)
        response = None
        if company is not None:
            body = json.dumps(company, ensure_ascii=False, separators=(",", ":")).encode()
            digest = hashlib.sha256(body).hexdigest()[:32]
            response = CachedResponse(body, f'"{digest}"')
        with self._lock:
            self._cache[cnpj] = response
            self._cache.move_to_end(cnpj)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return response

    def find(self, cnpj: str) -> dict | None:
        basico, ordem, dv = cnpj[:8], cnpj[8:12], cnpj[12:]
        est = self._one(
            "SELECT * FROM estabelecimentos "
            "WHERE cnpj_basico = ? AND cnpj_ordem = ? AND cnpj_dv = ? LIMIT 1",
            [basico, ordem, dv],
        )
        if est is None:
            return None
        emp = self._one("SELECT * FROM empresas WHERE cnpj_basico = ? LIMIT 1", [basico]) or {}
        sim = self._one("SELECT * FROM simples WHERE cnpj_basico = ? LIMIT 1", [basico])
        socios = self._all("SELECT * FROM socios WHERE cnpj_basico = ?", [basico])
        return self._assemble(cnpj, est, emp, sim, socios)

    def _country(self, code: str | None, abroad: bool) -> str | None:
        # A Receita só preenche o país quando ele é estrangeiro.
        if code is None:
            return None if abroad else "BRASIL"
        return _describe(self.lookups["paises"], code)

    def _assemble(
        self, cnpj: str, est: dict, emp: dict, sim: dict | None, socios: list[dict]
    ) -> dict:
        tables = self.lookups
        motivo = est["motivo_situacao_cadastral"]
        secundarios = [
            _labelled(tables["cnaes"], code.strip())
            for code in (est["cnae_fiscal_secundaria"] or "").split(",")
            if code.strip()
        ]
        telefones = [
            {"ddd": est[ddd], "numero": est[numero], "is_fax": is_fax}
            for ddd, numero, is_fax in (
                ("ddd_1", "telefone_1", False),
                ("ddd_2", "telefone_2", False),
                ("ddd_fax", "fax", True),
            )
            if est[numero]
        ]
        logradouro = " ".join(p for p in (est["tipo_logradouro"], est["logradouro"]) if p)
        # Quem não consta no arquivo do Simples nunca optou pelo regime.
        sim = sim or {"opcao_simples": "N", "opcao_mei": "N"}

        return {
            "cnpj": cnpj,
            "razao_social": emp.get("razao_social"),
            "nome_fantasia": est["nome_fantasia"],
            "matriz_filial": _describe(MATRIZ_FILIAL, est["identificador_matriz_filial"]),
            "situacao_cadastral": _describe(SITUACAO, est["situacao_cadastral"]),
            "data_situacao_cadastral": _iso(est["data_situacao_cadastral"]),
            "motivo_situacao_cadastral": (
                None
                if motivo is None or _key(motivo) == "0"
                else _describe(tables["motivos"], motivo)
            ),
            "data_inicio_atividade": _iso(est["data_inicio_atividade"]),
            "cnae_principal": _labelled(tables["cnaes"], est["cnae_fiscal_principal"]),
            "cnaes_secundarios": secundarios,
            "cnaes_secundarios_count": len(secundarios),
            "natureza_juridica": _labelled(tables["naturezas"], emp.get("natureza_juridica")),
            "qualificacao_responsavel": _labelled(
                tables["qualificacoes"], emp.get("qualificacao_responsavel")
            ),
            "capital_social": emp.get("capital_social"),
            "porte_empresa": _describe(PORTE, emp.get("porte_empresa")),
            "ente_federativo_responsavel": emp.get("ente_federativo_responsavel"),
            "logradouro": logradouro or None,
            "numero": est["numero"],
            "complemento": est["complemento"],
            "bairro": est["bairro"],
            "cep": est["cep"],
            "municipio": est["nome_cidade_exterior"]
            or _describe(tables["municipios"], est["municipio"]),
            "uf": est["uf"],
            "pais": self._country(est["pais"], abroad=est["uf"] == "EX"),
            "email": est["correio_eletronico"],
            "telefones": telefones,
            "situacao_especial": est["situacao_especial"],
            "data_situacao_especial": _iso(est["data_situacao_especial"]),
            "opcao_simples": SIM_NAO.get(sim["opcao_simples"]),
            "data_opcao_simples": _iso(sim.get("data_opcao_simples")),
            "data_exclusao_simples": _iso(sim.get("data_exclusao_simples")),
            "opcao_mei": SIM_NAO.get(sim["opcao_mei"]),
            "data_opcao_mei": _iso(sim.get("data_opcao_mei")),
            "data_exclusao_mei": _iso(sim.get("data_exclusao_mei")),
            "QSA": [self._partner(s) for s in socios],
        }

    def _partner(self, s: dict) -> dict:
        representante = s["nome_representante"]
        qualificacoes = self.lookups["qualificacoes"]
        return {
            "nome_socio": s["nome_socio"],
            "cnpj_cpf_socio": s["cnpj_cpf_socio"],
            "identificador_socio": _describe(TIPO_SOCIO, s["identificador_socio"]),
            "qualificacao_socio": _describe(qualificacoes, s["qualificacao_socio"]),
            "data_entrada_sociedade": _iso(s["data_entrada_sociedade"]),
            "pais_socio": self._country(s["pais"], abroad=s["identificador_socio"] == "3"),
            "representante_legal": representante,
            "qualificacao_representante": (
                _describe(qualificacoes, s["qualificacao_representante_legal"])
                if representante
                else None
            ),
            "faixa_etaria": _describe(FAIXA_ETARIA, s["faixa_etaria"]),
        }


class Repository:
    """Entrega a base atual e troca para uma nova, sem reiniciar, quando publicada."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self._dataset: Dataset | None = None
        self._checked_at = float("-inf")
        self._lock = threading.Lock()

    def dataset(self) -> Dataset:
        if time.monotonic() - self._checked_at > POINTER_CHECK_SECONDS:
            # Só uma thread recarrega; as demais seguem com a base já aberta.
            if self._lock.acquire(blocking=self._dataset is None):
                try:
                    self._refresh()
                finally:
                    self._lock.release()
        if self._dataset is None:
            raise DatasetUnavailable
        return self._dataset

    def _refresh(self) -> None:
        if time.monotonic() - self._checked_at <= POINTER_CHECK_SECONDS:
            return
        try:
            path = read_pointer(self._settings.data_dir)
            if path and (self._dataset is None or path != self._dataset.path):
                self._dataset = Dataset(path, self._settings)
                logger.info("Base carregada: %s", path.name)
        except (OSError, ValueError, KeyError, duckdb.Error):
            logger.exception("Falha ao carregar a base publicada")
        # Sem base, tenta de novo na próxima requisição.
        if self._dataset is not None:
            self._checked_at = time.monotonic()
