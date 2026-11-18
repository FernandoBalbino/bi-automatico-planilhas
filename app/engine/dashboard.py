"""Chart Recommender + Dashboard Builder (sem IA).

Um gráfico entra quando: é uma pergunta de negócio válida (métrica × dimensão permitidas pelo
papel das colunas), mostra um padrão real (eta², desigualdade, Mann-Kendall, Gini, Spearman) e
usa a forma visual certa (tabela de regras). Diversidade por MMR. Títulos e frases por template,
preenchidos com os números já calculados."""
from __future__ import annotations

import datetime as dt
import math
import re

import numpy as np

from .planner import Planner, _close
from .stats import gini, mann_kendall, skewness, spearman, unevenness
from .vocab import COST_HINTS, GENERIC, MONTH_LABELS, ORDER_HINTS, REVENUE_HINTS, norm_text, strip_accents, tokens

MEASURE = ("medida_aditiva", "medida_semiaditiva", "medida_nao_aditiva")
GRAIN_LABEL = {"day": "dia", "week": "semana", "month": "mês", "quarter": "trimestre", "year": "ano",
               "label": "período", "year_num": "ano", "month_num": "mês"}
MAX_MAIN_VISUALS = 10
EMPTY = ("(vazio)", "(não encontrado)")
STATUS_HINTS = {"status", "situacao", "fase", "etapa", "andamento"}
# estados (radicais, sem acento) que anulam o valor ou ainda não o confirmam
NEG_STATES = ["cancelad", "estornad", "estorno", "recusad", "negad", "reprovad", "rejeitad", "devolvid", "reembolsad",
              "chargeback", "expirad", "invalid", "inadimpl", "desist"]
PEND_STATES = ["pendent", "analise", "aguard", "processand", "processament", "agendad"]
# status de etapa (obra, projeto, processo): "aguardando terreno/inauguração" é uma fase, não um valor a confirmar
LIFECYCLE_STATES = ["andamento", "conclu", "execu", "licita", "paralis", "inaugur", "iniciad", "planejad", "projet",
                    "constru", "entregue", "implant", "obra", "contratad", "homologad"]
# ... a não ser que o status também fale de dinheiro ("aguardando pagamento", "pago", "estornado"): aí é transação
PAYMENT_STATES = ["pag", "fatur", "estorn", "reembols", "aprovad", "recusad", "chargeback", "cobran", "compensad",
                  "liquidad", "quitad", "boleto", "pix", "cartao", "reembolso"]
SALES_ORDER = {"pedido", "venda", "cupom", "nota_fiscal", "ticket", "compra"}
REFUND_HINTS = {"devolucao", "reembolso", "estorno", "estornado", "refund", "troca", "chargeback"}
REFUND_OK = {"estornad", "estorno", "devolvid", "reembolsad", "chargeback"}   # em devoluções, é o valor efetivo
AUTO_NAME = re.compile(r"^Coluna [A-Z]{1,3}$")   # coluna sem cabeçalho na planilha
GENERIC_DATE = {"data", "dia", "mes", "ano", "periodo", "competencia", "emissao", "venda", "lancamento", "movimento"}


# ------------------------------------------------------------------ utilidades
def _fmt_kind(col: dict) -> str:
    tk = set(tokens(col["name"]))
    if col.get("flags", {}).get("percent"):
        return "percent"
    if col.get("flags", {}).get("currency") or tk & {"valor", "receita", "faturamento", "preco", "custo", "lucro",
                                                       "salario", "frete", "desconto", "despesa", "meta", "orcamento",
                                                       "comissao", "pagamento", "montante", "imposto", "ticket"}:
        return "currency"
    if col["dtype"] == "int":
        return "int"
    return "number"


def fmt_value(v, kind: str) -> str:
    if v is None:
        return "—"
    v = float(v)
    if kind == "percent":
        return f"{v * 100:.1f}%".replace(".", ",")
    a = abs(v)
    if a >= 1e9:
        s = f"{v / 1e9:.2f} bi"
    elif a >= 1e6:
        s = f"{v / 1e6:.2f} mi"
    elif a >= 1e4:
        s = f"{v / 1e3:.1f} mil"
    elif kind == "int" or (v.is_integer() and kind != "currency"):
        s = f"{v:,.0f}"
    else:
        s = f"{v:,.2f}"
    s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return ("R$ " + s) if kind == "currency" else s


def fmt_period(d, grain: str) -> str:
    if d is None:
        return "(sem data)"
    if isinstance(d, str):
        return d
    if isinstance(d, (int, float)):
        if grain == "month_num":
            return MONTH_LABELS[int(d) - 1] if 1 <= int(d) <= 12 else str(d)
        return str(int(d))
    if grain == "year":
        return str(d.year)
    if grain == "quarter":
        return f"T{(d.month - 1) // 3 + 1}/{d.year}"
    if grain == "month":
        return f"{MONTH_LABELS[d.month - 1]}/{d.year}"
    if grain == "week":
        return f"Sem. {d.strftime('%d/%m/%y')}"
    return d.strftime("%d/%m/%Y")


def _choose_grain(span_days: int) -> str:
    if span_days <= 60:
        return "day"
    if span_days <= 180:
        return "week"
    if span_days <= 731:
        return "month"
    if span_days <= 1830:
        return "quarter"
    return "year"


def _plural(w: str) -> str:
    if w.endswith("ão"):
        return w[:-2] + "ões"
    if w.endswith(("r", "z")):
        return w + "es"
    if w.endswith("ao"):
        return w[:-2] + "oes"
    if w.endswith("l"):
        return w[:-1] + "is"
    if w.endswith("m"):
        return w[:-1] + "ns"
    return w if w.endswith("s") else w + "s"


def _entity_plural(col_name: str, table_name: str) -> str:
    """'Vend.' -> 'Vendedores'; 'Cód' + 'Cad Prod' -> 'Produtos'; 'Cliente' -> 'Clientes'."""
    for name in (col_name, table_name):
        tk = [t for t in tokens(name) if t not in GENERIC and len(t) > 2 and not t.isdigit()]
        if tk:
            w = tk[0].replace("_", " ")
            return _plural(w).capitalize()
    return table_name


def _singular_label(plural: str) -> str:
    w = plural
    if w.endswith("oes"):
        return w[:-3] + "ão"
    if w.endswith("res") or w.endswith("zes"):
        return w[:-2]
    if w.endswith("is"):
        return w[:-2] + "l"
    if w.endswith("ns"):
        return w[:-2] + "m"
    if w.endswith("s"):
        return w[:-1]
    return w


def _first_match(cols, hints):
    for h in hints:
        hk = set(h.split())
        for c in cols:
            ct = set(tokens(c["name"]))
            if hk <= ct:
                return c
    return None


