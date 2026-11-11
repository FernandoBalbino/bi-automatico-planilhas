"""Retrato do resultado do motor, para comparar antes e depois de uma mudança:

    .venv/Scripts/python.exe -m tests.snapshot "planilha.xlsx" "dados.csv" > antes.txt
    (muda o código)
    .venv/Scripts/python.exe -m tests.snapshot "planilha.xlsx" "dados.csv" > depois.txt
    diff antes.txt depois.txt

Cada argumento é um processamento: "a.xlsx" (todas as abas), "a.xlsx::Aba 1|Aba 2" (só essas abas) ou
"a.csv+b.csv" (vários arquivos juntos). Os datasets criados são apagados no fim.
"""
import os
import sys

from app import pipeline
from app.engine.dashboard import render_demo, render_kpi, render_visual


def _v(x):
    if isinstance(x, float):
        return f"{x:.2f}"
    return str(x)


def _data(r):
    pts = []
    for d in (r.get("data") or [])[:3]:
        if isinstance(d, dict):
            val = d.get("v", d.get("real", (d.get("vals") or [None])[0]))
            pts.append(f"{d.get('x')}={_v(val)}")
    return ", ".join(pts)


def snapshot(job: str):
    files, _, sheets = job.partition("::")
    paths = files.split("+")
    items = [(p, os.path.basename(p)) for p in paths]
    only = {(0, s) for s in sheets.split("|")} if sheets else None
    did = pipeline.process(items, only=only)
    out = [f"## {job}"]
    try:
        m = pipeline.load(did, "model")
        dash = pipeline.load(did, "dashboard")
        q = pipeline.load(did, "quality")
        _, planner = pipeline.get_planner(did)
        for t in m["tables"]:
            out.append(f"T {t['name']} linhas={t['n_rows']} tipo={t['type']} removidas={len(t['lineage'].get('removed_rows', []))}")
            out += [f"  C {c['name']} {c['dtype']} {c['role']}" for c in t["columns"]]
        out += [f"R {r['from_label']} -> {r['to_label']} ({r['status']})" for r in m["relationships"] if r["status"] != "rejeitada"]
        out.append(f"P principal={planner.tables[dash['primary']]['name']}")
        for k in dash["kpis"]:
            r = render_kpi(planner, dash, k, {})
            out.append(f"K {r['label']} = {_v(r.get('value'))} {r.get('sub') or ''}".rstrip())
        for v in ([dash["main"]] if dash["main"] else []) + dash["visuals"]:
            r = render_visual(planner, dash, v, {})
            out.append(f"V [{v['type']}] {v['title']} :: {r.get('error') or _data(r)}")
        d = render_demo(planner, dash, {})
        out.append(f"D titulo={d['title']} | {d['hero']['label']} = {_v(d['hero']['value'])}")
        out += [f"D kpi {k['label']} = {_v(k['value'])}" for k in d["kpis"]]
        out += [f"D grafico [{v['type']}] {v['title']} :: {v.get('error') or _data(v)}" for v in d["charts"] + d["complex"]]
        if d.get("table"):
            out.append(f"D tabela {', '.join(d['table']['labels'])}: {len(d['table']['rows'])} linhas")
        out.append(f"Q {q['summary']}")
    finally:
        pipeline.delete_dataset(did)
    return out


if __name__ == "__main__":
    for job in sys.argv[1:]:
        try:
            print("\n".join(snapshot(job)))
        except Exception as e:     # um arquivo com erro não impede o retrato dos outros
            print(f"## {job}\nERRO {type(e).__name__}: {e}")
        print()
