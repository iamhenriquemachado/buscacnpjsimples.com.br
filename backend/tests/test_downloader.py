import asyncio
import io
import zipfile

import httpx
import pytest

from etl import downloader
from etl.downloader import (
    EXPECTED_FILES,
    DownloadError,
    RemoteFile,
    download_file,
    download_month,
    extract_zip,
    resolve_month,
)

SHARE = "https://rfb.test/dav"


def zip_bytes(name="DADOS.CSV", content=b'"1";"a"\n' * 100):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, content)
    return buffer.getvalue()


class FakeReceita:
    """Servidor WebDAV em memória."""

    def __init__(self, months):
        self.months = months
        self.requests = []
        self.intercept = None

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def handle(self, request):
        self.requests.append(request)
        path = request.url.path.removeprefix("/dav").strip("/")
        if request.method == "PROPFIND":
            return self.listing(path)
        if self.intercept and (response := self.intercept(request)):
            return response
        month, name = path.split("/")
        data = self.months[month][name]
        if range_header := request.headers.get("range"):
            start = int(range_header.removeprefix("bytes=").rstrip("-"))
            return httpx.Response(206, content=data[start:])
        return httpx.Response(200, content=data)

    def listing(self, path):
        if path and path not in self.months:
            return httpx.Response(404)
        items = (
            [(f"{path}/{n}", len(d)) for n, d in self.months[path].items()]
            if path
            else [(f"{m}/", None) for m in self.months] + [("cnpj.tar.gz", 9)]
        )
        body = "".join(
            f"<d:response><d:href>/dav/{href}</d:href><d:propstat><d:prop>"
            + (f"<d:getcontentlength>{size}</d:getcontentlength>" if size else "")
            + "<d:getetag>&quot;abc&quot;</d:getetag></d:prop></d:propstat></d:response>"
            for href, size in items
        )
        xml = f'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">{body}</d:multistatus>'
        return httpx.Response(207, text=xml)

    def gets(self):
        return [r for r in self.requests if r.method == "GET"]


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    async def instant(_):
        return None

    monkeypatch.setattr(downloader.asyncio, "sleep", instant)


@pytest.fixture
def full_month():
    return {name: zip_bytes(f"{name[:-4].upper()}.CSV") for name in EXPECTED_FILES}


def fetch(server, data, tmp_path, name="Cnaes.zip"):
    async def run():
        async with server.client() as client:
            remote = RemoteFile(name, len(data), "abc")
            return await download_file(client, f"{SHARE}/2026-12/{name}", remote, tmp_path)

    return asyncio.run(run())


def test_uses_latest_complete_month(full_month):
    partial = dict(list(full_month.items())[:5])
    server = FakeReceita({"2026-10": full_month, "2026-11": full_month, "2026-12": partial})

    async def run(month):
        async with server.client() as client:
            return (await resolve_month(client, SHARE, month))[0]

    assert asyncio.run(run(None)) == "2026-11"
    assert asyncio.run(run("2026-10")) == "2026-10"
    with pytest.raises(DownloadError):
        asyncio.run(run("2026-12"))


def test_downloads_and_extracts_month_once(full_month, tmp_path):
    server = FakeReceita({"2026-12": full_month})
    for _ in range(2):
        month, folder = asyncio.run(download_month(SHARE, tmp_path, client=server.client()))
    assert month == "2026-12"
    assert folder == tmp_path / "extract" / "2026-12"
    assert len(list(folder.iterdir())) == len(EXPECTED_FILES)
    assert len(server.gets()) == len(EXPECTED_FILES)


def test_resumes_partial_download(tmp_path):
    data = zip_bytes()
    server = FakeReceita({"2026-12": {"Cnaes.zip": data}})
    (tmp_path / "Cnaes.zip.abc.part").write_bytes(data[:50])
    assert fetch(server, data, tmp_path).read_bytes() == data
    assert server.gets()[0].headers["range"] == "bytes=50-"


def test_restarts_when_server_ignores_range(tmp_path):
    data = zip_bytes()
    server = FakeReceita({"2026-12": {"Cnaes.zip": data}})
    server.intercept = lambda request: httpx.Response(200, content=data)
    (tmp_path / "Cnaes.zip.abc.part").write_bytes(data[:50])
    assert fetch(server, data, tmp_path).read_bytes() == data


def test_recovers_from_truncated_response(tmp_path):
    data = zip_bytes()
    server = FakeReceita({"2026-12": {"Cnaes.zip": data}})
    server.intercept = lambda request: (
        httpx.Response(200, content=data[:30]) if len(server.gets()) == 1 else None
    )
    assert fetch(server, data, tmp_path).read_bytes() == data
    assert len(server.gets()) == 2


def test_gives_up_after_max_attempts(tmp_path):
    server = FakeReceita({})
    server.intercept = lambda request: httpx.Response(503)
    with pytest.raises(DownloadError):
        fetch(server, zip_bytes(), tmp_path)
    assert len(server.gets()) == downloader.MAX_ATTEMPTS
    assert not (tmp_path / "Cnaes.zip").exists()


def test_corrupt_zip_is_discarded(full_month, tmp_path):
    broken = bytearray(full_month["Cnaes.zip"])
    broken[45] ^= 0xFF
    full_month["Cnaes.zip"] = bytes(broken)
    server = FakeReceita({"2026-12": full_month})
    with pytest.raises(DownloadError):
        asyncio.run(download_month(SHARE, tmp_path, client=server.client()))
    assert not (tmp_path / "downloads/2026-12/Cnaes.zip").exists()
    assert not (tmp_path / "extract/2026-12/CNAES.CSV").exists()


@pytest.mark.parametrize("name", ["../fora.csv", "/abs.csv", "pasta/a.csv", "..", "C:x.csv"])
def test_rejects_unsafe_zip_paths(name, tmp_path):
    path = tmp_path / "mal.zip"
    path.write_bytes(zip_bytes(name))
    target = tmp_path / "out"
    target.mkdir()
    with pytest.raises(DownloadError, match="Nome inesperado"):
        extract_zip(path, target)
    assert list(target.iterdir()) == []