# ------------------------------------------------------------------ catálogo do modelo
class Catalog:
    def __init__(self, model: dict, planner: Planner):
        self.m = model
        self.p = planner
        self.tables = planner.tables
        self.facts = self._facts()
        self.primary = self._primary()
        self.main_time = {}
        self.time_cols = {}
        for f in self.facts:
            self._time(f)
        model["main_time"] = dict(self.main_time)
        self.metrics = {f: self._metrics(f) for f in self.facts}
        self.dims = {f: self._dims(f) for f in self.facts}

    def _facts(self):
        types = {t["id"]: t["type"] for t in self.m["tables"]}
        facts = [tid for tid, ty in types.items() if ty in ("fato", "metas", "snapshot", "cabecalho")]
        if not facts:
            refd = {r["to_table"] for r in self.p.active}
            facts = [tid for tid in types if tid not in refd and not self.tables[tid].get("synthetic")]
        if not facts:
            facts = [max(self.tables, key=lambda t: self.tables[t]["n_rows"])]
        return facts

    def _primary(self):
        def score(tid):   # a tabela de eventos mais conectada (vendas ligadas a produto, cliente, canal…)
            t = self.tables[tid]
            has_rev = any(c["role"] == "medida_aditiva" for c in t["columns"])
            links = sum(1 for r in self.p.active if r["from_table"] == tid)
            return (t["type"] in ("fato", "cabecalho"), links, has_rev, t["type"] != "metas", t["n_rows"])
        return max(self.facts, key=score)

    def _status(self, f):
        """Coluna de status com estados que anulam o valor (cancelado, estornado, recusado) ou ainda não o
        confirmam (pendente, em análise). Em tabela de devolução, estornado/reembolsado É o valor efetivo."""
        t = self.tables[f]
        refund = bool(set(tokens(t["name"])) & REFUND_HINTS) or any(
            set(tokens(c["name"])) & REFUND_HINTS for c in t["columns"] if c["role"] in MEASURE)
        neg = [s for s in NEG_STATES if not (refund and s in REFUND_OK)]
        for c in t["columns"]:
            if c["role"] not in ("atributo", "flag") or not set(tokens(c["name"])) & STATUS_HINTS:
                continue
            vals = [r[0] for r in self.p.run(f"SELECT DISTINCT {c['id']} FROM {f} WHERE {c['id']} IS NOT NULL LIMIT 60")]
            words = {v: strip_accents(str(v).lower()).split() for v in vals}
            lifecycle = any(w.startswith(s) for v in vals for w in words[v] for s in LIFECYCLE_STATES)
            money = any(w.startswith(s) for v in vals for w in words[v] for s in PAYMENT_STATES)
            states = neg if lifecycle and not money else neg + PEND_STATES
            excl = sorted(v for v in vals if any(w.startswith(s) for w in words[v] for s in states))
            if excl and len(excl) < len(vals):
                return c["id"], excl
        return None

    def _time(self, f):
        t = self.tables[f]
        dates = [c for c in t["columns"] if c["role"] == "tempo" and c["dtype"] in ("date", "datetime")]
        other = [c for c in t["columns"] if c["role"] == "tempo" and c["dtype"] not in ("date", "datetime")]
        if dates:
            def sc(c):
                tk = set(tokens(c["name"]))
                return (c["profile"]["n"] - c["profile"]["nulls"], bool(tk & {"data", "emissao", "venda", "periodo", "mes", "competencia"}))
            c = max(dates, key=sc)
            self.main_time[f] = c["id"]
            span = c["profile"].get("span_days", 0) or 0
            g = c.get("time_grain") or "day"
            grain = _choose_grain(span)
            order = ["day", "week", "month", "quarter", "year"]
            if g in order and order.index(grain) < order.index(g):
                grain = g
            self.time_cols[f] = {"table": f, "col": c["id"], "grain": grain, "name": c["name"], "base_grain": g,
                                 "min": c["profile"].get("min"), "max": c["profile"].get("max")}
        elif other:
            c = other[0]
            self.time_cols[f] = {"table": f, "col": c["id"], "grain": c.get("time_grain") or "label", "name": c["name"]}

    def _metrics(self, f):
        t = self.tables[f]
        cols = t["columns"]
        add = [c for c in cols if c["role"] == "medida_aditiva"]
        out = []
        rev = _first_match(add, REVENUE_HINTS)
        derived = None
        if not rev:   # vendas sem coluna de valor: Σ Qtd × Preço unitário (× (1 − Desconto)), nunca o frete
            qty = _first_match(add, ["quantidade"])
            price = next((c for c in cols if c["role"] == "medida_nao_aditiva" and set(tokens(c["name"])) & {"preco", "unitario"}), None)
            if qty and price and not t.get("derivations"):
                disc = next((c for c in cols if "desconto" in tokens(c["name"]) and c["dtype"] == "float"
                             and (c.get("flags", {}).get("percent") or c["profile"].get("in_0_1"))), None)
                derived = {"id": f"{f}:rev", "fact": f, "kind": "sum", "format": "currency", "additive": True, "weight": 1.0,
                           "main": True, "short": "Valor vendido",
                           "expr": f"f.{qty['id']} * f.{price['id']}" + (f" * (1 - COALESCE(f.{disc['id']}, 0))" if disc else ""),
                           "label": f"Valor vendido (Σ {qty['name']} × {price['name']}" + (f" − {disc['name']})" if disc else ")")}
        if not rev and not derived:
            rev = next((c for c in add if _fmt_kind(c) == "currency"), None) or (add[0] if add else None)
        cost = _first_match([c for c in add if c is not rev], COST_HINTS)
        active_n = {(r["from_table"], r["from_col"]) for r in self.p.active}
        order_col = None
        for c in cols:
            if c["role"] == "identificador" and c["profile"]["uniqueness"] < 0.98 and set(tokens(c["name"])) & ORDER_HINTS:
                order_col = c
                break
        tname = t["name"]
        if rev:
            out.append({"id": f"{f}:sum:{rev['id']}", "fact": f, "kind": "sum", "col": rev["id"], "label": rev["name"],
                        "format": _fmt_kind(rev), "additive": True, "weight": 1.0, "main": True})
        elif derived:
            out.append(derived)
        if order_col:
            out.append({"id": f"{f}:cd:{order_col['id']}", "fact": f, "kind": "count_distinct", "col": order_col["id"],
                        "label": f"Qtd. de {order_col['name']}", "format": "int", "additive": False, "weight": 0.85})
        out.append({"id": f"{f}:count", "fact": f, "kind": "count", "label": f"Qtd. de registros ({tname})" if len(self.facts) > 1 else "Qtd. de registros",
                    "format": "int", "additive": True, "weight": 0.6 if (order_col or rev or derived) else 0.9, "main": not (rev or derived)})
        for c in add:
            if c is rev:
                continue
            out.append({"id": f"{f}:sum:{c['id']}", "fact": f, "kind": "sum", "col": c["id"], "label": c["name"],
                        "format": _fmt_kind(c), "additive": True, "weight": 0.75})
        for c in cols:
            if c["role"] == "medida_semiaditiva":
                if f in self.main_time:
                    out.append({"id": f"{f}:last:{c['id']}", "fact": f, "kind": "last", "col": c["id"], "time_col": self.main_time[f],
                                "label": f"{c['name']} (último)", "format": _fmt_kind(c), "additive": False, "weight": 0.75})
                else:
                    out.append({"id": f"{f}:sum:{c['id']}", "fact": f, "kind": "sum", "col": c["id"], "label": c["name"],
                                "format": _fmt_kind(c), "additive": True, "weight": 0.7})
            elif c["role"] == "medida_nao_aditiva":
                if c.get("agg") == "ratio" and c.get("derivation"):
                    d = c["derivation"]
                    numc = next(x for x in cols if x["id"] == d["num"])
                    out.append({"id": f"{f}:ratio:{c['id']}", "fact": f, "kind": "ratio", "num": d["num"], "den": d["den"],
                                "col": c["id"], "label": f"{c['name']} médio (Σ {numc['name']} ÷ Σ {next(x for x in cols if x['id'] == d['den'])['name']})",
                                "short": f"{c['name']} médio", "additive": False, "weight": 0.65,
                                "format": "percent" if c.get("flags", {}).get("percent") or "percentual" in tokens(c["name"]) else _fmt_kind(numc)})
                else:
                    out.append({"id": f"{f}:avg:{c['id']}", "fact": f, "kind": "avg", "col": c["id"], "label": f"Média de {c['name']}",
                                "format": "percent" if (c.get("flags", {}).get("percent") or c["profile"].get("in_0_1")) else _fmt_kind(c),
                                "additive": False, "weight": 0.6})
        for d in t.get("derivations", []):
            if d.get("cross"):
                numc = next(x for x in cols if x["id"] == d["total"])
                denc = next(x for x in cols if x["id"] == d["qty"])
                out.append({"id": f"{f}:xratio:{d['total']}:{d['qty']}", "fact": f, "kind": "ratio", "num": d["total"],
                            "den": d["qty"], "col": d["total"], "label": f"{d['label']} (Σ {numc['name']} ÷ Σ {denc['name']})",
                            "short": d["label"], "format": _fmt_kind(numc), "additive": False, "weight": 0.65})
        if (rev or derived) and order_col:
            # "ticket médio" é valor por pedido/venda; por contrato ou protocolo é "valor médio por contrato"
            otk = set(tokens(order_col["name"]))
            sales = bool(otk & SALES_ORDER)
            ent = next((t.replace("_", " ") for t in tokens(order_col["name"]) if t in ORDER_HINTS), None)
            vname = (rev["name"] if rev else derived.get("short", "Valor"))
            out.append({"id": f"{f}:ticket", "fact": f, "kind": "ticket", "den": order_col["id"],
                        "label": "Ticket médio" if sales or not ent else f"{vname} médio por {ent}",
                        "col": rev["id"] if rev else None, "expr": None if rev else derived["expr"],
                        "format": _fmt_kind(rev) if rev else "currency", "additive": False,
                        "weight": 0.7 if sales or not ent else 0.5})
        if rev and cost:
            out.append({"id": f"{f}:margin", "fact": f, "kind": "margin", "num": rev["id"], "den": cost["id"], "col": rev["id"],
                        "label": "Margem %", "format": "percent", "additive": False, "weight": 0.75})
        for r in self.p.active:
            if r["from_table"] == f:
                c = next(x for x in cols if x["id"] == r["from_col"])
                out.append({"id": f"{f}:cd:{c['id']}", "fact": f, "kind": "count_distinct", "col": c["id"],
                            "label": f"{_entity_plural(c['name'], self.tables[r['to_table']]['name'])} distintos",
                            "format": "int", "additive": False, "weight": 0.55, "kpi_only": True,
                            "entity": self.tables[r["to_table"]]["name"]})
        bycol = {c["id"]: c for c in cols}
        for m in out:   # valor repetido em todas as linhas do grupo: soma uma vez por grupo
            if m["kind"] == "sum" and m.get("col") and bycol[m["col"]].get("repeat_key"):
                m["repeat_key"] = bycol[m["col"]]["repeat_key"]
        st = self._status(f)
        if st:
            scol, excl = st
            cut = {"col": scol, "mode": "exclude", "values": excl}
            for m in [m for m in out if m["kind"] == "sum" and m["format"] == "currency"]:
                name = m.get("short", m["label"])
                eff = dict(m, id=m["id"] + ":eff", label=f"{name} efetivo", short=f"{name} efetivo", status=cut,
                           status_note="sem " + ", ".join(excl))
                m.update(main=False, all_status=True, by_status=scol, weight=m["weight"] * 0.6,
                         label=f"{m['label']} (todos os status)", short=f"{name} (todos os status)")
                out.insert(out.index(m), eff)
            for m in out:
                if m["kind"] == "ticket":
                    m["status"] = cut
        # remove duplicados de id
        seen, uniq = set(), []
        for m in out:
            if m["id"] not in seen:
                seen.add(m["id"])
                uniq.append(m)
        return uniq

    def _dims(self, f):
        out = []
        active_n = {(r["from_table"], r["from_col"]) for r in self.p.active}
        keys_1 = {(r["to_table"], r["to_col"]) for r in self.p.active}
        fact_rows = self.tables[f]["n_rows"]
        labels = {}
        for tid, path in self.p.paths(f).items():
            t = self.tables[tid]
            fds = t.get("fds", [])
            taken_one_to_one = set()
            for c in t["columns"]:
                if c["role"] not in ("atributo", "flag"):
                    continue
                if (tid, c["id"]) in active_n:
                    continue
                prof = c["profile"]
                if prof["distinct"] < 2:
                    continue
                if tid == f and prof["distinct"] > 0.5 * max(1, fact_rows) and prof["distinct"] > 30:
                    continue
                if c.get("flags", {}).get("numeric_text"):
                    continue    # valores (R$, quantidades) que ficaram como texto nunca viram categoria
                if c.get("flags", {}).get("mostly_dates") or c.get("flags", {}).get("aux"):
                    continue    # datas misturadas com texto não são categoria; coluna criada pelo sistema é só filtro
                if c["id"] in taken_one_to_one:
                    continue
                for fd in fds:
                    if fd.get("one_to_one") and fd["from"] == c["id"]:
                        taken_one_to_one.add(fd["to"])
                w = 1.0 if tid != f else 0.9
                if c["role"] == "flag":
                    w = 0.7
                section = (t.get("lineage") or {}).get("sections", {}).get("column") == c["name"]
                if section:
                    w = 1.0     # seções da planilha: o agrupamento que o próprio autor escolheu
                if (tid, c["id"]) in keys_1 and t.get("synthetic"):
                    w = 1.0
                if c.get("flags", {}).get("hidden"):
                    w *= 0.5    # coluna que o autor escondeu na planilha: vale menos como recorte
                ref = {"table": tid, "col": c["id"]}
                name = c["name"]
                if tid != f and set(tokens(name)) <= GENERIC and path:
                    # "Nome"/"Descrição" de uma dimensão -> nome da entidade ("Vendedor", "Produto")
                    ent = _entity_plural(next(x for x in self.tables[path[-1]["from_table"]]["columns"]
                                              if x["id"] == path[-1]["from_col"])["name"], t["name"])
                    name = _singular_label(ent)
                out.append({"ref": ref, "name": name, "table_name": t["name"], "weight": w,
                            "semantic": c.get("semantic"), "role": c["role"], "section": section})
        names = {}
        for d in out:
            names.setdefault(norm_text(d["name"]), []).append(d)
        for k, ds in names.items():
            if len(ds) > 1:
                for d in ds:
                    d["label"] = f"{d['name']} ({d['table_name']})"
            else:
                ds[0]["label"] = ds[0]["name"]
        return out


