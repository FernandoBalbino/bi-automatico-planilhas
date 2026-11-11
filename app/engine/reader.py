"""File Parser: lê xlsx/xlsm/xls/ods/csv para grades de células e extrai evidência declarada
(PROCV/VLOOKUP/PROCX/XLOOKUP/CORRESP e listas suspensas) das fórmulas."""
from __future__ import annotations

import csv
import datetime as dt
import io
import os
import re
from dataclasses import dataclass, field


@dataclass
class Sheet:
    name: str
    rows: list[list]                       # grade absoluta a partir de A1
    merges: list[tuple[int, int, int, int]] = field(default_factory=list)  # r0,c0,r1,c1 (inclusivo)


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


def read_excel(path: str) -> list[Sheet]:
    from python_calamine import CalamineWorkbook

    wb = CalamineWorkbook.from_path(path)
    sheets = []
    for name in wb.sheet_names:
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


def read_declared(path: str) -> list[Declared]:
    """Fórmulas de busca e validações de lista são o usuário declarando uma relação."""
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
    try:
        for ws in wb.worksheets:
            scanned = 0
            for row in ws.iter_rows():
                for cell in row:
                    v = cell.value
                    if not isinstance(v, str) or not v.startswith("="):
                        continue
                    scanned += 1
                    for m in _LOOKUP.finditer(v):
                        src_col = letter_to_col(m.group(1))
                        tsheet = m.group(2) or m.group(3)
                        tcol = letter_to_col(m.group(4))
                        key = (ws.title, src_col, tsheet, tcol)
                        if key in found:
                            found[key].count += 1
                        else:
                            found[key] = Declared(ws.title, src_col, tsheet, tcol, "PROCV")
                    if scanned > 20000:
                        break
                if scanned > 20000:
                    break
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
    return list(found.values())


def read_files(items: list[tuple[str, str]]) -> tuple[list[Sheet], list[Declared]]:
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
    for path, original in items:
        ext = os.path.splitext(original)[1].lower()
        base = os.path.splitext(os.path.basename(original))[0]
        if prefix and base.startswith(prefix):
            base = base[len(prefix):]
        if ext in CSV_EXT:
            s, d = read_csv(path, name=base), []
        else:
            s, d = read_file(path)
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


def read_file(path: str) -> tuple[list[Sheet], list[Declared]]:
    ext = os.path.splitext(path)[1].lower()
    if os.path.getsize(path) > MAX_FILE_MB * 1e6:
        raise ValueError(f"Arquivo maior que {MAX_FILE_MB} MB.")
    if ext in CSV_EXT:
        return read_csv(path), []
    if ext in EXCEL_EXT:
        sheets = read_excel(path)
        try:
            declared = read_declared(path)
        except Exception:
            declared = []
        return sheets, declared
    raise ValueError("Formato não suportado. Use .xlsx, .xlsm, .xls, .ods ou .csv.")
