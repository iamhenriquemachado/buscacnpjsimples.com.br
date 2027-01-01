"""Baixa os dados da Receita, gera a base e a publica para a API.

Uso (na pasta backend): uv run python -m scripts.run_etl [--month AAAA-MM]
"""

import argparse
import asyncio
import logging
import re
import shutil
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import get_settings  # noqa: E402
from etl.builder import BuildError, build  # noqa: E402
from etl.downloader import DownloadError, download_month  # noqa: E402

logger = logging.getLogger("buscacnpj.etl")


def month_arg(value: str) -> str:
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise argparse.ArgumentTypeError("use o formato AAAA-MM")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", type=month_arg, help="mês AAAA-MM (padrão: o mais recente)")
    parser.add_argument("--source-dir", type=Path, help="pasta com CSVs já extraídos; não baixa")
    parser.add_argument(
        "--skip-download", action="store_true", help="usa os CSVs já extraídos de --month"
    )
    parser.add_argument("--keep", type=int, default=2, help="bases geradas a manter (padrão: 2)")
    parser.add_argument(
        "--cleanup", action="store_true", help="apaga ZIPs e CSVs baixados após publicar"
    )
    args = parser.parse_args(argv)
    if args.skip_download and not (args.month or args.source_dir):
        parser.error("--skip-download exige --month")
    if args.cleanup and args.source_dir:
        parser.error("--cleanup não se aplica a --source-dir")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = get_settings()
    month = args.month
    try:
        if args.source_dir:
            source = args.source_dir
        elif args.skip_download:
            source = settings.data_dir / "extract" / month
        else:
            month, source = asyncio.run(
                download_month(settings.share_url, settings.data_dir, month)
            )
        build(source, settings, month, args.keep)
    except (BuildError, DownloadError, OSError, duckdb.Error) as exc:
        logger.error("ETL interrompido; a base publicada não foi alterada. %s", exc)
        return 1

    if args.cleanup:
        for folder in ("downloads", "extract"):
            shutil.rmtree(settings.data_dir / folder / month, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
