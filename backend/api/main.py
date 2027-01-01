"""API pública de consulta de CNPJ."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api.cnpj import normalize
from api.ratelimit import RateLimiter
from api.repository import DatasetUnavailable, Repository
from config import Settings, get_settings

CACHE_CONTROL = "public, max-age=3600"
MESSAGES = {404: "Recurso não encontrado.", 405: "Método não permitido."}


def error(status: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(
        {"erro": code, "mensagem": message},
        status_code=status,
        headers={"Cache-Control": "no-store", **(headers or {})},
    )


class GuardMiddleware:
    """Aplica o limite por IP e os cabeçalhos de segurança."""

    def __init__(self, app: ASGIApp, limiter: RateLimiter):
        self.app = app
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_secure(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [
                    *message["headers"],
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                ]
            await send(message)

        if scope["path"] != "/health":
            # O uvicorn só troca este IP pelo X-Forwarded-For vindo do proxy confiável.
            ip = scope["client"][0] if scope.get("client") else "desconhecido"
            wait = self.limiter.hit(ip)
            if wait:
                response = error(
                    429,
                    "limite_excedido",
                    f"Limite de {self.limiter.per_second} requisições por segundo excedido. "
                    f"Tente novamente em {wait} segundos.",
                    {"Retry-After": str(wait)},
                )
                await response(scope, receive, send_secure)
                return
        await self.app(scope, receive, send_secure)


def etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    tags = [tag.strip().removeprefix("W/") for tag in header.split(",")]
    return "*" in tags or etag in tags


def create_app(settings: Settings | None = None, limiter: RateLimiter | None = None) -> FastAPI:
    settings = settings or get_settings()
    repository = Repository(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Abre a base antes da primeira requisição; sem base, a API responde 503.
        try:
            await run_in_threadpool(repository.dataset)
        except DatasetUnavailable:
            pass
        yield

    app = FastAPI(
        title="Busca CNPJ Simples",
        version="1.0.0",
        description="Consulta pública de CNPJ com dados abertos da Receita Federal.",
        lifespan=lifespan,
    )
    app.add_middleware(
        GuardMiddleware, limiter=limiter or RateLimiter(settings.rate_limit_per_second)
    )
    # Adicionado por último para ficar por fora: respostas 429 também levam CORS.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET"],
        expose_headers=["Retry-After", "ETag"],
    )

    @app.exception_handler(DatasetUnavailable)
    async def unavailable(_: Request, __: DatasetUnavailable) -> JSONResponse:
        return error(503, "base_indisponivel", "Base de dados indisponível.", {"Retry-After": "60"})

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        message = MESSAGES.get(exc.status_code, "Requisição inválida.")
        return error(exc.status_code, "erro_http", message, dict(exc.headers or {}))

    @app.exception_handler(Exception)
    async def internal_error(_: Request, __: Exception) -> JSONResponse:
        return error(500, "erro_interno", "Erro interno.")

    # `:path` aceita a barra do CNPJ com pontuação: 00.000.000/0001-91.
    @app.get("/cnpj/{cnpj:path}", summary="Consulta um CNPJ")
    async def get_cnpj(cnpj: str, request: Request) -> Response:
        normalized = normalize(cnpj)
        if normalized is None:
            return error(
                400, "cnpj_invalido", "CNPJ inválido. Confira os caracteres e o dígito verificador."
            )
        dataset = await run_in_threadpool(repository.dataset)
        found, response = dataset.cached(normalized)
        if not found:
            response = await run_in_threadpool(dataset.fetch, normalized)
        if response is None:
            return error(404, "cnpj_nao_encontrado", "CNPJ não encontrado na base.")
        headers = {"ETag": response.etag, "Cache-Control": CACHE_CONTROL}
        if etag_matches(request.headers.get("if-none-match"), response.etag):
            return Response(status_code=304, headers=headers)
        return Response(response.body, media_type="application/json", headers=headers)

    @app.get("/status", summary="Informações da base publicada")
    async def status() -> JSONResponse:
        info = (await run_in_threadpool(repository.dataset)).info
        return JSONResponse(
            {
                "referencia": info["referencia"],
                "data_extracao": info["data_extracao"].isoformat(),
                "atualizado_em": info["gerado_em"].isoformat(timespec="seconds") + "Z",
                "total_cnpjs": info["total_cnpjs"],
            },
            headers={"Cache-Control": "public, max-age=300"},
        )

    @app.get("/health", include_in_schema=False)
    async def health() -> dict:
        await run_in_threadpool(repository.dataset)
        return {"status": "ok"}

    return app


app = create_app()
