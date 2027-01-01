"""API do produto. O navegador só fala com esta API."""
from __future__ import annotations

import base64
import csv
import io
import json
import os
import secrets
import tempfile
import traceback
from pathlib import Path
from urllib.parse import quote

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import pipeline
from .engine.dashboard import render_demo, render_kpi, render_visual, slicer_values
from .engine.reader import CSV_EXT, EXCEL_EXT, MAX_FILE_MB, sheet_choices

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"

app = FastAPI(title="Prisma — motor de BI automático (sem IA)", version=pipeline.ENGINE_VERSION)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

# Senha opcional: defina BI_SENHA (e opcionalmente BI_USUARIO, padrão "admin") ao expor na rede/VPS.
# Sem BI_SENHA o sistema só deve escutar em 127.0.0.1 (padrão dos scripts iniciar.*).
_USER = os.environ.get("BI_USUARIO", "admin")
_PASS = os.environ.get("BI_SENHA")


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    if _PASS:
        ok = False
        hdr = request.headers.get("authorization", "")
        if hdr.lower().startswith("basic "):
            try:
                user, _, pwd = base64.b64decode(hdr[6:]).decode("utf-8").partition(":")
                ok = secrets.compare_digest(user, _USER) and secrets.compare_digest(pwd, _PASS)
            except Exception:
                ok = False
        if not ok:
            return Response("Autenticação necessária", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="Prisma", charset="UTF-8"'})
    return await call_next(request)


@app.middleware("http")
async def revalidate_front(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"   # recarregar a página sempre traz o JS/CSS atual (304 se igual)
    return resp


@app.exception_handler(FileNotFoundError)
async def not_found(_request: Request, _exc: FileNotFoundError):
    return JSONResponse({"detail": "Dataset não encontrado."}, status_code=404)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/datasets")
def datasets():
    return pipeline.list_datasets()


EXAMPLE_SRC = ROOT / "samples" / "Controle Vendas 2025.xlsx"


@app.post("/api/exemplo")
def exemplo():
    """Painel de exemplo (planilha fictícia de vendas) para a página de vitrine."""
    if not EXAMPLE_SRC.exists():
        raise HTTPException(404, "Planilha de exemplo não encontrada em samples/.")
    did = pipeline.example_dataset(EXAMPLE_SRC)
    m = pipeline.load(did, "model")
    return {"id": did, "tables": len(m["tables"]),
            "relationships": sum(1 for r in m["relationships"] if r["status"] == "aceita"),
            "rows": sum(t.get("n_rows", 0) for t in m["tables"]),
            "seconds": (m.get("timings") or {}).get("total")}


@app.post("/api/upload")
def upload(files: list[UploadFile] = File(...), sheets: str | None = Form(None)):
    """Um arquivo (xlsx, xlsm, xls, ods, csv, tsv) ou vários de uma vez — por exemplo, um CSV por aba
    exportado do Google Sheets. Todos viram um único modelo e o motor relaciona as tabelas entre si.
    Excel com várias abas: sem `sheets`, devolve {"choose": [...]} para o usuário escolher; o navegador
    reenvia os arquivos com `sheets` = JSON [{"file": 0, "sheet": "CONVÊNIOS"}, ...] ("" = CSV inteiro)."""
    only = None
    if sheets:
        try:
            only = {(int(s["file"]), str(s.get("sheet") or "")) for s in json.loads(sheets)}
        except (ValueError, TypeError, KeyError, AttributeError):
            raise HTTPException(400, "Seleção de abas inválida.")
        if not only:
            raise HTTPException(400, "Escolha ao menos uma aba.")
    if not files:
        raise HTTPException(400, "Envie ao menos um arquivo.")
    if len(files) > 20:
        raise HTTPException(400, "Envie no máximo 20 arquivos de uma vez.")
    tmps, total = [], 0
    try:
        for file in files:
            name = os.path.basename(file.filename or "planilha.xlsx")
            ext = Path(name).suffix.lower()
            if ext not in EXCEL_EXT | CSV_EXT:
                raise HTTPException(400, f"Formato não suportado: {name}. Use .xlsx, .xlsm, .xls, .ods, .csv ou .tsv.")
            fd, tmp = tempfile.mkstemp(suffix=ext)
            tmps.append((tmp, name))
            with os.fdopen(fd, "wb") as out:
                while chunk := file.file.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_FILE_MB * 1024 * 1024:
                        raise HTTPException(413, f"Arquivos somam mais que {MAX_FILE_MB} MB.")
                    out.write(chunk)
        if only is None:
            try:
                choices = sheet_choices(tmps)
            except Exception:
                choices = None          # arquivo ilegível: o processamento abaixo dá o erro certo
            if choices:
                return {"choose": choices}
        try:
            did = pipeline.process(tmps, only=only)
        except ValueError as e:
            raise HTTPException(422, str(e))
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(500, f"Erro ao processar a planilha: {e}")
        return {"id": did}
    finally:
        for tmp, _ in tmps:
            try:
                os.remove(tmp)
            except OSError:
                pass


def _load(did: str, name: str):
    try:
        return pipeline.load(did, name)
    except FileNotFoundError:
        raise HTTPException(404, "Dataset não encontrado.")


@app.get("/api/d/{did}/model")
def model(did: str):
    m = _load(did, "model")
    m.pop("candidates", None)
    return m


@app.get("/api/d/{did}/quality")
def quality(did: str):
    return _load(did, "quality")


@app.get("/api/d/{did}/spec")
def spec(did: str):
    dash = _load(did, "dashboard")
    model, planner = pipeline.get_planner(did)
    for s in dash["filters"]["slicers"]:
        s["values"] = slicer_values(planner, dash["primary"], s["ref"])
    return {
        "file_name": model["file_name"],
        "primary": dash["primary"],
        "primary_name": planner.tables[dash["primary"]]["name"],
        "filters": dash["filters"],
        "facts": [{"id": f, "name": planner.tables[f]["name"]} for f in dash["facts"]],
        "tables": [{"id": t["id"], "name": t["name"], "type": t["type"]} for t in model["tables"]],
        "n_visuals": len(dash["visuals"]) + (1 if dash["main"] else 0),
        "n_more": len(dash["more"]),
        "checks": dash["checks"],
        "timings": model.get("timings"),
    }


@app.post("/api/d/{did}/render")
def render(did: str, body: dict = Body(default={})):
    dash = _load(did, "dashboard")
    _, planner = pipeline.get_planner(did)
    filters = body.get("filters") or {}
    out = {"kpis": [render_kpi(planner, dash, k, filters) for k in dash["kpis"]]}
    out["main"] = render_visual(planner, dash, dash["main"], filters) if dash["main"] else None
    out["visuals"] = [render_visual(planner, dash, v, filters) for v in dash["visuals"]]
    if body.get("include_more"):
        out["more"] = [render_visual(planner, dash, v, filters) for v in dash["more"]]
    return JSONResponse(out)


@app.post("/api/d/{did}/demo")
def demo(did: str, body: dict = Body(default={})):
    dash = _load(did, "dashboard")
    if "demo" not in dash:          # dataset enviado antes da tela de demonstração existir
        pipeline.refresh(did)
        dash = _load(did, "dashboard")
    _, planner = pipeline.get_planner(did)
    return JSONResponse(render_demo(planner, dash, body.get("filters") or {}))


@app.post("/api/d/{did}/detail")
def detail(did: str, body: dict = Body(default={})):
    dash = _load(did, "dashboard")
    _, planner = pipeline.get_planner(did)
    table = body.get("table") or dash["primary"]
    if table not in planner.tables:
        raise HTTPException(404, "Tabela não encontrada.")
    filters = body.get("filters") if table in dash["facts"] else None
    return planner.detail(table, filters, body.get("search"), int(body.get("page", 0)), int(body.get("page_size", 50)))


def _safe_cell(v):
    if v is None:
        return ""
    s = str(v)
    if s and s[0] in "=+-@\t\r":
        return "'" + s   # evita injeção de fórmula ao abrir no Excel
    return s


@app.post("/api/d/{did}/export")
def export(did: str, body: dict = Body(default={})):
    dash = _load(did, "dashboard")
    _, planner = pipeline.get_planner(did)
    table = body.get("table") or dash["primary"]
    if table not in planner.tables:
        raise HTTPException(404, "Tabela não encontrada.")
    filters = body.get("filters") if table in dash["facts"] else None
    header, rows = planner.export_rows(table, filters, body.get("search"))
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf, delimiter=";")
    w.writerow([_safe_cell(x) for x in header])   # nomes de coluna vêm da planilha: também podem ser fórmula
    for r in rows:
        w.writerow([_safe_cell(v) for v in r])
    name = "".join(ch for ch in planner.tables[table]["name"] if ch.isalnum() or ch in " -_.()") or "dados"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.csv"})


@app.post("/api/d/{did}/relationships/{rid}")
def relationship(did: str, rid: str, body: dict = Body(default={})):
    action = body.get("action")
    if action not in ("confirmar", "rejeitar", "desfazer"):
        raise HTTPException(400, "Ação inválida.")
    try:
        pipeline.set_relationship(did, rid, action)
    except KeyError:
        raise HTTPException(404, "Relação não encontrada.")
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"ok": True}


@app.delete("/api/d/{did}")
def delete(did: str):
    pipeline.delete_dataset(did)
    return {"ok": True}