# ------------------------------------------------------------------ construção
def _group_stats(planner: Planner, fact: str, ref: dict, measure_cols: list[str]):
    q = planner.q(fact)
    g = q.group_expr(ref)
    parts = ["COUNT(*)"]
    for c in measure_cols:
        parts += [f"COUNT(f.{c})", f"SUM(f.{c})", f"SUM(f.{c} * f.{c})"]
    sql = f"SELECT {g} AS g, {', '.join(parts)} FROM {q.from_sql()} GROUP BY 1"
    rows = planner.run(sql)
    return rows


def _eta_from_groups(rows, idx):
    """idx: posição de (count, sum, sumsq) da medida."""
    n = sum(r[idx] or 0 for r in rows)
    if n < 3:
        return 0.0
    s = sum(float(r[idx + 1] or 0) for r in rows)
    ss = sum(float(r[idx + 2] or 0) for r in rows)
    ss_tot = ss - s * s / n
    if ss_tot <= 1e-12:
        return 0.0
    ss_b = sum((float(r[idx + 1] or 0) ** 2) / r[idx] for r in rows if r[idx]) - s * s / n
    return max(0.0, min(1.0, ss_b / ss_tot))


def _useful_cross(planner: Planner, fact: str, a: dict, b: dict) -> bool:
    """Um cruzamento só entra quando mostra algo que as duas barras separadas não mostram: as dimensões não se
    determinam (cada A com um único B é hierarquia, o mapa repetiria a barra) e as combinações se repetem (com
    cada combinação aparecendo uma vez, o mapa é uma grade de 1)."""
    q = planner.q(fact)
    rows = planner.run(f"SELECT {q.group_expr(a['ref'])}, {q.group_expr(b['ref'])}, COUNT(*) FROM {q.from_sql()} GROUP BY 1, 2")
    cells = [r for r in rows if r[0] not in EMPTY and r[1] not in EMPTY]
    total = sum(r[2] for r in cells)
    if sum(r[2] for r in rows) < 12 or not total:
        return False    # poucos registros: a tabela de detalhe mostra melhor que um mapa
    for i in (0, 1):    # ≥95% das linhas seguem "cada A com um único B" (ou B quase constante): é a barra de A
        best: dict = {}
        for r in cells:
            best[r[i]] = max(best.get(r[i], 0), r[2])
        if sum(best.values()) >= 0.95 * total:
            return False
    return sum(1 for r in cells if r[2] >= 2) >= 2


