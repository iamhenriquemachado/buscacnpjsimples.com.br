"""Configuração central, lida de variáveis de ambiente."""

import os
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent


def _int(name: str, default: int) -> int:
    return int(os.getenv(name) or default)


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(
        default_factory=lambda: Path(os.getenv("DATA_DIR") or BACKEND_DIR / "data").resolve()
    )
    # Compartilhamento público (Nextcloud) onde a Receita publica os arquivos.
    share_url: str = field(
        default_factory=lambda: (
            os.getenv("RFB_SHARE_URL")
            or "https://arquivos.receitafederal.gov.br/public.php/dav/files/YggdBLfdninEJX9"
        ).rstrip("/")
    )
    etl_memory_limit: str = field(default_factory=lambda: os.getenv("ETL_MEMORY_LIMIT") or "4GB")
    etl_threads: int = field(default_factory=lambda: _int("ETL_THREADS", 4))
    api_memory_limit: str = field(default_factory=lambda: os.getenv("API_MEMORY_LIMIT") or "1GB")
    api_threads: int = field(default_factory=lambda: _int("API_THREADS", 4))
    cache_size: int = field(default_factory=lambda: _int("CACHE_SIZE", 10_000))
    rate_limit_per_second: int = field(default_factory=lambda: _int("RATE_LIMIT_PER_SECOND", 50))


def get_settings() -> Settings:
    return Settings()
