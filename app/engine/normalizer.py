"""Table Normalizer: encontra as tabelas dentro das abas e devolve colunas tipadas.

Trata: várias tabelas na mesma aba, cabeçalho fora da linha 1, cabeçalho em 2 linhas
(mesclas), linhas de total/subtotal, cabeçalho repetido, tabela cruzada (despivota),
abas com o mesmo layout (empilha), nulos disfarçados, números e datas no formato BR,
chaves com zeros à esquerda."""
from __future__ import annotations

import datetime as dt
import math
import re
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from .reader import Sheet, col_letter
from .values import (NULL_TOKENS_STRICT, canon, classify_date, classify_number, date_from, number_from,
                     parse_period_label)
from .vocab import MONTH_LABELS, norm_text, strip_accents, tokens


@dataclass
class Column:
    id: str
    name: str
    dtype: str                      # int | float | text | date | datetime
    values: list
    grain: str | None = None        # datas: day | month | quarter | year | datetime
    flags: dict = field(default_factory=dict)
    src_col: int | None = None      # coluna absoluta na aba (para evidência declarada)


@dataclass
class Table:
    id: str
    name: str
    sheet: str
    range: str
    columns: list[Column]
    n_rows: int
    lineage: dict = field(default_factory=dict)

    def col(self, cid: str) -> Column:
        for c in self.columns:
            if c.id == cid:
                return c
        raise KeyError(cid)


@dataclass
class RawTable:
    sheet: str
    r0: int
    c0: int
    r1: int
    c1: int
    header_vals: list               # valores crus do cabeçalho
    names: list[str]
    rows: list[list]
    src_cols: list[int | None]
    lineage: dict


TOTAL_RE = re.compile(r"^\s*(sub\s*-?\s*total|total(\s+geral)?|totais|soma\b|somat[oó]rio|grand\s+total|total\s+general)", re.I)
TOTAL_WORD_RE = re.compile(r"\b(sub\s*-?\s*total|total(\s+geral)?|totais)\b", re.I)   # "AGRESTE SUBTOTAL"
TOTAL_COL_RE = re.compile(r"^\s*(total(\s+geral)?|acumulado|soma|m[eé]dia|ytd|consolidado)\s*$", re.I)


# ------------------------------------------------------------------ grade e blocos
def _apply_merges(sheet: Sheet) -> list[list]:
    rows = sheet.rows
    if not sheet.merges:
        return rows
    width = max((len(r) for r in rows), default=0)
    grid = [list(r) + [None] * (width - len(r)) for r in rows]
    for (r0, c0, r1, c1) in sheet.merges:
        if r0 >= len(grid) or c0 >= width:
            continue
        v = grid[r0][c0]
        if v is None:
            continue
        for r in range(r0, min(r1, len(grid) - 1) + 1):
            for c in range(c0, min(c1, width - 1) + 1):
                if grid[r][c] is None:
                    grid[r][c] = v
    return grid


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    out, start = [], None
    for i, m in enumerate(mask):
        if m and start is None:
            start = i
        elif not m and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(mask)))
    return out


def _cut(occ, r0, r1, c0, c1, depth, out):
    sub = occ[r0:r1, c0:c1]
    ra = sub.any(axis=1)
    if not ra.any():
        return
    ri = np.where(ra)[0]
    r0, r1 = r0 + ri[0], r0 + ri[-1] + 1
    ca = occ[r0:r1, c0:c1].any(axis=0)
    ci = np.where(ca)[0]
    c0, c1 = c0 + ci[0], c0 + ci[-1] + 1
    sub = occ[r0:r1, c0:c1]
    if depth > 6:
        out.append((r0, r1, c0, c1))
        return
    bands = _runs(sub.any(axis=1))
    if len(bands) > 1:
        for a, b in bands:
            _cut(occ, r0 + a, r0 + b, c0, c1, depth + 1, out)
        return
    cb = _runs(sub.any(axis=0))
    if len(cb) > 1:
        for a, b in cb:
            _cut(occ, r0, r1, c0 + a, c0 + b, depth + 1, out)
        return
    out.append((r0, r1, c0, c1))


