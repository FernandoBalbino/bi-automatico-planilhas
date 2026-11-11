"""Query Planner: intenção (métrica × dimensões × filtros) -> SQL DuckDB.

Regras que tornam os erros clássicos impossíveis por construção:
- agrega no grão do fato e só navega do lado N para o lado 1 (dimensão deduplicada pela chave)
- LEFT JOIN a partir do fato; órfãos viram "(não encontrado)"
- medida não aditiva = razão de somas; semiaditiva = último valor no tempo
- dois fatos (meta × realizado) são agregados separadamente e só então juntados (drill-across)
Todo SQL sai daqui; valores de filtro vão como parâmetros.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

TIME_FMT = {"day": "day", "week": "week", "month": "month", "quarter": "quarter", "year": "year"}


class InvariantError(Exception):
    pass


class Planner:
    def __init__(self, model: dict, con):
        self.m = model
        self.con = con
        self.tables = {t["id"]: t for t in model["tables"]}
        self.cols = {(t["id"], c["id"]): c for t in model["tables"] for c in t["columns"]}
        self.active = [r for r in model["relationships"] if r["status"] == "aceita" and r.get("active")]
        self.out = defaultdict(list)
        for r in self.active:
            self.out[r["from_table"]].append(r)
        self._paths = {}

    # ------------------------------------------------------------- caminhos N -> 1
    def paths(self, fact: str) -> dict:
        if fact in self._paths:
            return self._paths[fact]
        res = {fact: []}
        queue = [fact]
        while queue:
            u = queue.pop(0)
            for r in self.out[u]:
                v = r["to_table"]
                if v not in res:
                    res[v] = res[u] + [r]
                    queue.append(v)
        self._paths[fact] = res
        return res

    def reachable(self, fact: str, table: str) -> bool:
        return table in self.paths(fact)

    def q(self, fact: str) -> "Query":
        return Query(self, fact)

    def run(self, sql: str, params=None):
        cur = self.con.cursor()
        try:
            return cur.execute(sql, params or []).fetchall()
        finally:
            cur.close()

    # ------------------------------------------------------------- métricas
    @staticmethod
    def cond(m: dict) -> str | None:
        """Linhas que entram na métrica: só a 1ª de cada grupo (valor repetido) e/ou recorte por status."""
        conds = []
        if m.get("repeat_key"):
            conds.append(f"f._first_{m['repeat_key']}")
        st = m.get("status")
        if st:
            vals = ", ".join("'" + str(v).replace("'", "''") + "'" for v in st["values"])
            if st["mode"] == "exclude":
                conds.append(f"(f.{st['col']} IS NULL OR f.{st['col']} NOT IN ({vals}))")
            else:
                conds.append(f"f.{st['col']} IN ({vals})")
        return " AND ".join(conds) or None

    def value_sql(self, m: dict) -> str:
        """Valor por linha da métrica: coluna ou expressão derivada (Qtd × Preço), já com os recortes."""
        base = m.get("expr") or f"f.{m['col']}"
        c = self.cond(m)
        return f"CASE WHEN {c} THEN {base} END" if c else base

    def metric_sql(self, m: dict) -> str:
        k = m["kind"]
        if k == "count":
            return "COUNT(*)"
        if k == "sum":
            return f"SUM({self.value_sql(m)})"
        if k == "avg":
            return f"AVG({self.value_sql(m)})"
        if k == "count_distinct":
            return f"COUNT(DISTINCT f.{m['col']})"
        if k in ("max", "min"):
            return f"{k.upper()}({self.value_sql(m)})"
        if k == "ratio":
            n, d = m["num"], m["den"]
            both = f"f.{n} IS NOT NULL AND f.{d} IS NOT NULL"
            return f"SUM(CASE WHEN {both} THEN f.{n} END) / NULLIF(SUM(CASE WHEN {both} THEN f.{d} END), 0)"
        if k == "ticket":   # valor ÷ pedidos, os dois no mesmo recorte (ex.: só pedidos não cancelados)
            c = self.cond(m)
            den = f"CASE WHEN {c} THEN f.{m['den']} END" if c else f"f.{m['den']}"
            return f"SUM({self.value_sql(m)}) / NULLIF(COUNT(DISTINCT {den}), 0)"
        if k == "margin":
            return f"(SUM(f.{m['num']}) - SUM(f.{m['den']})) / NULLIF(SUM(f.{m['num']}), 0)"
        raise ValueError(k)

    def aggregate(self, metric: dict, groups: list[dict], filters: dict | None = None, exclude_ref=None,
                  order: str = "value", limit: int | None = None, extra_where: list | None = None):
        fact = metric["fact"]
        q = self.q(fact)
        gex = [q.group_expr(g) for g in groups]
        where, params = q.where(filters, exclude_ref)
        for w, p in extra_where or []:
            where.append(w)
            params.extend(p)
        wsql = (" WHERE " + " AND ".join(where)) if where else ""
        sel = ", ".join(f"{e} AS g{i}" for i, e in enumerate(gex))
        gnames = ", ".join(f"g{i}" for i in range(len(gex)))
        if metric["kind"] == "last":
            tcol = metric["time_col"]
            inner = f"SELECT {sel + ', ' if sel else ''}f.{tcol} AS __t, f.{metric['col']} AS __m FROM {q.from_sql()}{wsql}"
            tidx = next((i for i, g in enumerate(groups) if "grain" in g and g["table"] == fact), None)
            if tidx is not None:
                sql = (f"WITH b AS ({inner}), lt AS (SELECT g{tidx}, MAX(__t) AS mt FROM b GROUP BY g{tidx}) "
                       f"SELECT {', '.join('b.g%d' % i for i in range(len(gex)))}, SUM(__m) AS v FROM b JOIN lt "
                       f"ON b.g{tidx} = lt.g{tidx} AND b.__t = lt.mt GROUP BY {', '.join('b.g%d' % i for i in range(len(gex)))}")
            elif gex:
                sql = (f"WITH b AS ({inner}) SELECT {gnames}, SUM(__m) AS v FROM b "
                       f"WHERE __t = (SELECT MAX(__t) FROM b) GROUP BY {gnames}")
            else:
                sql = f"WITH b AS ({inner}) SELECT SUM(__m) AS v FROM b WHERE __t = (SELECT MAX(__t) FROM b)"
        else:
            msql = self.metric_sql(metric)
            if gex:
                sql = f"SELECT {sel}, {msql} AS v FROM {q.from_sql()}{wsql} GROUP BY {gnames}"
            else:
                sql = f"SELECT {msql} AS v FROM {q.from_sql()}{wsql}"
        if gex:
            if order == "value":
                sql = f"SELECT * FROM ({sql}) ORDER BY v DESC NULLS LAST, g0"
            else:
                sql = f"SELECT * FROM ({sql}) ORDER BY {gnames}"
            if limit:
                sql += f" LIMIT {int(limit)}"
        rows = self.run(sql, params)
        return rows, q.ignored

    def total(self, metric: dict, filters=None, exclude_ref=None, extra_where=None):
        rows, _ = self.aggregate(metric, [], filters, exclude_ref, extra_where=extra_where)
        return rows[0][0] if rows else None

    def raw_values(self, fact: str, exprs: list[str], filters=None, refs: list[dict] | None = None, limit=200000,
                   not_null: list[str] | None = None):
        """Linhas no grão do fato (para estatística, histograma e dispersão)."""
        q = self.q(fact)
        sel = [q.group_expr(r) for r in (refs or [])] + [e for e in exprs]
        where, params = q.where(filters, None)
        for c in not_null or []:
            where.append(f"f.{c} IS NOT NULL")
        wsql = (" WHERE " + " AND ".join(where)) if where else ""
        sql = f"SELECT {', '.join(sel)} FROM {q.from_sql()}{wsql} LIMIT {int(limit)}"
        return self.run(sql, params)

    # ------------------------------------------------------------- invariantes
    def check_row_preservation(self, fact: str) -> dict:
        q = self.q(fact)
        for t in self.paths(fact):
            if t != fact:
                q.alias(t)
        n_join = self.run(f"SELECT COUNT(*) FROM {q.from_sql()}")[0][0]
        n_fact = self.run(f"SELECT COUNT(*) FROM {fact}")[0][0]
        return {"ok": n_join == n_fact, "fact_rows": n_fact, "joined_rows": n_join,
                "joins": len(self.paths(fact)) - 1}

    def reconcile(self, metric: dict) -> dict:
        """Sem filtros, o total da métrica (com junções) = total na tabela de origem (órfãos incluídos)."""
        if metric["kind"] not in ("sum", "count"):
            return {"ok": True, "skipped": True}
        got = self.total(metric)
        if metric["kind"] == "count":
            exp = self.run(f"SELECT COUNT(*) FROM {metric['fact']}")[0][0]
        else:
            exp = self.run(f"SELECT SUM({self.value_sql(metric)}) FROM {metric['fact']} f")[0][0]
        ok = _close(got, exp)
        return {"ok": ok, "got": got, "expected": exp}

    # ------------------------------------------------------------- detalhe
    def detail(self, fact: str, filters=None, search: str | None = None, page: int = 0, page_size: int = 50):
        t = self.tables[fact]
        q = self.q(fact)
        cols = [c for c in t["columns"]]
        where, params = q.where(filters, None)
        if search:
            ors = [f"CAST(f.{c['id']} AS VARCHAR) ILIKE ?" for c in cols]
            where.append("(" + " OR ".join(ors) + ")")
            params.extend([f"%{search}%"] * len(cols))
        wsql = (" WHERE " + " AND ".join(where)) if where else ""
        total = self.run(f"SELECT COUNT(*) FROM {q.from_sql()}{wsql}", params)[0][0]
        sel = ", ".join(f"f.{c['id']}" for c in cols)
        rows = self.run(f"SELECT {sel} FROM {q.from_sql()}{wsql} ORDER BY f._rid LIMIT {int(page_size)} OFFSET {int(page) * int(page_size)}", params)
        return {"columns": [{"id": c["id"], "name": c["name"], "dtype": c["dtype"], "role": c["role"]} for c in cols],
                "rows": [[_jsonable(v) for v in r] for r in rows], "total": total}

    def export_rows(self, fact: str, filters=None, search=None):
        t = self.tables[fact]
        q = self.q(fact)
        cols = t["columns"]
        where, params = q.where(filters, None)
        if search:
            ors = [f"CAST(f.{c['id']} AS VARCHAR) ILIKE ?" for c in cols]
            where.append("(" + " OR ".join(ors) + ")")
            params.extend([f"%{search}%"] * len(cols))
        wsql = (" WHERE " + " AND ".join(where)) if where else ""
        sel = ", ".join(f"f.{c['id']}" for c in cols)
        rows = self.run(f"SELECT {sel} FROM {q.from_sql()}{wsql} ORDER BY f._rid", params)
        return [c["name"] for c in cols], rows


class Query:
    def __init__(self, planner: Planner, fact: str):
        self.p = planner
        self.fact = fact
        self.paths = planner.paths(fact)
        self.joins: dict[str, str] = {}
        self.order: list[str] = []
        self.ignored: list[str] = []

    def alias(self, table: str) -> str:
        if table == self.fact:
            return "f"
        if table not in self.joins:
            path = self.paths[table]
            parent = path[-1]["from_table"]
            self.alias(parent)
            self.joins[table] = f"j{len(self.joins)}"
            self.order.append(table)
        return self.joins[table]

    def from_sql(self) -> str:
        parts = [f"{self.fact} f"]
        for table in self.order:
            rel = self.paths[table][-1]
            k = rel["key"]
            pa = self.alias(rel["from_table"])
            a = self.joins[table]
            parts.append(f"LEFT JOIN (SELECT * FROM {table} QUALIFY row_number() OVER (PARTITION BY {k} ORDER BY _rid) = 1) {a} "
                         f"ON {pa}.{k} = {a}.{k}")
        return " ".join(parts)

    def dim_expr(self, ref: dict) -> str:
        a = self.alias(ref["table"])
        col = self.p.cols[(ref["table"], ref["col"])]
        base = f"{a}.{col['id']}"
        if col["dtype"] in ("date", "datetime"):
            v = f"strftime({base}, '%d/%m/%Y')"
        elif col["dtype"] == "float":
            v = f"CAST(ROUND({base}, 6) AS VARCHAR)"
        else:
            v = f"CAST({base} AS VARCHAR)"
        if ref["table"] != self.fact:
            return f"CASE WHEN {a}._rid IS NULL THEN '(não encontrado)' ELSE COALESCE({v}, '(vazio)') END"
        return f"COALESCE({v}, '(vazio)')"

    def time_expr(self, ref: dict) -> str:
        a = self.alias(ref["table"])
        g = ref["grain"]
        base = f"{a}.{ref['col']}"
        if g in TIME_FMT:
            return f"CAST(date_trunc('{TIME_FMT[g]}', {base}) AS DATE)"
        return base

    def group_expr(self, ref: dict) -> str:
        return self.time_expr(ref) if "grain" in ref else self.dim_expr(ref)

    def where(self, filters: dict | None, exclude_ref):
        where, params = [], []
        if not filters:
            return where, params
        per = filters.get("period")
        tcol = self.p.m.get("main_time", {}).get(self.fact)
        if per and tcol and (per.get("from") or per.get("to")):
            base = f"f.{tcol}"
            if per.get("from"):
                where.append(f"{base} >= CAST(? AS DATE)")
                params.append(per["from"])
            if per.get("to"):
                where.append(f"{base} < CAST(? AS DATE) + INTERVAL 1 DAY")
                params.append(per["to"])
        for f in filters.get("dims", []):
            ref = f["ref"]
            if exclude_ref and ref["table"] == exclude_ref["table"] and ref["col"] == exclude_ref["col"]:
                continue
            if not f.get("values"):
                continue
            if not self.p.reachable(self.fact, ref["table"]):
                self.ignored.append(f"{self.p.tables[ref['table']]['name']}.{self.p.cols[(ref['table'], ref['col'])]['name']}")
                continue
            e = self.dim_expr(ref)
            where.append(f"{e} IN ({', '.join('?' for _ in f['values'])})")
            params.extend([str(v) for v in f["values"]])
        return where, params


def _close(a, b) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(b)))


def _jsonable(v):
    if isinstance(v, (dt.datetime, dt.date)):
        return v.strftime("%d/%m/%Y") if not isinstance(v, dt.datetime) or not (v.hour or v.minute) else v.strftime("%d/%m/%Y %H:%M")
    if isinstance(v, float) and v != v:
        return None
    return v
