"""File Parser: lê xlsx/xlsm/xls/ods/csv para grades de células e extrai evidência declarada
(PROCV/VLOOKUP/PROCX/XLOOKUP/CORRESP e listas suspensas) das fórmulas."""
from __future__ import annotations

import ast
import csv
import datetime as dt
import io
import os
import re
from collections import Counter
from dataclasses import dataclass, field


@dataclass
class Sheet:
    name: str
    rows: list[list]                       # grade absoluta a partir de A1
    merges: list[tuple[int, int, int, int]] = field(default_factory=list)  # r0,c0,r1,c1 (inclusivo)
    col_formats: dict[int, str] = field(default_factory=dict)   # coluna -> "currency" | "percent" (formato do Excel)
    recalc: dict[tuple[int, int], str] = field(default_factory=dict)  # (r, c) -> fórmula sem valor salvo; "" = recalculada
    hidden_rows: set[int] = field(default_factory=set)          # 0-based; só .xlsx/.xlsm
    hidden_cols: set[int] = field(default_factory=set)
    # (r, c) -> (linha inicial, linha final, só visíveis): a célula é =SOMA(X5:X9) / =SUBTOTAL(9|109; X5:X9) da coluna
    sum_ranges: dict[tuple[int, int], tuple[int, int, bool]] = field(default_factory=dict)
    merge_moves: list = field(default_factory=list)   # (linha, col ini, col fim, col escolhida): mescla em linha de dados


@dataclass
class Declared:
    sheet: str
    col: int            # coluna (0-based) na aba de origem
    target_sheet: str
    target_col: int
    kind: str           # "PROCV" | "lista suspensa"
    count: int = 1


MAX_FILE_MB = 60
EXCEL_EXT = {".xlsx", ".xlsm", ".xls", ".xlsb", ".ods"}
CSV_EXT = {".csv", ".txt", ".tsv"}


def col_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def letter_to_col(s: str) -> int:
    n = 0
    for ch in s.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _clean(v):
    if isinstance(v, str):
        if v.strip() == "":
            return None
        return v
    if isinstance(v, float) and v != v:
        return None
    if isinstance(v, dt.time):
        return v.strftime("%H:%M:%S")
    if isinstance(v, dt.timedelta):
        return v.total_seconds() / 3600.0
    return v


def read_excel(path: str, names: set[str] | None = None) -> list[Sheet]:
    from python_calamine import CalamineWorkbook

    wb = CalamineWorkbook.from_path(path)
    sheets = []
    for name in wb.sheet_names:
        if names is not None and name not in names:
            continue
        try:
            sh = wb.get_sheet_by_name(name)
        except Exception:
            continue
        try:
            data = sh.to_python(skip_empty_area=False)
        except Exception:
            continue
        rows = [[_clean(v) for v in r] for r in data]
        merges = []
        try:
            mr = sh.merged_cell_ranges or []
            for (a, b) in mr:
                merges.append((a[0], a[1], b[0], b[1]))
        except Exception:
            pass
        sheets.append(Sheet(name=name, rows=rows, merges=merges))
    return sheets


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _count_outside_quotes(line: str, d: str) -> int:
    n, inq = 0, False
    for ch in line:
        if ch == '"':
            inq = not inq
        elif ch == d and not inq:
            n += 1
    return n


def read_csv(path: str, name: str | None = None) -> list[Sheet]:
    """CSV/TSV (inclusive o exportado pelo Google Sheets/Excel): codificação, delimitador e aspas."""
    with open(path, "rb") as f:
        raw = f.read()
    text = _decode(raw)
    head = "\n".join(text.splitlines()[:50])
    best, best_score = ",", -1.0
    if path.lower().endswith(".tsv"):
        best_score, best = 99.0, "\t"
    for d in (";", ",", "\t", "|"):
        counts = [_count_outside_quotes(ln, d) for ln in head.splitlines() if ln.strip()]
        if not counts:
            continue
        mode = max(set(counts), key=counts.count)
        if mode == 0:
            continue
        consistency = counts.count(mode) / len(counts)
        score = consistency * 10 + min(mode, 30) / 30
        if score > best_score:
            best, best_score = d, score
    reader = csv.reader(io.StringIO(text), delimiter=best)
    rows = [[_clean(c) for c in r] for r in reader]
    name = name or os.path.splitext(os.path.basename(path))[0]
    return [Sheet(name=name, rows=rows)]


