"""Teste de fumaça do motor: processa as planilhas de exemplo e imprime o que foi decidido.

    .venv/Scripts/python.exe -m tests.smoke "samples/Controle Vendas 2025.xlsx"
"""
import sys
import time

from app import pipeline
from app.engine.dashboard import render_kpi, render_visual


def main(path):
    t = time.time()
    did = pipeline.process(path, path.replace("\\", "/").split("/")[-1])
    model = pipeline.load(did, "model")
    dash = pipeline.load(did, "dashboard")
    print(f"\n=== {model['file_name']}  ({time.time() - t:.2f}s)  id={did}")
    for tb in model["tables"]:
        print(f"\n[{tb['id']}] {tb['name']}  {tb['n_rows']} linhas  tipo={tb['type']}  grão: {tb['grain']['sentence']}")
        for c in tb["columns"]:
            extra = f" deriv={c['derivation']}" if c.get("derivation") else ""
            print(f"    {c['name']:<22} {c['dtype']:<8} {c['role']:<20} {c.get('semantic') or '':<9} {c['evidence'][-1][:70]}{extra}")
        for tr in tb["lineage"].get("transformations", []):
            print("    ~", tr)
        for rr in tb["lineage"].get("removed_rows", []):
            print("    - removida:", rr["reason"], rr["preview"][:60])
    print("\nRELAÇÕES")
    for r in model["relationships"]:
        if r["status"] == "rejeitada" and r["evidence"]["containment"] < 0.9:
            continue
        print(f"  {r['status']:<10} act={str(r.get('active'))[:1]} p={r['p']:.3f} {r['from_label']} -> {r['to_label']}  "
              f"lvl={r['evidence']['level']} cont={r['evidence']['containment']} rnd={r['evidence']['randomness_p']} "
              f"spec={r['evidence']['specificity']} name={r['evidence']['name']} {'; '.join(r['notes'])[:90]}")
    print("\nCHECKS", dash["checks"]["row_preservation"])
    bad = {k: v for k, v in dash["checks"]["reconciliation"].items() if not v.get("ok")}
    print("reconciliação com falha:", bad)
    _, planner = pipeline.get_planner(did)
    print("\nKPIs")
    for k in dash["kpis"]:
        print("  ", render_kpi(planner, dash, k, {}))
    print("\nVISUAIS")
    for v in ([dash["main"]] if dash["main"] else []) + dash["visuals"]:
        r = render_visual(planner, dash, v, {})
        print(f"  [{v['type']:<11}] {v['title']:<55} score={v['score']:.2f} {r.get('error') or r.get('insight', '')[:90]}")
    print("  mais:", [v["title"] for v in dash["more"]][:8])
    q = pipeline.load(did, "quality")
    print("\nQUALIDADE", q["summary"])
    for it in q["items"][:14]:
        print(f"  {it['severity']:<5} {it['title'][:80]}")
    return did


if __name__ == "__main__":
    for p in sys.argv[1:]:
        main(p)
