"""Regressões vindas de planilhas reais. Roda sem pytest:

    .venv/Scripts/python.exe -m tests.regressoes

Planilha exportada por sistema (Apache POI): título mesclado sobre a tabela, coluna "#" com número
repetido, valores em R$ que são fórmulas gravadas SEM o resultado. O openpyxl também grava fórmulas
sem resultado, então ele reproduz o caso sem precisar dos dados reais.
"""
import os
import tempfile

import openpyxl

from app import pipeline
from app.engine.dashboard import render_demo
from app.engine.normalizer import normalize
from app.engine.reader import eval_formula, read_file
from app.engine.vocab import tokens


def _planilha(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CONCLUIDAS REFORMAS E MANUTENÇÕ"           # Excel corta em 31 caracteres
    ws["A1"] = "CONCLUIDAS REFORMAS E MANUTENÇÕES"
    ws.merge_cells("A1:D1")
    ws.append(["#", "LOTE", "TIPO", "ACUMULADO"])
    linhas = [
        (1, "LESTE", "MANUTENÇÃO", 1000.5),
        (2, "LESTE ", "REFORMA", "=100+200.25"),           # espaço sobrando + fórmula sem resultado
        (3, "=B4", "MANUTENÇÃO", "=SUM(10+20)"),           # =B4 copia o texto da célula acima
        (3, "SERTÃO", "MANUTENÇÃO", "=D3+D4"),             # "#" repetido por engano
        (5, "SERTÃO", "REFORMA", None),
        (6, "AGRESTE", "MANUTENÇÃO", "=IF(1>0,5,0)"),      # função não suportada: fica vazia e é reportada
    ]
    for r in linhas:
        ws.append(list(r))
    for row in ws.iter_rows(min_row=3, min_col=4, max_col=4):
        row[0].number_format = "[$R$]#,##0.00"
    ws["D10"] = "=SUM(D3:D8)"                              # total fora da tabela (depois de linha vazia)
    wb.save(path)


def _execucao(path):
    """Formato da planilha de obras em execução: subtotal por lote com o rótulo no meio da linha
    ("LESTE SUBTOTAL"), numeração que recomeça, cabeçalho numérico, "%" = pago ÷ obra e datas com "SEM PREVISÃO"."""
    import datetime as dt
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "EXECUÇÃO"
    ws["A1"] = "OBRAS - EM EXECUÇÃO"
    ws.merge_cells("A1:H1")
    ws.append([3, "LOTE", "ESCOLA", "VALOR DA OBRA", "VALOR PAGO", "STATUS", "%", "PREVISÃO"])
    linhas = [
        (1, "LESTE", "E.E. A", 100, 50, "EM EXECUÇÃO", dt.date(2026, 9, 20)),
        (2, "LESTE", "E.E. B", 200, 100, "EM EXECUÇÃO", "SEM PREVISÃO"),
        (3, "LESTE", "E.E. C", 300, 150, "EM EXECUÇÃO", dt.date(2026, 10, 5)),
        "LESTE SUBTOTAL",
        (1, "SERTÃO", "E.E. D", 400, 200, "EM EXECUÇÃO", dt.date(2026, 10, 5)),
        (2, "SERTÃO", "E.E. E", 500, 250, "EM EXECUÇÃO", "SEM PREVISÃO"),
        (3, "SERTÃO", "E.E. F", 600, 0, "NÃO INICIADA", dt.date(2026, 10, 10)),
        "SERTÃO SUBTOTAL",
        "TOTAL",
    ]
    first = None
    for r in linhas:
        n = ws.max_row + 1
        if isinstance(r, str):        # subtotal/total: rótulo na coluna C e SOMA das linhas do grupo
            ws.cell(n, 3, r)
            for col in "DE":
                ws[f"{col}{n}"] = f"=SUM({col}{first}:{col}{n - 1})"
            first = None
            continue
        first = first or n
        num, lote, escola, obra, pago, status, prev = r
        ws.append([num, lote, escola, obra, pago, status, f"=E{n}/D{n}", prev])
        ws[f"G{n}"].number_format = "0%"
    wb.save(path)


def main():
    # avaliador: só aritmética, referências e SOMA; o resto é recusado
    cells = {(0, 0): 2.0, (1, 0): 3.0, (2, 0): "texto"}
    get = lambda r, c: cells.get((r, c))
    assert eval_formula("=A1*A2-1", get) == 5.0
    assert eval_formula("=SUM(A1:A3)+SOMA(1;2)".replace(";", ","), get) == 8.0   # SOMA ignora texto
    assert eval_formula("=A3", get) == "texto"
    for ruim in ("=__import__('os')", "=9^9^9", "=A1&A2", "=A3+1", "=1/0", "=Plan2!A1", "=().__class__"):
        try:
            eval_formula(ruim, get)
        except Exception:
            continue
        raise AssertionError(f"deveria recusar {ruim}")

    fd, path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    try:
        _planilha(path)
        sheets, _ = read_file(path)
        tables, _ = normalize(sheets, "teste.xlsx")
        t = tables[0]
        nomes = [c.name for c in t.columns]
        assert nomes == ["#", "LOTE", "TIPO", "ACUMULADO"], nomes             # título não vira "TÍTULO › coluna"
        assert t.name == "CONCLUIDAS REFORMAS E MANUTENÇÕES", t.name           # nome inteiro, não o da aba cortado
        acc = t.col("c3")
        assert acc.values == [1000.5, 300.25, 30.0, 1300.75, None, None], acc.values
        assert acc.flags.get("currency"), acc.flags                           # formato R$ do Excel
        assert t.col("c1").values[2] == "LESTE", t.col("c1").values
        assert t.lineage["formulas"]["recalculated"] == 4 and t.lineage["formulas"]["failed"] == 1, t.lineage["formulas"]

        did = pipeline.process(path, "teste.xlsx")
        try:
            m = pipeline.load(did, "model")
            roles = {c["name"]: c["role"] for c in m["tables"][0]["columns"]}
            assert roles["#"] == "identificador", roles                       # "#" nunca é somado
            assert roles["ACUMULADO"] == "medida_aditiva", roles
            q = pipeline.load(did, "quality")
            titulos = " | ".join(i["title"] for i in q["items"])
            assert "4 fórmula(s) recalculada(s)" in titulos and "1 fórmula(s) sem resultado" in titulos, titulos

            # demonstração: KPIs simples batem com a planilha, com e sem filtro
            dash = pipeline.load(did, "dashboard")
            _, planner = pipeline.get_planner(did)
            d = render_demo(planner, dash, {})
            kpi = {k["label"]: k["value"] for k in d["kpis"]}
            assert abs(d["hero"]["value"] - 2631.5) < 1e-6, d["hero"]
            assert kpi["Total de registros"] == 6 and kpi["Maior valor"] == 1300.75 and kpi["Menor valor"] == 30, kpi
            lote = next(c["id"] for c in m["tables"][0]["columns"] if c["name"] == "LOTE")
            leste = {"dims": [{"ref": {"table": "t0", "col": lote}, "values": ["LESTE"]}]}
            assert abs(render_demo(planner, dash, leste)["hero"]["value"] - 1330.75) < 1e-6   # =B4 virou LESTE
        finally:
            pipeline.delete_dataset(did)
    finally:
        os.remove(path)

    assert tokens("STATUS") == ("status",) and tokens("Bônus") == ("bonus",)   # não vira "statu"/"bonu"
    fd, path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    try:
        _execucao(path)
        did = pipeline.process(path, "execucao.xlsx")
        try:
            m = pipeline.load(did, "model")
            t = m["tables"][0]
            assert t["n_rows"] == 6, t["n_rows"]                                # 2 subtotais + total removidos
            col = {c["name"]: c for c in t["columns"]}
            assert col["3"]["role"] == "identificador", col["3"]["evidence"]    # numeração que recomeça
            assert col["VALOR DA OBRA"]["role"] == "medida_aditiva", col["VALOR DA OBRA"]["evidence"]
            assert col["%"]["role"] == "medida_nao_aditiva", col["%"]["evidence"]   # % é a taxa, não a parte
            assert col["PREVISÃO"]["dtype"] == "date" and col["PREVISÃO"]["flags"]["disguised_nulls"] == {"SEM PREVISÃO": 2}
            dash = pipeline.load(did, "dashboard")
            _, planner = pipeline.get_planner(did)
            d = render_demo(planner, dash, {})
            kpi = {k["label"]: k["value"] for k in d["kpis"]}
            assert d["hero"]["value"] == 2100 and kpi["VALOR PAGO"] == 750 and kpi["Total de ESCOLAS"] == 6, (d["hero"], kpi)
            assert kpi["EM EXECUÇÃO"] == 5, kpi
            assert any(v["type"] == "multibar" and not v.get("error") for v in d["charts"]), [v["type"] for v in d["charts"]]
            vazios = [(v["title"], x["x"]) for v in d["charts"] for x in v.get("data", []) if x["x"] in ("(vazio)", "(não encontrado)")]
            assert not vazios, vazios
        finally:
            pipeline.delete_dataset(did)
    finally:
        os.remove(path)
    print("ok: regressões passaram")


if __name__ == "__main__":
    main()
