"""Fluxo de um upload: parse -> normalização -> perfil -> papéis -> granularidade ->
relações -> modelo semântico -> dashboard. Cada dataset vira uma pasta em data/<id>/."""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import duckdb
import polars as pl

from .engine.dashboard import build_dashboard
from .engine.grain import detect_grain, functional_dependencies, preliminary_type
from .engine.normalizer import Column, Table, normalize
from .engine.planner import Planner
from .engine.profiler import profile_table
from .engine.reader import read_files
from .engine.relationships import (cross_validate, find_relationships, fmt_num, fmt_pct, key_value,
                                   resolve_global, synthesize_conformed)
from .engine.semantic import MEASURE_ROLES, ROLE_LABELS, classify_table

ENGINE_VERSION = "0.1.0-sem-ia"
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)

_cons: dict[str, duckdb.DuckDBPyConnection] = {}
_lock = threading.Lock()
_ID_RE = re.compile(r"[a-f0-9]{10}")


def dataset_dir(did: str) -> Path:
    """Único caminho para chegar à pasta de um dataset: id estrito e pasta garantidamente dentro de data/."""
    if not isinstance(did, str) or not _ID_RE.fullmatch(did):
        raise FileNotFoundError(did)
    p = (DATA_DIR / did).resolve()
    if p.parent != DATA_DIR.resolve():
        raise FileNotFoundError(did)
    return p


# ------------------------------------------------------------------ helpers
def _pl_series(c: Column) -> pl.Series:
    if c.dtype == "int":
        return pl.Series(c.id, c.values, dtype=pl.Int64)
    if c.dtype == "float":
        return pl.Series(c.id, c.values, dtype=pl.Float64)
    if c.dtype == "date":
        return pl.Series(c.id, [v.date() if isinstance(v, dt.datetime) else v for v in c.values], dtype=pl.Date)
    if c.dtype == "datetime":
        return pl.Series(c.id, c.values, dtype=pl.Datetime("us"))
    return pl.Series(c.id, c.values, dtype=pl.Utf8)


def _final_types(ptypes: dict, rels: list, sems: dict) -> dict:
    one = {r["to_table"] for r in rels if r["status"] == "aceita" and r.get("active")}
    nside = {r["from_table"] for r in rels if r["status"] == "aceita" and r.get("active")}
    out = {}
    for tid, pt in ptypes.items():
        roles = {s["role"] for s in sems[tid].values()}
        if tid in one:
            if "medida_aditiva" in roles and "tempo" in roles and tid in nside:
                out[tid] = "cabecalho"
            else:
                out[tid] = "dimensao"
        else:
            out[tid] = pt if pt != "dimensao" or tid not in nside else ("fato" if roles & set(MEASURE_ROLES) else "lista")
    return out


TYPE_LABELS = {"fato": "Fato (eventos)", "dimensao": "Dimensão (entidades)", "cabecalho": "Cabeçalho de fato",
               "metas": "Metas / orçamento", "snapshot": "Snapshot (saldos)", "lista": "Lista / cadastro"}


def _trim_profile(p: dict) -> dict:
    q = dict(p)
    q["top"] = q.get("top", [])[:6]
    return q


def _synthetic_sem():
    return {"c0": {"role": "atributo", "confidence": 0.9, "evidence": ["Dimensão sintetizada a partir de dois fatos"],
                   "semantic": None, "semantic_label": None, "agg": None, "derivation": None, "time_grain": None}}