def build_dashboard(model: dict, planner: Planner) -> dict:
    cat = Catalog(model, planner)
    checks = {"row_preservation": {}, "reconciliation": {}}
    for f in cat.facts:
        checks["row_preservation"][f] = planner.check_row_preservation(f)
    cands = []
    main_visual = None
    for f in cat.facts:
        metrics = [m for m in cat.metrics[f] if not m.get("kpi_only")]
        for m in metrics:
            checks["reconciliation"][m["id"]] = planner.reconcile(m)
        bad = {m["id"] for m in metrics if not checks["reconciliation"][m["id"]]["ok"]}
        if not checks["row_preservation"][f]["ok"]:
            continue
        metrics = [m for m in metrics if m["id"] not in bad]
        if not metrics:
            continue
        main_m = next((m for m in metrics if m.get("main")), metrics[0])
        fact_w = 1.0 if f == cat.primary else 0.8
        # ---------- evolução
        tc = cat.time_cols.get(f)
        if tc:
            tref = {"table": f, "col": tc["col"], "grain": tc["grain"]}
            for m in [m for m in metrics if not m.get("all_status")][:4]:
                rows, _ = planner.aggregate(m, [tref], order="key")
                series = [r[1] for r in rows if r[0] is not None]
                if len(series) < 3:
                    continue
                if len(series) < 6 and tc["grain"] not in ("label", "month_num", "year_num", "year", "quarter"):
                    continue
                tau, z = mann_kendall([float(x or 0) for x in series])
                arr = np.array([float(x or 0) for x in series])
                cv = float(arr.std() / abs(arr.mean())) if arr.mean() else 0.0
                interest = 0.5 + 0.5 * max(min(1.0, abs(z) / 3), min(1.0, cv))
                v = {"type": "line", "fact": f, "metric": m["id"], "time": tref,
                     "title": f"{m.get('short', m['label'])} por {GRAIN_LABEL.get(tc['grain'], 'período')}" + (
                         "" if set(tokens(tc["name"])) & GENERIC_DATE else f" de {tc['name']}"),   # "por dia de PREVISÃO PARA ENTREGA"
                     "score": interest * m["weight"] * fact_w, "dim_key": "time", "reasons": [
                         f"{len(series)} períodos", f"Mann-Kendall z = {z:.2f}".replace(".", ",")]}
                if m is main_m and f == cat.primary and main_visual is None:
                    main_visual = v
                else:
                    v["score"] *= 0.75
                    cands.append(v)
        # ---------- rankings / composição / pareto
        dims = cat.dims[f]
        mcols = []
        for m in metrics:
            if m["kind"] in ("sum", "avg", "ratio", "last") and m.get("col") and m["col"] not in mcols:
                mcols.append(m["col"])
        mcols = mcols[:6]
        for d in dims:
            rows = _group_stats(planner, f, d["ref"], mcols)
            k = len(rows)
            if k < 2:
                continue
            d["k"] = k
            counts = [r[1] for r in rows]
            n_tot = sum(counts)
            small = sum(1 for c in counts if c < 5) / k
            nullish = sum(r[1] for r in rows if r[0] in ("(vazio)", "(não encontrado)")) / max(1, n_tot)
            top_share = max(counts) / max(1, n_tot)
            pen = 1 - min(0.6, 0.5 * small + 0.5 * nullish)
            if top_share > 0.95:
                pen *= 0.2
            d["max_count"] = max(counts)
            for m in metrics:
                st_col = (m.get("status") or {}).get("col") or m.get("by_status")
                on_status = d["ref"]["table"] == f and d["ref"]["col"] == st_col
                if (m.get("all_status") and not on_status) or (m.get("status") and on_status):
                    continue    # "todos os status" só no detalhe por status; o efetivo esconderia os excluídos
                if m["kind"] in ("count", "count_distinct") and max(counts) <= 1:
                    continue    # cada categoria é uma linha só: contar dá 1 em todas, nada a mostrar
                if m["kind"] == "count":
                    sep = unevenness(counts)
                elif m.get("col") in mcols:
                    idx = 2 + 3 * mcols.index(m["col"])
                    eta = _eta_from_groups(rows, idx)
                    if m["kind"] == "sum":
                        sums = [float(r[idx + 1] or 0) for r in rows]
                        sep = 0.5 * eta + 0.5 * unevenness([abs(x) for x in sums])
                    else:
                        sep = eta
                else:
                    sep = 0.3
                base = (0.5 + 0.5 * sep) * m["weight"] * d["weight"] * pen * fact_w
                dk = f"{d['ref']['table']}.{d['ref']['col']}"
                if 3 <= k <= 30 or (k > 30 and m["additive"]) or (k > 30 and not m["additive"]):
                    cands.append({"type": "bar", "fact": f, "metric": m["id"], "dim": d["ref"], "dim_key": dk,
                                  "title": f"{m.get('short', m['label'])} por {d['label']}", "score": base,
                                  "top_n": 10 if k > 30 else None, "k": k,
                                  "reasons": [f"{k} categorias", f"separação {sep:.2f}".replace(".", ",")]})
                if 2 <= k <= 6 and m["additive"] and m["kind"] in ("sum", "count"):
                    cands.append({"type": "donut", "fact": f, "metric": m["id"], "dim": d["ref"], "dim_key": dk,
                                  "title": f"{m.get('short', m['label'])} por {d['label']}", "score": base * 0.9, "k": k,
                                  "reasons": [f"{k} categorias: composição"]})
                if k >= 20 and m.get("main") and m["kind"] in ("sum", "count") and (m["kind"] == "count" or m.get("col") in mcols):
                    idx = 2 + 3 * mcols.index(m["col"]) if m["kind"] == "sum" else None
                    vals = [float(r[idx + 1] or 0) for r in rows] if idx is not None else [float(c) for c in counts]
                    gi = gini(vals)
                    sv = sorted(vals, reverse=True)
                    tot = sum(sv) or 1
                    top20 = sum(sv[:max(1, int(round(0.2 * len(sv))))]) / tot
                    if top20 >= 0.4:
                        cands.append({"type": "pareto", "fact": f, "metric": m["id"], "dim": d["ref"], "dim_key": dk,
                                      "title": f"Concentração de {m.get('short', m['label'])} por {d['label']}",
                                      "score": (0.4 + 0.6 * gi) * 0.75 * d["weight"] * fact_w, "k": k,
                                      "reasons": [f"Gini {gi:.2f}".replace(".", ","), f"top 20% = {top20:.0%}"]})
        # ---------- cruzamento (heatmap)
        small_dims = sorted([d for d in dims if 2 <= d.get("k", 0) <= 12], key=lambda d: -d["weight"])[:4]
        for i in range(len(small_dims)):
            for j in range(i + 1, len(small_dims)):
                a, b = small_dims[i], small_dims[j]
                if a["ref"]["table"] == b["ref"]["table"] and any(
                        fd["from"] in (a["ref"]["col"], b["ref"]["col"]) and fd["to"] in (a["ref"]["col"], b["ref"]["col"])
                        for fd in planner.tables[a["ref"]["table"]].get("fds", [])):
                    continue  # hierarquia, não cruzamento
                if (main_m.get("status") or {}).get("col") in (a["ref"]["col"], b["ref"]["col"]):
                    continue  # efetivo cruzado pelo próprio status esconderia os excluídos
                if not _useful_cross(planner, f, a, b):
                    continue
                cands.append({"type": "heatmap", "fact": f, "metric": main_m["id"], "dim": a["ref"], "dim2": b["ref"],
                              "dim_key": f"{a['ref']['col']}x{b['ref']['col']}",
                              "title": f"{main_m.get('short', main_m['label'])} por {a['label']} e {b['label']}",
                              "score": 0.42 * a["weight"] * b["weight"] * fact_w,
                              "reasons": [f"{a['k']} × {b['k']} combinações"]})
        # ---------- distribuição e dispersão
        tbl = planner.tables[f]
        add_cols = [c for c in tbl["columns"] if c["role"] == "medida_aditiva"]
        if main_m["kind"] == "sum" and main_m.get("col") and tbl["n_rows"] >= 30:
            c = next(c for c in tbl["columns"] if c["id"] == main_m["col"])
            if c["profile"]["distinct"] >= 10:
                vals = np.array([float(r[0]) for r in planner.raw_values(f, [f"f.{c['id']}"], not_null=[c["id"]], limit=50000)])
                sk = skewness(vals) if len(vals) else 0
                cands.append({"type": "hist", "fact": f, "col": c["id"], "metric": main_m["id"], "dim_key": f"hist:{c['id']}",
                              "title": f"Distribuição de {c['name']} (por registro)", "score": (0.25 + 0.15 * min(1, abs(sk) / 3)) * fact_w,
                              "reasons": [f"assimetria {sk:.2f}".replace(".", ",")]})
        deriv_sets = [set(dv.values()) for dv in [{k: v for k, v in d.items() if k in ("total", "qty", "rate")} for d in tbl.get("derivations", [])]]
        for i in range(len(add_cols)):
            for j in range(i + 1, len(add_cols)):
                a, b = add_cols[i], add_cols[j]
                if any({a["id"], b["id"]} <= s for s in deriv_sets):
                    continue
                rows = planner.raw_values(f, [f"f.{a['id']}", f"f.{b['id']}"], not_null=[a["id"], b["id"]], limit=5000)
                if len(rows) < 20:
                    continue
                x = np.array([float(r[0]) for r in rows])
                y = np.array([float(r[1]) for r in rows])
                rho = spearman(x, y)
                if abs(rho) >= 0.3:
                    cands.append({"type": "scatter", "fact": f, "x": a["id"], "y": b["id"], "dim_key": f"sc:{a['id']}{b['id']}",
                                  "metric": f"{f}:sum:{a['id']}", "title": f"{a['name']} × {b['name']} (por registro)",
                                  "score": abs(rho) * 0.5 * fact_w, "reasons": [f"Spearman ρ = {rho:.2f}".replace(".", ",")]})

    # ---------- meta × realizado (drill-across)
    targets = []
    for mf in [f for f in cat.facts if planner.tables[f]["type"] == "metas" and f != cat.primary]:
        mkeys = {(d["ref"]["table"], d["ref"]["col"]) for d in cat.dims.get(mf, [])}

        def shared(fx):   # dimensões que o realizado e a meta alcançam (canal, filial, vendedor…)
            return [d for d in cat.dims.get(fx, []) if (d["ref"]["table"], d["ref"]["col"]) in mkeys and d["ref"]["table"] not in (fx, mf)]
        reals = sorted((fx for fx in cat.facts if fx != mf and planner.tables[fx]["type"] != "metas"),
                       key=lambda fx: (-len(shared(fx)), fx != cat.primary))
        if not reals:
            continue
        f = reals[0]                      # o fato ligado à meta, não necessariamente a tabela principal
        real = next((m for m in cat.metrics.get(f, []) if m.get("main") and m["kind"] == "sum"), None)
        # mesma unidade (R$ com R$); meta de faturamento nunca contra frete/custo
        goal = next((g for g in cat.metrics[mf] if g["kind"] == "sum" and real and g["format"] == real["format"]), None)
        if not real or not goal or (set(tokens(goal["label"])) & {"faturamento", "receita", "venda", "vendas"}
                                    and set(tokens(real.get("short", real["label"]))) & {"frete", "custo", "despesa", "imposto"}):
            continue
        common = shared(f)
        if not common and not (f in cat.time_cols and mf in cat.time_cols):
            continue
        scope = _target_scope(planner, f, mf, common)
        base = {"fact": f, "metric": real["id"], "goal_fact": mf, "goal_metric": goal["id"], "scope": scope}
        for d in common[:2]:
            targets.append(dict(base, type="target", dim=d["ref"], dim_key=f"target:{d['ref']['col']}",
                                title=f"Realizado × Meta por {d['label']}", score=0.95,
                                reasons=["drill-across: cada fato agregado separado, depois juntado"]))
        if f in cat.time_cols and mf in cat.time_cols:
            targets.append(dict(base, type="target_time", dim_key="target:time", title="Realizado × Meta por mês",
                                score=0.9, reasons=["comparação no nível comum: mês"]))

    # ---------- seleção com diversidade (MMR)
    target_dims = {(t["dim"]["table"], t["dim"]["col"]) for t in targets if t.get("dim")}
    for c in cands:
        if c["type"] == "bar" and c.get("k", 0) > 30 and not c.get("top_n"):
            c["top_n"] = 10
        if targets and planner.tables[c["fact"]]["type"] == "metas":
            c["score"] *= 0.5   # já aparecem no Realizado × Meta
        if c.get("dim") and (c["dim"]["table"], c["dim"]["col"]) in target_dims and c["type"] in ("bar", "donut"):
            c["score"] *= 0.6
    pool = sorted(cands, key=lambda c: -c["score"])
    selected = list(targets)
    def sim(a, b):
        return (0.45 * (a.get("metric") == b.get("metric")) + 0.45 * (a.get("dim_key") == b.get("dim_key"))
                + 0.1 * (a["type"] == b["type"]))
    rest = []
    while pool:
        best, best_v = None, -1e9
        for c in pool:
            mx = max((sim(c, s) for s in selected), default=0)
            val = c["score"] - 0.4 * mx
            if val > best_v:
                best, best_v = c, val
        pool.remove(best)
        if any(s.get("metric") == best.get("metric") and s.get("dim_key") == best.get("dim_key") for s in selected + rest):
            continue
        if len(selected) < MAX_MAIN_VISUALS:
            selected.append(best)
        elif len(rest) < 16:
            rest.append(best)
        else:
            break
    if len(cat.facts) > 1:
        # várias tabelas de fatos: o gráfico que não é da principal diz de qual tabela (aba) veio
        for v in selected + rest:
            if v.get("type") in ("target", "target_time") or not v.get("fact") or v["fact"] == cat.primary:
                continue
            nm = planner.tables[v["fact"]]["name"]
            if norm_text(nm) not in norm_text(v["title"]):
                v["title"] = f"{v['title']} · {nm}"
    for i, v in enumerate(([main_visual] if main_visual else []) + selected + rest):
        v["id"] = f"v{i}"
    # ---------- KPIs
    kpis = []
    pm = cat.metrics.get(cat.primary, [])
    main_k = next((m for m in pm if m.get("main")), None)
    pick = [main_k] if main_k else []
    pick += [m for m in pm if m["kind"] == "sum" and not m.get("main") and not m.get("all_status")][:1]
    cnt = next((m for m in pm if m["kind"] == "count_distinct" and not m.get("kpi_only")), None) or \
        next((m for m in pm if m["kind"] == "count"), None)
    if cnt and cnt not in pick:
        pick.append(cnt)
    pick += [m for m in pm if m["kind"] in ("ticket", "margin")]
    pick += [m for m in pm if m["kind"] == "ratio"][:1]
    ents = [m for m in pm if m.get("kpi_only")]
    ents.sort(key=lambda m: (0 if "cliente" in m["label"].lower() else 1, m["label"]))
    pick += ents[:1]
    cap = 4 if targets else 5
    for m in pick:
        if m and len(kpis) < cap and all(k["metric"] != m["id"] for k in kpis):
            kpis.append({"metric": m["id"], "label": m.get("short", m["label"])})
    if targets:
        kpis.append({"metric": "target", "label": "% da meta", "target": targets[0]})
    # ---------- filtros
    slicers = []
    seen = set()
    dim_usage = {}
    for v in selected:
        if v.get("dim"):
            k = (v["dim"]["table"], v["dim"]["col"])
            dim_usage[k] = dim_usage.get(k, 0) + 1
    for d in sorted(cat.dims.get(cat.primary, []), key=lambda d: (-dim_usage.get((d["ref"]["table"], d["ref"]["col"]), 0), -d["weight"])):
        k = (d["ref"]["table"], d["ref"]["col"])
        if k in seen or not (2 <= d.get("k", 0) <= 60):
            continue
        seen.add(k)
        slicers.append({"ref": d["ref"], "label": d["label"]})
        if len(slicers) >= 6:
            break
    period = None
    if cat.primary in cat.time_cols and cat.time_cols[cat.primary].get("min"):
        tc = cat.time_cols[cat.primary]
        period = {"label": tc["name"], "min": tc["min"][:10], "max": tc["max"][:10]}
    metrics_index = {m["id"]: m for f in cat.facts for m in cat.metrics[f]}
    demo = _build_demo(cat, planner, selected + rest, main_visual)
    return {
        "demo": demo,
        "primary": cat.primary,
        "facts": cat.facts,
        "time_cols": cat.time_cols,
        "main_time": cat.main_time,
        "metrics": metrics_index,
        "kpis": kpis,
        "main": main_visual,
        "visuals": selected,
        "more": rest,
        "filters": {"period": period, "slicers": slicers},
        "checks": checks,
        "dims": {f: [{"ref": d["ref"], "label": d["label"]} for d in cat.dims[f]] for f in cat.facts},
    }