_LOOKUP = re.compile(
    r"(?:VLOOKUP|PROCV|XLOOKUP|PROCX|HLOOKUP|PROCH|MATCH|CORRESP|_xlfn\.XLOOKUP)\(\s*\$?([A-Z]{1,3})\$?\d+\s*[;,]\s*"
    r"(?:'([^']+)'|([A-Za-z0-9_À-ſ\.]+))!\$?([A-Z]{1,3})",
    re.I,
)
_RANGE_REF = re.compile(r"^=?(?:'([^']+)'|([A-Za-z0-9_À-ſ\.]+))!\$?([A-Z]{1,3})\$?\d*", re.I)
_SUM_RE = re.compile(
    r"^=\s*(?:(?:SUM|SOMA)\(|SUBTOTAL\(\s*(9|109)\s*[,;])\s*\$?([A-Z]{1,3})\$?(\d+)\s*:\s*\$?([A-Z]{1,3})\$?(\d+)\s*\)\s*$", re.I)


def sum_range(formula: str, col: int):
    """=SOMA(G14:G19) ou =SUBTOTAL(109;G5:G114) na própria coluna -> (linha ini, linha fim, só visíveis), 0-based.
    Qualquer outra coisa (outra coluna, conta junto, /2) -> None: só vale o que não deixa dúvida."""
    m = _SUM_RE.match(formula or "")
    if not m or letter_to_col(m.group(2)) != col or letter_to_col(m.group(4)) != col:
        return None
    a, b = int(m.group(3)) - 1, int(m.group(5)) - 1
    return (min(a, b), max(a, b), m.group(1) == "109")


def _hidden(ws) -> tuple[set[int], set[int]]:
    """Linhas e colunas ocultas (0-based). Modo somente leitura não traz essa informação: devolve vazio."""
    rows, cols = set(), set()
    for k, d in (getattr(ws, "row_dimensions", None) or {}).items():
        if getattr(d, "hidden", False) and isinstance(k, int):
            rows.add(k - 1)
    for k, d in (getattr(ws, "column_dimensions", None) or {}).items():
        if getattr(d, "hidden", False):
            lo, hi = getattr(d, "min", None), getattr(d, "max", None)
            if lo and hi and hi - lo < 200:
                cols.update(range(lo - 1, hi))
            else:
                cols.add(letter_to_col(k))
    return rows, cols


