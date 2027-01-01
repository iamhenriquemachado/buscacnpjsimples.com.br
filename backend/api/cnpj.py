"""Normalização e validação de CNPJ, numérico ou alfanumérico (IN RFB 2.229/2024)."""

import re

_SEPARATORS = re.compile(r"[.\-/\s]")
_FORMAT = re.compile(r"[0-9A-Z]{12}[0-9]{2}")
_WEIGHTS = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)


def check_digits(base: str) -> str:
    """Calcula os dois dígitos verificadores dos 12 primeiros caracteres."""
    value = base
    for _ in range(2):
        weights = _WEIGHTS[-len(value) :]
        total = sum((ord(c) - 48) * w for c, w in zip(value, weights, strict=True))
        rest = total % 11
        value += "0" if rest < 2 else str(11 - rest)
    return value[-2:]


def normalize(raw: str) -> str | None:
    """Devolve o CNPJ com 14 caracteres, ou None se for inválido."""
    if len(raw) > 32:
        return None
    cnpj = _SEPARATORS.sub("", raw).upper()
    if not _FORMAT.fullmatch(cnpj) or check_digits(cnpj[:12]) != cnpj[12:]:
        return None
    return cnpj