# ------------------------------------------------------------------ demonstração
def _plural_name(name: str) -> str:
    """'MUNICIPIO' -> 'MUNICIPIOS'; 'Região' -> 'Regiões'; 'Forma de pagamento' -> 'Formas de pagamento'."""
    first, _, rest = name.strip().partition(" ")
    first = first.rstrip(".:")
    p = _plural(first.lower())
    p = p.upper() if first.isupper() else p.capitalize() if first[:1].isupper() else p
    return f"{p} {rest}".strip()


def m_additive(m: dict) -> bool:
    return bool(m.get("additive")) and m["kind"] in ("sum", "count")


# "1ª Medição - UNEAL…", "4ª União dos Palmares": cada linha é o N-ésimo evento (medição, parcela…) de algo.
# Sem acento (strip_accents), "º"/"ª" viram "o"/"a": "1o medicao - uneal", "4a uniao dos palmares".
ORDINAL_RE = re.compile(r"^\s*\d{1,3}\s?(?:o|a|°)(?![a-z])\s*[-.]?\s*([a-z]*)")
EVENT_WORDS = {"medicao": "Medições", "parcela": "Parcelas", "etapa": "Etapas", "fase": "Fases", "aditivo": "Aditivos",
               "reajuste": "Reajustes", "pagamento": "Pagamentos", "repasse": "Repasses", "entrega": "Entregas"}


def _event_label(values: list, *context: str) -> str | None:
    """Coluna-entidade cujos valores começam por ordinal ("2ª Medição - X") não conta obras, conta medições.
    A palavra vem do próprio valor ou, se ele só tiver o ordinal ("4ª União dos Palmares"), do nome da aba."""
    vals = [strip_accents(str(v)).lower() for v in values if v is not None]
    if len(vals) < 3:
        return None
    ords = [m for m in (ORDINAL_RE.match(v) for v in vals) if m]
    if len(ords) < 0.6 * len(vals):
        return None
    words = [(tokens(m.group(1)) or ("",))[0] for m in ords if m.group(1)]
    if words:
        w = max(set(words), key=words.count)
        if w in EVENT_WORDS and words.count(w) >= 0.5 * len(ords):
            return EVENT_WORDS[w]
    for ctx in context:
        for t in tokens(ctx or ""):
            if t in EVENT_WORDS:
                return EVENT_WORDS[t]
    return None