# ------------------------------------------------------------------ processamento
def process(src_path, original_name: str | None = None, only: set[tuple[int, str]] | None = None) -> str:
    """src_path: caminho de um arquivo, ou lista de (caminho, nome original) para vários arquivos.
    only: abas escolhidas pelo usuário, como {(índice do arquivo, nome da aba)}; "" = o CSV inteiro."""
    t0 = time.time()
    did = uuid.uuid4().hex[:10]
    ddir = DATA_DIR / did
    ddir.mkdir(parents=True)
    items = src_path if isinstance(src_path, list) else [(src_path, original_name or Path(src_path).name)]
    stored_items = []
    try:
        for i, (p, orig) in enumerate(items):
            ext = Path(orig).suffix.lower() or Path(p).suffix.lower()
            stored = ddir / f"original_{i}{ext}"
            shutil.copyfile(p, stored)
            stored_items.append((str(stored), orig))
    except Exception:
        shutil.rmtree(ddir, ignore_errors=True)   # cópia falhou: não deixa pasta vazia em data/
        raise
    original_name = items[0][1] if len(items) == 1 else f"{items[0][1]} + {len(items) - 1} arquivo(s)"
    picked = sorted(n for _, n in only or () if n)
    if len(items) == 1 and len(picked) == 1:
        original_name = f"{original_name} — {picked[0]}"   # "OBRAS 2026.xlsx — CONVÊNIOS"
    timings = {}
    try:
        sheets, declared = read_files(stored_items, only)
        timings["leitura"] = time.time() - t0
        tables, notes = normalize(sheets, original_name)
        if not tables:
            raise ValueError("Nenhuma tabela com dados foi encontrada no arquivo.")
        timings["normalizacao"] = time.time() - t0
        profiles = {t.id: profile_table(t) for t in tables}
        sems, derivs = {}, {}
        for t in tables:
            sems[t.id], derivs[t.id] = classify_table(t, profiles[t.id])
        grains = {t.id: detect_grain(t, profiles[t.id], sems[t.id]) for t in tables}
        fds = {t.id: functional_dependencies(t, profiles[t.id], sems[t.id]) for t in tables}
        ptypes = {t.id: preliminary_type(t, profiles[t.id], sems[t.id], grains[t.id]) for t in tables}
        timings["perfil_papeis_grao"] = time.time() - t0
        cands = find_relationships(tables, profiles, sems, ptypes, declared)
        cross_validate(tables, cands, sems, derivs)
        tbid = {t.id: t for t in tables}
        rels = resolve_global(cands, ptypes, tbid)

        def make_table(name, colname, values):
            tid = f"t{len(tables)}"
            return Table(tid, name, "(sintetizada)", "", [Column("c0", colname, "text", values)], len(values),
                         lineage={"sheet": "(sintetizada)", "range": "", "preamble": [], "removed_rows": [],
                                  "transformations": ["Dimensão sintetizada com os valores distintos de dois fatos"]})

        synth = synthesize_conformed(tables, sems, profiles, rels, ptypes, make_table)
        synth_ids = set()
        for (t, fa, a, fb, b, n_inter, jacc) in synth:
            synth_ids.add(t.id)
            profiles[t.id] = profile_table(t)
            sems[t.id] = _synthetic_sem()
            grains[t.id] = detect_grain(t, profiles[t.id], sems[t.id])
            fds[t.id] = []
            derivs[t.id] = []
            ptypes[t.id] = "dimensao"
            tbid[t.id] = t
            for (ft, fc) in ((fa, a), (fb, b)):
                pn = profiles[ft.id][fc.id]
                cands.append({
                    "from_table": ft.id, "from_col": fc.id, "to_table": t.id, "to_col": "c0",
                    "from_label": f"{ft.name}.{fc.name}", "to_label": f"{t.name}.{fc.name}", "p": 0.95,
                    "evidence": {"containment": 1.0, "coverage": 1.0, "uniqueness_1": 1.0, "uniqueness_1_norm": 1.0,
                                 "usage": pn["distinct"] / max(1, t.n_rows), "surprise": None, "randomness_p": None,
                                 "specificity": None, "format": None, "format_raw": 1.0, "semantic": 0, "name": None,
                                 "direction": 1.0, "declared": 0, "level": 1, "level_name": "espaços, maiúsculas e acentos",
                                 "n_distinct_n": pn["distinct"], "n_distinct_1": t.n_rows, "n_shared": n_inter,
                                 "orphan_rows": 0, "rows_n": pn["n"] - pn["nulls"], "range": None},
                    "eliminated": None, "declared_kind": None, "one_to_one": False, "name_key_alert": False,
                    "clumped": False, "synthetic": True,
                    "synthetic_note": f"Dimensão sintetizada: {fa.name}.{a.name} e {fb.name}.{b.name} compartilham "
                                      f"{n_inter} valores (Jaccard {jacc:.2f}). Fato nunca liga direto em fato.".replace(".", ",", 0),
                })
        if synth:
            rels = resolve_global(cands, ptypes, tbid)
        for i, c in enumerate(cands):
            c["key"] = f"__k{i}"
        for r, c in zip(rels, cands):
            r["key"] = c["key"]
            if c.get("synthetic"):
                r["notes"].insert(0, c["synthetic_note"])
        timings["relacoes"] = time.time() - t0
        types = _final_types(ptypes, rels, sems)

        # ---------- Parquet + colunas de junção normalizadas
        keyed = [(c, r) for c, r in zip(cands, rels) if r["status"] in ("aceita", "sugerida")]
        for t in tables:
            series = [_pl_series(c) for c in t.columns]
            series.append(pl.Series("_rid", list(range(t.n_rows)), dtype=pl.Int64))
            for k in sorted({s["repeat_key"] for s in sems.get(t.id, {}).values() if s.get("repeat_key")}):
                seen, first = set(), []          # 1ª linha de cada grupo: valor repetido soma uma vez
                for v in t.col(k).values:
                    first.append(v is None or v not in seen)
                    seen.add(v)
                series.append(pl.Series(f"_first_{k}", first, dtype=pl.Boolean))
            for c, r in keyed:
                lvl = c["evidence"]["level"]
                if c["from_table"] == t.id:
                    col = t.col(c["from_col"])
                    series.append(pl.Series(c["key"], [key_value(v, col.dtype, lvl) for v in col.values], dtype=pl.Utf8))
                elif c["to_table"] == t.id:
                    col = t.col(c["to_col"])
                    series.append(pl.Series(c["key"], [key_value(v, col.dtype, lvl) for v in col.values], dtype=pl.Utf8))
            pl.DataFrame(series).write_parquet(ddir / f"{t.id}.parquet")
        timings["parquet"] = time.time() - t0

        # ---------- modelo semântico
        mtables = []
        for t in tables:
            lin = {k: v for k, v in t.lineage.items() if k not in ("row_numbers",)}
            cols = []
            for c in t.columns:
                s = sems[t.id][c.id]
                cols.append({"id": c.id, "name": c.name, "dtype": c.dtype, "grain": c.grain, "flags": c.flags,
                             "profile": _trim_profile(profiles[t.id][c.id]), **s,
                             "role_label": ROLE_LABELS.get(s["role"], s["role"])})
            mtables.append({
                "id": t.id, "name": t.name, "sheet": t.sheet, "range": t.range, "n_rows": t.n_rows,
                "type": types[t.id], "type_label": TYPE_LABELS.get(types[t.id], types[t.id]), "ptype": ptypes[t.id],
                "grain": grains[t.id], "fds": fds[t.id], "derivations": derivs[t.id], "lineage": lin,
                "columns": cols, "synthetic": t.id in synth_ids,
            })
        model = {
            "id": did, "file_name": original_name, "created": dt.datetime.now().isoformat(timespec="seconds"),
            "engine_version": ENGINE_VERSION, "tables": mtables, "candidates": cands, "relationships": rels,
            "notes": notes, "declared": [d.__dict__ for d in declared],
        }
        _finish(ddir, model)
        timings["total"] = time.time() - t0
        model["timings"] = {k: round(v, 2) for k, v in timings.items()}
        _save(ddir / "model.json", model)
        return did
    except Exception:
        shutil.rmtree(ddir, ignore_errors=True)
        raise