def find_blocks(grid: list[list]) -> list[tuple[int, int, int, int]]:
    if not grid:
        return []
    width = max((len(r) for r in grid), default=0)
    if width == 0:
        return []
    occ = np.zeros((len(grid), width), dtype=bool)
    for i, r in enumerate(grid):
        for j, v in enumerate(r):
            if v is not None:
                occ[i, j] = True
    out: list[tuple[int, int, int, int]] = []
    _cut(occ, 0, len(grid), 0, width, 0, out)
    out.sort()
    # junta blocos lado a lado com as mesmas linhas e 1 coluna vazia entre eles (coluna vazia no meio da tabela)
    merged = True
    while merged:
        merged = False
        for i in range(len(out)):
            for j in range(len(out)):
                if i == j:
                    continue
                a, b = out[i], out[j]
                if a[0] == b[0] and a[1] == b[1] and b[2] - a[3] == 1:
                    out[i] = (a[0], a[1], a[2], b[3])
                    out.pop(j)
                    merged = True
                    break
            if merged:
                break
    return out


# ------------------------------------------------------------------ cabeçalho
def _texty(v) -> bool:
    if v is None:
        return False
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return float(v).is_integer() and 1990 <= v <= 2100   # anos em cabeçalho de tabela cruzada
    if isinstance(v, (dt.date, dt.datetime)):
        return False
    s = str(v).strip()
    if len(s) > 80:
        return False
    if classify_number(s) is not None:
        return bool(re.fullmatch(r"(19|20)\d{2}", s))
    if classify_date(s) is not None:
        return bool(re.search(r"[a-z]", s, re.I))   # "Jan/2025" em cabeçalho sim; "15/03/2025" não
    return True


def _row_stats(row):
    filled = [v for v in row if v is not None]
    if not filled:
        return 0, 0.0, 0.0, 0
    texty = sum(_texty(v) for v in filled) / len(filled)
    # célula mesclada repete o valor nas vizinhas ("OBJETO" em C:D): repetição colada conta uma vez
    runs = [v for i, v in enumerate(filled) if i == 0 or str(v).strip().lower() != str(filled[i - 1]).strip().lower()]
    uniq = len({str(v).strip().lower() for v in filled}) / len(runs)
    return len(filled), texty, uniq, len(runs)


