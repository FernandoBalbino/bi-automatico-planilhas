"""Semantic Engine sem IA: papel analítico de cada coluna por validadores, dicionário,
perfil e testes de derivação. Cada decisão carrega a lista de evidências."""
from __future__ import annotations

import itertools
import re

import numpy as np

from .normalizer import Column, Table
from .validators import detect_semantic, semantic_label
from .values import canon
from .vocab import (CONCEPTS, FLAG_PAIRS, ID_HINTS, MEASURE_ADD, MEASURE_NONADD, MEASURE_SEMI, NOT_MEASURE,
                    TIME_HINTS, strip_accents, tokens)

MEASURE_ROLES = ("medida_aditiva", "medida_semiaditiva", "medida_nao_aditiva")
ORDINAL = re.compile(r"^\s*\d{1,3}\s?[ºª°]\.?\s*$")
ROLE_LABELS = {
    "identificador": "Identificador",
    "atributo": "Atributo",
    "tempo": "Tempo",
    "medida_aditiva": "Medida aditiva",
    "medida_semiaditiva": "Medida semiaditiva",
    "medida_nao_aditiva": "Medida não aditiva",
    "flag": "Indicador (sim/não)",
    "texto_livre": "Texto livre",
}


def _sem(role, conf, ev, **kw):
    d = {"role": role, "confidence": round(conf, 2), "evidence": ev, "semantic": None, "semantic_label": None,
         "agg": None, "derivation": None, "time_grain": None}
    d.update(kw)
    if role == "medida_aditiva":
        d["agg"] = d.get("agg") or "sum"
    elif role == "medida_semiaditiva":
        d["agg"] = "last"
    elif role == "medida_nao_aditiva":
        d["agg"] = d.get("agg") or "avg"
    return d


_ROWNUM_NAME = re.compile(r"^(#|n|no|n[o.]?\s?de\s?ordem|num|item|itens|ordem|seq|sequencia|linha|contador|cont)$")


def _row_number(col: Column, prof: dict) -> bool:
    """"#", "Nº", "Item", "Ordem" com 1, 2, 3… (às vezes recomeçando a cada grupo): é a numeração das linhas.
    Sem cabeçalho ("Coluna A"), só quando os valores são exatamente 1, 2, 3… na ordem."""
    if col.dtype != "int":
        return False
    xs = [v for v in col.values if v is not None]
    if len(xs) < 3 or min(xs) < 0 or max(xs) > len(col.values) + 5:
        return False
    raw = strip_accents(col.name).lower().replace("º", "o").replace("°", "o").strip(" .:")
    raw = re.sub(r"\s+", " ", raw)
    if re.fullmatch(r"coluna [a-z]{1,3}", raw):
        return xs == list(range(1, len(xs) + 1))
    if not _ROWNUM_NAME.match(raw):
        return False
    steps = sum(1 for a, b in zip(xs, xs[1:]) if b == a + 1 or b in (0, 1))
    return steps >= 0.8 * (len(xs) - 1)