def _build_demo(cat: Catalog, planner: Planner, visuals: list, main_visual) -> dict:
    """Tela de demonstração: primeiro KPIs simples (totais, distintos, maior/menor), depois composição
    (barras e roscas), uma tabela agrupada e, por último, os cruzamentos que o recomendador já escolheu."""
    f = cat.primary
    t = planner.tables[f]
    pm = cat.metrics.get(f, [])
    count = next(m for m in pm if m["kind"] == "count")
    main = next((m for m in pm if m.get("main") and m["kind"] == "sum"), None)
    n = t["n_rows"]
    # coluna-entidade: nomes quase únicos por linha (ex.: ESCOLA) -> "Total de ESCOLAS". Código de processo,
    # coluna sem cabeçalho ou categoria que repete (MUNICIPIO com 2 convênios) não é a entidade da tabela.
    ent = max((c for c in t["columns"] if c["dtype"] == "text" and c["role"] == "atributo" and not AUTO_NAME.match(c["name"])
               and n >= 5 and c["profile"]["distinct"] >= 0.97 * n), key=lambda c: c["profile"]["distinct"], default=None)
    # sem entidade, a linha é o registro: "Total de CONVÊNIOS" quando o nome da tabela é um plural simples
    tname = t["name"].strip()
    rows_label = f"Total de {tname}" if re.fullmatch(r"[^\W\d_]+(?: [^\W\d_]+){0,2}", tname) and tname[-1] in "sS" else "Total de registros"
    pre = [p for p in (t.get("lineage") or {}).get("preamble", []) if isinstance(p, str)]
    ent_plural = event = None
    if ent:   # "1ª Medição - UNEAL", "2ª Medição - UNEAL"…: a linha é uma medição, não uma obra
        vals = [r[0] for r in planner.run(f"SELECT {ent['id']} FROM {f} WHERE {ent['id']} IS NOT NULL LIMIT 2000")]
        event = _event_label(vals, t["name"], *pre)
        ent_plural = event or _plural_name(ent["name"])
    # com entidade, "quantidade" conta entidades distintas (escolas), não linhas (a mesma escola pode repetir);
    # com evento (medição), cada linha é um evento: conta linhas, mesmo que duas medições tenham o mesmo texto
    qty = {"id": f"{f}:demo:cd:{ent['id']}", "fact": f, "kind": "count_distinct", "col": ent["id"], "format": "int",
           "label": f"Qtd. de {ent_plural}", "additive": False} if ent and not event else \
        dict(count, id=f"{f}:demo:count", label=f"Qtd. de {ent_plural}") if event else count
    named_id = lambda c: (c["role"] == "identificador" and not AUTO_NAME.match(c["name"]) and not re.search(r"\(\d+\)$", c["name"])
                          and c.get("semantic") != "ordinal"
                          and any(len(w) > 2 and w.isalpha() for w in set(tokens(c["name"])) - GENERIC - {"id", "codigo", "numero", "referencia"}))
    uid = next((c for c in t["columns"] if named_id(c) and n >= 5 and c["profile"]["distinct"] == n), None)
    if not ent and uid and rows_label == "Total de registros":   # uma linha por item: "Total de Itens"
        rows_label = f"Total de {_entity_plural(uid['name'], t['name'])}"
    kpis = [{"label": f"Total de {ent_plural}" if ent else rows_label, "format": "int", "metric": qty}]
    dims = [d for d in cat.dims.get(f, []) if d.get("k", 0) >= 2]
    dims = [d for d in dims if not AUTO_NAME.match(d["label"])] or dims      # "Coluna D" só se não houver outra
    fk = {(r["from_table"], r["from_col"]) for r in planner.active}
    # ids que se repetem (pedido com vários itens) contam à parte: itens ≠ pedidos ≠ transações
    distinct = [{"label": f"Total de {_entity_plural(c['name'], t['name'])}", "format": "int",
                 "metric": {"fact": f, "kind": "count_distinct", "col": c["id"]}}
                for c in t["columns"] if named_id(c) and (f, c["id"]) not in fk and 2 <= c["profile"]["distinct"] < 0.98 * n]
    distinct += [{"label": "Total de " + m["label"].removesuffix(" distintos"), "format": "int", "metric": m}
                 for m in pm if m.get("kpi_only")]
    distinct += [{"label": f"Total de {_plural_name(d['label'])}", "format": "int",
                  "metric": {"fact": f, "kind": "count_distinct", "col": d["ref"]["col"]}}
                 for d in sorted(dims, key=lambda d: -d["k"])
                 if d["ref"]["table"] == f and 5 <= d["k"] <= 500 and not set(tokens(d["label"])) & STATUS_HINTS
                 and d["ref"]["col"] != (ent or {}).get("id")]       # a entidade já é o 1º KPI
    distinct = [k for i, k in enumerate(distinct) if k["label"] not in {x["label"] for x in distinct[:i]}]
    # ordem: totais simples (entidades, cada medida somável, status) -> distintos -> taxa -> maior/menor/média
    cost = lambda m: bool(set(tokens(m.get("short", m["label"]))) & {"frete", "custo", "despesa", "imposto", "juros", "multa", "desconto"})
    # lado a lado só medidas da mesma família (previsto × executado), nunca venda × frete
    comp = [m for m in pm if m["kind"] == "sum" and main and m["format"] == main["format"] and not m.get("all_status")
            and (m is main or cost(m) == cost(main))][:3]
    ids_first = [k for k in distinct if k["metric"].get("kind") == "count_distinct" and k["metric"].get("col") in
                 {c["id"] for c in t["columns"] if named_id(c)} and not k["metric"].get("kpi_only")]
    kpis += ids_first[:1]           # itens × pedidos: o 2º total simples
    distinct = [k for k in distinct if k not in ids_first[:1]]
    kpis += [{"label": m.get("short", m["label"]), "sub": "Total", "format": m["format"], "metric": m}
             for m in pm if m["kind"] == "sum" and m is not main and not m.get("all_status")][:2]
    plain = next((m for m in pm if m.get("all_status") and main and main.get("status") and m["id"] + ":eff" == main["id"]), None)
    if plain:   # o que ficou fora do efetivo, visível: "Estornado: R$ 188 mil"
        kpis.append({"label": " + ".join(main["status"]["values"]), "sub": plain.get("short", plain["label"]),
                     "format": plain["format"], "metric": plain,
                     "where": {"ref": {"table": f, "col": main["status"]["col"]}, "values": main["status"]["values"]}})
    for d in dims:
        if 2 <= d["k"] <= 8 and set(tokens(d["label"])) & STATUS_HINTS:
            top = planner.aggregate(qty, [d["ref"]], order="value", limit=1)[0]
            if top and top[0][0] not in EMPTY:     # ex.: "EM EXECUÇÃO: 66"
                kpis.append({"label": str(top[0][0]), "sub": d["label"], "format": "int", "metric": qty,
                             "where": {"ref": d["ref"], "values": [top[0][0]]}})
            break
    kpis += [{"label": m["label"], "format": "percent", "metric": m}       # "Execução média" (média simples)
             for m in pm if m["kind"] == "avg" and m["format"] == "percent"][:1]
    kpis += distinct[:2]
    kpis += [{"label": m.get("short", m["label"]), "sub": m["label"].partition("(")[2].rstrip(")") or None,
              "format": m["format"], "metric": m} for m in pm if m["kind"] == "ratio"][:1]
    if main:
        name = next((c["name"] for c in t["columns"] if c["id"] == main.get("col")), main.get("short", main["label"]))
        for kind, label in (("max", "Maior valor"), ("min", "Menor valor"), ("avg", "Média por registro")):
            kpis.append({"label": label, "sub": name, "format": main["format"],
                         "metric": {"fact": f, "kind": kind, "col": main.get("col"), "expr": main.get("expr"), "status": main.get("status")}})
    kpis = kpis[:6]

    by_k = sorted(dims, key=lambda d: (d["k"], -d["weight"]))
    mids = [d for d in by_k if 3 <= d["k"] <= 16] or [d for d in by_k if d["k"] <= 16]
    smalls = [d for d in by_k if d["k"] <= 8]
    bigs = [d for d in by_k if d["k"] > 16]
    grouped = [d for d in mids if d.get("max_count", 2) >= 2]   # fatias com mais de um registro
    pie = (grouped or mids)[-1] if mids else None     # a dimensão com mais fatias que ainda cabe numa rosca
    charts, used = [], set()
    if len(comp) >= 2 and pie:                 # previsto × executado: as medidas lado a lado, largura total
        charts.append({"id": "demo_cmp", "type": "multibar", "fact": f, "metric": main["id"], "metrics": [m["id"] for m in comp],
                       "dim": pie["ref"], "title": " × ".join(m["label"] for m in comp) + f" por {pie['label']}",
                       "wide": True, "top_n": 15})

    def add(typ, m, d, top_n=None):
        if not m or not d or len([c for c in charts if not c.get("wide")]) >= 6:
            return
        if typ == "bar" and m is main and charts and charts[0]["type"] == "multibar" and charts[0]["dim"] == d["ref"]:
            return      # já é a 1ª série do gráfico de comparação
        st_col = (m.get("status") or {}).get("col") or m.get("by_status")
        on_status = d["ref"]["table"] == f and d["ref"]["col"] == st_col
        if (m.get("all_status") and not on_status) or (m.get("status") and on_status):
            return      # efetivo por status esconderia os excluídos; "todos os status" só no detalhe por status
        if m["kind"] in ("count", "count_distinct") and d.get("max_count", 2) <= 1:
            return      # cada categoria é um registro: a contagem daria 1 em todas
        key = (m["id"], d["ref"]["table"], d["ref"]["col"])    # mesma medida × dimensão não repete em barra e rosca
        if key in used:
            return
        used.add(key)
        name = m["label"] if m.get("id") == f"{f}:demo:count" else "Quantidade" if m["kind"] == "count" else m.get("short", m["label"])
        charts.append({"id": f"demo{len(charts)}", "type": typ, "fact": f, "metric": m["id"], "dim": d["ref"],
                       "title": f"{name} por {d['label']}", "top_n": top_n})

    add("bar", main or qty, mids[0] if mids else (bigs[0] if bigs else None), 10)
    sec_d = next((d for d in dims if d.get("section") and 2 <= d["k"] <= 16), None)
    if sec_d and main:   # o valor por seção (ESCOLAS × MANUTENÇÃO) vem antes das contagens
        add("donut" if sec_d["k"] <= 6 and m_additive(main) else "bar", main, sec_d, 10)
    add("donut", qty, pie)
    add("donut", main, pie)
    add("bar", qty, smalls[0] if smalls else None)
    add("bar", main or qty, bigs[0] if bigs else None, 10)
    add("donut", qty, smalls[1] if len(smalls) > 1 else None)
    if plain:   # detalhe por status com todos os valores (Aprovado × Estornado)
        add("bar", plain, next((d for d in dims if d["ref"] == {"table": f, "col": main["status"]["col"]}), None))
    pct = next((m for m in pm if m["kind"] == "avg" and m["format"] == "percent"), None)
    add("bar", pct, mids[0] if mids else (bigs[0] if bigs else None), 10)     # "% de execução por STATUS"
    if main:   # sobrou espaço: o valor por cada categoria com grupos (VALOR por Seção, por CONSTRUTORA…)
        for d in sorted([d for d in dims if 2 <= d["k"] <= 16 and d.get("max_count", 2) >= 2], key=lambda d: (-d["weight"], d["k"])):
            add("donut" if d["k"] <= 3 and m_additive(main) else "bar", main, d, 10)

    tdims = sorted(sorted([d for d in dims if d["k"] <= 200], key=lambda d: -d["k"])[:3], key=lambda d: d["k"])
    pool = [v for v in visuals if v["type"] in ("heatmap", "pareto", "target", "target_time", "scatter", "hist")]
    firsts = [v for i, v in enumerate(pool) if v["type"] not in {w["type"] for w in pool[:i]}]   # um de cada tipo antes de repetir
    # título escrito acima da tabela é mais completo que o nome da aba ("UNEAL" -> "UNEAL MEDIÇÕES PENDENTES")
    title = t["name"]
    if pre and " · " not in title and len(pre[0]) <= 70 and set(tokens(title)) <= set(tokens(pre[0])) and norm_text(pre[0]) != norm_text(title):
        title = re.sub(r"\s+", " ", pre[0]).strip()
    return {
        "title": title,
        "hero": {"label": f"Total {main.get('short', main['label'])}" if main else rows_label, "note": (main or {}).get("status_note"), "format": (main or count)["format"],
                 "metric": main or count},
        "kpis": kpis,
        "trend": dict(main_visual, id="demo_trend") if main_visual else None,
        "charts": charts,
        "table": {"dims": [d["ref"] for d in tdims], "labels": [d["label"] for d in tdims]} if len(tdims) >= 2 else None,
        "count_metric": qty["id"],
        "metrics": {qty["id"]: qty} if ent else {},
        "sum_metrics": [m["id"] for m in comp] or ([main["id"]] if main else []),
        "complex": (firsts + [v for v in pool if v not in firsts])[:4],
    }


def render_demo(planner: Planner, spec: dict, filters: dict) -> dict:
    d = spec["demo"]
    spec = dict(spec, metrics={**spec["metrics"], **d.get("metrics", {})})

    def total(k):
        fl = filters
        if k.get("where"):     # KPI de uma categoria (ex.: STATUS = EM EXECUÇÃO) somado aos filtros da tela
            fl = dict(filters or {}, dims=list((filters or {}).get("dims") or []) + [k["where"]])
        try:
            return _f(planner.total(k["metric"], fl))
        except Exception:   # um KPI que falha não derruba a tela
            return None

    out = {
        "title": d["title"],
        "hero": {"label": d["hero"]["label"], "format": d["hero"]["format"], "value": total(d["hero"]), "note": d["hero"].get("note")},
        "kpis": [{"label": k["label"], "sub": k.get("sub"), "format": k["format"], "value": total(k)} for k in d["kpis"]],
        "trend": render_visual(planner, spec, d["trend"], filters) if d.get("trend") else None,
        "charts": [dict(render_visual(planner, spec, v, filters), wide=v.get("wide")) for v in d["charts"]],
        "complex": [render_visual(planner, spec, v, filters) for v in d["complex"]],
        "table": None,
    }
    tb = d.get("table")
    if tb:
        qm = spec["metrics"][d["count_metric"]]
        ms = [spec["metrics"][i] for i in d.get("sum_metrics", [])]
        rows, _ = planner.aggregate(qm, tb["dims"], filters, limit=300)
        sums = [{tuple(r[:-1]): r[-1] for r in planner.aggregate(m, tb["dims"], filters)[0]} for m in ms]
        out["table"] = {"labels": tb["labels"], "qty_label": qm["label"] if d.get("metrics") else "Quantidade",
                        "sum_labels": [m["label"] for m in ms], "format": ms[0]["format"] if ms else None,
                        "truncated": len(rows) == 300,
                        "rows": [[*r[:-1], _f(r[-1])] + [_f(s.get(tuple(r[:-1]))) for s in sums] for r in rows]}
    return out


