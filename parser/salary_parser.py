from __future__ import annotations

import re
from models import Salary


def _num(v: str) -> float | None:
    d = re.sub(r"[^\d]", "", v)
    return float(d) if d else None


def parse_salary(raw: str | None) -> Salary:
    s = Salary(raw=raw)
    if not raw:
        return s
    t = raw.lower()
    if "на руки" in t:
        s.gross = False
    if "до вычета налогов" in t:
        s.gross = True
    if any(x in t for x in ["₽", "руб", "rur"]):
        s.currency = "RUR"
    elif any(x in t for x in ["$", "usd"]):
        s.currency = "USD"
    elif any(x in t for x in ["€", "eur"]):
        s.currency = "EUR"
    m = re.search(r"от\s*([\d\s]+)", t)
    if m:
        s.value_from = _num(m.group(1))
    m = re.search(r"до\s*([\d\s]+)", t)
    if m:
        s.value_to = _num(m.group(1))
    m = re.search(r"([\d\s]+)\s*[–-]\s*([\d\s]+)", t)
    if m:
        s.value_from = _num(m.group(1))
        s.value_to = _num(m.group(2))
    return s
