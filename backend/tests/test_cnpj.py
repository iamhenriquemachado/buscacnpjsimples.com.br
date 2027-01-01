import pytest

from api.cnpj import check_digits, normalize


@pytest.mark.parametrize(
    "raw",
    ["00000000000191", "00.000.000/0001-91", "00.000.000/000191", " 00 000 000 0001 91 "],
)
def test_accepts_documented_formats(raw):
    assert normalize(raw) == "00000000000191"


def test_accepts_official_alphanumeric_example():
    assert check_digits("12ABC34501DE") == "35"
    assert normalize("12.abc.345/01de-35") == "12ABC34501DE35"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "123",
        "00000000000192",
        "12ABC34501DE36",
        "12ABC34501DEA5",
        "000000000001910",
        "' OR 1=1 --",
        "٠٠٠٠٠٠٠٠٠٠٠١٩١",
        "0" * 10_000,
    ],
)
def test_rejects_invalid(raw):
    assert normalize(raw) is None