def _finish(ddir: Path, model: dict):
    """(Re)calcula tipos, dashboard e qualidade a partir do modelo salvo."""
    con = open_con(model["id"], fresh=True, model=model)
    planner = Planner(model, con)
    dash = build_dashboard(model, planner)
    model["main_time"] = dash["main_time"]
    _save(ddir / "dashboard.json", dash)
    _save(ddir / "quality.json", build_quality(model, dash))
    _save(ddir / "model.json", model)


def _save(path: Path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, default=str)


def load(did: str, name: str):
    if name not in ("model", "dashboard", "quality"):
        raise FileNotFoundError(name)
    p = dataset_dir(did) / f"{name}.json"
    if not p.exists():
        raise FileNotFoundError(did)
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def open_con(did: str, fresh: bool = False, model: dict | None = None):
    with _lock:
        if not fresh and did in _cons:
            return _cons[did]
        ddir = dataset_dir(did)
        if model is None:
            model = load(did, "model")
        con = duckdb.connect(":memory:")
        con.execute("SET threads TO 2")
        con.execute("SET memory_limit = '1GB'")
        for t in model["tables"]:
            if not re.fullmatch(r"t\d+", t["id"]):
                raise ValueError("id de tabela inválido no modelo")
            path = str((ddir / f"{t['id']}.parquet")).replace("\\", "/").replace("'", "''")
            con.execute(f"CREATE TABLE {t['id']} AS SELECT * FROM read_parquet('{path}')")
        # sandbox: depois de carregar, nada de acesso externo
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
        old = _cons.pop(did, None)
        _cons[did] = con
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        return con