def classify_column(col: Column, prof: dict, table: Table) -> dict:
    tk = set(tokens(col.name))
    nn = prof["n"] - prof["nulls"]
    is_num = col.dtype in ("int", "float")
    ev: list[str] = []

    if col.dtype in ("date", "datetime"):
        g = col.grain or "day"
        lbl = {"day": "dia", "datetime": "data e hora", "month": "mês", "quarter": "trimestre", "year": "ano"}.get(g, g)
        ev.append(f"Valores são datas (nível {lbl})")
        if col.flags.get("invalid"):
            ev.append(f"{col.flags['invalid']} valor(es) não reconhecidos como data viraram nulo")
        return _sem("tempo", 0.97, ev, time_grain=g)
    if col.flags.get("period_label"):
        return _sem("tempo", 0.8, ["Rótulos de período (sem ano) vindos de cabeçalho"], time_grain="label")
    if nn == 0:
        return _sem("atributo", 0.3, ["Coluna sem valores"])
    if _row_number(col, prof):
        return _sem("identificador", 0.9, ["Numeração das linhas (#, item, ordem): não é chave, medida nem categoria"],
                    row_number=True)

    strs = [canon(v) for v in col.values if v is not None]
    sem, rate, srole = detect_semantic(strs, is_num)
    if sem and is_num and sem not in ("cpf", "cnpj", "cpf_cnpj", "nfe"):
        sem = None
    if sem == "placa" and not tk & {"placa", "veiculo", "carro", "frota"}:
        sem = None      # "SKU-1001" tem formato de placa, mas é código

    # flag
    if prof["distinct"] <= 2 and nn >= 2:
        dn = {strip_accents(s).lower().strip() for s in strs[:20000]}
        if any(dn <= pair for pair in FLAG_PAIRS) and not (tk & MEASURE_ADD and is_num and dn != {"0", "1"}):
            return _sem("flag", 0.9, [f"Só dois valores ({', '.join(sorted(dn))})"])

    if sem == "mes":
        return _sem("tempo", 0.85, [f"{rate:.0%} dos valores são nomes de mês"], semantic="mes", semantic_label="nome de mês", time_grain="label")
    if sem:
        lbl = semantic_label(sem)
        ev.append(f"{rate:.0%} dos valores passam no validador de {lbl}")
        return _sem(srole, 0.97, ev, semantic=sem, semantic_label=lbl)

    if is_num and col.dtype == "int":
        mn, mx = prof.get("min", 0), prof.get("max", 0)
        if "ano" in tk and 1900 <= mn and mx <= 2100:
            return _sem("tempo", 0.9, ["Nome indica ano e valores entre 1900 e 2100"], time_grain="year_num")
        if "mes" in tk and 1 <= mn and mx <= 12:
            return _sem("tempo", 0.85, ["Nome indica mês e valores entre 1 e 12"], time_grain="month_num")

    if not is_num:
        if len(strs) >= 3 and sum(1 for s in strs if ORDINAL.match(s)) >= 0.95 * len(strs):
            # "1ª", "2ª", "3º": posição numa sequência (a 2ª creche do município), como a coluna "#"
            return _sem("identificador", 0.8, ["Ordinais (1ª, 2ª, 3ª…): número de sequência, não entidade nem categoria"],
                        semantic="ordinal", semantic_label="ordinal")
        avg_len = prof.get("avg_len", 0)
        if avg_len > 40 and prof["uniqueness"] > 0.6:
            return _sem("texto_livre", 0.85, [f"Textos longos (média de {avg_len:.0f} caracteres) e quase todos diferentes"])
        if tk & ID_HINTS and not (tk & (MEASURE_ADD | MEASURE_NONADD)):
            ev.append("Nome indica código/identificador")
            return _sem("identificador", 0.85, ev)
        sig_share = prof["signatures"][0][1] if prof.get("signatures") else 0
        if prof["uniqueness"] >= 0.98 and prof.get("has_digit", 0) >= 0.9 and prof.get("has_space", 1) <= 0.05 and sig_share >= 0.8:
            ev.append(f"Valores únicos com formato fixo ({prof['signatures'][0][0]})")
            return _sem("identificador", 0.8, ev)
        if prof.get("leading_zeros", 0) > 0 or col.flags.get("leading_zeros"):
            ev.append("Zeros à esquerda: é código, não número")
            return _sem("identificador", 0.8, ev)
        if prof.get("has_digit", 0) >= 0.95 and prof.get("has_space", 1) <= 0.05 and sig_share >= 0.9 and prof["distinct"] >= 5:
            ev.append(f"Códigos com formato fixo ({prof['signatures'][0][0]})")
            return _sem("identificador", 0.65, ev)
        ev.append("Texto curto com valores repetidos: categoria")
        return _sem("atributo", 0.75, ev)

    # ----- numéricas
    if tk & NOT_MEASURE:
        return _sem("atributo", 0.7, ["Nome indica coordenada/telefone/CEP: nunca somar"])
    # palavras cruas (plural preservado: "Unidades", "Itens") também valem como dica de medida
    tk = tk | set(re.findall(r"[a-z]+", strip_accents(col.name.lower())))
    measure_tk = tk & (MEASURE_ADD | MEASURE_NONADD | MEASURE_SEMI)
    id_hint = bool(tk & ID_HINTS) or ("numero" in tk and not measure_tk and "item" not in tk)
    entity_hint = bool({CONCEPTS.get(t) for t in tk} & set(CONCEPTS.values())) and col.dtype == "int"
    if id_hint and not measure_tk:
        return _sem("identificador", 0.85, ["Nome indica código/identificador: nunca somar, só contar distintos"])
    if col.flags.get("percent") or tk & {"percentual", "taxa"}:
        return _sem("medida_nao_aditiva", 0.85, ["Percentual/taxa: recalcular, nunca somar"])
    if tk & MEASURE_SEMI:
        return _sem("medida_semiaditiva", 0.8, ["Nome indica saldo/estoque: soma no tempo é proibida (usa o último valor)"])
    if "total" in tk or "quantidade" in tk or "valor" in tk and not tk & MEASURE_NONADD:
        if col.dtype == "float" and prof.get("in_0_1") and "valor" not in tk and "quantidade" not in tk and "total" not in tk:
            return _sem("medida_nao_aditiva", 0.6, ["Valores entre 0 e 1 parecem proporção"])
        return _sem("medida_aditiva", 0.85, ["Nome indica valor/quantidade/total"])
    if tk & MEASURE_NONADD:
        return _sem("medida_nao_aditiva", 0.8, ["Nome indica preço/média/taxa: não somar"])
    if tk & MEASURE_ADD:
        if col.dtype == "float" and prof.get("in_0_1"):
            return _sem("medida_nao_aditiva", 0.6, ["Valores entre 0 e 1 parecem proporção"])
        return _sem("medida_aditiva", 0.8, ["Nome indica medida somável"])
    if entity_hint:
        return _sem("identificador", 0.75, ["Nome é uma entidade e os valores são inteiros: código de referência"])
    if col.dtype == "int":
        if prof.get("sequential"):
            return _sem("identificador", 0.75, ["Inteiros únicos em sequência: identificador"])
        seq = [v for v in col.values if v is not None]
        steps = sum(1 for a, b in zip(seq, seq[1:]) if b in (a + 1, 1))
        inc = sum(1 for a, b in zip(seq, seq[1:]) if b == a + 1)       # coluna só de 1s não é numeração
        if len(seq) >= 5 and seq[0] <= 1 and steps >= 0.9 * (len(seq) - 1) and inc >= 0.5 * (len(seq) - 1):
            return _sem("identificador", 0.75, ["Numeração de linhas (1, 2, 3… recomeçando por grupo): nunca somar"])
        fl = prof.get("fixed_len")
        if fl and fl >= 4 and prof.get("min", 0) >= 1000 and prof["uniqueness"] < 0.98 and prof["distinct"] >= 5:
            return _sem("identificador", 0.6, [f"Inteiros de {fl} dígitos repetidos: parecem código"])
        if fl and fl >= 5 and prof["uniqueness"] >= 0.98:
            return _sem("identificador", 0.65, [f"Inteiros únicos de {fl} dígitos: parecem código"])
        mn, mx = prof.get("min", 0), prof.get("max", 0)
        if 1990 <= mn and mx <= 2100 and prof["distinct"] <= 30:
            return _sem("tempo", 0.6, ["Inteiros entre 1990 e 2100: parecem anos"], time_grain="year_num")
    if col.dtype == "float" and prof.get("in_0_1"):
        return _sem("medida_nao_aditiva", 0.55, ["Valores entre 0 e 1 parecem proporção"])
    return _sem("medida_aditiva", 0.55, ["Numérica sem dica de nome: tratada como medida aditiva"])