# ------------------------------------------------------------------ render (com filtros)
def _same(a, b):
    return a and b and a["table"] == b["table"] and a["col"] == b["col"]


def _parts_check(planner, metric, values, filters, exclude_ref):
    if metric["kind"] not in ("sum", "count"):
        return None
    tot = planner.total(metric, filters, exclude_ref)
    s = sum(float(v or 0) for v in values)
    if not _close(s, tot or 0):
        return f"partes ({s}) ≠ total ({tot})"
    return None


def slicer_values(planner: Planner, fact: str, ref: dict, limit=60):
    q = planner.q(fact)
    e = q.dim_expr(ref)
    rows = planner.run(f"SELECT {e} AS g, COUNT(*) FROM {q.from_sql()} GROUP BY 1 ORDER BY 1 LIMIT {limit}")
    return [r[0] for r in rows]


def render_visual(planner: Planner, spec: dict, v: dict, filters: dict) -> dict:
    metrics = spec["metrics"]
    m = metrics.get(v.get("metric"))
    out = {"id": v["id"], "type": v["type"], "title": v["title"], "reasons": v.get("reasons", [])}
    try:
        if v["type"] == "line":
            tref = v["time"]
            rows, ign = planner.aggregate(m, [tref], filters, order="key")
            err = _parts_check(planner, m, [r[1] for r in rows], filters, None)
            if err:
                return dict(out, error="Invariante falhou: " + err)
            nulls = [r for r in rows if r[0] is None]
            rows = [r for r in rows if r[0] is not None]
            out["data"] = [{"x": fmt_period(r[0], tref["grain"]), "v": _f(r[1])} for r in rows]
            out["format"] = m["format"]
            out["metric_label"] = m.get("short", m["label"])
            if nulls and nulls[0][1]:
                out["note"] = f"{fmt_value(nulls[0][1], m['format'])} sem data não aparecem no eixo"
            if len(rows) >= 2:
                first, last = float(rows[0][1] or 0), float(rows[-1][1] or 0)
                tau, z = mann_kendall([float(r[1] or 0) for r in rows])
                trend = "tendência de alta" if z > 1.96 else "tendência de queda" if z < -1.96 else "sem tendência clara"
                best = max(rows, key=lambda r: float(r[1] or 0))
                out["insight"] = (f"{trend.capitalize()} ({len(rows)} períodos). Pico em {fmt_period(best[0], tref['grain'])}: "
                                  f"{fmt_value(best[1], m['format'])}.")
            out["ignored"] = ign
        elif v["type"] in ("bar", "donut", "pareto"):
            rows, ign = planner.aggregate(m, [v["dim"]], filters, exclude_ref=v["dim"], order="value")
            vals = [r[1] for r in rows]
            err = _parts_check(planner, m, vals, filters, v["dim"])
            if err:
                return dict(out, error="Invariante falhou: " + err)
            data = [{"x": r[0], "v": _f(r[1])} for r in rows]
            if v["type"] != "pareto":   # sem categoria vai para o fim (em cinza): nunca "lidera" o gráfico
                data = [d for d in data if d["x"] not in EMPTY] + [dict(d, empty=True) for d in data if d["x"] in EMPTY]
            total = sum(float(d["v"] or 0) for d in data) if m["additive"] else None
            top_n = v.get("top_n")
            if v["type"] == "bar" and top_n and len(data) > top_n:
                rest = data[top_n:]
                data = data[:top_n]
                if m["additive"]:
                    data.append({"x": f"Outros ({len(rest)})", "v": sum(float(d["v"] or 0) for d in rest), "others": True})
                out["note"] = f"Top {top_n} de {len(rows)}"
            out["data"] = data
            out["format"] = m["format"]
            out["metric_label"] = m.get("short", m["label"])
            out["dim"] = v["dim"]
            out["ignored"] = ign
            if v["type"] == "pareto":
                sv = [float(d["v"] or 0) for d in data]
                tot = sum(sv) or 1
                cum, acc = [], 0.0
                for x in sv:
                    acc += x
                    cum.append(acc / tot)
                for d, c in zip(data, cum):
                    d["cum"] = c
                n20 = max(1, int(round(0.2 * len(sv))))
                share = sum(sv[:n20]) / tot
                k80 = next((i + 1 for i, c in enumerate(cum) if c >= 0.8), len(cum))
                out["insight"] = (f"{n20 / len(sv):.0%} dos itens ({n20} de {len(sv)}) = {share:.0%} de {out['metric_label']}. "
                                  f"{k80} itens fazem 80%.").replace(".", ",", 0)
            elif data and total:
                top = data[0]
                out["insight"] = f"{top['x']} lidera com {fmt_value(top['v'], m['format'])} ({float(top['v'] or 0) / total:.0%} do total)."
            elif data:
                out["insight"] = f"{data[0]['x']} lidera com {fmt_value(data[0]['v'], m['format'])}."
            counts, _ = planner.aggregate(metrics_count(spec, m["fact"]), [v["dim"]], filters, exclude_ref=v["dim"])
            cmap = {r[0]: r[1] for r in counts}
            for d in data:
                d["n"] = cmap.get(d["x"])
        elif v["type"] == "multibar":    # várias medidas da mesma unidade lado a lado (previsto × executado)
            ms = [metrics[i] for i in v["metrics"]]
            series, ign = [], []
            for mm in ms:
                rows, ign = planner.aggregate(mm, [v["dim"]], filters, exclude_ref=v["dim"])
                err = _parts_check(planner, mm, [r[1] for r in rows], filters, v["dim"])
                if err:
                    return dict(out, error="Invariante falhou: " + err)
                series.append({r[0]: _f(r[1]) for r in rows})
            keys = list(dict.fromkeys(k for s in series for k in s))      # ordem: maior valor da 1ª medida
            keys = [k for k in keys if k not in EMPTY] + [k for k in keys if k in EMPTY]
            top_n = v.get("top_n") or len(keys)
            if len(keys) > top_n:
                out["note"] = f"Top {top_n} de {len(keys)}"
            out["data"] = [{"x": k, "vals": [s.get(k) for s in series], "empty": k in EMPTY} for k in keys[:top_n]]
            out["series"] = [mm.get("short", mm["label"]) for mm in ms]
            out["format"] = ms[0]["format"]
            out["metric_label"] = out["series"][0]
            out["dim"] = v["dim"]
            out["ignored"] = ign
            tots = [sum(float(x or 0) for x in s.values()) for s in series]
            if tots[0]:
                out["insight"] = "; ".join(f"{lb}: {fmt_value(tt, out['format'])}" + (f" ({tt / tots[0]:.0%} de {out['series'][0]})" if i else "")
                                           for i, (lb, tt) in enumerate(zip(out["series"], tots))) + "."
        elif v["type"] == "heatmap":
            rows, ign = planner.aggregate(m, [v["dim"], v["dim2"]], filters, order="key")
            err = _parts_check(planner, m, [r[2] for r in rows], filters, None)
            if err:
                return dict(out, error="Invariante falhou: " + err)
            out["data"] = [{"x": r[0], "y": r[1], "v": _f(r[2])} for r in rows]
            out["format"] = m["format"]
            out["metric_label"] = m.get("short", m["label"])
            if rows:
                b = max(rows, key=lambda r: float(r[2] or 0))
                out["insight"] = f"Maior valor: {b[0]} × {b[1]} = {fmt_value(b[2], m['format'])}."
            out["ignored"] = ign
        elif v["type"] == "hist":
            expr = planner.value_sql(m) if m and m.get("col") == v["col"] else f"f.{v['col']}"   # mesmo recorte do efetivo
            rows = planner.raw_values(v["fact"], [expr], filters, not_null=[v["col"]], limit=200000)
            x = np.array([float(r[0]) for r in rows if r[0] is not None])
            if len(x) < 5:
                return dict(out, error="Poucos registros com os filtros atuais")
            q1, q3 = np.percentile(x, [25, 75])
            iqr = q3 - q1
            bw = 2 * iqr / (len(x) ** (1 / 3)) if iqr > 0 else 0
            nb = int(min(30, max(5, math.ceil((x.max() - x.min()) / bw)))) if bw > 0 else 10
            hist, edges = np.histogram(x, bins=nb)
            col = planner.cols[(v["fact"], v["col"])]
            fk = m["format"] if m else "number"
            out["data"] = [{"x": f"{fmt_value(edges[i], fk)} – {fmt_value(edges[i + 1], fk)}", "v": int(hist[i])} for i in range(len(hist))]
            out["format"] = "int"
            out["metric_label"] = "Registros"
            p5, med, p95 = np.percentile(x, [5, 50, 95])
            out["insight"] = f"Mediana {fmt_value(med, fk)}; 90% dos registros entre {fmt_value(p5, fk)} e {fmt_value(p95, fk)} (n = {len(x)})."
        elif v["type"] == "scatter":
            rows = planner.raw_values(v["fact"], [f"f.{v['x']}", f"f.{v['y']}"], filters, not_null=[v["x"], v["y"]], limit=3000)
            cx, cy = planner.cols[(v["fact"], v["x"])], planner.cols[(v["fact"], v["y"])]
            out["data"] = [[_f(r[0]), _f(r[1])] for r in rows]
            out["x_label"], out["y_label"] = cx["name"], cy["name"]
            if len(rows) >= 3:
                rho = spearman(np.array([float(r[0]) for r in rows]), np.array([float(r[1]) for r in rows]))
                out["insight"] = f"Correlação de Spearman ρ = {rho:.2f} (n = {len(rows)}).".replace("0.", "0,").replace("-0,", "−0,")
        elif v["type"] in ("target", "target_time"):
            gm = metrics[v["goal_metric"]]
            bad = _unreachable(planner, v["goal_fact"], filters) + _unreachable(planner, v["fact"], filters)
            if bad:
                return dict(out, error=f"o filtro em {', '.join(sorted(set(bad)))} não existe nos dois lados (realizado e meta); "
                                       f"comparar assim daria um número errado")
            window = common_window(planner, spec, v["fact"], v["goal_fact"])
            if window.get("disjoint"):
                return dict(out, error="realizado e meta não têm período em comum")
            fl = _scoped(filters, v.get("scope"))      # só os recortes que têm meta (ex.: canais)
            if v["type"] == "target":
                ra, _ = planner.aggregate(m, [v["dim"]], fl, exclude_ref=v["dim"], extra_where=window.get(v["fact"]))
                rb, _ = planner.aggregate(gm, [v["dim"]], fl, exclude_ref=v["dim"], extra_where=window.get(v["goal_fact"]))
                keys = []
                da, db = {}, {}
                for r in ra:
                    da[r[0]] = r[1]
                    keys.append(r[0])
                for r in rb:
                    db[r[0]] = r[1]
                    if r[0] not in da:
                        keys.append(r[0])
                out["dim"] = v["dim"]
            else:
                ta = {"table": v["fact"], "col": spec["time_cols"][v["fact"]]["col"], "grain": "month"}
                tb = {"table": v["goal_fact"], "col": spec["time_cols"][v["goal_fact"]]["col"], "grain": "month"}
                ra, _ = planner.aggregate(m, [ta], fl, order="key", extra_where=window.get(v["fact"]))
                rb, _ = planner.aggregate(gm, [tb], fl, order="key", extra_where=window.get(v["goal_fact"]))
                da = {fmt_period(r[0], "month"): r[1] for r in ra if r[0] is not None}
                db = {fmt_period(r[0], "month"): r[1] for r in rb if r[0] is not None}
                allk = sorted({r[0] for r in ra if r[0] is not None} | {r[0] for r in rb if r[0] is not None})
                keys = [fmt_period(k, "month") for k in allk]
            out["data"] = [{"x": k, "real": _f(da.get(k)), "goal": _f(db.get(k)),
                            "pct": (float(da[k]) / float(db[k])) if da.get(k) is not None and db.get(k) else None} for k in keys]
            out["format"] = m["format"]
            out["metric_label"] = m.get("short", m["label"])
            out["goal_label"] = gm["label"]
            tr = sum(float(da[k] or 0) for k in da if db.get(k) is not None)   # só o que tem meta entra no total
            tg = sum(float(x or 0) for x in db.values())
            notes = [f"Comparação no período comum: {window['label']}"] if window.get("label") else []
            notes += [_scope_note(v.get("scope"))] if v.get("scope") else []
            sem = [str(k) for k in keys if db.get(k) is None and da.get(k) and k not in EMPTY]
            notes += [f"Sem meta: {', '.join(sem[:6])}"] if sem else []
            if notes:
                out["note"] = " · ".join(notes)
            if tg:
                hit = sum(1 for d in out["data"] if d["pct"] is not None and d["pct"] >= 1)
                n_goal = sum(1 for d in out["data"] if d["goal"] is not None)   # só quem tem meta conta
                out["insight"] = f"Realizado {fmt_value(tr, m['format'])} de {fmt_value(tg, m['format'])} ({tr / tg:.0%} da meta); {hit} de {n_goal} batem a meta."
    except Exception as e:  # nunca derruba o dashboard inteiro
        return dict(out, error=f"Falha ao calcular: {e}")
    return out


