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
                     parse_period_label, signature)
from .vocab import ID_HINTS, MEASURE_ADD, MEASURE_NONADD, MEASURE_SEMI, MONTH_LABELS, norm_text, strip_accents, tokens

MEASURE_NAME = MEASURE_ADD | MEASURE_NONADD | MEASURE_SEMI
HIDDEN_ROW_COL = "Linha oculta na planilha"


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
def _kind(v) -> str | None:
    """num | date | text (para comparar o tipo de uma célula com o de uma coluna)."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "text"
    if isinstance(v, (int, float)):
        return "num"
    if isinstance(v, (dt.date, dt.datetime)):
        return "date"
    s = str(v).strip()
    if not s:
        return None
    if classify_number(s):
        return "num"
    if classify_date(s):
        return "date"
    return "text"


_STOP = {"DE", "DA", "DO", "DAS", "DOS", "EM", "COM", "PARA", "POR"}


def _words(v) -> set[str]:
    return {w for w in re.findall(r"[A-Z0-9]+", norm_text(str(v))) if len(w) >= 3 and w not in _STOP}


def _is_data_value(v) -> bool:
    """Número ou data numa linha = linha de dados (ano solto, como 2025 num cabeçalho, não conta)."""
    k = _kind(v)
    if k == "num":
        x = _as_num(v)
        return not (x is not None and float(x).is_integer() and 1990 <= x <= 2100)
    return k == "date"


def _merge_target(grid, v, r0, r1, c0, c1, hidden: set, cache: dict) -> int:
    """Mescla de várias colunas numa linha de dados (ex.: o município ocupando B:D): o valor pertence a UMA coluna.
    Escolhe, entre as colunas visíveis da faixa, a que tem valores do mesmo tipo, o mesmo valor em outra linha ou
    as mesmas palavras e o mesmo formato ("MACEIÓ (TRAPICHE)" combina com a coluna onde há "MACEIÓ (…)")."""
    cands = [c for c in range(c0, c1 + 1) if c not in hidden] or list(range(c0, c1 + 1))
    if len(cands) == 1:
        return cands[0]
    vk = _kind(v)
    vn = norm_text(str(v))
    vw = _words(v) if vk == "text" else set()
    vs = signature(vn, collapse=True)
    best, best_s = cands[0], -1.0
    for c in cands:
        if c not in cache:
            col = [row[c] for row in grid if c < len(row) and row[c] is not None][:5000]
            kinds = [_kind(x) for x in col]
            texts = [norm_text(str(x)) for x, k in zip(col, kinds) if k == "text"]
            words = set()
            for t in texts[:3000]:
                words |= _words(t)
            cache[c] = (Counter(kinds), set(texts), words, Counter(signature(t, collapse=True) for t in texts), len(texts))
        kinds, texts, words, sigs, ntext = cache[c]
        n = sum(kinds.values())
        if not n:
            s = 0.0
        else:
            s = kinds[vk] / n
            if vk == "text":
                s += 2.0 * (vn in texts) + (1.5 * len(vw & words) / len(vw) if vw else 0.0)
                s += 0.5 * sigs[vs] / ntext if ntext else 0.0
        if s > best_s + 1e-9:
            best, best_s = c, s
    return best


def _apply_merges(sheet: Sheet) -> list[list]:
    """Desfaz as mesclas propagando o valor para todas as células (cabeçalho em 2 níveis, título, rótulo de seção).
    Nas linhas de dados, _unspread desfaz a propagação quando ela copiaria o valor para colunas de outro assunto."""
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


def _unspread(sheet: Sheet, rows: list[list], r_start: int, c0: int, lin: dict, ref_rows: list[list] | None = None):
    """Mescla de várias colunas numa linha de DADOS (abaixo do cabeçalho) que tem outro conteúdo fora da mescla:
    o valor é de UMA coluna (o município ocupando B:D), não de todas — espalhado, viraria também construtora e
    status. Fica na coluna da faixa que combina com ele (ver _merge_target); as outras voltam a ficar vazias.
    Linha que é só a mescla (rótulo de seção) continua propagada. rows: linhas absolutas r_start…, colunas c0…"""
    if not rows or not sheet.merges:
        return
    width = len(rows[0])
    hidden = set(getattr(sheet, "hidden_cols", ()) or ())
    todo = []
    for (mr0, mc0, mr1, mc1) in sheet.merges:      # 1ª passada: tira as cópias (para não contarem como evidência)
        a, b = max(mc0, c0), min(mc1, c0 + width - 1)
        if b <= a or mr1 < r_start or mr0 >= r_start + len(rows):
            continue
        v = sheet.rows[mr0][mc0] if mr0 < len(sheet.rows) and mc0 < len(sheet.rows[mr0]) else None
        if v is None:
            continue
        for r in range(max(mr0, r_start), min(mr1, r_start + len(rows) - 1) + 1):
            row = rows[r - r_start]
            if not any(x is not None for j, x in enumerate(row) if not (a <= c0 + j <= b)):
                continue        # a linha é só a mescla: rótulo de seção (ou título), fica como está
            for c in range(a, b + 1):
                if row[c - c0] == v:
                    row[c - c0] = None
            todo.append((row, r, a, b, v, mc0, mc1))
    if not todo:
        return
    # 2ª passada: cada valor vai para a coluna que combina com ele, olhando as demais linhas da tabela
    grid = [[None] * c0 + list(x) for x in (ref_rows if ref_rows is not None else rows)]
    cache: dict = {}
    for row, r, a, b, v, mc0, mc1 in todo:
        tgt = _merge_target(grid, v, -1, -1, a, b, hidden, cache)
        row[tgt - c0] = v
        lin.setdefault("merge_moves", []).append([r + 1, col_letter(mc0), col_letter(mc1), col_letter(tgt)])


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


def _cells(grid, r, c0, c1):
    return [grid[r][c] if c < len(grid[r]) else None for c in range(c0, c1)]


def join_header_blocks(grid: list[list], blocks: list[tuple[int, int, int, int]]):
    """Título + cabeçalho separados dos dados por 1–2 linhas vazias (às vezes uma mescla vazia): o bloco de cima é
    só o cabeçalho e o de baixo começa direto nos dados. Separados, a 1ª linha de dados viraria cabeçalho.
    Junta só quando o de baixo tem colunas numéricas, a 1ª linha dele traz número nelas e o cabeçalho traz texto."""
    blocks = sorted(blocks)
    out, used = [], set()
    for i, (ar0, ar1, ac0, ac1) in enumerate(blocks):
        if i in used:
            continue
        joined = None
        if ar1 - ar0 <= 3:
            for j in range(i + 1, len(blocks)):
                br0, br1, bc0, bc1 = blocks[j]
                if br0 - ar1 > 2:
                    break
                if j in used or br0 - ar1 < 1 or abs(bc0 - ac0) > 1 or abs(bc1 - ac1) > 1:
                    continue
                c0, c1 = min(ac0, bc0), max(ac1, bc1)
                hrow = _cells(grid, ar1 - 1, c0, c1)
                _nf, texty, uniq, runs = _row_stats(hrow)
                body = [_cells(grid, r, c0, c1) for r in range(br0, br1)]
                if not (runs >= max(2, math.ceil(0.5 * (c1 - c0))) and texty >= 0.8 and uniq >= 0.9) or len(body) < 3:
                    break
                num = [k for k in range(c1 - c0) if len(_num_rows(body[1:], k)) >= max(2, 0.6 * sum(r[k] is not None for r in body[1:]))]
                if (num and any(_as_num(body[0][k]) is not None for k in num)
                        and all(_as_num(hrow[k]) is None for k in num)):
                    joined = (ar0, br1, c0, c1)
                    used.add(j)
                break
        out.append(joined or (ar0, ar1, ac0, ac1))
    return sorted(out)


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
def _sheet_lineage(sheet: Sheet, lin: dict, r_from: int, r_to: int, c0: int, c1: int):
    """Informações da aba para as linhas de dados [r_from, r_to) (0-based) da tabela: mescla larga (rótulo de
    seção), linhas e colunas ocultas, fórmulas SOMA de cada célula e mesclas reposicionadas. Linhas em 1-based."""
    width = c1 - c0
    wide = set(lin.get("wide_merge_rows", []))
    for (mr0, mc0, mr1, mc1) in sheet.merges:
        span = min(mc1, c1 - 1) - max(mc0, c0) + 1
        if r_from <= mr0 < r_to and span >= max(2, math.ceil(0.5 * width)):
            wide.update(range(mr0 + 1, mr1 + 2))          # linhas absolutas, 1-based (como first_data_row)
    if wide:
        lin["wide_merge_rows"] = sorted(wide)
    hid = [r + 1 for r in getattr(sheet, "hidden_rows", ()) if r_from <= r < r_to]
    if hid:
        lin["hidden_rows"] = sorted(set(lin.get("hidden_rows", [])) | set(hid))
    hc = [c for c in getattr(sheet, "hidden_cols", ()) if c0 <= c < c1]
    if hc:
        lin["hidden_cols"] = sorted(set(lin.get("hidden_cols", [])) | set(hc))
    sr = lin.setdefault("sum_ranges", {})
    for (r, c), (a, b, vis) in getattr(sheet, "sum_ranges", {}).items():
        if r_from <= r < r_to and c0 <= c < c1:
            sr[f"{r + 1}:{c}"] = [a + 1, b + 1, vis]
    if not sr:
        lin.pop("sum_ranges")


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
        _sheet_lineage(sheet, lin, r0, r1, c0, c1)
        _unspread(sheet, block, r0, c0, lin)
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
    _sheet_lineage(sheet, lin, r0 + h + 1, r1, c0, c1)
    _unspread(sheet, data, r0 + h + 1, c0, lin)
    inside = [(f"{col_letter(c)}{r + 1}", f) for (r, c), f in sorted(sheet.recalc.items()) if r0 + h < r < r1 and c0 <= c < c1]
    if inside:
        failed = [(a, f) for a, f in inside if f]
        lin["formulas"] = {"recalculated": len(inside) - len(failed), "failed": len(failed),
                           "examples": [f"{a}: {f}" for a, f in failed[:5]]}
    return RawTable(sheet.name, r0, c0, r1, c1, list(header), names, data, list(range(c0, c1)), lin), [], False


CONT_GAP = 3    # até 3 linhas vazias entre um grupo e outro ainda são a mesma tabela


def _is_label_row(row) -> bool:
    """Linha que é um rótulo só (seção, título, total sem números), repetido se mesclado."""
    vals = [v for v in row if v is not None]
    return bool(vals) and all(_kind(v) == "text" for v in vals) and len({norm_text(str(v)) for v in vals}) == 1


def _col_kinds(prev: RawTable) -> list[set | None]:
    """Tipos que cada coluna aceita (os que aparecem em 20%+ dos registros; coluna mista aceita os dois)."""
    out = []
    recs = [r for r in prev.rows if not _is_label_row(r)]
    for j in range(len(prev.names)):
        cnt = Counter(_kind(r[j]) for r in recs if j < len(r) and r[j] is not None)
        tot = sum(cnt.values())
        out.append({k for k, n in cnt.items() if n >= 0.2 * tot} if tot else None)
    return out


def _continuation(sheet: Sheet, grid, prev: RawTable, blk, rt: RawTable | None, headerless: bool) -> list[list] | None:
    """Linhas vazias separando os grupos de uma mesma tabela (um lote, uma seção): o bloco de baixo não tem
    cabeçalho, fica dentro das colunas da tabela de cima e traz valores do mesmo tipo em cada coluna. Devolve as
    linhas do bloco alinhadas às colunas da tabela de cima (pela posição na planilha), ou None."""
    r0, r1, c0, c1 = blk
    if r0 < prev.r1:
        return None
    # regra antiga (mantida): bloco sem cabeçalho com as mesmas colunas, a qualquer distância
    same = (headerless and rt is not None and abs(prev.c0 - c0) <= 1 and abs(prev.c1 - c1) <= 1
            and len(rt.rows[0]) == len(prev.names))
    if r0 - prev.r1 > CONT_GAP or c0 < prev.c0 or c1 > prev.c1 or prev.lineage.get("header_row") is None:
        return rt.rows if same else None
    rows = [_cells(grid, r, prev.c0, prev.c1) for r in range(r0, r1)]
    moves: dict = {}
    _unspread(sheet, rows, r0, prev.c0, moves, ref_rows=prev.rows + rows)
    kinds = _col_kinds(prev)
    if rt is not None and not headerless:
        # o bloco achou um "cabeçalho": só é continuação se esse cabeçalho for, na verdade, um registro (os valores
        # existem nas mesmas colunas da tabela de cima ou são números/datas)
        hdr = {sc: v for sc, v in zip(rt.src_cols, rt.header_vals) if v is not None}
        pnames = {norm_text(n) for n in prev.names if n}
        if not hdr or sum(norm_text(str(v)) in pnames for v in hdr.values()) >= 0.6 * len(hdr):
            return None     # cabeçalho repetido: é outra tabela com o mesmo layout
        seen = {}
        hits = 0
        for sc, v in hdr.items():
            j = sc - prev.c0
            if j not in seen:
                seen[j] = {norm_text(str(r[j])) for r in prev.rows if j < len(r) and r[j] is not None}
            hits += (_kind(v) in ("num", "date") or norm_text(str(v)) in seen[j]
                     or bool(TOTAL_RE.match(str(v))))       # "TOTAL GERAL" nunca é cabeçalho
        if hits < 0.5 * len(hdr) or rt.lineage.get("preamble"):
            return None
    ok = tot = 0
    for r in rows:
        if _is_label_row(r):
            continue        # rótulo de seção/total entre os grupos: não diz nada sobre o tipo das colunas
        for j, v in enumerate(r):
            if v is None or kinds[j] is None:
                continue
            tot += 1
            ok += _kind(v) in kinds[j]
    if any(_is_label_row(r) for r in rows) and tot == 0:
        tot = ok = 1        # bloco só de rótulos (seção solta entre grupos): segue a tabela
    if tot == 0 or ok < 0.7 * tot:
        return rt.rows if same else None
    if moves.get("merge_moves"):
        prev.lineage["merge_moves"] = prev.lineage.get("merge_moves", []) + moves["merge_moves"]
    return rows


def _lone_label(grid, blk) -> bool:
    """Bloco de uma linha só com um rótulo (repetido se mesclado): rótulo de seção solto entre linhas vazias."""
    r0, r1, c0, c1 = blk
    if r1 - r0 != 1:
        return False
    vals = {norm_text(str(v)) for v in _cells(grid, r0, c0, c1) if v is not None}
    return len(vals) == 1 and _kind(next(v for v in _cells(grid, r0, c0, c1) if v is not None)) == "text"


def _as_num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    c = classify_number(v) if isinstance(v, str) else None
    return number_from(c, "br") if c else None


SECTION_COL = "Seção"
SUM_TOL = 0.005          # total declarado × soma calculada: até 0,5% ainda identifica a linha de total
CENT = 0.005             # "confere" exige o mesmo valor ao centavo


def _label(v) -> str | None:
    """Texto que não é número (rótulo); None para número, vazio ou outro tipo."""
    if not isinstance(v, str):
        return None
    s = re.sub(r"\s+", " ", v).strip()
    if not s or classify_number(s) is not None:
        return None
    return s


def _section_text(s: str) -> bool:
    return (len(s) <= 80 and bool(re.search(r"[^\W\d_]", s)) and not TOTAL_RE.match(s) and not TOTAL_WORD_RE.search(s)
            and classify_date(s) is None and s.lower() not in NULL_TOKENS_STRICT)


def _find_sections(t: RawTable, first: int) -> dict[int, str]:
    """Linhas de seção: um único rótulo ocupando a linha ("ESCOLAS", "MANUTENÇÃO", "CONSÓRCIO PDA") acima dos
    registros daquele grupo. Mesclado na largura da tabela é prova; célula solta (o mesmo arquivo exportado em CSV)
    só vale se os registros têm várias colunas preenchidas, o rótulo não aparece nos dados e a tabela começa por ele
    (ou há mais de um). Retorna {índice da linha: rótulo}."""
    width = len(t.names)
    if width < 3:
        return {}
    wide = set(t.lineage.get("wide_merge_rows", []))
    hdr = {norm_text(n) for n in t.names if n}
    hid = _hidden_j(t)          # coluna oculta (às vezes preenchida até o fim da aba) não decide a estrutura
    pos = {j: k for k, j in enumerate(j for j in range(width) if j not in hid)}
    cands = {}
    for i, row in enumerate(t.rows):
        filled = [(j, v) for j, v in enumerate(row) if v is not None and j not in hid]
        if not filled or not all(isinstance(v, str) for _, v in filled):
            continue
        labs = [_label(v) for _, v in filled]
        if None in labs or len({x.casefold() for x in labs}) != 1:
            continue
        lab = labs[0]
        if not _section_text(lab) or norm_text(lab) in hdr:
            continue
        # o mesmo rótulo em colunas vizinhas é a cópia de uma mescla estreita (B:D): vale como uma célula só
        glued = len(filled) >= 2 and all(pos.get(b) == pos.get(a, -9) + 1 for (a, _), (b, _) in zip(filled, filled[1:]))
        if len(filled) >= 2 and (first + i) in wide:
            cands[i] = (lab, True)
        elif (len(filled) == 1 or glued) and pos.get(filled[0][0], 99) <= 1:
            cands[i] = (lab, (first + i) in wide)
    if not cands:
        return {}
    nonempty = [i for i, row in enumerate(t.rows) if any(v is not None for j, v in enumerate(row) if j not in hid)]
    others = [i for i in nonempty if i not in cands]
    if not others:
        return {}
    fill = sorted(sum(v is not None for j, v in enumerate(t.rows[i]) if j not in hid) for i in others)
    rich = fill[len(fill) // 2] >= max(3, math.ceil(0.5 * width))
    seen = {str(v).strip().casefold() for i in others for v in t.rows[i] if isinstance(v, str)}
    starts = nonempty[0] in cands
    weak_count = Counter(lab.casefold() for lab, strong in cands.values() if not strong)
    # sequências de rótulos seguidos: até 3 e depois registros = cabeçalho de seção em níveis ("25 ESCOLAS" › "LOTE 01");
    # mais que isso, ou sem registros depois, é uma lista de valores (uma coluna), não seções
    run_ok, run = {}, []
    for k, i in enumerate(nonempty):
        if i in cands:
            run.append(i)
        if run and (i not in cands or k == len(nonempty) - 1):
            ok = len(run) <= 3 and i not in cands
            run_ok.update({x: ok for x in run})
            run = []
    out = {}
    for i, (lab, strong) in cands.items():
        if strong or (rich and run_ok.get(i) and weak_count[lab.casefold()] == 1 and lab.casefold() not in seen
                      and (starts or len(cands) >= 2)):
            out[i] = lab
    return out if len(out) <= len(others) else {}


def _hidden_j(t: RawTable) -> set[int]:
    hc = set(t.lineage.get("hidden_cols", []))
    return {j for j, sc in enumerate(t.src_cols) if sc is not None and sc in hc} if hc else set()


def _num_rows(rows: list, j: int) -> list[float]:
    return [x for x in (_as_num(r[j]) if j < len(r) else None for r in rows) if x is not None]


def _colname(t: RawTable, j: int) -> str:
    if j < len(t.names) and t.names[j]:
        return t.names[j]
    return f"Coluna {col_letter(t.src_cols[j]) if j < len(t.src_cols) and t.src_cols[j] is not None else j + 1}"


def _total_filter(t: RawTable, label, kept: list):
    """"TOTAL FUNDEB" soma só as linhas com FONTE = FUNDEB: acha a coluna onde o qualificador do rótulo é um valor."""
    if not isinstance(label, str):
        return None
    q = re.sub(r"\s+", " ", TOTAL_WORD_RE.sub(" ", label)).strip(" -:–")
    if not q or not re.search(r"[^\W\d_]", q):
        return None
    qn = norm_text(q)
    for j in range(len(t.names)):
        hits = [(n, r) for n, r in kept if j < len(r) and isinstance(r[j], str) and norm_text(r[j]) == qn]
        if hits:
            return f"{_colname(t, j)} = {q}", hits
    return None


def _checks(t: RawTable, row: list, kept: list, group: list, section, skip=None, rown=None) -> list[dict]:
    """Confere cada número de uma linha de total com a soma calculada: das linhas que o rótulo filtra ("TOTAL
    FUNDEB"), do grupo acima (desde o último rótulo ou total) e de todas as linhas acima. Quando a diferença é
    exatamente o que está digitado como texto ("R$ 10.280.227,68" em célula de texto), explica: a SOMA do Excel
    ignora texto. Retorna uma conferência por coluna."""
    out = []
    scopes = []
    filt = _total_filter(t, skip, kept)
    if filt:
        scopes.append((filt[1], "filtro", filt[0]))
    scopes += [([kept[k] for k in group], "grupo", None), (kept, "geral", None)]
    ranges = t.lineage.get("sum_ranges") or {}
    hidden = set(t.lineage.get("hidden_rows", []))
    order = ("ok", "aprox", "texto", "diverge")
    for j, v in enumerate(row):
        d = _as_num(v) if v is not None and v != skip else None
        if d is None:
            continue
        name = _colname(t, j)
        best = None
        col_scopes = scopes
        sc = t.src_cols[j] if j < len(t.src_cols) else None
        fr = ranges.get(f"{rown}:{sc}") if rown is not None and sc is not None else None
        if fr:
            # a própria célula diz o que soma (=SOMA(G14:G19)): esse é o grupo, sem adivinhar
            a, b, vis = fr
            frows = [(n, r) for n, r in kept if a <= n <= b and not (vis and n in hidden)]
            fx = f"{'SUBTOTAL(109; ' if vis else 'SOMA('}{col_letter(sc)}{a}:{col_letter(sc)}{b})"
            col_scopes = [(frows, "fórmula", fx)]
        for scope_rows, scope, ftxt in col_scopes:
            rows_only = [r for _, r in scope_rows]
            xs = _num_rows(rows_only, j)
            if not xs:
                if scope_rows and abs(d) <= CENT:     # grupo sem nenhum valor e total 0: confere
                    cand = {"col": name, "declared": d, "computed": 0.0, "rows": len(scope_rows), "scope": scope,
                            "status": "ok", "kind": "soma"}
                    if scope == "fórmula":
                        cand["formula"] = ftxt
                    if best is None or order.index("ok") < order.index(best["status"]):
                        best = cand
                continue
            s = sum(xs)
            diff = abs(d - s)
            status = "ok" if diff <= CENT + 1e-9 * abs(s) else "aprox" if s and diff <= SUM_TOL * abs(s) else "diverge"
            kind = "soma"
            as_text = [(n, r[j]) for n, r in scope_rows if j < len(r) and isinstance(r[j], str) and _as_num(r[j]) is not None]
            if status == "diverge" and as_text:
                tsum = sum(_as_num(x) for _, x in as_text)
                if abs(d - (s - tsum)) <= 0.05 + 1e-7 * abs(s):
                    status = "texto"
            if status == "diverge":
                mean = s / len(xs)
                if all(0 <= x <= 1 for x in xs) and 0 <= d <= 1 and abs(d - mean) <= 0.005:
                    status, kind, s = "ok", "média", mean          # "% de execução" no total é a média, não a soma
                elif float(d).is_integer() and int(d) in (len(xs), len(scope_rows)):
                    status, kind, s = "ok", "contagem", float(int(d))   # "#" do total = quantidade de linhas
                elif all(0 <= x <= 1 for x in xs) and 0 <= d <= 1:
                    continue                                        # taxa não se soma: nada a conferir
            cand = {"col": name, "declared": d, "computed": round(s, 6), "rows": len(scope_rows), "scope": scope,
                    "status": status, "kind": kind}
            if status == "texto":
                cand["as_text"] = [{"row": n, "value": str(x).strip()} for n, x in as_text[:5]]
                cand["as_text_sum"] = round(sum(_as_num(x) for _, x in as_text), 6)
            if ftxt and scope == "fórmula":
                cand["formula"] = ftxt
            elif ftxt:
                cand["filter"] = ftxt
            if scope == "grupo" and len(scope_rows) == len(kept):
                cand["scope"] = "geral"
            if scope == "grupo" and section:
                cand["section"] = section
            if best is None or order.index(status) < order.index(best["status"]):
                best = cand
        if best is not None:
            out.append(best)
    return out


def _clean_rows(t: RawTable):
    """Remove linhas vazias, cabeçalhos repetidos, rótulos de seção (viram a coluna Seção) e linhas de total ou
    subtotal (conferindo o total declarado com a soma calculada); remove colunas vazias."""
    hdr_norm = [norm_text(n) for n in t.names]
    kept, removed = [], t.lineage["removed_rows"]
    first = t.lineage.get("first_data_row") or (t.r0 + 1)
    sections = _find_sections(t, first)
    textish = [any(_label(v) for v in row) for i, row in enumerate(t.rows) if i not in sections and any(v is not None for v in row)]
    texty = bool(textish) and sum(textish) / len(textish) >= 0.6
    # o 1º grupo às vezes tem o rótulo acima do cabeçalho ("AR CONDICIONADOS - FOMENTO" sob o título)
    pre = t.lineage.get("preamble", [])
    lead = pre[-1] if sections and len(pre) >= 2 and len(pre[-1]) <= 60 and ":" not in pre[-1] and _section_text(pre[-1]) else None
    section, group, sec_of = lead, [], []
    hid = _hidden_j(t)
    fills = sorted(n for n in (sum(1 for j, v in enumerate(row) if v is not None and j not in hid)
                               for i, row in enumerate(t.rows) if i not in sections) if n)
    rich_rows = bool(fills) and fills[len(fills) // 2] >= 3     # registro típico tem 3+ células preenchidas
    closed, n_totals = None, 0
    for i, row in enumerate(t.rows):
        if all(v is None for v in row):
            continue
        rown = first + i
        if closed is not None:
            # o total geral fecha a tabela: o que vem abaixo é rascunho/conta, não registro
            removed.append({"row": rown, "reason": "abaixo do total geral (fora da tabela)",
                            "preview": " | ".join(str(v) for v in row if v is not None)[:120]})
            continue
        if hid and all(v is None for j, v in enumerate(row) if j not in hid):
            removed.append({"row": rown, "reason": "valor só em coluna oculta da planilha",
                            "preview": " | ".join(str(v) for v in row if v is not None)[:120]})
            continue
        if i in sections:
            section, group = sections[i], []
            removed.append({"row": rown, "reason": "rótulo de seção", "preview": section})
            continue
        txt = [str(v) for v in row if isinstance(v, str)]
        if [norm_text(v) if v is not None else "" for v in row] == hdr_norm:
            removed.append({"row": rown, "reason": "cabeçalho repetido", "preview": " | ".join(txt[:4])})
            continue
        lab = next((s for s in txt if len(s.strip()) <= 60 and TOTAL_WORD_RE.search(s)), None)
        rest = [v for v in row if v is not None and v != lab]
        # subtotal com o rótulo no meio ("AGRESTE SUBTOTAL"): o único texto da linha é o rótulo (repetido se mesclado)
        sub = lab is not None and not any(isinstance(v, str) for v in rest) and len(rest) <= max(1, len(row) // 2)
        if sub or any(TOTAL_RE.match(s) for s in txt[:3]):
            e = {"row": rown, "reason": "linha de total/subtotal", "preview": " | ".join(str(v) for v in row if v is not None)[:120]}
            chk = _checks(t, row, kept, group, section, skip=lab, rown=rown)
            if chk:
                e["checks"] = chk
            removed.append(e)
            group = []
            ltxt = lab or next((s for s in txt[:3] if TOTAL_RE.match(s)), "")
            explicit = bool(re.fullmatch(r"\s*total\s+geral\s*[:.]?\s*", ltxt, re.I))
            bare = bool(re.fullmatch(r"\s*(total|totais)\s*[:.]?\s*", ltxt, re.I))
            if kept and (explicit or (bare and n_totals >= 1 and chk and all(
                    c["status"] in ("ok", "aprox") and (c["scope"] == "geral" or (c["scope"] == "fórmula" and c["rows"] == len(kept)))
                    for c in chk))):
                closed = rown
            n_totals += 1
            continue
        vrow = [None if j in hid else v for j, v in enumerate(row)] if hid else row   # o que aparece na planilha
        vis = [v for v in vrow if v is not None]
        if texty and kept and len(vis) == 1 and _as_num(vis[0]) is not None and rich_rows:
            # um número sozinho, sem nenhum rótulo, numa tabela em que os registros têm identificação: é uma conta
            # solta (rascunho, conferência) e não um registro; somado, inflaria o total
            if not (_checks(t, row, kept, group, section, rown=rown) or [{"status": "diverge"}])[0]["status"] in ("ok", "aprox"):
                removed.append({"row": rown, "reason": "número solto sem identificação (conta fora da tabela)",
                                "preview": " | ".join(str(v) for v in vis)[:120]})
                continue
        if texty and kept and not any(_label(v) for v in vrow) and all(_as_num(v) is not None for v in vrow if v is not None):
            # subtotal sem rótulo: só números, cada um igual à soma do grupo acima (ou de tudo acima)
            chk = _checks(t, row, kept, group, section, rown=rown)
            if chk and all(c["status"] != "diverge" for c in chk) and any(
                    c["kind"] == "soma" and abs(c["computed"]) > CENT for c in chk):
                geral = all(c["scope"] == "geral" for c in chk)
                removed.append({"row": rown, "reason": "linha igual à soma das anteriores" if geral else "subtotal sem rótulo (soma do grupo acima)",
                                "preview": " | ".join(str(v) for v in row if v is not None)[:120], "checks": chk})
                group = []
                continue
        kept.append((rown, row))
        sec_of.append(section)
        group.append(len(kept) - 1)
    # fim da tabela com o mesmo valor sozinho, repetido linha após linha (fórmula ou valor arrastado até o fim da aba):
    # não são registros
    run = []
    for k in range(len(kept) - 1, -1, -1):
        vis = [(j, v) for j, v in enumerate(kept[k][1]) if v is not None and j not in hid]
        if len(vis) != 1 or (run and (vis[0][0] != run[0][1] or norm_text(str(vis[0][1])) != run[0][2])):
            break
        run.append((k, vis[0][0], norm_text(str(vis[0][1]))))
    if len(run) >= 3 and len(run) < len(kept):
        for k, _, _ in run:
            rown, row = kept[k]
            removed.append({"row": rown, "reason": "mesmo valor sozinho repetido no fim da tabela (preenchimento residual)",
                            "preview": " | ".join(str(v) for v in row if v is not None)[:120]})
            del kept[k]
            del sec_of[k]
    # última linha igual à soma das anteriores (sem texto)
    if len(kept) >= 3:
        rown, last = kept[-1]
        if not any(isinstance(v, str) and not classify_number(v) for v in last):
            # CSV traz "R$48.574.581,34" como texto: compara pelo número que o texto representa
            nums_idx = [j for j, v in enumerate(last) if _as_num(v) is not None]
            ok = 0
            for j in nums_idx:
                s = sum(_as_num(r[j]) or 0.0 for _, r in kept[:-1])
                if s and abs(s - _as_num(last[j])) <= SUM_TOL * abs(s):
                    ok += 1
            if nums_idx and ok == len(nums_idx):
                e = {"row": rown, "reason": "linha igual à soma das anteriores", "preview": " | ".join(str(v) for v in last if v is not None)[:120]}
                chk = _checks(t, last, kept[:-1], [], None, rown=rown)
                if chk:
                    e["checks"] = chk
                removed.append(e)
                kept.pop()
                sec_of.pop()
    labels = list(dict.fromkeys(s for s in sec_of if s))
    if labels:
        counts = {lb: sum(1 for s in sec_of if s == lb) for lb in labels}
        t.lineage["sections"] = {"labels": labels, "counts": counts, "column": SECTION_COL if len(labels) >= 2 else None,
                                 "without": sum(1 for s in sec_of if not s)}
        if len(labels) >= 2:     # os registros ganham a coluna Seção (a 1ª seção pode ter vindo de cima do cabeçalho)
            for (_, r), s in zip(kept, sec_of):
                r.append(s)
            t.names.append(SECTION_COL)
            t.header_vals.append(SECTION_COL)
            t.src_cols.append(None)
        else:
            t.lineage["transformations"].append(f"Rótulo de seção \"{labels[0]}\" acima dos registros removido (vale para todos)")
    # registros em linhas ocultas: entram nos números (a planilha só os escondeu), marcados para poder filtrar
    hidden_rows = set(t.lineage.get("hidden_rows", []))
    n_hidden = sum(1 for n, _ in kept if n in hidden_rows)
    if n_hidden and n_hidden < len(kept):
        for n, r in kept:
            r.append("Sim" if n in hidden_rows else "Não")
        t.names.append(HIDDEN_ROW_COL)
        t.header_vals.append(HIDDEN_ROW_COL)
        t.src_cols.append(None)
        t.lineage["hidden_records"] = {"count": n_hidden, "rows": [n for n, _ in kept if n in hidden_rows][:20]}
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
_CODE_TEXT = re.compile(r"^\D{0,10}\d{1,5}\s*/\s*(\d{2}|\d{4})$")
CODE_NAMES = ID_HINTS | {"processo", "numero", "termo", "convenio", "edital", "pregao", "licitacao", "ata", "empenho",
                         "oficio", "portaria", "decreto", "lei", "resolucao", "nota"}


def _date_of(v):
    """Data guardada pela planilha: datetime/date ou número de série do Excel (1990–2050)."""
    if isinstance(v, dt.datetime):
        return v
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day)
    if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer() and 32874 <= v <= 54789:
        return dt.datetime(1899, 12, 30) + dt.timedelta(days=int(v))
    return None


TIME_NAMES = {"data", "dt", "mes", "ano", "periodo", "competencia", "vencimento", "emissao", "prazo", "inicio", "fim"}


def _code_column(name: str, vals: list) -> bool:
    """Coluna de código (Nº do contrato, processo) com códigos no formato 14/2025: o formato parece mês/ano, mas não
    é data. Nome com data/mês/competência continua podendo ser data."""
    tk = set(tokens(name))
    if not tk & CODE_NAMES or tk & TIME_NAMES:
        return False
    return sum(1 for v in vals if isinstance(v, str) and _CODE_TEXT.match(v.strip())) >= 2


def _codes_from_dates(name: str, vals: list) -> int:
    """'06/2024' digitado numa coluna de número de contrato vira data no Excel/Sheets (1º/06/2024). Se a coluna é de
    código e já tem códigos no formato 14/2025, a data no dia 1 volta a ser o código '06/2024'. Altera vals."""
    if not _code_column(name, vals):
        return 0
    n = 0
    for i, v in enumerate(vals):
        if isinstance(v, str):
            continue
        d = _date_of(v)
        if d is not None and d.day == 1 and not (d.hour or d.minute):
            vals[i] = f"{d.month:02d}/{d.year}"
            n += 1
    return n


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
    codes = _codes_from_dates(name, vals)
    code_col = codes > 0 or _code_column(name, vals)
    nonnull = [v for v in vals if v is not None]
    flags: dict = {}
    if codes:
        flags["dates_as_codes"] = codes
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
    marked = False
    if marks and rest and max(k["date"] + k["sdate"], k["num"] + k["snum"]) >= 0.9 * rest:
        for i, v in enumerate(vals):
            if isinstance(v, str) and v in marks:
                disguised[v] += 1
                vals[i] = None
        flags["disguised_nulls"] = dict(disguised)
        total = rest
        marked = True
    num_share = (k["num"] + k["snum"]) / total
    date_share = (k["date"] + k["sdate"]) / total
    code_like = (leading_zero > 0 and leading_zero >= 0.01 * max(digit_strings, 1)) or (long_digits >= 0.5 * max(digit_strings, 1) and digit_strings > 0 and k["num"] == 0)
    if code_like:
        flags["leading_zeros"] = leading_zero
    nums_n = k["num"] + k["snum"]
    measure_name = bool(set(tokens(name)) & MEASURE_NAME)
    # coluna com nome de medida ("VALOR", "QTD") e poucos rótulos sem número no meio ("A CONFIRMAR", "ISENTO"): os
    # rótulos são nulos disfarçados. Sem isso, 1 texto em 8 linhas faria a coluna inteira virar texto (e o valor, categoria)
    if (not marked and not code_like and measure_name and 0.6 <= num_share < 0.9 and nums_n >= 3
            and k["date"] + k["sdate"] == 0 and k["bool"] == 0 and all(not any(ch.isdigit() for ch in s) for s in texts)):
        for i, v in enumerate(vals):
            if isinstance(v, str) and v in texts:
                disguised[v] += 1
                vals[i] = None
        flags["disguised_nulls"] = dict(disguised)
        total = nums_n
        num_share = 1.0

    if code_col:    # coluna de código: "14/2025" (ou o "06/2024" recuperado) não é data nem número
        date_share = num_share = 0.0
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
    # metade ou mais são valores (R$, decimais) mas sobrou texto: fica texto, marcado para nunca virar categoria
    amountish = sum(1 for c in snum.values() if c[3] or c[0] in ("br", "us")) + sum(
        1 for v in vals if isinstance(v, float) and not v.is_integer())
    if not code_like and nums_n >= 2 and ((measure_name and num_share >= 0.3) or (num_share >= 0.5 and amountish >= 0.5 * nums_n)):
        flags["numeric_text"] = round(num_share, 2)
        flags["numeric_examples"] = [s for s, _ in texts.most_common(3)]
    if date_share >= 0.5 and texts:
        # metade ou mais são datas, o resto é texto ("1ª QUINZENA DE SETEMBRO"): não é categoria nem dá para datar
        flags["mostly_dates"] = round(date_share, 2)
        flags["date_examples"] = [s for s, _ in texts.most_common(3)]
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


# ------------------------------------------------------------------ colunas sem nome e linhas repetidas
AUTO_COL = re.compile(r"^Coluna [A-Z]{1,3}$")
# formatos inconfundíveis de documentos do setor público (sem cabeçalho, o formato diz o que a coluna é)
NAME_PATTERNS = [
    (re.compile(r"^\d{4}\s?NE\s?\d{3,7}$", re.I), "Nota de empenho"),          # 2025NE05756 (SIAFI/SIAFE)
    (re.compile(r"^\d{4}\s?OB\s?\d{3,7}$", re.I), "Ordem bancária"),
    (re.compile(r"^[A-Z]{0,3}:?\s?\d{4,5}\.\d{6,10}/\d{4}(-\d{1,2})?$", re.I), "Processo"),   # E:01800.0000009062/2026, SEI
]


def _name_unnamed(cols: list[Column], lineage: dict):
    """'Coluna F' (sem cabeçalho na planilha) ganha nome quando o formato dos valores não deixa dúvida."""
    from .validators import detect_semantic, semantic_label
    taken = {norm_text(c.name) for c in cols}
    for c in cols:
        if not AUTO_COL.match(c.name):
            continue
        vals = [canon(v) for v in c.values if v is not None]
        if len(vals) < 2:
            continue
        new = next((nm for rx, nm in NAME_PATTERNS if c.dtype == "text" and all(rx.match(v.strip()) for v in vals)), None)
        if new is None:
            sem, rate, _ = detect_semantic(vals, c.dtype in ("int", "float"))
            new = semantic_label(sem) if sem and rate >= 0.95 else None
            new = new[:1].upper() + new[1:] if new else None
        if new and norm_text(new) not in taken:
            lineage.setdefault("transformations", []).append(f"{c.name} (sem cabeçalho) nomeada pelo formato dos valores: {new}")
            taken.add(norm_text(new))
            c.name = new


def _duplicates(cols: list[Column], rt: RawTable):
    """Linhas com todas as colunas iguais: mantidas (podem ser dois lançamentos iguais), mas reportadas."""
    nums = rt.lineage.get("row_numbers") or []
    seen: dict = {}
    for k in range(len(rt.rows)):
        seen.setdefault(tuple(c.values[k] for c in cols), []).append(nums[k] if k < len(nums) else k + 1)
    groups = [g for g in seen.values() if len(g) > 1]
    if groups:
        rt.lineage["duplicates"] = {"count": sum(len(g) - 1 for g in groups), "examples": [g[:4] for g in groups[:5]]}


def _percent_domain(col: Column):
    """Coluna de percentual (formato % ou nome com %) com quase tudo entre −100% e 150% e alguns valores fora
    (297.864,97 digitado no lugar do %): os de fora viram vazio e são reportados, em vez de distorcer a média."""
    if col.dtype != "float":
        return
    if not (col.flags.get("percent") or "%" in col.name or "percentual" in tokens(col.name)):
        return
    xs = [x for x in col.values if x is not None]
    ok = [x for x in xs if -1.0 <= x <= 1.5]
    if not xs or len(ok) == len(xs) or len(ok) < 0.8 * len(xs):
        return
    bad = [x for x in xs if not (-1.0 <= x <= 1.5)]
    col.values = [x if x is None or -1.0 <= x <= 1.5 else None for x in col.values]
    col.flags["out_of_range"] = {"count": len(bad), "examples": [round(b, 2) for b in bad[:3]]}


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
        blocks = join_header_blocks(grid, find_blocks(grid))
        sheet_tables, loose = [], []
        for blk in sorted(blocks, key=lambda b: (b[0], b[2])):     # ordem de leitura: de cima para baixo, da esquerda
            if sheet_tables:
                p = sheet_tables[-1]
                if p.r0 <= blk[0] and blk[1] <= p.r1 and p.c0 <= blk[2] and blk[3] <= p.c1:
                    continue    # pedaço já lido junto com a continuação (coluna preenchida só em algumas linhas)
            rt, texts, headerless = _extract(sh, grid, blk)
            prev = sheet_tables[-1] if sheet_tables else None
            rows = None
            if prev is not None:
                if rt is None and _lone_label(grid, blk):
                    r0, r1, c0, c1 = blk
                    if prev.r1 <= r0 <= prev.r1 + CONT_GAP and prev.c0 <= c0 and c1 <= prev.c1:
                        rows = [_cells(grid, r0, prev.c0, prev.c1)]
                elif rt is not None:
                    rows = _continuation(sh, grid, prev, blk, rt, headerless)
            if rows is not None:
                r0, r1 = blk[0], blk[1]
                prev.rows.extend([[None] * len(prev.names) for _ in range(r0 - prev.r1)])  # linhas vazias (removidas depois)
                prev.rows.extend(rows)
                prev.r1 = r1
                prev.lineage["range"] = f"{col_letter(prev.c0)}{prev.r0 + 1}:{col_letter(prev.c1 - 1)}{prev.r1}"
                prev.lineage.setdefault("continued_at", []).append(r0 + 1)
                _sheet_lineage(sh, prev.lineage, r0, r1, prev.c0, prev.c1)
                continue
            if rt is None:
                loose.extend(texts)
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
            at = rt.lineage.pop("continued_at", None)
            if at:
                more = f" (e mais {len(at) - 6})" if len(at) > 6 else ""
                rt.lineage["transformations"].append(
                    f"Linha(s) vazia(s) no meio da tabela ignorada(s): {len(at)} trecho(s) abaixo do cabeçalho lidos como a "
                    f"mesma tabela (dados continuam na(s) linha(s) {', '.join(map(str, at[:6]))}{more})")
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
        # a coluna "Linha oculta na planilha" é criada pelo sistema: não muda o layout da aba
        key = tuple(norm_text(n) for n in rt.names if n != HIDDEN_ROW_COL)
        groups.setdefault(key, []).append(rt)
    for members in groups.values():
        if len(members) >= 2 and any(HIDDEN_ROW_COL in m.names for m in members):
            for m in members:
                if HIDDEN_ROW_COL not in m.names:
                    for r in m.rows:
                        r.append("Não")
                    m.names.append(HIDDEN_ROW_COL)
                    m.header_vals.append(HIDDEN_ROW_COL)
                    m.src_cols.append(None)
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
            if rt.src_cols[j] is not None and rt.src_cols[j] in set(rt.lineage.get("hidden_cols", [])):
                col.flags["hidden"] = True
            if n == HIDDEN_ROW_COL and rt.src_cols[j] is None:
                col.flags["aux"] = True    # coluna criada pelo sistema: filtro, não análise
            _percent_domain(col)
            cols.append(col)
        empty = [c.name for c in cols if all(v is None for v in c.values)]
        cols = [c for c in cols if not all(v is None for v in c.values)]
        for j, c in enumerate(cols):
            c.id = f"c{j}"
        if empty:
            rt.lineage["transformations"].append("Colunas sem nenhum valor removidas: " + ", ".join(empty))
        if not cols:
            continue
        _name_unnamed(cols, rt.lineage)
        if not rt.lineage.get("unpivoted"):
            _duplicates(cols, rt)
        tables.append(Table(id=f"t{len(tables)}", name=nm, sheet=rt.sheet, range=rt.lineage["range"],
                            columns=cols, n_rows=len(rt.rows), lineage=rt.lineage))
    return tables, notes
