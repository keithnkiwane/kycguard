"""ICAO 9303 check-digit method (weights 7-3-1), used to validate document numbers.

Simplification: KYCGuard applies this check to the document number of every
document type in the sample schema. Real systems validate the full machine-readable
zone (MRZ) of passports and use other formats for national IDs.
"""

WEIGHTS = (7, 3, 1)


def char_value(c: str) -> int:
    if c.isdigit():
        return int(c)
    if "A" <= c.upper() <= "Z":
        return ord(c.upper()) - ord("A") + 10
    if c == "<":
        return 0
    raise ValueError(f"invalid MRZ character: {c!r}")


def check_digit(field: str) -> int:
    return sum(char_value(c) * WEIGHTS[i % 3] for i, c in enumerate(field)) % 10


def is_valid(field: str, digit) -> bool:
    try:
        return check_digit(field) == int(digit)
    except (ValueError, TypeError):
        return False
