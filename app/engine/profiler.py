"""Data Profiler: mede cada coluna (determinístico)."""
from __future__ import annotations

import datetime as dt
import math
from collections import Counter

from .normalizer import Column, Table
from .values import canon, signature


def _entropy(counter: Counter, total: int) -> float:
    if total <= 0:
        return 0.0
    h = 0.0
    for c in counter.values():
        p = c / total
        h -= p * math.log2(p)
    return h


def profile_column(col: Column, n_rows: int) -> dict:
    vals = col.values
    nonnull = [v for v in vals if v is not None]
    nn = len(nonnull)
    keys = [canon(v) for v in nonnull]
    cnt = Counter(keys)
    distinct = len(cnt)
    p: dict = {
        "n": n_rows,
        "nulls": n_rows - nn,
        "null_pct": (n_rows - nn) / n_rows if n_rows else 0.0,
        "distinct": distinct,
        "uniqueness": distinct / nn if nn else 0.0,
        "top": [[k, c] for k, c in cnt.most_common(8)],
        "entropy": round(_entropy(cnt, nn), 3),
    }
    if nn == 0:
        return p
    if col.dtype in ("int", "float"):
        xs = [float(v) for v in nonnull]
        p["min"] = min(xs)
        p["max"] = max(xs)
        p["sum"] = sum(xs)
        p["mean"] = p["sum"] / nn
        p["std"] = math.sqrt(sum((x - p["mean"]) ** 2 for x in xs) / nn) if nn > 1 else 0.0
        p["is_integer"] = col.dtype == "int"
        p["n_negative"] = sum(1 for x in xs if x < 0)
        p["n_zero"] = sum(1 for x in xs if x == 0)
        p["in_0_1"] = all(0 <= x <= 1 for x in xs)
        if col.dtype == "int":
            lens = Counter(len(str(abs(int(x)))) for x in xs)
            L, c = lens.most_common(1)[0]
            p["fixed_len"] = L if c / nn >= 0.95 else None
            if distinct >= 0.98 * nn and nn >= 5:   # tolera um ou outro número repetido por engano
                s = sorted(set(int(x) for x in xs))
                diffs = [b - a for a, b in zip(s, s[1:])]
                p["sequential"] = sum(1 for d in diffs if d == 1) / len(diffs) >= 0.9 if diffs else False
            else:
                p["sequential"] = False
    elif col.dtype in ("date", "datetime"):
        ds = [v for v in nonnull if isinstance(v, (dt.date, dt.datetime))]
        p["min"] = min(ds).isoformat()
        p["max"] = max(ds).isoformat()
        p["span_days"] = (max(ds) - min(ds)).days
    else:
        lens = [len(k) for k in keys]
        p["avg_len"] = sum(lens) / nn
        p["min_len"] = min(lens)
        p["max_len"] = max(lens)
        lc = Counter(lens)
        L, c = lc.most_common(1)[0]
        p["fixed_len"] = L if c / nn >= 0.95 else None
        p["has_space"] = sum(1 for k in keys[:5000] if " " in k) / min(nn, 5000)
        p["has_digit"] = sum(1 for k in keys[:5000] if any(ch.isdigit() for ch in k)) / min(nn, 5000)
        p["leading_zeros"] = sum(1 for k in keys[:5000] if len(k) > 1 and k[0] == "0" and k.isdigit()) / min(nn, 5000)
    sigs = Counter(signature(k) for k in list(cnt.keys())[:5000])
    tot = sum(sigs.values())
    p["signatures"] = [[s, round(c / tot, 3)] for s, c in sigs.most_common(5)]
    return p


def profile_table(t: Table) -> dict[str, dict]:
    return {c.id: profile_column(c, t.n_rows) for c in t.columns}
