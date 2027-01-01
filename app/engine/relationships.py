"""Relationship Engine: decide qual coluna ligar a qual pelos VALORES.

Estágio 1  candidatos (lado 1 quase único; lado N não-medida; escada de normalizações)
Estágio 2  evidências (contenção, cobertura, unicidade, uso, surpresa, aleatoriedade,
           especificidade, formato, tipo semântico, nome, direção, PROCV declarado)
Estágio 3  eliminatórios + score logístico com pesos à mão
Estágio 4  coerência global (uma coluna -> uma tabela; um caminho ativo; ambiguidade = abstenção)
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict

from .normalizer import Table
from .semantic import MEASURE_ROLES
from .values import LEVELS, _n1, canon, normalize_level, signature
from .vocab import name_similarity

ACCEPT, SUGGEST = 0.90, 0.60
LEVEL_NAMES = [l[0] for l in LEVELS]


def fmt_pct(x: float) -> str:
    if x >= 0.9995:
        return "100%"
    return f"{x * 100:.1f}%".replace(".", ",")


def fmt_num(x) -> str:
    if isinstance(x, float) and x.is_integer():
        x = int(x)
    if isinstance(x, int):
        return f"{x:,}".replace(",", ".")
    return str(x)


class KeyCache:
    """Contadores de valores normalizados por (tabela, coluna, nível)."""

    def __init__(self, tables: list[Table]):
        self.tables = {t.id: t for t in tables}
        self._c: dict = {}

    def counter(self, tid: str, cid: str, level: int) -> Counter:
        key = (tid, cid, level)
        if key in self._c:
            return self._c[key]
        col = self.tables[tid].col(cid)
        cnt: Counter = Counter()
        is_text = col.dtype == "text"
        for v in col.values:
            s = canon(v)
            if s is None:
                continue
            if level >= 4 and not is_text:
                k = _n1(s) if level != 4 else normalize_level(s, 2) or _n1(s)
            else:
                k = normalize_level(s, level)
                if k is None:
                    k = _n1(s)
            cnt[k] += 1
        self._c[key] = cnt
        return cnt

    def keyset(self, tid, cid, level) -> set:
        return set(self.counter(tid, cid, level).keys())


def _is_int_like(vals) -> bool:
    for v in vals:
        if not v.lstrip("-").isdigit():
            return False
    return True


def _surprise(s1: set, inter: set, all_vals) -> float:
    """-log10 da chance de a sobreposição ocorrer por acaso, normalizada em [0,1]."""
    k = len(inter)
    if k == 0:
        return 0.0
    if _is_int_like(all_vals):
        nums = [int(v) for v in all_vals]
        u = max(nums) - min(nums) + 1
    else:
        sig = Counter(signature(v) for v in list(s1)[:2000]).most_common(1)[0][0]
        u = 1.0
        for ch in sig:
            u *= 26 if ch == "L" else 10 if ch == "D" else 1
            if u > 1e12:
                break
        u = max(u, len(s1))
    density = min(1.0, len(s1) / u)
    if density >= 1.0:
        return 0.0
    log10p = k * math.log10(density)
    return max(0.0, min(1.0, -log10p / 6.0))


def _ks_uniform_p(ranks: list[float]) -> float:
    n = len(ranks)
    if n == 0:
        return 1.0
    d = 0.0
    for i, r in enumerate(ranks):
        d = max(d, abs((i + 1) / n - r), abs(i / n - r))
    lam = (math.sqrt(n) + 0.12 + 0.11 / math.sqrt(n)) * d
    p = 0.0
    for j in range(1, 101):
        term = 2 * (-1) ** (j - 1) * math.exp(-2 * j * j * lam * lam)
        p += term
        if abs(term) < 1e-10:
            break
    return max(0.0, min(1.0, p))


def _randomness(s1: set, inter: set):
    """Os valores do lado N se espalham pelo domínio do lado 1 ou se amontoam num trecho?"""
    if len(inter) < 5 or len(s1) < 10:
        return None, None
    if _is_int_like(s1):
        ordered = sorted(s1, key=lambda v: int(v))
    else:
        ordered = sorted(s1)
    pos = {v: i for i, v in enumerate(ordered)}
    m = len(ordered) - 1
    ranks = sorted(pos[v] / m for v in inter)
    p = _ks_uniform_p(ranks)
    return p, (ordered[0], ordered[-1])


def _sig_dist(vals, collapse=True) -> dict:
    c = Counter(signature(v, collapse=collapse) for v in list(vals)[:3000])
    tot = sum(c.values()) or 1
    return {k: v / tot for k, v in c.items()}


def _format_sim(a, b) -> float:
    da, db = _sig_dist(a), _sig_dist(b)
    return sum(min(da.get(k, 0), db.get(k, 0)) for k in set(da) | set(db))


def _sigmoid(z):
    return 1 / (1 + math.exp(-z))


def build_value_index(tables, sems, cache: KeyCache) -> tuple[dict, int]:
    """valor normalizado -> nº de colunas (não-medida) que o contêm: base da especificidade."""
    df: Counter = Counter()
    ncols = 0
    for t in tables:
        for c in t.columns:
            if sems[t.id][c.id]["role"] in MEASURE_ROLES or sems[t.id][c.id]["role"] == "texto_livre":
                continue
            ks = cache.keyset(t.id, c.id, 1)
            if len(ks) > 50000:
                continue
            ncols += 1
            df.update(ks)
    return df, max(ncols, 2)


def find_relationships(tables: list[Table], profiles: dict, sems: dict, ptypes: dict, declared: list) -> list[dict]:
    cache = KeyCache(tables)
    df, ncols = build_value_index(tables, sems, cache)
    idf_ref = math.log(ncols / 2) if ncols > 2 else 1.0

    one_side, n_side = [], []
    for t in tables:
        for c in t.columns:
            s, p = sems[t.id][c.id], profiles[t.id][c.id]
            if s["role"] in ("identificador", "atributo") and p["distinct"] >= 2 and not s.get("row_number"):
                n_side.append((t, c))
                if p["uniqueness"] >= 0.98 and p["null_pct"] <= 0.05:
                    one_side.append((t, c))

    decl_map = defaultdict(int)
    for d in declared:
        decl_map[(d.sheet, d.col, d.target_sheet, d.target_col)] += d.count
    decl_kind = {(d.sheet, d.col, d.target_sheet, d.target_col): d.kind for d in declared}

    cands = []
    for (t1, c1) in one_side:
        p1 = profiles[t1.id][c1.id]
        s1sem = sems[t1.id][c1.id]
        for (t2, c2) in n_side:
            if t2.id == t1.id:
                continue
            p2 = profiles[t2.id][c2.id]
            if p2["distinct"] > p1["distinct"] * 1.05 + 5:
                continue
            best = None
            for level in range(len(LEVELS)):
                S1 = cache.keyset(t1.id, c1.id, level)
                SN = cache.keyset(t2.id, c2.id, level)
                if not SN or not S1:
                    continue
                inter = SN & S1
                cont = len(inter) / len(SN)
                if best is None or cont > best[1] + 1e-9:
                    best = (level, cont, inter, S1, SN)
                if cont >= 0.9:
                    break
            if best is None or best[1] < 0.5:
                continue
            level, cont, inter, S1, SN = best
            # unicidade do lado 1 depois da normalização
            c1cnt = cache.counter(t1.id, c1.id, level)
            uniq1_norm = len(c1cnt) / max(1, sum(c1cnt.values()))
            cnN = cache.counter(t2.id, c2.id, level)
            rows_n = sum(cnN.values())
            covered = sum(cnt for v, cnt in cnN.items() if v in S1)
            coverage = covered / rows_n if rows_n else 0.0
            usage = len(inter) / len(S1)
            surprise = _surprise(S1, inter, S1 | SN)
            rand_p, rng = _randomness(S1, inter)
            # especificidade
            spec_vals = []
            for v in list(inter)[:2000]:
                dfv = max(2, df.get(v, 2))
                idf = math.log(ncols / dfv) / idf_ref if idf_ref > 0 else 1.0
                lf = min(1.0, len(v) / 4)
                spec_vals.append(max(0.0, min(1.0, idf)) * lf)
            spec = sum(spec_vals) / len(spec_vals) if spec_vals else 0.0
            raw1 = cache.keyset(t1.id, c1.id, 0)
            rawN = cache.keyset(t2.id, c2.id, 0)
            fmt_raw = _format_sim(raw1, rawN)
            fmt_norm = _format_sim(S1, SN)
            fmt = max(fmt_raw, 0.7 * fmt_norm)
            sN = sems[t2.id][c2.id]
            sem_f, sem_conflict = 0.0, False
            a, b = s1sem.get("semantic"), sN.get("semantic")
            if a and b:
                fam = {"cpf", "cnpj", "cpf_cnpj"}
                if a == b or (a in fam and b in fam):
                    sem_f = 1.0
                else:
                    sem_conflict = True
            name_f = name_similarity(c2.name, c1.name, t1.name)
            ty1, ty2 = ptypes[t1.id], ptypes[t2.id]
            if ty1 == "dimensao" and ty2 in ("fato", "metas", "snapshot", "lista"):
                direction = 1.0
            elif ty1 == "dimensao" and ty2 == "dimensao":
                direction = 0.6
            elif ty1 in ("fato", "snapshot") and ty2 == "dimensao":
                direction = 0.1
            else:
                direction = 0.5
            dkey = (t2.sheet, c2.src_col, t1.sheet, c1.src_col)
            declared_f = 1.0 if decl_map.get(dkey) else 0.0
            size_f = min(1.0, math.log10(max(len(SN), 1)) / 2)
            lvl_w = LEVELS[level][2]

            ev = {
                "containment": round(cont, 4), "coverage": round(coverage, 4), "uniqueness_1": round(p1["uniqueness"], 4),
                "uniqueness_1_norm": round(uniq1_norm, 4), "usage": round(usage, 4), "surprise": round(surprise, 3),
                "randomness_p": None if rand_p is None else round(rand_p, 4), "specificity": round(spec, 3),
                "format": round(fmt, 3), "format_raw": round(fmt_raw, 3), "semantic": sem_f, "name": round(name_f, 3),
                "direction": direction, "declared": declared_f, "level": level, "level_name": LEVEL_NAMES[level],
                "n_distinct_n": len(SN), "n_distinct_1": len(S1), "n_shared": len(inter), "orphan_rows": rows_n - covered,
                "rows_n": rows_n, "range": rng,
            }
            # ---- estágio 3: eliminatórios
            elim = None
            if cont < 0.90:
                elim = f"contenção de {fmt_pct(cont)} (mínimo 90%)"
            elif uniq1_norm < 0.98:
                elim = "lado 1 deixa de ser único depois da normalização"
            elif sem_conflict:
                elim = "tipos semânticos diferentes nos dois lados"
            elif len(SN) < 5 and not sem_f and not declared_f:
                elim = f"só {len(SN)} valores distintos no lado N: pouca evidência"
            clumped = rand_p is not None and rand_p < 0.001
            z = (-5.5 + 3.0 * max(0.0, min(1.0, (cont - 0.9) / 0.1)) + 1.0 * coverage + 1.5 * surprise
                 + 1.5 * (0.5 if rand_p is None else min(1.0, rand_p / 0.2)) + 1.5 * spec + 0.8 * fmt + 1.5 * sem_f
                 + 1.2 * name_f + 0.6 * direction + 2.5 * declared_f + 0.5 * size_f - 6.0 * (1 - lvl_w)
                 - (2.0 if clumped else 0.0))
            prob = _sigmoid(z)
            if elim:
                prob = min(prob, 0.3)
            cands.append({
                "from_table": t2.id, "from_col": c2.id, "to_table": t1.id, "to_col": c1.id,
                "from_label": f"{t2.name}.{c2.name}", "to_label": f"{t1.name}.{c1.name}",
                "p": round(prob, 4), "evidence": ev, "eliminated": elim,
                "declared_kind": decl_kind.get(dkey),
                "one_to_one": p2["uniqueness"] >= 0.98 and p2["null_pct"] <= 0.05,
                "name_key_alert": sems[t1.id][c1.id]["role"] == "atributo" and profiles[t1.id][c1.id].get("has_space", 0) > 0.3,
                "clumped": clumped,
            })
    return cands


def resolve_global(cands: list[dict], ptypes: dict, tables_by_id: dict) -> list[dict]:
    """Estágio 4: transforma candidatos em relações aceitas / sugeridas / rejeitadas, coerentes entre si."""
    rels = [dict(c) for c in cands]
    for r in rels:
        r.setdefault("user", None)
        r["notes"] = []
        if r.get("user") == "rejeitada":
            r["status"] = "rejeitada"
        elif r["eliminated"]:
            r["status"] = "rejeitada"
            r["notes"].append("Eliminada: " + r["eliminated"])
        elif r.get("user") == "confirmada":
            r["status"] = "aceita"
            r["notes"].append("Confirmada pelo usuário")
        elif r["p"] >= ACCEPT:
            r["status"] = "aceita"
        elif r["p"] >= SUGGEST:
            r["status"] = "sugerida"
        else:
            r["status"] = "rejeitada"
            r["notes"].append(f"Confiança {r['p']:.2f} abaixo de 0,60")

    # 1:1 em dois sentidos: fica um só
    by_pair = {}
    for r in rels:
        if r["status"] == "rejeitada":
            continue
        key = frozenset([(r["from_table"], r["from_col"]), (r["to_table"], r["to_col"])])
        if key in by_pair:
            o = by_pair[key]
            def pref(x):
                return (1 if x.get("user") == "confirmada" else 0,
                        1 if ptypes.get(x["to_table"]) == "dimensao" else 0,
                        tables_by_id[x["to_table"]].n_rows, x["p"])
            keep, drop = (o, r) if pref(o) >= pref(r) else (r, o)
            drop["status"] = "rejeitada"
            drop["notes"].append("Mesma ligação 1:1 no sentido oposto já considerada")
            by_pair[key] = keep
        else:
            by_pair[key] = r

    # uma coluna N aponta para no máximo uma tabela
    groups = defaultdict(list)
    for r in rels:
        if r["status"] in ("aceita", "sugerida"):
            groups[(r["from_table"], r["from_col"])].append(r)
    for key, g in groups.items():
        g.sort(key=lambda x: (x.get("user") == "confirmada", x["p"]), reverse=True)
        top = g[0]
        if top.get("user") == "confirmada":
            others = g[1:]
            for o in others:
                o["status"] = "rejeitada"
                o["notes"].append(f"A coluna já está ligada a {top['to_label']} (confirmada)")
            continue
        if len(g) > 1 and top["p"] - g[1]["p"] < 0.10:
            names = " e ".join(x["to_label"] for x in g[:3])
            for x in g:
                if x["status"] == "aceita":
                    x["status"] = "sugerida"
                x["notes"].append(f"Ambígua: os valores cabem em {names} com evidência parecida. O sistema se absteve.")
                x["ambiguous"] = True
        else:
            for o in g[1:]:
                o["status"] = "rejeitada"
                o["notes"].append(f"A coluna já aponta para {top['to_label']} com evidência maior")

    # um único caminho ativo (N -> 1) entre duas tabelas; sem ciclos
    acc = sorted([r for r in rels if r["status"] == "aceita"], key=lambda x: (x.get("user") == "confirmada", x["p"]), reverse=True)
    adj = defaultdict(set)

    def reach(src):
        seen, stack = set(), [src]
        while stack:
            u = stack.pop()
            for v in adj[u]:
                if v not in seen:
                    seen.add(v)
                    stack.append(v)
        return seen

    for r in acc:
        a, b = r["from_table"], r["to_table"]
        anc = {x for x in list(adj.keys()) + [a] if x == a or a in reach(x)}
        desc = reach(b) | {b}
        conflict = a in desc or any(y in reach(x) for x in anc for y in desc)
        if conflict:
            r["active"] = False
            r["notes"].append("Inativa: criaria um segundo caminho entre as mesmas tabelas (o caminho mais forte foi mantido)")
        else:
            r["active"] = True
            adj[a].add(b)
    for r in rels:
        r.setdefault("active", False)
        if r["status"] != "aceita":
            r["active"] = False
        r["cardinality"] = "1:1" if r.get("one_to_one") else "N:1"
        r["card_text"] = evidence_card(r, tables_by_id)
    for i, r in enumerate(rels):
        r["id"] = f"r{i}"
    return rels


def key_value(v, dtype: str, level: int):
    """Mesmo critério do KeyCache, linha a linha (usado para gravar as colunas de junção)."""
    s = canon(v)
    if s is None:
        return None
    if level >= 4 and dtype != "text":
        return _n1(s) if level != 4 else normalize_level(s, 2) or _n1(s)
    k = normalize_level(s, level)
    return _n1(s) if k is None else k


def synthesize_conformed(tables: list[Table], sems: dict, profiles: dict, rels: list[dict], ptypes: dict,
                         make_table) -> list[tuple]:
    """Fato nunca liga direto em fato: quando dois fatos compartilham uma coluna (Vendedor) e não existe
    a dimensão como aba, cria-se a dimensão com os valores distintos dos dois lados."""
    cache = KeyCache(tables)
    facts = [t for t in tables if ptypes[t.id] in ("fato", "metas", "snapshot")]
    linked_n = {(r["from_table"], r["from_col"]) for r in rels if r["status"] in ("aceita", "sugerida")}
    out = []
    done = set()
    for i, fa in enumerate(facts):
        for fb in facts[i + 1:]:
            for a in fa.columns:
                if sems[fa.id][a.id]["role"] != "atributo" or (fa.id, a.id) in linked_n:
                    continue
                pa = profiles[fa.id][a.id]
                if not (2 <= pa["distinct"] <= 5000):
                    continue
                for b in fb.columns:
                    if sems[fb.id][b.id]["role"] != "atributo" or (fb.id, b.id) in linked_n:
                        continue
                    pb = profiles[fb.id][b.id]
                    if not (2 <= pb["distinct"] <= 5000):
                        continue
                    if (fa.id, a.id) in done or (fb.id, b.id) in done:
                        continue
                    la, lb = cache.keyset(fa.id, a.id, 1), cache.keyset(fb.id, b.id, 1)
                    inter = la & lb
                    if len(inter) < 2:
                        continue
                    cont_small = len(inter) / min(len(la), len(lb))
                    jacc = len(inter) / len(la | lb)
                    nm = max(name_similarity(a.name, b.name, fb.name), name_similarity(b.name, a.name, fa.name))
                    if cont_small >= 0.9 and jacc >= 0.5 and _format_sim(la, lb) >= 0.6 and (nm >= 0.5 or len(inter) >= 5):
                        disp = {}
                        for col in (a, b):
                            for v in col.values:
                                if v is None:
                                    continue
                                disp.setdefault(_n1(canon(v)), canon(v))
                        values = sorted(disp.values())
                        t = make_table(f"Dim {a.name}", a.name, values)
                        tables.append(t)
                        out.append((t, fa, a, fb, b, len(inter), jacc))
                        done.add((fa.id, a.id))
                        done.add((fb.id, b.id))
                        break
    return out


def cross_validate(tables: list[Table], rels: list[dict], sems: dict, derivs: dict):
    """Depois da junção, Valor ≈ Qtd × Preço(dimensão) em >= 90% das linhas é talvez a evidência mais
    forte de que a relação está certa — e confirma que o Preço é não aditivo."""
    import numpy as np

    tb = {t.id: t for t in tables}
    for r in rels:
        if r.get("eliminated") or r["p"] < SUGGEST:
            continue
        F, D = tb[r["from_table"]], tb[r["to_table"]]
        rates = [c for c in D.columns if sems[D.id][c.id]["role"] == "medida_nao_aditiva" and c.dtype in ("int", "float")]
        adds = [c for c in F.columns if sems[F.id][c.id]["role"] in ("medida_aditiva", "medida_nao_aditiva")
                and c.dtype in ("int", "float")]
        if not rates or len(adds) < 2:
            continue
        lvl = r["evidence"]["level"]
        kc1, kcn = D.col(r["to_col"]), F.col(r["from_col"])
        dmap = {}
        for i, v in enumerate(kc1.values):
            k = key_value(v, kc1.dtype, lvl)
            if k is not None:
                dmap.setdefault(k, i)
        idx = [dmap.get(key_value(v, kcn.dtype, lvl)) for v in kcn.values]
        best = None
        for rate in rates:
            R = np.array([np.nan if (i is None or rate.values[i] is None) else float(rate.values[i]) for i in idx])
            for a in adds:
                for b in adds:
                    if a.id == b.id:
                        continue
                    A = np.array([np.nan if v is None else float(v) for v in a.values])
                    B = np.array([np.nan if v is None else float(v) for v in b.values])
                    m = ~(np.isnan(A) | np.isnan(B) | np.isnan(R)) & (A != 0)
                    n = int(m.sum())
                    if n < 10:
                        continue
                    share = float((np.abs(A[m] - B[m] * R[m]) <= np.maximum(0.01 * np.abs(A[m]), 0.011)).mean())
                    if share >= 0.9 and (best is None or share > best[0]):
                        best = (share, a, b, rate, n)
        if best:
            share, a, b, rate, n = best
            text = f"{a.name} ≈ {b.name} × {D.name}.{rate.name}"
            r["evidence"]["cross"] = {"share": share, "text": text, "n": n}
            r["p"] = max(r["p"], 0.95)
            sems[D.id][rate.id]["evidence"].append(f"Confirmado não aditivo pela validação cruzada ({text})")
            if sems[F.id][a.id]["role"] != "medida_aditiva":
                sems[F.id][a.id]["role"] = "medida_aditiva"
                sems[F.id][a.id]["agg"] = "sum"
            derivs[F.id].append({"total": a.id, "qty": b.id, "rate": rate.id, "rate_table": D.id, "share": share,
                                 "n": n, "cross": True, "label": f"{rate.name} médio"})


def evidence_card(r: dict, tables_by_id: dict) -> str:
    ev = r["evidence"]
    t1 = tables_by_id[r["to_table"]]
    c1 = t1.col(r["to_col"])
    parts = [f"{r['from_label']} → {r['to_label']}."]
    parts.append(f"{fmt_pct(ev['containment'])} dos {fmt_num(ev['n_distinct_n'])} valores distintos existem em {t1.name}")
    if ev["level"] > 0:
        parts[-1] += f" (comparação: {ev['level_name']})"
    u = ev["uniqueness_1"]
    parts.append(f"{c1.name} é único" if u >= 0.9995 else f"{c1.name} é único em {fmt_pct(u)} das linhas")
    if ev.get("range") and ev.get("randomness_p") is not None and all(str(x).lstrip("-").isdigit() for x in ev["range"]):
        lo, hi = ev["range"]
        if ev["randomness_p"] >= 0.01:
            parts.append(f"valores espalhados por toda a faixa {lo}–{hi}")
        else:
            parts.append(f"valores amontoados num trecho da faixa {lo}–{hi}")
    if ev["format_raw"] >= 0.8:
        parts.append("mesmo formato")
    if ev["semantic"]:
        parts.append("validador de documento passa nos dois lados")
    if ev["declared"]:
        parts.append(f"declarada na planilha ({r.get('declared_kind') or 'PROCV'})")
    if ev.get("cross"):
        cx = ev["cross"]
        parts.append(f"validação cruzada: {cx['text']} em {fmt_pct(cx['share'])} das linhas após a junção")
    if ev["orphan_rows"]:
        parts.append(f"{fmt_num(ev['orphan_rows'])} linha(s) sem par irão para \"(não encontrado)\"")
    txt = "; ".join(parts[1:])
    txt = parts[0] + " " + txt[0].upper() + txt[1:] + "."
    txt += f" Confiança {r['p']:.2f}".replace(".", ",") + "."
    if r.get("name_key_alert") and r["status"] == "aceita":
        txt += " Alerta: nome como chave é frágil (homônimos, grafia)."
    return txt