_REF = re.compile(r"(?<![A-Za-z0-9_.])\$?([A-Z]{1,3})\$?([1-9]\d{0,6})(?::\$?([A-Z]{1,3})\$?([1-9]\d{0,6}))?(?![A-Za-z0-9_(])")
_AST_OK = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Call, ast.Name, ast.Load,
           ast.Add, ast.Sub, ast.Mult, ast.Div, ast.UAdd, ast.USub)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def eval_formula(f: str, cell):
    """Subconjunto seguro do Excel: + - * /, parênteses, referências da mesma aba e SOMA/SUM.
    cell(r, c) devolve o valor da célula (0-based). Qualquer outra coisa levanta exceção."""
    expr = f.lstrip("=").strip()
    one = _REF.fullmatch(expr)
    if one and not one.group(3):                      # =B151 copia o valor (texto ou número)
        v = cell(int(one.group(2)) - 1, letter_to_col(one.group(1)))
        return 0.0 if v is None else v

    def num(r, c):
        v = cell(r, c)
        if v is None:
            return 0.0
        if _is_num(v):
            return float(v)
        raise ValueError("texto usado em conta")

    def rng(r0, c0, r1, c1):
        r0, r1, c0, c1 = min(r0, r1), max(r0, r1), min(c0, c1), max(c0, c1)
        if (r1 - r0 + 1) * (c1 - c0 + 1) > 1_000_000:
            raise ValueError("intervalo grande demais")
        return [cell(r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]

    def total(*args):   # SOMA ignora texto e vazio, como o Excel
        return sum(sum(float(x) for x in a if _is_num(x)) if isinstance(a, list) else a for a in args)

    def ref(m):
        r0, c0 = int(m.group(2)) - 1, letter_to_col(m.group(1))
        if m.group(3):
            return f"_rng({r0},{c0},{int(m.group(4)) - 1},{letter_to_col(m.group(3))})"
        return f"_num({r0},{c0})"

    py = re.sub(r"\b(?:SUM|SOMA)\(", "_sum(", _REF.sub(ref, expr), flags=re.I)
    tree = ast.parse(py, mode="eval")
    for node in ast.walk(tree):
        if (not isinstance(node, _AST_OK) or (isinstance(node, ast.Name) and node.id not in ("_sum", "_rng", "_num"))
                or (isinstance(node, ast.Constant) and not _is_num(node.value))
                or (isinstance(node, ast.Call) and not isinstance(node.func, ast.Name))):
            raise ValueError(f"fórmula não suportada: {f}")
    return eval(compile(tree, "<fórmula>", "eval"), {"__builtins__": {}}, {"_sum": total, "_rng": rng, "_num": num})


def _recalc(sh: Sheet):
    """Arquivo gravado por sistema (ex.: Apache POI) sem o resultado das fórmulas: recalcula o que for simples.
    Recalculada vira "" em sh.recalc; a que falhar mantém a fórmula ali e a célula fica vazia (e é reportada)."""
    rows, pending, memo, busy = sh.rows, sh.recalc, {}, set()

    def cell(r, c):
        if (r, c) in pending:
            if (r, c) not in memo:
                if (r, c) in busy:
                    raise ValueError("referência circular")
                busy.add((r, c))
                try:
                    memo[(r, c)] = eval_formula(pending[(r, c)], cell)
                finally:
                    busy.discard((r, c))
            return memo[(r, c)]
        return rows[r][c] if r < len(rows) and c < len(rows[r]) else None

    for (r, c) in sorted(pending):     # de cima para baixo: saldos acumulados não estouram a recursão
        try:
            v = cell(r, c)
        except Exception:
            continue
        while len(rows) <= r:
            rows.append([])
        rows[r].extend([None] * (c + 1 - len(rows[r])))
        rows[r][c] = _clean(v)
        pending[(r, c)] = ""


def read_declared(path: str, sheets: list[Sheet] | None = None) -> list[Declared]:
    """Fórmulas de busca e validações de lista são o usuário declarando uma relação.
    Com `sheets`, a mesma varredura também lê o formato numérico (R$, %) de cada coluna e recalcula
    fórmulas quando o arquivo não traz o valor delas."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".xlsx", ".xlsm"):
        return []
    try:
        import openpyxl
    except ImportError:
        return []
    found: dict[tuple, Declared] = {}
    size_mb = os.path.getsize(path) / 1e6
    try:
        wb = openpyxl.load_workbook(path, read_only=size_mb > 8, data_only=False)
    except Exception:
        return []
    grids = {s.name: s for s in sheets or []}
    has_cache = False
    try:
        for ws in wb.worksheets:
            scanned = 0
            sh = grids.get(ws.title)
            if sheets is not None and sh is None:
                continue        # aba que o usuário não escolheu
            fmts: dict[int, Counter] = {}
            if sh is not None:
                sh.hidden_rows, sh.hidden_cols = _hidden(ws)
            for row in ws.iter_rows():
                for cell in row:
                    v = cell.value
                    is_formula = isinstance(v, str) and v.startswith("=")
                    if sh is not None and (is_formula or _is_num(v)):
                        nf = getattr(cell, "number_format", None) or ""
                        kind = "percent" if "%" in nf else "currency" if any(ch in nf for ch in "$€£") else ""
                        fmts.setdefault(cell.column - 1, Counter())[kind] += 1
                    if not is_formula:
                        continue
                    scanned += 1
                    if sh is not None:
                        r, c = cell.row - 1, cell.column - 1
                        sr = sum_range(v, c)
                        if sr:
                            sh.sum_ranges[(r, c)] = sr
                        if (sh.rows[r][c] if r < len(sh.rows) and c < len(sh.rows[r]) else None) is None:
                            sh.recalc[(r, c)] = v
                        else:
                            has_cache = True
                    for m in _LOOKUP.finditer(v):
                        src_col = letter_to_col(m.group(1))
                        tsheet = m.group(2) or m.group(3)
                        tcol = letter_to_col(m.group(4))
                        key = (ws.title, src_col, tsheet, tcol)
                        if key in found:
                            found[key].count += 1
                        else:
                            found[key] = Declared(ws.title, src_col, tsheet, tcol, "PROCV")
                    if scanned > 20000 and has_cache:   # sem cache é preciso ver todas, senão valores somem
                        break
                if scanned > 20000 and has_cache:
                    break
            if sh is not None:
                for c, cnt in fmts.items():
                    kind, n = cnt.most_common(1)[0]
                    if kind and n >= 0.5 * sum(cnt.values()):
                        sh.col_formats[c] = kind
            dvs = getattr(ws, "data_validations", None)
            if dvs is not None:
                for dv_ in getattr(dvs, "dataValidation", []) or []:
                    if dv_.type != "list" or not dv_.formula1:
                        continue
                    m = _RANGE_REF.match(dv_.formula1)
                    if not m:
                        continue
                    tsheet = m.group(1) or m.group(2)
                    tcol = letter_to_col(m.group(3))
                    for rng in str(dv_.sqref).split():
                        mm = re.match(r"\$?([A-Z]{1,3})", rng)
                        if mm:
                            key = (ws.title, letter_to_col(mm.group(1)), tsheet, tcol)
                            found.setdefault(key, Declared(ws.title, key[1], tsheet, tcol, "lista suspensa"))
    finally:
        try:
            wb.close()
        except Exception:
            pass
    for sh in grids.values():
        if has_cache:
            sh.recalc.clear()   # o Excel salvou os resultados: vale o que está no arquivo
        else:
            _recalc(sh)
    return list(found.values())


def read_files(items: list[tuple[str, str]], only: set[tuple[int, str]] | None = None) -> tuple[list[Sheet], list[Declared]]:
    """Vários arquivos de uma vez (ex.: um CSV por aba exportado do Google Sheets).
    Cada CSV vira uma "aba" com o nome do arquivo; abas de Excel mantêm o próprio nome."""
    sheets, declared = [], []
    used = set()
    bases = [os.path.splitext(os.path.basename(o))[0] for _, o in items]
    prefix = ""
    if len(bases) >= 2:
        # Google Sheets exporta "<Planilha> - <Aba>.csv": tira o prefixo comum
        common = os.path.commonprefix(bases)
        cut = common.rfind(" - ")
        if cut > 0 and all(len(b) > cut + 3 for b in bases):
            prefix = common[:cut + 3]
    for idx, (path, original) in enumerate(items):
        ext = os.path.splitext(original)[1].lower()
        base = os.path.splitext(os.path.basename(original))[0]
        if prefix and base.startswith(prefix):
            base = base[len(prefix):]
        if ext in CSV_EXT:
            if only is not None and (idx, "") not in only:
                continue
            s, d = read_csv(path, name=base), []
        else:
            s, d = read_file(path, None if only is None else {n for i, n in only if i == idx})
        for sh in s:
            nm, k = sh.name, 2
            while nm in used:
                nm = f"{sh.name} ({k})"
                k += 1
            used.add(nm)
            for dd in d:
                if dd.sheet == sh.name:
                    dd.sheet = nm
            sh.name = nm
            sheets.append(sh)
        declared.extend(d)
    return sheets, declared


def sheet_choices(items: list[tuple[str, str]]) -> list[dict] | None:
    """Abas com dados de cada arquivo, para o usuário escolher antes de processar. None quando não há
    o que escolher (nenhum Excel com 2+ abas com dados: CSVs enviados juntos já são uma escolha)."""
    from python_calamine import CalamineWorkbook

    out, ask = [], False
    for idx, (path, original) in enumerate(items):
        fname = os.path.basename(original)
        if os.path.splitext(original)[1].lower() in CSV_EXT:
            out.append({"file": idx, "file_name": fname, "sheet": "", "label": fname, "rows": None, "cols": None,
                        "columns": [], "hidden": False, "default": True})
            continue
        wb = CalamineWorkbook.from_path(path)
        found = []
        try:
            hidden = {m.name for m in getattr(wb, "sheets_metadata", []) if str(m.visible).rsplit(".", 1)[-1] != "Visible"}
            for name in wb.sheet_names:
                try:
                    sh = wb.get_sheet_by_name(name)
                    top = [[_clean(v) for v in r] for _, r in zip(range(12), sh.iter_rows())]
                except Exception:
                    continue
                filled = [[v for v in r if v is not None] for r in top]
                if sum(1 for r in filled if r) < 2:      # aba vazia ou só com um título
                    continue
                header = max(filled, key=len)            # a linha mais cheia do topo costuma ser o cabeçalho
                found.append({"file": idx, "file_name": fname, "sheet": name, "label": name, "rows": sh.height,
                              "cols": sh.width, "columns": [str(v).strip()[:40] for v in header[:8]],
                              "hidden": name in hidden, "default": False})
        finally:
            wb.close()
        visible = [c for c in found if not c["hidden"]] or found
        if visible:   # a 1ª aba visível com cara de tabela vem marcada (não o "LEIA-ME" de 2 colunas)
            next((c for c in visible if (c["cols"] or 0) >= 3 and (c["rows"] or 0) >= 5), visible[0])["default"] = True
        ask |= len(found) >= 2
        out.extend(found)
    return out if ask else None


def read_file(path: str, names: set[str] | None = None) -> tuple[list[Sheet], list[Declared]]:
    ext = os.path.splitext(path)[1].lower()
    if os.path.getsize(path) > MAX_FILE_MB * 1e6:
        raise ValueError(f"Arquivo maior que {MAX_FILE_MB} MB.")
    if ext in CSV_EXT:
        return read_csv(path), []
    if ext in EXCEL_EXT:
        sheets = read_excel(path, names)
        try:
            declared = read_declared(path, sheets)
        except Exception:
            declared = []
        return sheets, declared
    raise ValueError("Formato não suportado. Use .xlsx, .xlsm, .xls, .ods ou .csv.")
