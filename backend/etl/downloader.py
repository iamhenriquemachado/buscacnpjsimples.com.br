"""Baixa e extrai os arquivos mensais publicados pela Receita Federal."""

import asyncio
import logging
import os
import re
import shutil
import xml.etree.ElementTree as ET  # noqa: S405 - a expansão de entidades é barrada abaixo
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

import httpx

logger = logging.getLogger("buscacnpj.etl")

DAV = "{DAV:}"
EXPECTED_FILES = frozenset(
    [f"{name}.zip" for name in (
        "Cnaes", "Motivos", "Municipios", "Naturezas", "Paises", "Qualificacoes", "Simples",
    )]
    + [f"{name}{i}.zip" for name in ("Empresas", "Estabelecimentos", "Socios") for i in range(10)]
)  # fmt: skip
MAX_PARALLEL = 3
MAX_ATTEMPTS = 5
CHUNK = 1024 * 1024
MAX_EXTRACTED_BYTES = 40 * 1024**3  # Por arquivo; barra ZIPs maliciosos.


class DownloadError(Exception):
    """Os arquivos do mês não puderam ser obtidos por completo."""


@dataclass(frozen=True)
class RemoteFile:
    name: str
    size: int
    etag: str


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=120.0), follow_redirects=True)


async def _propfind(client: httpx.AsyncClient, url: str) -> list[tuple[str, ET.Element]]:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = await client.request("PROPFIND", url, headers={"Depth": "1"})
            response.raise_for_status()
            break
        except httpx.HTTPError as exc:
            if attempt == MAX_ATTEMPTS:
                raise DownloadError(f"Não foi possível listar {url}: {exc}") from exc
            await asyncio.sleep(2**attempt)
    if b"<!DOCTYPE" in response.content or b"<!ENTITY" in response.content:
        raise DownloadError("Resposta inesperada do servidor da Receita")
    try:
        root = ET.fromstring(response.content)  # noqa: S314
    except ET.ParseError as exc:
        raise DownloadError("Resposta inesperada do servidor da Receita") from exc
    entries = []
    for item in root.iter(f"{DAV}response"):
        name = unquote(item.findtext(f"{DAV}href", "")).rstrip("/").rsplit("/", 1)[-1]
        entries.append((name, item))
    return entries


async def list_months(client: httpx.AsyncClient, share_url: str) -> list[str]:
    entries = await _propfind(client, f"{share_url}/")
    return sorted(name for name, _ in entries if re.fullmatch(r"\d{4}-\d{2}", name))


async def list_files(client: httpx.AsyncClient, share_url: str, month: str) -> list[RemoteFile]:
    files = []
    for name, item in await _propfind(client, f"{share_url}/{month}/"):
        size = next((e.text for e in item.iter(f"{DAV}getcontentlength")), None)
        etag = next((e.text for e in item.iter(f"{DAV}getetag")), None)
        if name in EXPECTED_FILES and size:
            files.append(RemoteFile(name, int(size), (etag or "").strip('"')))
    return files


async def resolve_month(
    client: httpx.AsyncClient, share_url: str, month: str | None
) -> tuple[str, list[RemoteFile]]:
    """Usa o mês pedido ou o mais recente que já esteja completo."""
    candidates = [month] if month else (await list_months(client, share_url))[:-4:-1]
    for candidate in candidates:
        files = await list_files(client, share_url, candidate)
        missing = EXPECTED_FILES - {f.name for f in files}
        if not missing:
            return candidate, files
        logger.warning("Mês %s incompleto: faltam %d arquivo(s)", candidate, len(missing))
    raise DownloadError("Nenhum mês completo disponível")


