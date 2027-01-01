"""Ponteiro para a base publicada (`current.json`), compartilhado entre ETL e API."""

import json
import os
import re
from pathlib import Path

POINTER_NAME = "current.json"
DATASET_RE = re.compile(r"^cnpj-\d{4}-\d{2}-\d{14}\.duckdb$")


def _read(data_dir: Path) -> dict | None:
    try:
        pointer = json.loads((data_dir / POINTER_NAME).read_text("utf-8"))
    except FileNotFoundError:
        return None
    if not DATASET_RE.match(pointer["file"]):
        raise ValueError("current.json aponta para um arquivo inválido")
    return pointer


def read_pointer(data_dir: Path) -> Path | None:
    """Caminho da base atual, ou None se nada foi publicado."""
    pointer = _read(data_dir)
    return data_dir / pointer["file"] if pointer else None


def read_total(data_dir: Path) -> int:
    """Total de CNPJs da base atual; 0 se nada foi publicado."""
    pointer = _read(data_dir)
    return pointer["total_cnpjs"] if pointer else 0


def write_pointer(data_dir: Path, dataset: Path, total: int) -> None:
    """Troca a base atual de forma atômica."""
    tmp = data_dir / (POINTER_NAME + ".tmp")
    tmp.write_text(json.dumps({"file": dataset.name, "total_cnpjs": total}), "utf-8")
    os.replace(tmp, data_dir / POINTER_NAME)
