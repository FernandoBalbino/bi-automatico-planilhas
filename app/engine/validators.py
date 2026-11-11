"""Detectores determinísticos de tipo semântico. Dígito verificador é prova, não palpite."""
from __future__ import annotations

import re

from .vocab import MONTHS, UF_NAMES, strip_accents


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def cpf_valid(s: str) -> bool:
    d = _digits(s)
    if len(d) < 11 and len(d) >= 9 and s.strip().isdigit():
        d = d.zfill(11)  # CPF guardado como número perde os zeros à esquerda
    if len(d) != 11 or d == d[0] * 11:
        return False
    nums = [int(c) for c in d]
    for i in (9, 10):
        tot = sum(nums[j] * ((i + 1) - j) for j in range(i))
        dv = (tot * 10) % 11
        if dv == 10:
            dv = 0
        if dv != nums[i]:
            return False
    return True


def cnpj_valid(s: str) -> bool:
    d = _digits(s)
    if len(d) < 14 and len(d) >= 12 and s.strip().isdigit():
        d = d.zfill(14)
    if len(d) != 14 or d == d[0] * 14:
        return False
    nums = [int(c) for c in d]
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6] + w1
    for w, pos in ((w1, 12), (w2, 13)):
        tot = sum(nums[i] * w[i] for i in range(len(w)))
        dv = 11 - (tot % 11)
        dv = 0 if dv >= 10 else dv
        if dv != nums[pos]:
            return False
    return True


_RE_CEP = re.compile(r"^\d{5}-?\d{3}$")
_RE_EMAIL = re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")
_RE_TEL = re.compile(r"^(\+?55\s?)?(\(?\d{2}\)?\s?)?9?\d{4}[-\s]?\d{4}$")
_RE_PLACA = re.compile(r"^[A-Z]{3}-?\d[A-Z0-9]\d{2}$")
_RE_NFE = re.compile(r"^\d{44}$")
_RE_NCM = re.compile(r"^\d{4}\.?\d{2}\.?\d{2}$")

WEEKDAYS = {"segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo",
            "seg", "ter", "qua", "qui", "sex", "sab", "dom",
            "segunda-feira", "terca-feira", "quarta-feira", "quinta-feira", "sexta-feira"}


def _uf(s: str) -> bool:
    t = strip_accents(s).upper().strip()
    return t in UF_NAMES or t in set(UF_NAMES.values())


def _month(s: str) -> bool:
    return strip_accents(s).lower().strip().rstrip(".") in MONTHS


def _weekday(s: str) -> bool:
    return strip_accents(s).lower().strip().rstrip(".") in WEEKDAYS


# nome -> (função, rótulo, papel sugerido)
DETECTORS = {
    "cpf": (cpf_valid, "CPF", "identificador"),
    "cnpj": (cnpj_valid, "CNPJ", "identificador"),
    "email": (lambda s: bool(_RE_EMAIL.match(s.strip())), "e-mail", "identificador"),
    "cep": (lambda s: bool(_RE_CEP.match(s.strip())), "CEP", "atributo"),
    "telefone": (lambda s: bool(_RE_TEL.match(s.strip())) and len(_digits(s)) >= 10, "telefone", "identificador"),
    "placa": (lambda s: bool(_RE_PLACA.match(s.strip().upper())), "placa de veículo", "identificador"),
    "nfe": (lambda s: bool(_RE_NFE.match(_digits(s))) and len(_digits(s)) == 44, "chave de NF-e", "identificador"),
    "uf": (_uf, "UF", "atributo"),
    "mes": (_month, "nome de mês", "tempo"),
    "dia_semana": (_weekday, "dia da semana", "atributo"),
}


def detect_semantic(values: list[str], is_numeric: bool) -> tuple[str | None, float, str | None]:
    """Retorna (tipo, % que passou, papel sugerido). Só aceita com >=95% dos valores."""
    if not values:
        return None, 0.0, None
    sample = values[:3000]
    n = len(sample)
    best = (None, 0.0, None)
    for key, (fn, _label, role) in DETECTORS.items():
        if is_numeric and key in ("email", "placa", "uf", "mes", "dia_semana", "cep"):
            continue
        if is_numeric and key == "telefone":
            continue
        ok = 0
        for v in sample:
            try:
                if fn(v):
                    ok += 1
            except Exception:
                pass
        rate = ok / n
        if rate > best[1]:
            best = (key, rate, role)
    # CPF e CNPJ misturados na mesma coluna
    if best[1] < 0.95:
        mixed = sum(1 for v in sample if cpf_valid(v) or cnpj_valid(v)) / n
        if mixed >= 0.95:
            return "cpf_cnpj", mixed, "identificador"
    if best[1] >= 0.95:
        return best
    return None, best[1], None


def semantic_label(key: str | None) -> str | None:
    if key is None:
        return None
    if key == "cpf_cnpj":
        return "CPF/CNPJ"
    return DETECTORS[key][1]