async def download_file(
    client: httpx.AsyncClient, url: str, remote: RemoteFile, target_dir: Path
) -> Path:
    """Baixa um arquivo, retomando de onde parou, e confere o tamanho publicado."""
    target = target_dir / remote.name
    if target.exists() and target.stat().st_size == remote.size:
        logger.info("%s já baixado", remote.name)
        return target

    # O ETag no nome impede emendar partes de versões diferentes do arquivo.
    tag = re.sub(r"[^0-9A-Za-z]", "", remote.etag)[:16]
    part = target_dir / f"{remote.name}.{tag}.part"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            done = part.stat().st_size if part.exists() else 0
            if done > remote.size:
                part.unlink()
                done = 0
            if done < remote.size:
                headers = {"Range": f"bytes={done}-"} if done else {}
                async with client.stream("GET", url, headers=headers) as response:
                    response.raise_for_status()
                    # Sem 206 o servidor ignorou o Range e mandou o arquivo inteiro.
                    mode = "ab" if response.status_code == 206 else "wb"
                    with part.open(mode) as output:
                        async for chunk in response.aiter_bytes(CHUNK):
                            await asyncio.to_thread(output.write, chunk)
            size = part.stat().st_size
            if size == remote.size:
                os.replace(part, target)
                logger.info("%s baixado (%.1f MB)", remote.name, size / 1e6)
                return target
            reason = f"tamanho {size}, esperado {remote.size}"
        except (httpx.HTTPError, OSError) as exc:
            reason = repr(exc)
        logger.warning("%s: tentativa %d falhou (%s)", remote.name, attempt, reason)
        if attempt < MAX_ATTEMPTS:
            await asyncio.sleep(2**attempt)
    raise DownloadError(f"Falha ao baixar {remote.name}")


def extract_zip(zip_path: Path, extract_dir: Path) -> list[Path]:
    """Extrai um ZIP plano. A leitura completa confere o CRC de cada arquivo."""
    extracted = []
    try:
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                name = info.filename
                if info.is_dir() or not re.fullmatch(r"[\w.$-]+", name) or name.startswith("."):
                    raise DownloadError(f"Nome inesperado em {zip_path.name}: {name!r}")
                if info.file_size > MAX_EXTRACTED_BYTES:
                    raise DownloadError(f"Arquivo grande demais em {zip_path.name}: {name}")
                target = extract_dir / name
                if not (target.exists() and target.stat().st_size == info.file_size):
                    part = extract_dir / f"{name}.part"
                    with archive.open(info) as source, part.open("wb") as output:
                        shutil.copyfileobj(source, output, CHUNK)
                    os.replace(part, target)
                extracted.append(target)
    except (zipfile.BadZipFile, EOFError, OSError) as exc:
        raise DownloadError(f"Não foi possível extrair {zip_path.name}: {exc}") from exc
    return extracted


async def download_month(
    share_url: str,
    data_dir: Path,
    month: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[str, Path]:
    """Baixa e extrai um mês. Devolve o mês e a pasta com os CSVs."""
    async with client or new_client() as http:
        month, files = await resolve_month(http, share_url, month)
        download_dir = data_dir / "downloads" / month
        extract_dir = data_dir / "extract" / month
        download_dir.mkdir(parents=True, exist_ok=True)
        extract_dir.mkdir(parents=True, exist_ok=True)
        total = sum(f.size for f in files)
        logger.info("Mês %s: %d arquivos, %.1f GB", month, len(files), total / 1e9)

        downloads = asyncio.Semaphore(MAX_PARALLEL)

        async def process(remote: RemoteFile) -> None:
            async with downloads:
                path = await download_file(
                    http, f"{share_url}/{month}/{remote.name}", remote, download_dir
                )
                try:
                    await asyncio.to_thread(extract_zip, path, extract_dir)
                except DownloadError:
                    # ZIP corrompido com tamanho certo: descarta para baixar de novo.
                    path.unlink(missing_ok=True)
                    raise

        # Espera todos: uma falha não desperdiça os downloads em andamento.
        results = await asyncio.gather(*(process(f) for f in files), return_exceptions=True)
        errors = [r for r in results if isinstance(r, BaseException)]
        if errors:
            raise DownloadError(f"{len(errors)} arquivo(s) com falha") from errors[0]
    return month, extract_dir
