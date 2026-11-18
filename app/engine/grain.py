"""Grain Detector: o que uma linha representa, tipo da tabela e dependências funcionais."""
from __future__ import annotations

import itertools
from collections import Counter, defaultdict

from .normalizer import Table
from .semantic import MEASURE_ROLES
from .values import canon
from .vocab import ID_HINTS, MEASURE_ADD, TARGET_HINTS, has_any, tokens

KEY_ROLES = ("identificador", "atributo", "tempo")


def _key_values(t: Table, cid: str):
    return [canon(v) for v in t.col(cid).values]


def detect_grain(t: Table, profiles: dict, sems: dict) -> dict:
    n = t.n_rows
    # numeração das linhas (#) é única por construção: não diz o que a linha representa
    cands = [c for c in t.columns if sems[c.id]["role"] in KEY_ROLES and not sems[c.id].get("row_number")]
    tol = max(0, int(0.005 * n))
    singles = []
    for c in cands:
        p = profiles[c.id]
        nn = n - p["nulls"]
        dups = nn - p["distinct"]
        viol = dups + p["nulls"]
        if viol == 0 and n > 0:
            singles.append((c, True, 0))
        elif viol <= tol and n >= 20:
            singles.append((c, False, viol))

    def pref(item):
        c, exact, viol = item
        s = sems[c.id]
        return (0 if exact else 1, 0 if s["role"] == "identificador" else 1,
                0 if has_any(c.name, ID_HINTS) else 1, viol, c.id)

    if singles:
        singles.sort(key=pref)
        c, exact, viol = singles[0]
        res = {"columns": [c.id], "names": [c.name], "exact": exact, "violations": viol, "kind": "coluna",
               "alternatives": [s[0].id for s in singles[1:4]]}
        if not exact:
            res["examples"] = _dup_examples(t, [c.id])
        res["sentence"] = f"Cada linha é identificada por {c.name}" + ("" if exact else f" ({viol} repetição(ões) ou vazio(s) tolerado(s))")
        return res

    # pares e trios com poda
    ordered = sorted(cands, key=lambda c: -profiles[c.id]["distinct"])[:10]
    for size in (2, 3):
        best = None
        for combo in itertools.combinations(ordered, size):
            prod = 1
            for c in combo:
                prod *= max(1, profiles[c.id]["distinct"] + (1 if profiles[c.id]["nulls"] else 0))
            if prod < n:
                continue
            # poda: nenhuma parte já é única (garantido: não há singles)
            vals = [_key_values(t, c.id) for c in combo]
            seen = Counter(zip(*vals))
            viol = n - len(seen)
            if viol <= (tol if size == 2 else 0):
                score = (viol, sum(0 if sems[c.id]["role"] == "identificador" else 1 for c in combo),
                         sum(0 if has_any(c.name, ID_HINTS) else 1 for c in combo))
                if best is None or score < best[0]:
                    best = (score, combo, viol)
        if best:
            _, combo, viol = best
            names = [c.name for c in combo]
            res = {"columns": [c.id for c in combo], "names": names, "exact": viol == 0, "violations": viol,
                   "kind": "par" if size == 2 else "trio"}
            if viol:
                res["examples"] = _dup_examples(t, res["columns"])
            res["sentence"] = "Cada linha é uma combinação única de " + " × ".join(names)
            has_measure = any(sems[c.id]["role"] in MEASURE_ROLES for c in t.columns)
            has_time = any(sems[c.id]["role"] == "tempo" for c in combo)
            if size == 3 and has_measure and has_time:
                res["sentence"] += " (provável coincidência num fato de eventos: tratado como registro)"
                res["kind"] = "linha"
            return res
        if len(ordered) > 8:
            ordered = ordered[:8]
    return {"columns": [], "names": [], "exact": False, "violations": None, "kind": "linha",
            "sentence": "Nenhuma combinação de até 3 colunas identifica as linhas: cada linha é um registro (evento); "
                        "o sistema usa um identificador interno"}


def _dup_examples(t: Table, cids: list[str], k: int = 5):
    vals = [_key_values(t, c) for c in cids]
    cnt = Counter(zip(*vals))
    out = []
    for key, c in cnt.most_common(k):
        if c <= 1:
            break
        out.append({"key": " | ".join("(vazio)" if v is None else str(v) for v in key), "count": c})
    return out


def functional_dependencies(t: Table, profiles: dict, sems: dict, max_rows: int = 30000) -> list[dict]:
    """A -> B quando cada valor de A tem um único B em >= 99% dos casos (hierarquias e dimensões embutidas)."""
    cols = [c for c in t.columns if sems[c.id]["role"] in ("atributo", "identificador")
            and 2 <= profiles[c.id]["distinct"] < t.n_rows][:14]
    out = []
    if len(cols) < 2 or t.n_rows < 10:
        return out
    vals = {c.id: _key_values(t, c.id)[:max_rows] for c in cols}
    for a in cols:
        for b in cols:
            if a.id == b.id or profiles[a.id]["distinct"] < profiles[b.id]["distinct"]:
                continue
            groups: dict = defaultdict(Counter)
            for x, y in zip(vals[a.id], vals[b.id]):
                if x is None or y is None:
                    continue
                groups[x][y] += 1
            total = sum(sum(g.values()) for g in groups.values())
            if not total:
                continue
            consistent = sum(g.most_common(1)[0][1] for g in groups.values())
            share = consistent / total
            if share >= 0.99 and len(groups) >= 2 and len(groups) <= 0.8 * total:
                exc = [{"a": k, "b": sorted(g.keys())[:4]} for k, g in groups.items() if len(g) > 1][:5]
                out.append({"from": a.id, "to": b.id, "from_name": a.name, "to_name": b.name,
                            "share": round(share, 4), "exceptions": exc,
                            "one_to_one": profiles[a.id]["distinct"] == profiles[b.id]["distinct"]})
    return out


def preliminary_type(t: Table, profiles: dict, sems: dict, grain: dict) -> str:
    roles = Counter(s["role"] for s in sems.values())
    n_add = roles["medida_aditiva"]
    n_semi = roles["medida_semiaditiva"]
    has_time = roles["tempo"] > 0
    name_tk = set(tokens(t.name)) | {tk for c in t.columns if sems[c.id]["role"] in MEASURE_ROLES for tk in tokens(c.name)}
    single_key = grain["kind"] == "coluna"
    attrs = roles["atributo"] + roles["identificador"]
    if name_tk & TARGET_HINTS and (n_add or n_semi):
        return "metas"
    if single_key and n_add <= 1 and attrs >= 2 and not (has_time and n_add):
        return "dimensao"
    if n_semi and has_time:
        return "snapshot"
    if n_add or n_semi or roles["medida_nao_aditiva"]:
        return "fato"
    if single_key:
        return "dimensao"
    return "lista"