def _header_name(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return f"{MONTH_LABELS[v.month - 1]}/{v.year}" if getattr(v, "day", 1) == 1 else v.strftime("%d/%m/%Y")
    return re.sub(r"\s+", " ", str(v)).strip()


def _detect_header(block: list[list]):
    """Retorna (idx do cabeçalho, idx da linha superior combinada | None) ou (None, None)."""
    width = len(block[0]) if block else 0
    need = max(1, math.ceil(0.5 * width))
    for r in range(min(12, len(block) - 1)):
        nf, texty, uniq, runs = _row_stats(block[r])
        if runs >= need and texty >= 0.8 and uniq >= 0.9:   # título mesclado é um trecho só: nunca cabeçalho
            upper = None
            if r >= 1:
                pf, pt, pu, _ = _row_stats(block[r - 1])
                # um só valor repetido (título mesclado sobre a tabela) não distingue colunas: é preâmbulo
                distinct = len({str(v).strip().lower() for v in block[r - 1] if v is not None})
                if pf >= 2 and pt >= 0.8 and (pf < nf or pu < 0.9) and distinct >= 2:
                    upper = r - 1
            return r, upper
    return None, None


# ------------------------------------------------------------------ extração por aba
def _extract(sheet: Sheet, grid, blk) -> tuple[RawTable | None, list[str], bool]:
    """Retorna (tabela, textos soltos, sem_cabecalho)."""
    r0, r1, c0, c1 = blk
    block = [[(grid[r][c] if c < len(grid[r]) else None) for c in range(c0, c1)] for r in range(r0, r1)]
    filled = sum(1 for row in block for v in row if v is not None)
    texts = [str(v).strip() for row in block for v in row if v is not None]
    if filled <= 2 or (len(block) == 1 and filled <= 3):
        return None, texts, False
    h, upper = _detect_header(block)
    if h is None:
        # sem cabeçalho: pode ser continuação de uma tabela acima (linha vazia no meio)
        names = [f"Coluna {col_letter(c0 + j)}" for j in range(c1 - c0)]
        lin = {"sheet": sheet.name, "range": f"{col_letter(c0)}{r0 + 1}:{col_letter(c1 - 1)}{r1}",
               "header_row": None, "preamble": [], "transformations": [], "removed_rows": []}
        return RawTable(sheet.name, r0, c0, r1, c1, [None] * len(names), names, block, list(range(c0, c1)), lin), [], True
    header = block[h]
    names = []
    up_vals = None
    if upper is not None:
        up_vals, last = [], None
        for v in block[upper]:
            if v is not None:
                last = v
            up_vals.append(last)
    for j, v in enumerate(header):
        nm = _header_name(v)
        if up_vals is not None and up_vals[j] is not None:
            up = _header_name(up_vals[j])
            nm = f"{up} › {nm}" if nm and up != nm else (nm or up)
        names.append(nm)
    pre_rows = range(0, upper if upper is not None else h)
    preamble = []
    for r in pre_rows:
        t = " ".join(dict.fromkeys(str(v).strip() for v in block[r] if v is not None))   # mesclada repete o valor
        if t:
            preamble.append(t)
    data = block[h + 1:]
    lin = {
        "sheet": sheet.name,
        "range": f"{col_letter(c0)}{r0 + 1}:{col_letter(c1 - 1)}{r1}",
        "header_row": r0 + h + 1,
        "preamble": preamble,
        "transformations": [],
        "removed_rows": [],
        "first_data_row": r0 + h + 2,
    }
    if upper is not None:
        lin["transformations"].append("Cabeçalho em 2 linhas combinado (níveis unidos com ›)")
    inside = [(f"{col_letter(c)}{r + 1}", f) for (r, c), f in sorted(sheet.recalc.items()) if r0 + h < r < r1 and c0 <= c < c1]
    if inside:
        failed = [(a, f) for a, f in inside if f]
        lin["formulas"] = {"recalculated": len(inside) - len(failed), "failed": len(failed),
                           "examples": [f"{a}: {f}" for a, f in failed[:5]]}
    return RawTable(sheet.name, r0, c0, r1, c1, list(header), names, data, list(range(c0, c1)), lin), [], False


def _as_num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    c = classify_number(v) if isinstance(v, str) else None
    return number_from(c, "br") if c else None


def _clean_rows(t: RawTable):
    """Remove linhas vazias, cabeçalhos repetidos e linhas de total; remove colunas vazias."""
    hdr_norm = [norm_text(n) for n in t.names]
    kept, removed = [], t.lineage["removed_rows"]
    first = t.lineage.get("first_data_row") or (t.r0 + 1)
    for i, row in enumerate(t.rows):
        if all(v is None for v in row):
            continue
        rown = first + i
        txt = [str(v) for v in row if isinstance(v, str)]
        if [norm_text(v) if v is not None else "" for v in row] == hdr_norm:
            removed.append({"row": rown, "reason": "cabeçalho repetido", "preview": " | ".join(txt[:4])})
            continue
        lab = next((s for s in txt if len(s.strip()) <= 60 and TOTAL_WORD_RE.search(s)), None)
        rest = [v for v in row if v is not None and v != lab]
        # subtotal com o rótulo no meio ("AGRESTE SUBTOTAL"): o único texto da linha é o rótulo (repetido se mesclado)
        sub = lab is not None and not any(isinstance(v, str) for v in rest) and len(rest) <= max(1, len(row) // 2)
        if sub or any(TOTAL_RE.match(s) for s in txt[:3]):
            removed.append({"row": rown, "reason": "linha de total/subtotal", "preview": " | ".join(str(v) for v in row if v is not None)[:120]})
            continue
        kept.append((rown, row))
    # última linha igual à soma das anteriores (sem texto)
    if len(kept) >= 3:
        rown, last = kept[-1]
        if not any(isinstance(v, str) and not classify_number(v) for v in last):
            # CSV traz "R$48.574.581,34" como texto: compara pelo número que o texto representa
            nums_idx = [j for j, v in enumerate(last) if _as_num(v) is not None]
            ok = 0
            for j in nums_idx:
                s = sum(_as_num(r[j]) or 0.0 for _, r in kept[:-1])
                if s and abs(s - _as_num(last[j])) <= 0.005 * abs(s):
                    ok += 1
            if nums_idx and ok == len(nums_idx):
                removed.append({"row": rown, "reason": "linha igual à soma das anteriores", "preview": " | ".join(str(v) for v in last if v is not None)[:120]})
                kept.pop()
    t.rows = [r for _, r in kept]
    t.lineage["row_numbers"] = [n for n, _ in kept]
    # colunas totalmente vazias (sem nome e sem dado)
    keep_cols = [j for j in range(len(t.names)) if t.names[j] or any(r[j] is not None for r in t.rows)]
    if len(keep_cols) < len(t.names):
        t.names = [t.names[j] for j in keep_cols]
        t.header_vals = [t.header_vals[j] for j in keep_cols]
        t.src_cols = [t.src_cols[j] for j in keep_cols]
        t.rows = [[r[j] for j in keep_cols] for r in t.rows]
    # nomes vazios / duplicados
    seen = Counter()
    for j, n in enumerate(t.names):
        n = n or f"Coluna {col_letter(t.src_cols[j]) if t.src_cols[j] is not None else j + 1}"
        seen[n] += 1
        t.names[j] = n if seen[n] == 1 else f"{n} ({seen[n]})"


# ------------------------------------------------------------------ tabela cruzada
def _year_hint(*texts) -> int | None:
    for t in texts:
        if not t:
            continue
        m = re.search(r"\b(19|20)\d{2}\b", str(t))
        if m:
            return int(m.group(0))
    return None


def _period_value(p, year_hint):
    """-> (valor, grain, rótulo_texto?)"""
    kind = p[0]
    if kind == "date":
        return p[1], p[2], None
    if kind == "year":
        return dt.datetime(p[1], 1, 1), "year", None
    if kind == "month":
        if year_hint:
            return dt.datetime(year_hint, p[1], 1), "month", None
        return f"{p[1]:02d} {MONTH_LABELS[p[1] - 1]}", "label", True
    if kind == "quarter":
        y = p[1] or year_hint
        if y:
            return dt.datetime(y, 3 * p[2] - 2, 1), "quarter", None
        return f"T{p[2]}", "label", True
    return None, None, None


def _maybe_unpivot(t: RawTable, file_name: str):
    periods = [parse_period_label(h) for h in t.header_vals]
    pcols = [j for j, p in enumerate(periods) if p is not None]
    if len(pcols) < 3:
        return
    # colunas de período devem ser numéricas
    for j in pcols:
        vals = [r[j] for r in t.rows if r[j] is not None]
        if not vals:
            continue
        num = sum(1 for v in vals if (isinstance(v, (int, float)) and not isinstance(v, bool)) or (isinstance(v, str) and classify_number(v)))
        if num / len(vals) < 0.9:
            return
    total_cols = [j for j in range(len(t.names)) if j not in pcols and TOTAL_COL_RE.match(t.names[j] or "")]
    id_cols = [j for j in range(len(t.names)) if j not in pcols and j not in total_cols]
    yh = _year_hint(t.sheet, *t.lineage.get("preamble", []), file_name)
    conv = [_period_value(periods[j], yh) for j in pcols]
    new_rows = []
    for r in t.rows:
        ids = [r[j] for j in id_cols]
        for j, (pv, _g, _l) in zip(pcols, conv):
            if r[j] is None:
                continue
            new_rows.append(ids + [pv, r[j]])
    grains = {g for _, g, _ in conv}
    labels = [t.names[j] for j in pcols]
    t.lineage["transformations"].append(
        f"Tabela cruzada despivotada: {len(pcols)} colunas de período ({labels[0]} … {labels[-1]}) viraram Período + Valor")
    if total_cols:
        t.lineage["transformations"].append(
            "Coluna(s) de total removida(s) antes de despivotar: " + ", ".join(t.names[j] for j in total_cols))
    t.names = [t.names[j] for j in id_cols] + ["Período", "Valor"]
    t.header_vals = [t.header_vals[j] for j in id_cols] + ["Período", "Valor"]
    t.src_cols = [t.src_cols[j] for j in id_cols] + [None, None]
    t.rows = new_rows
    t.lineage["period_grain"] = grains.pop() if len(grains) == 1 else None
    t.lineage["unpivoted"] = True


# ------------------------------------------------------------------ tipagem
def type_column(cid: str, name: str, raw: list, src_col=None, grain_hint=None) -> Column:
    disguised = Counter()
    vals = []
    for v in raw:
        if isinstance(v, str):
            s = v.strip()
            if s.lower() in NULL_TOKENS_STRICT:
                disguised[s] += 1
                vals.append(None)
                continue
            vals.append(s)
        else:
            vals.append(v)
    nonnull = [v for v in vals if v is not None]
    flags: dict = {}
    if disguised:
        flags["disguised_nulls"] = dict(disguised)
    if not nonnull:
        return Column(cid, name, "text", [None] * len(vals), flags=flags, src_col=src_col)

    k = Counter()
    texts = Counter()
    snum, sdate = {}, {}
    leading_zero = digit_strings = long_digits = 0
    for i, v in enumerate(vals):
        if v is None:
            continue
        if isinstance(v, bool):
            k["bool"] += 1
        elif isinstance(v, (int, float)):
            k["num"] += 1
        elif isinstance(v, (dt.datetime, dt.date)):
            k["date"] += 1
        else:
            s = str(v)
            if s.isdigit():
                digit_strings += 1
                if len(s) > 1 and s[0] == "0":
                    leading_zero += 1
                if len(s) >= 11:
                    long_digits += 1
            c = classify_number(s)
            if c:
                k["snum"] += 1
                snum[i] = c
                continue
            d = classify_date(s)
            if d:
                k["sdate"] += 1
                sdate[i] = d
                continue
            k["text"] += 1
            texts[s] += 1
    total = len(nonnull)
    # coluna de datas/números com um marcador repetido ("SEM PREVISÃO", "A DEFINIR"): o marcador é nulo disfarçado
    marks = {s for s, n in texts.items() if n >= 2 and not any(ch.isdigit() for ch in s)} if len(texts) <= 3 else set()
    rest = total - sum(texts[s] for s in marks)
    if marks and rest and max(k["date"] + k["sdate"], k["num"] + k["snum"]) >= 0.9 * rest:
        for i, v in enumerate(vals):
            if isinstance(v, str) and v in marks:
                disguised[v] += 1
                vals[i] = None
        flags["disguised_nulls"] = dict(disguised)
        total = rest
    num_share = (k["num"] + k["snum"]) / total
    date_share = (k["date"] + k["sdate"]) / total
    code_like = (leading_zero > 0 and leading_zero >= 0.01 * max(digit_strings, 1)) or (long_digits >= 0.5 * max(digit_strings, 1) and digit_strings > 0 and k["num"] == 0)
    if code_like:
        flags["leading_zeros"] = leading_zero

    if date_share >= 0.9 and k["sdate"] + k["date"] > 0:
        day_first = True
        a_gt = b_gt = False
        for c in sdate.values():
            if c[0] == "dmy":
                a, b = int(c[1][0]), int(c[1][1])
                a_gt |= a > 12
                b_gt |= b > 12
        if b_gt and not a_gt:
            day_first = False
        out, grains, invalid = [], Counter(), 0
        for i, v in enumerate(vals):
            if v is None:
                out.append(None)
                continue
            if isinstance(v, dt.datetime):
                out.append(v)
                grains["datetime" if (v.hour or v.minute or v.second) else "day"] += 1
            elif isinstance(v, dt.date):
                out.append(dt.datetime(v.year, v.month, v.day))
                grains["day"] += 1
            elif i in sdate:
                r = date_from(sdate[i], day_first)
                if r:
                    out.append(r[0])
                    grains[r[1]] += 1
                else:
                    out.append(None)
                    invalid += 1
            else:
                out.append(None)
                invalid += 1
        if invalid:
            flags["invalid"] = invalid
        dts = [d for d in out if d is not None]
        if grains.get("datetime"):
            dtype, grain = "datetime", "datetime"
        else:
            dtype = "date"
            grain = "month" if set(grains) == {"month"} else "day"
            if grain == "day" and len({(d.year, d.month, d.day) for d in dts}) >= 2:
                if all(d.day == 1 for d in dts):
                    grain = "year" if all(d.month == 1 for d in dts) and len({d.year for d in dts}) >= 2 else "month"
        if grain_hint in ("month", "quarter", "year"):
            grain = grain_hint
        flags["day_first"] = day_first
        return Column(cid, name, dtype, out, grain=grain, flags=flags, src_col=src_col)

    if num_share >= 0.9 and not code_like:
        br = sum(1 for c in snum.values() if c[0] == "br")
        us = sum(1 for c in snum.values() if c[0] == "us")
        style = "br" if br >= us else "us"
        out, invalid, pct, cur = [], 0, 0, 0
        for i, v in enumerate(vals):
            if v is None:
                out.append(None)
            elif isinstance(v, bool):
                out.append(float(v))
            elif isinstance(v, (int, float)):
                out.append(float(v))
            elif i in snum:
                c = snum[i]
                out.append(number_from(c, style))
                pct += c[2]
                cur += c[3]
            else:
                out.append(None)
                invalid += 1
        if invalid:
            flags["invalid"] = invalid
        if snum and pct >= 0.5 * len(snum):
            flags["percent"] = True
        if snum and cur >= 0.5 * len(snum):
            flags["currency"] = True
        if k["snum"]:
            flags["number_style"] = style
        nn = [x for x in out if x is not None]
        if all(float(x).is_integer() for x in nn) and all(abs(x) < 9e15 for x in nn):
            return Column(cid, name, "int", [int(x) if x is not None else None for x in out], flags=flags, src_col=src_col)
        return Column(cid, name, "float", out, flags=flags, src_col=src_col)

    if grain_hint == "label":
        flags["period_label"] = True
    out = []
    for v in vals:
        if v is None:
            out.append(None)
        elif isinstance(v, bool):
            out.append("VERDADEIRO" if v else "FALSO")
        elif isinstance(v, (dt.datetime, dt.date)):
            out.append(v.strftime("%d/%m/%Y"))
        elif isinstance(v, (int, float)):
            out.append(canon(v))
        else:
            out.append(re.sub(r"[ \t]+", " ", str(v)).strip())
    out, unified = _unify(out, name)
    if unified:
        flags["unified"] = unified
    return Column(cid, name, "text", out, flags=flags, src_col=src_col)


STATUSY = {"status", "situacao", "fase", "etapa", "andamento"}


def _unify(vals: list, name: str) -> tuple[list, dict]:
    """A mesma categoria escrita de jeitos diferentes vira uma só, na grafia mais usada: maiúsculas, acentos e
    espaços ("aprovado" = "Aprovado", "Pix" = "PIX"); em colunas de status também o gênero ("Concluída" =
    "Concluído"); e a sigla vira a forma por extenso quando ela existe na coluna ("PJ" = "Pessoa Jurídica").
    Retorna (valores, {variante: [canônica, ocorrências]})."""
    cnt = Counter(v for v in vals if v)
    if len(cnt) < 2:
        return vals, {}
    statusy = bool(set(tokens(name)) & STATUSY)

    def key(s):
        words = re.sub(r"[^a-z0-9]+", " ", strip_accents(s).lower()).split()
        if statusy:   # "concluido"/"concluida" -> "concluid"
            words = [w[:-1] if len(w) >= 5 and w[-1] in "ao" else w for w in words]
        return " ".join(words)

    groups: dict[str, list] = {}
    for s in cnt:
        groups.setdefault(key(s), []).append(s)
    mapping = {}
    for g in groups.values():
        if len(g) > 1:
            best = max(g, key=lambda s: (cnt[s], s[:1].isupper(), s))
            mapping.update({s: best for s in g if s != best})
    initials: dict[str, list] = {}
    for s in cnt:
        words = [w for w in re.split(r"[\s\-/]+", strip_accents(s)) if len(w) > 2]
        if len(words) >= 2 and s not in mapping:
            initials.setdefault("".join(w[0] for w in words).upper(), []).append(s)
    for s in cnt:
        longs = initials.get(s)
        if s not in mapping and 2 <= len(s) <= 4 and s.isalpha() and s.isupper() and longs and len(longs) == 1:
            mapping[s] = longs[0]
    if not mapping:
        return vals, {}
    return [mapping.get(v, v) if v else v for v in vals], {v: [c, cnt[v]] for v, c in mapping.items()}


# ------------------------------------------------------------------ orquestração
def _sheet_period(name: str):
    p = parse_period_label(name)
    if p:
        return p
    t = strip_accents(name.lower())
    m = re.fullmatch(r"([a-z]{3,9})\.?[\s/_-]*(\d{2}|\d{4})", t)
    if m:
        return parse_period_label(f"{m.group(1)}/{m.group(2)}")
    return None


def normalize(sheets: list[Sheet], file_name: str) -> tuple[list[Table], dict]:
    notes = {"sheets": [], "discarded_blocks": [], "unions": []}
    raws: list[RawTable] = []
    formats = {sh.name: sh.col_formats for sh in sheets}
    for sh in sheets:
        grid = _apply_merges(sh)
        blocks = find_blocks(grid)
        sheet_tables, loose = [], []
        for blk in blocks:
            rt, texts, headerless = _extract(sh, grid, blk)
            if rt is None:
                loose.extend(texts)
                continue
            if headerless and sheet_tables:
                prev = sheet_tables[-1]
                if abs(prev.c0 - rt.c0) <= 1 and abs(prev.c1 - rt.c1) <= 1 and len(rt.rows[0]) == len(prev.names):
                    gap_first = rt.r0 + 1
                    prev.rows.extend([[None] * len(prev.names)] * (rt.r0 - prev.r1))  # linhas vazias (removidas depois)
                    prev.rows.extend(rt.rows)
                    prev.r1 = rt.r1
                    prev.lineage["range"] = f"{col_letter(prev.c0)}{prev.r0 + 1}:{col_letter(prev.c1 - 1)}{prev.r1}"
                    prev.lineage["transformations"].append(f"Linha(s) vazia(s) no meio da tabela ignorada(s) (dados continuam na linha {gap_first})")
                    continue
            if headerless:
                rt.lineage["transformations"].append("Sem cabeçalho reconhecível: colunas nomeadas pela letra")
            if loose:
                rt.lineage["preamble"] = loose + rt.lineage["preamble"]
                loose = []
            sheet_tables.append(rt)
        if loose:
            notes["discarded_blocks"].append({"sheet": sh.name, "texts": loose[:10]})
        for rt in sheet_tables:
            _clean_rows(rt)
        sheet_tables = [t for t in sheet_tables if t.rows]
        for rt in sheet_tables:
            _maybe_unpivot(rt, file_name)
        notes["sheets"].append({"sheet": sh.name, "tables": len(sheet_tables)})
        raws.extend(sheet_tables)

    # abas com o mesmo layout -> empilhar
    groups: dict[tuple, list[RawTable]] = {}
    for rt in raws:
        key = tuple(norm_text(n) for n in rt.names)
        groups.setdefault(key, []).append(rt)
    final: list[RawTable] = []
    used = set()
    for key, members in groups.items():
        sheets_in = {m.sheet for m in members}
        if len(members) >= 2 and len(sheets_in) == len(members) and len(key) >= 2:
            periods = [_sheet_period(m.sheet) for m in members]
            yh = _year_hint(file_name)
            base = members[0]
            if all(p is not None for p in periods):
                conv = [_period_value(p, yh) for p in periods]
                extra_name = "Período"
                grain = conv[0][1]
                extra_vals = [c[0] for c in conv]
            else:
                extra_name, grain = "Origem", None
                extra_vals = [m.sheet for m in members]
            rows = []
            rownums = []
            for m, ev in zip(members, extra_vals):
                rows.extend([r + [ev] for r in m.rows])
                rownums.extend(m.lineage.get("row_numbers", []))
            lin = dict(base.lineage)
            lin["sheet"] = ", ".join(m.sheet for m in members)
            lin["range"] = "; ".join(f"{m.sheet}!{m.lineage['range']}" for m in members)
            lin["transformations"] = list(base.lineage["transformations"]) + [
                f"{len(members)} abas com o mesmo layout empilhadas ({members[0].sheet} … {members[-1].sheet}); coluna {extra_name} criada a partir do nome da aba"]
            lin["removed_rows"] = [dict(r, sheet=m.sheet) for m in members for r in m.lineage["removed_rows"]]
            lin["period_grain"] = grain if extra_name == "Período" else base.lineage.get("period_grain")
            lin["stacked_period"] = extra_name == "Período"
            name_new = f"{members[0].sheet}…{members[-1].sheet}"
            u = RawTable(name_new, base.r0, base.c0, base.r1, base.c1, base.header_vals + [extra_name],
                         base.names + [extra_name], rows, [None] * (len(base.names) + 1), lin)
            u.lineage["row_numbers"] = rownums
            final.append(u)
            notes["unions"].append({"sheets": [m.sheet for m in members], "column": extra_name})
            used.update(id(m) for m in members)
    order = {id(rt): i for i, rt in enumerate(raws)}
    final = [rt for rt in raws if id(rt) not in used] + final
    final.sort(key=lambda r: order.get(id(r), len(raws)))

    # nomes únicos
    tables: list[Table] = []
    name_count = Counter(rt.sheet for rt in final)
    seen = Counter()
    for ti, rt in enumerate(final):
        nm = rt.sheet
        title = rt.lineage["preamble"][-1] if rt.lineage.get("preamble") else None
        if name_count[nm] > 1:
            seen[nm] += 1
            nm = f"{nm} · {title[:40]}" if title else f"{nm} ({seen[nm]})"
        elif len(nm) == 31 and title and len(title) <= 80 and nm.split():
            # o Excel corta o nome da aba em 31 caracteres ("…MANUTENÇÕ"); o título acima da tabela vem inteiro
            cut = norm_text(nm).split()[-1]
            if any(w.startswith(cut) and len(w) > len(cut) for w in norm_text(title).split()):
                nm = re.sub(r"\s+", " ", title).strip()
        cols = []
        pgrain = rt.lineage.get("period_grain")
        for j, n in enumerate(rt.names):
            raw = [r[j] if j < len(r) else None for r in rt.rows]
            gh = pgrain if n == "Período" and (rt.lineage.get("unpivoted") or rt.lineage.get("stacked_period")) else None
            col = type_column(f"c{j}", n, raw, rt.src_cols[j], gh)
            fmt = formats.get(rt.sheet, {}).get(rt.src_cols[j])
            if fmt and col.dtype in ("int", "float"):
                col.flags[fmt] = True     # formato da célula no Excel: R$ ou %
            cols.append(col)
        empty = [c.name for c in cols if all(v is None for v in c.values)]
        cols = [c for c in cols if not all(v is None for v in c.values)]
        for j, c in enumerate(cols):
            c.id = f"c{j}"
        if empty:
            rt.lineage["transformations"].append("Colunas sem nenhum valor removidas: " + ", ".join(empty))
        if not cols:
            continue
        tables.append(Table(id=f"t{len(tables)}", name=nm, sheet=rt.sheet, range=rt.lineage["range"],
                            columns=cols, n_rows=len(rt.rows), lineage=rt.lineage))
    return tables, notes