def refresh(did: str):
    """Recalcula dashboard e qualidade de um dataset salvo (ex.: enviado antes de uma versão nova do motor)."""
    _finish(dataset_dir(did), load(did, "model"))


def get_planner(did: str):
    model = load(did, "model")
    return model, Planner(model, open_con(did))


def set_relationship(did: str, rid: str, action: str):
    """Confirmar / rejeitar uma relação: vira regra do usuário e o modelo é recalculado."""
    model = load(did, "model")
    rel = next((r for r in model["relationships"] if r["id"] == rid), None)
    if rel is None:
        raise KeyError(rid)
    idx = int(rid[1:])
    cand = model["candidates"][idx]
    if action == "confirmar":
        if rel["status"] == "rejeitada" and rel.get("eliminated"):
            raise ValueError("Esta relação foi eliminada por um teste eliminatório e não pode ser confirmada.")
        if not rel.get("key") or rel["status"] not in ("sugerida", "aceita"):
            raise ValueError("Só relações sugeridas podem ser confirmadas.")
        cand["user"] = "confirmada"
    elif action == "rejeitar":
        cand["user"] = "rejeitada"
    else:
        cand["user"] = None
    tb = {t["id"]: _TMeta(t) for t in model["tables"]}
    ptypes = {t["id"]: t["ptype"] for t in model["tables"]}
    rels = resolve_global(model["candidates"], ptypes, tb)
    for r, c in zip(rels, model["candidates"]):
        r["key"] = c["key"]
        if c.get("synthetic"):
            r["notes"].insert(0, c["synthetic_note"])
    # só relações que já têm coluna de junção gravada podem ficar ativas
    for r, old in zip(rels, model["relationships"]):
        if r["status"] == "aceita" and old["status"] not in ("aceita", "sugerida"):
            r["status"], r["active"] = "rejeitada", False
    model["relationships"] = rels
    sems = {t["id"]: {c["id"]: c for c in t["columns"]} for t in model["tables"]}
    types = _final_types(ptypes, rels, sems)
    for t in model["tables"]:
        t["type"] = types[t["id"]]
        t["type_label"] = TYPE_LABELS.get(t["type"], t["type"])
    _finish(dataset_dir(did), model)
    return model


