import glob, sys
from app import pipeline
from tests.smoke import main as _unused  # noqa
from app.engine.dashboard import render_kpi, render_visual

files = sorted(glob.glob("samples/csv_google_sheets/*"))
did = pipeline.process([(f, f.replace("\\", "/").split("/")[-1]) for f in files])
m = pipeline.load(did, "model"); d = pipeline.load(did, "dashboard")
print("arquivo:", m["file_name"])
for t in m["tables"]:
    print(f"  {t['name']:<40} {t['n_rows']:>5} {t['type']}")
for r in m["relationships"]:
    if r["status"] != "rejeitada":
        print(f"  {r['status']} p={r['p']:.3f} {r['from_label']} -> {r['to_label']}")
_, pl = pipeline.get_planner(did)
for k in d["kpis"]:
    x = render_kpi(pl, d, k, {}); print("  KPI", x["label"], x.get("value"))
print("  visuais:", [v["title"] for v in d["visuals"]])
