"""Parsing de valores no formato brasileiro, nulos disfarçados, assinaturas de formato
e a escada de normalizações usada para comparar chaves entre tabelas."""
from __future__ import annotations

import datetime as dt
import math
import re

from .vocab import MONTHS, UF_BY_NAME, UF_NAMES, strip_accents

NULL_TOKENS = {
    "-", "--", "---", "n/a", "na", "n.a.", "n.a", "nd", "n/d", "#n/d", "#n/a", "#ref!", "#valor!", "#value!",
    "#div/0!", "#nome?", "#name?", "#num!", "#nulo!", "#null!", "null", "none", "nan", "vazio", "s/i",
    "sem info", "sem informacao", "sem informação", "?", ".", "...", "—", "–", "x", "#erro", "#error",
}
# "x" é nulo só quando a coluna não é uma flag; tratado no normalizador
NULL_TOKENS_STRICT = NULL_TOKENS - {"x"}


def is_blank(v) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "") or (isinstance(v, float) and math.isnan(v))


def null_token(v) -> bool:
    return isinstance(v, str) and v.strip().lower() in NULL_TOKENS_STRICT


# ---------------------------------------------------------------- números
_CUR = re.compile(r"^(R\$|US\$|U\$|\$|€|£)\s*", re.I)
_RE_INT = re.compile(r"^\d+$")
_RE_BR_THOUS = re.compile(r"^\d{1,3}(\.\d{3})+(,\d+)?$")      # 1.234.567,89
_RE_BR_DEC = re.compile(r"^\d+,\d+$")                          # 1234,5  (ambíguo se 3 casas)
_RE_US_THOUS = re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$")       # 1,234,567.89
_RE_US_DEC = re.compile(r"^\d+\.\d+$")                         # 1234.5  (ambíguo se 3 casas)
_RE_SCI = re.compile(r"^\d+(\.\d+)?[eE][+-]?\d+$")


def classify_number(s: str):
    """Retorna (kind, negative, percent, currency, core) ou None.
    kind ∈ int | br | us | amb_dot | amb_comma | sci"""
    t = s.strip().replace(" ", " ")
    if not t:
        return None
    currency = False
    m = _CUR.match(t)
    if m:
        currency = True
        t = t[m.end():]
    t = t.strip()
    neg = False
    if t.startswith("(") and t.endswith(")"):
        neg, t = True, t[1:-1].strip()
    if t.startswith("-") or t.startswith("−"):
        neg, t = True, t[1:].strip()
    elif t.startswith("+"):
        t = t[1:].strip()
    if t.endswith("-"):
        neg, t = True, t[:-1].strip()
    if not currency:
        m = _CUR.match(t)
        if m:
            currency, t = True, t[m.end():].strip()
    pct = False
    if t.endswith("%"):
        pct, t = True, t[:-1].strip()
    t = t.replace(" ", "")
    if not t or not t[0].isdigit():
        return None
    if _RE_INT.match(t):
        kind = "int"
    elif _RE_BR_THOUS.match(t):
        # 1.234 (3 casas, sem vírgula) é ambíguo
        kind = "amb_dot" if ("," not in t and t.count(".") == 1) else "br"
    elif _RE_US_THOUS.match(t):
        kind = "amb_comma" if ("." not in t and t.count(",") == 1) else "us"
    elif _RE_BR_DEC.match(t):
        kind = "br"
    elif _RE_US_DEC.match(t):
        kind = "us"
    elif _RE_SCI.match(t):
        kind = "sci"
    else:
        return None
    return kind, neg, pct, currency, t


def number_from(cls, style: str) -> float:
    kind, neg, pct, _cur, t = cls
    if kind == "int":
        v = float(int(t))
    elif kind == "sci":
        v = float(t)
    elif kind == "br" or (kind == "amb_dot" and style == "br") or (kind == "amb_comma" and style == "br"):
        v = float(t.replace(".", "").replace(",", "."))
    else:  # us
        v = float(t.replace(",", ""))
    if neg:
        v = -v
    if pct:
        v = v / 100.0
    return v


# ---------------------------------------------------------------- datas
_RE_DMY = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?$")
_RE_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?Z?$")
_RE_MY = re.compile(r"^(\d{1,2})[/\-.](\d{4})$")
_RE_YM = re.compile(r"^(\d{4})[/\-.](\d{1,2})$")
_RE_MON_Y = re.compile(r"^([a-zç]{3,9})\.?[/\-\s.]*(?:de\s+)?(\d{2}|\d{4})$")
_RE_D_MON_Y = re.compile(r"^(\d{1,2})[/\-\s.]*(?:de\s+)?([a-zç]{3,9})\.?[/\-\s.]*(?:de\s+)?(\d{2}|\d{4})$")


def _year(y: str) -> int:
    yi = int(y)
    if len(y) == 2:
        yi += 2000 if yi < 70 else 1900
    return yi


def classify_date(s: str):
    """Retorna (kind, parts) ou None. kind ∈ dmy | iso | my | ym | mon_y | d_mon_y"""
    t = strip_accents(s.strip().lower())
    if len(t) < 5 or len(t) > 25:
        return None
    m = _RE_ISO.match(t)
    if m:
        return "iso", m.groups()
    m = _RE_DMY.match(t)
    if m:
        return "dmy", m.groups()
    m = _RE_MY.match(t)
    if m and 1 <= int(m.group(1)) <= 12:
        return "my", m.groups()
    m = _RE_YM.match(t)
    if m and 1 <= int(m.group(2)) <= 12 and 1900 <= int(m.group(1)) <= 2100:
        return "ym", m.groups()
    m = _RE_MON_Y.match(t)
    if m and m.group(1) in MONTHS:
        return "mon_y", m.groups()
    m = _RE_D_MON_Y.match(t)
    if m and m.group(2) in MONTHS:
        return "d_mon_y", m.groups()
    return None