def find_derivations(table: Table, sems: dict) -> list[dict]:
    """Testa total ≈ a × b em >= 90% das linhas. Confirma preço como não aditivo e registra a razão."""
    cols = [c for c in table.columns if c.dtype in ("int", "float") and sems[c.id]["role"] in MEASURE_ROLES][:12]
    if len(cols) < 3 or table.n_rows < 5:
        return []
    arr = {}
    for c in cols:
        arr[c.id] = np.array([np.nan if v is None else float(v) for v in c.values])
    found = []
    used_total = set()
    for a in cols:
        for b, c in itertools.combinations([x for x in cols if x.id != a.id], 2):
            A, B, C = arr[a.id], arr[b.id], arr[c.id]
            mask = ~(np.isnan(A) | np.isnan(B) | np.isnan(C)) & (A != 0)
            n = int(mask.sum())
            if n < 5:
                continue
            ok = np.abs(A[mask] - B[mask] * C[mask]) <= np.maximum(0.01 * np.abs(A[mask]), 0.011)
            share = float(ok.mean())
            if share >= 0.9 and a.id not in used_total:
                tb, tc = set(tokens(b.name)), set(tokens(c.name))
                def rate_score(x, tx):
                    s = 0
                    if tx & {"preco", "unitario", "taxa", "media", "tarifa", "custo"}:
                        s += 2
                    if "percentual" in tx or x.flags.get("percent"):   # "% = pago ÷ obra": o % é a taxa
                        s += 3
                    if x.dtype == "float":
                        s += 1
                    return s
                if rate_score(b, tb) >= rate_score(c, tc):
                    rate, qty = b, c
                else:
                    rate, qty = c, b
                found.append({"total": a.id, "qty": qty.id, "rate": rate.id, "share": share, "n": n})
                used_total.add(a.id)
    for d in found:
        a, q, r = table.col(d["total"]), table.col(d["qty"]), table.col(d["rate"])
        txt = f"{a.name} ≈ {q.name} × {r.name} em {d['share']:.0%} das linhas"
        sems[r.id] = _sem("medida_nao_aditiva", 0.95, sems[r.id]["evidence"] + [txt + ": recalculado como razão de somas"],
                          agg="ratio", derivation={"num": a.id, "den": q.id})
        if sems[a.id]["role"] != "medida_aditiva":
            sems[a.id] = _sem("medida_aditiva", 0.9, sems[a.id]["evidence"] + [txt])
        else:
            sems[a.id]["evidence"].append(txt)
        if sems[q.id]["role"] != "medida_aditiva":
            sems[q.id] = _sem("medida_aditiva", 0.85, sems[q.id]["evidence"] + [txt])
    return found