def _scoped(filters: dict | None, scope: list | None) -> dict | None:
    if not scope:
        return filters
    fl = dict(filters or {})
    fl["dims"] = list(fl.get("dims") or []) + [{"ref": s["ref"], "values": s["values"]} for s in scope]
    return fl


def _scope_note(scope: list) -> str:
    return "; ".join(f"só {s['label']} com meta ({', '.join(s['excluded'][:4])} sem meta)" for s in scope)


def _target_scope(planner: Planner, f: str, mf: str, common: list) -> list:
    """Recorte comparável: valores das dimensões em comum que existem nos dois lados. Ex.: a meta tem 3 canais
    e as vendas têm 4 (Televendas sem meta) -> a comparação usa só os 3."""
    out = []
    for d in common:
        cnt = lambda fx: {"fact": fx, "kind": "count"}
        gv = {r[0] for r in planner.aggregate(cnt(mf), [d["ref"]])[0]} - set(EMPTY)
        rv = {r[0] for r in planner.aggregate(cnt(f), [d["ref"]])[0]} - set(EMPTY)
        extra = sorted(str(x) for x in rv - gv)
        if gv and extra:
            out.append({"ref": d["ref"], "values": sorted(str(x) for x in gv), "label": d["label"], "excluded": extra})
    return out


def metrics_count(spec, fact):
    return spec["metrics"].get(f"{fact}:count") or {"id": f"{fact}:count", "fact": fact, "kind": "count", "additive": True, "format": "int", "label": "Registros"}


def common_window(planner: Planner, spec: dict, fa: str, fb: str) -> dict:
    """Dois fatos com granularidades de tempo diferentes só se comparam no nível comum (mês) e no período comum."""
    tcs = spec["time_cols"]
    if fa not in tcs or fb not in tcs or not tcs[fa].get("min") or not tcs[fb].get("min"):
        return {}
    a_min, a_max = tcs[fa]["min"][:10], tcs[fa]["max"][:10]
    b_min, b_max = tcs[fb]["min"][:10], tcs[fb]["max"][:10]
    lo = max(a_min, b_min)[:7] + "-01"
    hi_d = min(a_max, b_max)
    y, mo = int(hi_d[:4]), int(hi_d[5:7])
    nxt = dt.date(y + (mo == 12), 1 if mo == 12 else mo + 1, 1).isoformat()
    if lo >= nxt:
        return {"disjoint": True}    # sem período em comum: comparar daria um número sem sentido
    out = {"label": f"{MONTH_LABELS[int(lo[5:7]) - 1]}/{lo[:4]} a {MONTH_LABELS[mo - 1]}/{y}"}
    for f in (fa, fb):
        c = tcs[f]["col"]
        out[f] = [(f"f.{c} >= CAST(? AS DATE) AND f.{c} < CAST(? AS DATE)", [lo, nxt])]
    return out


def _unreachable(planner: Planner, fact: str, filters: dict | None) -> list[str]:
    """Filtros de dimensões que o fato não alcança (ex.: Categoria para a aba de Metas)."""
    out = []
    for f in (filters or {}).get("dims", []):
        if f.get("values") and not planner.reachable(fact, f["ref"]["table"]):
            out.append(planner.cols[(f["ref"]["table"], f["ref"]["col"])]["name"])
    return out


def render_kpi(planner: Planner, spec: dict, k: dict, filters: dict) -> dict:
    out = {"label": k["label"]}
    try:
        if k["metric"] == "target":
            v = k["target"]
            m, gm = spec["metrics"][v["metric"]], spec["metrics"][v["goal_metric"]]
            bad = _unreachable(planner, v["goal_fact"], filters)
            if bad:
                out.update(value=None, format="percent", sub=f"Meta não tem {', '.join(bad)}: comparação oculta")
                return out
            window = common_window(planner, spec, v["fact"], v["goal_fact"])
            if window.get("disjoint"):
                out.update(value=None, format="percent", sub="Realizado e meta não têm período em comum")
                return out
            fl = _scoped(filters, v.get("scope"))
            r = planner.total(m, fl, extra_where=window.get(v["fact"]))
            g = planner.total(gm, fl, extra_where=window.get(v["goal_fact"]))
            out["value"] = (float(r) / float(g)) if r is not None and g else None
            out["format"] = "percent"
            out["sub"] = f"{fmt_value(r, m['format'])} de {fmt_value(g, m['format'])}" + (
                f" ({window['label']}" + (f"; {_scope_note(v['scope'])}" if v.get("scope") else "") + ")" if window.get("label") else "")
            return out
        m = spec["metrics"][k["metric"]]
        out["value"] = _f(planner.total(m, filters))
        out["format"] = m["format"]
        f = m["fact"]
        tc = spec["time_cols"].get(f)
        if tc and tc.get("min") and tc["grain"] in ("day", "week", "month", "quarter", "year"):
            g = "month" if tc["grain"] in ("day", "week") else tc["grain"]
            rows, _ = planner.aggregate(m, [{"table": f, "col": tc["col"], "grain": g}], filters, order="key")
            rows = [r for r in rows if r[0] is not None]
            if len(rows) >= 2:
                cur, prev = rows[-1], rows[-2]
                out["period"] = fmt_period(cur[0], g)
                out["period_value"] = _f(cur[1])
                if prev[1]:
                    out["delta"] = (float(cur[1] or 0) - float(prev[1])) / abs(float(prev[1]))
                out["prev_label"] = fmt_period(prev[0], g)
    except Exception as e:
        out["error"] = str(e)
    return out


def _f(v):
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return v
    return None if x != x else x