def date_from(cls, day_first: bool = True):
    """Retorna (datetime, grain) ou None."""
    kind, g = cls
    try:
        if kind == "iso":
            y, mo, d, hh, mm, ss = g
            if hh is not None:
                return dt.datetime(int(y), int(mo), int(d), int(hh), int(mm), int(ss or 0)), "datetime"
            return dt.datetime(int(y), int(mo), int(d)), "day"
        if kind == "dmy":
            a, b, y, hh, mm, ss = g
            d, mo = (int(a), int(b)) if day_first else (int(b), int(a))
            if hh is not None:
                return dt.datetime(_year(y), mo, d, int(hh), int(mm), int(ss or 0)), "datetime"
            return dt.datetime(_year(y), mo, d), "day"
        if kind == "my":
            mo, y = g
            return dt.datetime(int(y), int(mo), 1), "month"
        if kind == "ym":
            y, mo = g
            return dt.datetime(int(y), int(mo), 1), "month"
        if kind == "mon_y":
            mon, y = g
            return dt.datetime(_year(y), MONTHS[mon], 1), "month"
        if kind == "d_mon_y":
            d, mon, y = g
            return dt.datetime(_year(y), MONTHS[mon], int(d)), "day"
    except (ValueError, KeyError):
        return None
    return None


def parse_period_label(s) -> tuple | None:
    """Rótulo de período em cabeçalho ou nome de aba: 'Jan', 'Jan/25', '2024', 'T1 2025', '03/2025'.
    Retorna (kind, value): ('date', datetime, grain) | ('month', n) | ('year', y) | ('quarter', y|None, q)."""
    if s is None:
        return None
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        if float(s).is_integer() and 1990 <= int(s) <= 2100:
            return ("year", int(s))
        return None
    if isinstance(s, (dt.date, dt.datetime)):
        d = s if isinstance(s, dt.datetime) else dt.datetime(s.year, s.month, s.day)
        return ("date", d, "month" if d.day == 1 else "day")
    t = strip_accents(str(s).strip().lower())
    if not t:
        return None
    if re.fullmatch(r"(19|20)\d{2}", t):
        return ("year", int(t))
    if t.rstrip(".") in MONTHS:
        return ("month", MONTHS[t.rstrip(".")])
    m = re.fullmatch(r"(?:(\d{4})\s*[-/ ]?\s*)?(?:t|q|tri|trim)\s*([1-4])(?:\s*[-/ ]?\s*(\d{4}))?", t) or \
        re.fullmatch(r"(?:(\d{4})\s*[-/ ]?\s*)?([1-4])\s*[ºo°]?\s*(?:tri|trim|trimestre)(?:\s*[-/ ]?\s*(?:de\s+)?(\d{4}))?", t)
    if m:
        y = m.group(1) or m.group(3)
        return ("quarter", int(y) if y else None, int(m.group(2)))
    c = classify_date(t)
    if c:
        r = date_from(c)
        if r:
            return ("date", r[0], r[1])
    return None


# ---------------------------------------------------------------- formatos e chaves
def signature(v: str, collapse: bool = False, maxlen: int = 24) -> str:
    """'PRD-00931' -> 'LLL-DDDDD' (collapse=True -> 'L-D')."""
    out = []
    for ch in str(v)[:maxlen]:
        if ch.isdigit():
            c = "D"
        elif ch.isalpha():
            c = "L"
        elif ch.isspace():
            c = " "
        else:
            c = ch
        if collapse and out and out[-1] == c:
            continue
        out.append(c)
    return "".join(out)


def canon(v) -> str | None:
    """Representação textual canônica de um valor já tipado (nível 0 = exato)."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v):
            return None
        if v.is_integer():
            return str(int(v))
        return repr(v)
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S") if (v.hour or v.minute or v.second) else v.strftime("%Y-%m-%d")
    if isinstance(v, dt.date):
        return v.strftime("%Y-%m-%d")
    return str(v)


def _n1(s: str) -> str:
    return re.sub(r"\s+", " ", strip_accents(s).upper().strip())


def _n2(s: str) -> str | None:
    t = s.strip()
    m = re.fullmatch(r"0*(\d+)(?:[.,]0+)?", t)
    if m:
        return m.group(1) or "0"
    return None


def _n3(s: str) -> str | None:
    d = re.sub(r"\D", "", s)
    if len(d) < 1 or len(d) < 0.5 * len(re.sub(r"\s", "", s)):
        return None
    return d.lstrip("0") or "0"


def _n4(s: str) -> str | None:
    m = re.search(r"\d+", s)
    if not m:
        return None
    return m.group(0).lstrip("0") or "0"


def _n5(s: str) -> str | None:
    t = _n1(s)
    if t in UF_NAMES:
        return t
    if t in UF_BY_NAME:
        return UF_BY_NAME[t]
    return t


# (nome, função, peso da evidência)
LEVELS = [
    ("exata", lambda s: s, 1.0),
    ("espaços, maiúsculas e acentos", _n1, 0.97),
    ("numérica canônica", _n2, 0.95),
    ("só dígitos", _n3, 0.90),
    ("primeiro número do texto", _n4, 0.78),
    ("dicionário (UF ↔ nome)", _n5, 0.85),
]


def normalize_level(s: str | None, level: int) -> str | None:
    if s is None:
        return None
    try:
        return LEVELS[level][1](s)
    except Exception:
        return None