def find_repeated(table: Table, sems: dict, profiles: dict):
    """Medida que se repete em todas as linhas de um mesmo identificador (ex.: "parcelas = 6" nas 6 linhas de
    parcela do pedido) somaria em dobro: marca para somar uma vez por identificador. Exige constância em ~todos
    os grupos E (valor = tamanho do grupo OU nome da medida citando o grupo), para não pegar coincidência."""
    ids = [c for c in table.columns if sems[c.id]["role"] == "identificador"
           and 3 <= profiles[c.id]["distinct"] and profiles[c.id]["uniqueness"] < 0.98]
    for m in table.columns:
        if sems[m.id]["role"] != "medida_aditiva" or m.dtype not in ("int", "float"):
            continue
        for idc in sorted(ids, key=lambda c: profiles[c.id]["distinct"]):
            groups: dict = {}
            for k, v in zip(idc.values, m.values):
                if k is not None:
                    groups.setdefault(k, []).append(v)
            multi = [vs for vs in groups.values() if len(vs) > 1]
            if len(multi) < 3:
                continue
            if sum(1 for vs in multi if len({v for v in vs if v is not None}) <= 1) < 0.98 * len(multi):
                continue
            size_match = sum(1 for vs in multi if vs[0] == len(vs)) >= 0.9 * len(multi)
            named = (set(tokens(m.name)) & set(tokens(idc.name))) - {"id", "codigo", "numero"}
            if size_match or named:
                sems[m.id]["repeat_key"] = idc.id
                sems[m.id]["evidence"].append(f"Repete o mesmo valor em todas as linhas de cada {idc.name}: soma uma vez por {idc.name}")
                break


def classify_table(table: Table, profiles: dict) -> tuple[dict, list]:
    sems = {c.id: classify_column(c, profiles[c.id], table) for c in table.columns}
    derivs = find_derivations(table, sems)
    find_repeated(table, sems, profiles)
    return sems, derivs