class _TMeta:
    def __init__(self, t):
        self.name = t["name"]
        self.n_rows = t["n_rows"]
        self._cols = {c["id"]: SimpleNamespace(name=c["name"]) for c in t["columns"]}

    def col(self, cid):
        return self._cols[cid]


def list_datasets():
    out = []
    for d in sorted(DATA_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        mp = d / "model.json"
        if not mp.exists() or (d / EXAMPLE_MARK).exists():   # o exemplo da vitrine não entra na lista
            continue
        try:
            with open(mp, encoding="utf-8") as f:
                m = json.load(f)
            out.append({"id": m["id"], "file_name": m["file_name"], "created": m["created"],
                        "tables": len(m["tables"]),
                        "relationships": sum(1 for r in m["relationships"] if r["status"] == "aceita")})
        except Exception:
            continue
    return out[:30]


EXAMPLE_MARK = "exemplo.json"
_example_lock = threading.Lock()


def example_dataset(src: Path) -> str:
    """Dataset da página de exemplo, gerado a partir de uma planilha fictícia de samples/.
    É refeito quando a planilha ou o código do motor mudam; só existe um por vez."""
    engine_dir = Path(__file__).resolve().parent / "engine"
    stamp = {"engine": ENGINE_VERSION, "source": src.name, "mtime": int(src.stat().st_mtime),
             "code": int(max(f.stat().st_mtime for f in engine_dir.glob("*.py")))}
    with _example_lock:
        keep = None
        for d in DATA_DIR.iterdir():
            mark = d / EXAMPLE_MARK
            if not mark.exists():
                continue
            try:
                ok = json.loads(mark.read_text(encoding="utf-8")) == stamp and (d / "model.json").exists()
            except (OSError, ValueError):
                ok = False
            if ok and keep is None:
                keep = d.name
            else:
                delete_dataset(d.name)
        if keep:
            return keep
        did = process(str(src), src.name)
        (dataset_dir(did) / EXAMPLE_MARK).write_text(json.dumps(stamp), encoding="utf-8")
        return did


def delete_dataset(did: str):
    ddir = dataset_dir(did)          # levanta erro para qualquer id fora do padrão (ex.: "..")
    with _lock:
        con = _cons.pop(did, None)
        if con is not None:
            con.close()
    if (ddir / "model.json").exists():
        shutil.rmtree(ddir, ignore_errors=True)


# ------------------------------------------------------------------ relatório de qualidade
def _br(x) -> str:
    x = float(x)
    s = f"{x:,.0f}" if x.is_integer() else f"{x:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _scope_text(c: dict) -> str:
    if c.get("formula"):
        return f"do intervalo da fórmula ={c['formula']}"
    if c.get("filter"):
        return f"com {c['filter']}"
    if c.get("section"):
        return f"da seção {c['section']}"
    return "do grupo acima" if c["scope"] == "grupo" else "acima"


def _check_text(c: dict) -> str:
    """Conferência de um total declarado na planilha com o que o sistema calculou."""
    if c["status"] == "ok":
        if c.get("kind") == "contagem":
            return f"{c['col']} {_br(c['declared'])} = quantidade de linhas ✓"
        what = "média" if c.get("kind") == "média" else "soma"
        return f"{c['col']} {_br(c['declared'])} = {what} de {c['rows']} linha(s) {_scope_text(c)} ✓"
    diff = abs(c["declared"] - c["computed"])
    if c["status"] == "aprox":
        return f"{c['col']} {_br(c['declared'])} ≈ soma {_br(c['computed'])} {_scope_text(c)} (diferença {_br(diff)})"
    if c["status"] == "texto":
        return (f"{c['col']} declarado {_br(c['declared'])} deixa de fora {len(c['as_text'])} valor(es) digitado(s) como texto; "
                f"soma completa {_br(c['computed'])} ✗")
    return f"{c['col']} declarado {_br(c['declared'])} ≠ soma {_br(c['computed'])} {_scope_text(c)} ✗"


def build_quality(model: dict, dash: dict) -> dict:
    items = []

    def add(sev, table, title, detail, examples=None):
        items.append({"severity": sev, "table": table, "title": title, "detail": detail, "examples": examples or []})

    for t in model["tables"]:
        tn = t["name"]
        lin = t["lineage"]
        if t.get("synthetic"):
            add("info", tn, "Dimensão sintetizada", "; ".join(lin.get("transformations", [])))
            continue
        add("info", tn, "Tabela detectada", f"Aba {lin.get('sheet')} · intervalo {lin.get('range')} · {fmt_num(t['n_rows'])} linhas · "
                                             f"{t['type_label']}. {t['grain']['sentence']}.")
        # totais escritos na planilha que não batem com a soma das linhas: o dashboard usa a soma das linhas
        for r in lin.get("removed_rows", []):
            for c in r.get("checks", []):
                if c["status"] == "texto":
                    add("aviso", tn, f"Total da planilha ignora valores digitados como texto: {c['col']} (linha {r['row']})",
                        f"A planilha declara {_br(c['declared'])}, mas a soma das {c['rows']} linha(s) {_scope_text(c)} dá "
                        f"{_br(c['computed'])}. A diferença ({_br(c['as_text_sum'])}) são valores digitados como texto, que a "
                        f"fórmula SOMA do Excel ignora. O dashboard soma todos; na planilha, converta essas células em número.",
                        [f"linha {x['row']}: \"{x['value']}\"" for x in c["as_text"]])
                elif c["status"] == "diverge":
                    add("aviso", tn, f"Total declarado diverge da soma: {c['col']} (linha {r['row']})",
                        f"A planilha declara {_br(c['declared'])}, mas a soma das {c['rows']} linha(s) {_scope_text(c)} dá "
                        f"{_br(c['computed'])} (diferença de {_br(abs(c['declared'] - c['computed']))}). O dashboard usa a soma "
                        f"das linhas; confira a fórmula do total na planilha.")
        sec = lin.get("sections")
        if sec and sec.get("column"):
            add("info", tn, f"{len(sec['labels'])} seções viraram a coluna {sec['column']}",
                "Rótulos que dividiam a tabela em grupos; cada registro guarda a sua seção (filtro e gráficos por seção).",
                [f"{lb}: {fmt_num(n)} registro(s)" for lb, n in list(sec["counts"].items())[:8]])
        dup = lin.get("duplicates")
        if dup:
            add("aviso", tn, f"{fmt_num(dup['count'])} linha(s) idêntica(s) a outra",
                "Todas as colunas iguais. Foram mantidas (podem ser dois lançamentos iguais); confira se não é cópia.",
                [f"linhas {', '.join(map(str, e))}" for e in dup["examples"]])
        hr = lin.get("hidden_records")
        if hr:
            add("aviso", tn, f"{fmt_num(hr['count'])} registro(s) estão em linhas ocultas na planilha",
                "Entram nos números (a planilha só os escondeu, não os apagou). A coluna \"Linha oculta na planilha\" "
                "permite filtrá-los.", [f"linha {n}" for n in hr["rows"][:5]])
        mv = lin.get("merge_moves")
        if mv:
            add("info", tn, f"{len(mv)} célula(s) mesclada(s) em linha de dados ficaram numa só coluna",
                "Espalhar o valor pela mescla copiaria o texto para colunas de outro assunto; ele ficou na coluna da "
                "mescla que combina com ele.", [f"linha {r}: mescla {a}:{b} → coluna {k}" for r, a, b, k in mv[:5]])
        if lin.get("preamble"):
            add("info", tn, "Preâmbulo descartado (guardado como metadado)", " / ".join(lin["preamble"])[:300])
        for tr in lin.get("transformations", []):
            add("info", tn, "Transformação aplicada", tr)
        fo = lin.get("formulas")
        if fo and fo["recalculated"]:
            add("aviso", tn, f"{fmt_num(fo['recalculated'])} fórmula(s) recalculada(s) pelo sistema",
                "O arquivo foi gravado sem o resultado das fórmulas (comum em planilhas exportadas por sistemas). "
                "Contas simples (+ − × ÷, referências e SOMA) foram refeitas aqui; sem isso essas células ficariam vazias.")
        if fo and fo["failed"]:
            add("erro", tn, f"{fmt_num(fo['failed'])} fórmula(s) sem resultado no arquivo ficaram vazias",
                "Usam funções que o sistema não recalcula. Abra e salve a planilha no Excel ou Google Sheets e envie de novo.",
                fo["examples"])
        rem = lin.get("removed_rows", [])
        if rem:
            by = {}
            for r in rem:
                by.setdefault(r["reason"], []).append(r)
            for reason, rs in by.items():
                add("aviso", tn, f"{len(rs)} linha(s) removida(s): {reason}",
                    "Se ficassem, todo SUM sairia dobrado." if "total" in reason or "soma" in reason else
                    "O rótulo virou a coluna Seção dos registros abaixo dele." if "seção" in reason else "",
                    [f"linha {r['row']}: {r['preview']}" + (" — " + "; ".join(_check_text(c) for c in r["checks"][:3]) if r.get("checks") else "")
                     for r in rs[:5]])
        for c in t["columns"]:
            fl = c.get("flags", {})
            p = c["profile"]
            if fl.get("disguised_nulls"):
                tot = sum(fl["disguised_nulls"].values())
                add("aviso", tn, f"{c['name']}: {tot} nulo(s) disfarçado(s) convertidos",
                    "Padrões: " + ", ".join(f'"{k}" ({v})' for k, v in fl["disguised_nulls"].items()))
            if fl.get("invalid"):
                add("aviso", tn, f"{c['name']}: {fl['invalid']} valor(es) fora do tipo da coluna viraram nulo", "")
            if fl.get("numeric_text"):
                add("aviso", tn, f"{c['name']}: {fmt_pct(fl['numeric_text'])} são números, mas a coluna tem textos",
                    "Ficou como texto: não é somada nem usada como categoria nos gráficos. Corrija os textos na planilha "
                    "para ela virar medida.", [f'"{s}"' for s in fl.get("numeric_examples", [])])
            if fl.get("dates_as_codes"):
                add("info", tn, f"{c['name']}: {fl['dates_as_codes']} código(s) que o Excel/Sheets transformou em data voltaram a ser código",
                    'Ex.: "06/2024" digitado vira a data 01/06/2024; numa coluna de código ele volta a ser 06/2024.')
            if fl.get("mostly_dates"):
                add("aviso", tn, f"{c['name']}: mistura datas e textos",
                    f"{fmt_pct(fl['mostly_dates'])} dos valores são datas e o resto é texto. A coluna fica como texto e não vira "
                    "categoria nos gráficos; para usá-la como data, escreva todas como data.",
                    [f'"{s}"' for s in fl.get("date_examples", [])])
            if fl.get("out_of_range"):
                oor = fl["out_of_range"]
                add("aviso", tn, f"{c['name']}: {oor['count']} valor(es) fora da faixa de percentual viraram vazio",
                    "Coluna de %: valores acima de 150% ou abaixo de −100% parecem digitados no lugar errado e distorceriam a média.",
                    [_br(x) for x in oor["examples"]])
            if fl.get("hidden"):
                add("info", tn, f"{c['name']}: coluna oculta na planilha", "Entra nos dados, com prioridade menor nos gráficos.")
            if c.get("row_number"):
                add("info", tn, f"{c['name']}: numeração das linhas", "Não é usada como chave de relação, medida nem categoria.")
            if c.get("repeat_key"):
                kn = next((x["name"] for x in t["columns"] if x["id"] == c["repeat_key"]), c["repeat_key"])
                add("aviso", tn, f"{c['name']}: valor repetido em cada {kn} — somado uma vez por {kn}",
                    f"O mesmo número aparece em todas as linhas de cada {kn}; somar linha a linha contaria em dobro.")
            if fl.get("unified"):
                add("aviso", tn, f"{c['name']}: {len(fl['unified'])} grafia(s) unificada(s)",
                    "A mesma categoria estava escrita de formas diferentes; vale a grafia mais usada (ou a forma por extenso da sigla).",
                    [f'"{v}" → "{k}" ({fmt_num(n)} linha(s))' for v, (k, n) in list(fl["unified"].items())[:6]])
            if p["null_pct"] > 0.2 and p["n"] >= 10:
                add("aviso", tn, f"{c['name']}: {fmt_pct(p['null_pct'])} vazio", "")
            elif p["nulls"] and c["role"] in MEASURE_ROLES:
                add("info", tn, f"{c['name']}: {fmt_num(p['nulls'])} registro(s) sem valor",
                    "Ficam fora das somas e médias (contam só na quantidade de registros).")
            if fl.get("number_style") == "br":
                add("info", tn, f"{c['name']}: números no formato brasileiro", "Ponto = milhar, vírgula = decimal.")
            if fl.get("leading_zeros"):
                add("info", tn, f"{c['name']}: códigos com zeros à esquerda mantidos como texto", "")
        g = t["grain"]
        if g.get("kind") != "linha" and not g.get("exact") and g.get("violations"):
            add("aviso", tn, f"Chave aproximada: {' × '.join(g['names'])}",
                f"{g['violations']} violação(ões) toleradas (até 0,5%).",
                [f"{e['key']} aparece {e['count']}×" for e in g.get("examples", [])])
        for fd in t.get("fds", []):
            if fd["exceptions"] and not fd.get("one_to_one"):
                add("aviso", tn, f"Hierarquia {fd['from_name']} → {fd['to_name']} com exceções",
                    f"Vale em {fmt_pct(fd['share'])} dos casos.",
                    [f"{fd['from_name']} {e['a']} aparece com {', '.join(map(str, e['b']))}" for e in fd["exceptions"]])
    tname = {t["id"]: t["name"] for t in model["tables"]}
    for m in dash.get("metrics", {}).values():
        if m.get("status") and m["kind"] == "sum":
            add("aviso", tname.get(m["fact"]), f"{m['label']}: {m['status_note']}",
                "Estados que anulam ou ainda não confirmam o valor ficam fora do total efetivo; o detalhe por status mostra todos.")
    for r in model["relationships"]:
        if r["status"] == "aceita":
            ev = r["evidence"]
            if ev.get("orphan_rows"):
                add("aviso", None, f"{fmt_num(ev['orphan_rows'])} registro(s) órfão(s) em {r['from_label']}",
                    f"Não existem em {r['to_label']}; aparecem como \"(não encontrado)\" nos gráficos (nada some).")
        if r.get("ambiguous"):
            add("aviso", None, f"Relação ambígua: {r['from_label']}", " ".join(r["notes"]))
    for f, chk in dash.get("checks", {}).get("row_preservation", {}).items():
        if not chk["ok"]:
            add("erro", None, "Invariante de preservação de linhas falhou",
                f"{chk['fact_rows']} linhas no fato, {chk['joined_rows']} após as junções.")
    for mid, chk in dash.get("checks", {}).get("reconciliation", {}).items():
        if not chk.get("ok"):
            add("erro", None, f"Reconciliação falhou para {mid}", f"{chk.get('got')} ≠ {chk.get('expected')}")
    for b in model["notes"].get("discarded_blocks", []):
        add("info", None, f"Textos soltos ignorados na aba {b['sheet']}", " / ".join(b["texts"])[:300])
    sev_order = {"erro": 0, "aviso": 1, "info": 2}
    items.sort(key=lambda x: sev_order[x["severity"]])
    return {"items": items, "summary": {s: sum(1 for i in items if i["severity"] == s) for s in sev_order}}
