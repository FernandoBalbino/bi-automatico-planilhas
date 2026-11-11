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
from app.engine.reader import eval_formula, read_file, sheet_choices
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


CONVENIOS = [  # município, objeto, processo, concedente, pago, status, % execução
    ("MAR VERMELHO", "Reforma da escola", "E:01800.0000005474/2022", 350000.0, 350000.0, "CONCLUÍDA", 1.0),
    ("PENEDO", "Construção de escola", "E:01800.0000028724/2021", 5881141.38, 5881141.34, "CONCLUÍDA", 1.0),
    ("BATALHA", "Quadra poliesportiva", "E:01800.0000014833/2026", 1989326.67, 994663.32, "EM LICITAÇÃO", 0.0),
    ("BATALHA", "Complexo educacional", "E:01800.0000031174/2026", 8293590.39, None, "EM LICITAÇÃO", 0.0),
    ("PALESTINA", "Quadra poliesportiva", "E:01800.0000001479/2024", 1330146.2, 273286.66, "EM ANDAMENTO", 0.15),
    ("FEIRA GRANDE", "Estádio", "E:01800.0000039616/2026", None, None, None, None),
]


def _convenios_xlsx(path):
    """Exportação xlsx: título mesclado, OBJETO mesclado sobre C:D (a D é o processo), PRAZO repetido,
    total sem rótulo em =SUM logo abaixo dos dados, gravado sem resultado das fórmulas."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CONVÊNIOS"
    ws["A1"] = "CONVÊNIOS"
    ws.merge_cells("A1:I1")
    ws.append(["#", "MUNICIPIO", "OBJETO", None, "VALOR TOTAL CONCEDENTE", "VALOR PAGO", "STATUS", "% EXECUÇÃO", "PRAZO"])
    ws.merge_cells("C2:D2")
    for i, (mun, obj, proc, conc, pago, st, pct) in enumerate(CONVENIOS, 1):
        ws.append([i, mun, obj, proc, conc, pago, st, pct, "Entregue" if pct == 1 else None])
        ws.cell(ws.max_row, 8).number_format = "0.00%"
    last = ws.max_row
    ws.append([None, None, None, None, f"=SUM(E3:E{last})", f"=SUM(F3:F{last})"])
    wb.save(path)


def _convenios_csv(path):
    """Exportação csv da mesma aba: números como texto "R$1.234,56" e "100,00%", cabeçalho D vazio, total sem rótulo."""
    import csv

    def brl(v):
        return "" if v is None else "R$" + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["CONVÊNIOS"] + [""] * 8)
        w.writerow(["#", "MUNICIPIO", "OBJETO", "", "VALOR TOTAL CONCEDENTE", "VALOR PAGO", "STATUS", "% EXECUÇÃO", "PRAZO"])
        for i, (mun, obj, proc, conc, pago, st, pct) in enumerate(CONVENIOS, 1):
            w.writerow([i, mun, obj, proc, brl(conc), brl(pago), st or "",
                        "" if pct is None else f"{pct * 100:.2f}%".replace(".", ","), "Entregue" if pct == 1 else ""])
        w.writerow(["", "", "", "", brl(sum(c[3] or 0 for c in CONVENIOS)), brl(sum(c[4] or 0 for c in CONVENIOS))] + [""] * 3)


def _demo_de(path, nome):
    did = pipeline.process(path, nome)
    try:
        m = pipeline.load(did, "model")
        dash = pipeline.load(did, "dashboard")
        _, planner = pipeline.get_planner(did)
        d = render_demo(planner, dash, {})
        cols = [c["name"] for c in m["tables"][0]["columns"]]
        return m["tables"][0]["n_rows"], cols, d["hero"]["value"], [(k["label"], round(k["value"] or 0, 4)) for k in d["kpis"]]
    finally:
        pipeline.delete_dataset(did)


def _varias_abas(path):
    """Download do Google Sheets: todas as abas vêm juntas (dados, cópia oculta e aba vazia)."""
    wb = openpyxl.Workbook()
    a = wb.active
    a.title = "CONVÊNIOS"
    a.append(["MUNICIPIO", "VALOR"])
    for r in (("PENEDO", 100), ("BATALHA", 200), ("BELÉM", 300)):
        a.append(list(r))
    b = wb.create_sheet("CRECHES PRAZOS")
    b.append(["CRECHE", "PRAZO", "VALOR"])
    for r in (("CRECHE A", "SET", 10), ("CRECHE B", "OUT", 20), ("CRECHE C", "OUT", 30)):
        b.append(list(r))
    c = wb.create_sheet("Cópia de CONVÊNIOS")
    c.append(["MUNICIPIO", "VALOR"])
    c.append(["PENEDO", 100])
    c.sheet_state = "hidden"
    wb.create_sheet("Vazia")
    wb.save(path)


def _varejo(path):
    """Semântica (desafio de varejo): grafias variadas, estorno, parcelas repetidas por pedido, devoluções por
    estado, vendas sem coluna de valor e meta só para alguns canais e um ano."""
    import datetime as dt
    wb = openpyxl.Workbook()
    v = wb.active
    v.title = "Vendas"
    v.append(["item_id", "pedido", "data", "canal", "Qtd", "Preço Unit. (R$)", "Desconto (%)", "Frete (R$)", "Situação"])
    itens = [("IT-1", "PED-1", dt.date(2025, 1, 5), "Loja", 2, 100.0, 0.1, 10.0, "Concluído"),
             ("IT-2", "PED-1", dt.date(2025, 1, 5), "Loja", 1, 50.0, 0.0, 0.0, "Concluída"),
             ("IT-3", "PED-2", dt.date(2025, 2, 7), "Site", 1, 300.0, 0.0, 20.0, "Concluído"),
             ("IT-4", "PED-3", dt.date(2025, 2, 9), "Telefone", 1, 1000.0, 0.0, 0.0, "Concluído"),
             ("IT-5", "PED-4", dt.date(2025, 3, 1), "Site", 3, 10.0, 0.0, 5.0, "Cancelado"),
             ("IT-6", "PED-5", dt.date(2026, 1, 3), "Loja", 1, 500.0, 0.0, 0.0, "Concluído")]
    for r in itens:
        v.append(list(r))
    for row in v.iter_rows(min_row=2, min_col=7, max_col=7):
        row[0].number_format = "0%"
    m = wb.create_sheet("Metas")
    m.append(["mes", "canal", "meta_faturamento"])
    for mes in (1, 2, 3):
        for canal, meta in (("Loja", 1000.0), ("Site", 500.0)):          # sem meta para Telefone; só 2025
            m.append([dt.date(2025, mes, 1), canal, meta])
    p = wb.create_sheet("Pagamentos")
    p.append(["transacao_id", "pedido_ref", "data_pagamento", "valor_recebido", "parcelas", "status_pagamento"])
    pg = [("TR-1-1", "PED-1", 60.0, 3, "Aprovado"), ("TR-1-2", "PED-1", 60.0, 3, "aprovado"), ("TR-1-3", "PED-1", 60.0, 3, "Aprovado"),
          ("TR-2-1", "PED-2", 150.0, 2, "aprovado"), ("TR-2-2", "PED-2", 150.0, 2, "Aprovado"),
          ("TR-3-1", "PED-3", 1000.0, 1, "Estornado"), ("TR-4-1", "PED-4", 30.0, 1, "Aprovado"),
          ("TR-5-1", "PED-5", 250.0, 2, "Aprovado"), ("TR-5-2", "PED-5", 250.0, 2, "aprovado")]
    for i, (t, ped, val, parc, st) in enumerate(pg):
        p.append([t, ped, dt.date(2025, 1, 1 + i), val, parc, st])
    d = wb.create_sheet("Devolucoes")
    d.append(["devolucao_id", "pedido", "data_solicitacao", "valor_estornado", "status"])
    for i, (val, st) in enumerate(((100.0, "Reembolsado"), (40.0, "Em análise"), (70.0, "Recusado"), (30.0, "Reembolsado"), (5.0, "Recusado"))):
        d.append([f"DEV-{i}", f"PED-{i + 1}", dt.date(2025, 3, 1 + i), val, st])
    wb.save(path)


def _render(path, only):
    did = pipeline.process(path, "varejo.xlsx", only={(0, a) for a in only})
    m = pipeline.load(did, "model")
    dash = pipeline.load(did, "dashboard")
    _, planner = pipeline.get_planner(did)
    return did, m, dash, planner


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

    # a mesma aba exportada em xlsx e em csv tem que dar o mesmo resultado
    tmp = tempfile.mkdtemp()
    try:
        x, c = os.path.join(tmp, "OBRAS.xlsx"), os.path.join(tmp, "CONVÊNIOS.csv")   # csv: a tabela leva o nome do arquivo
        _convenios_xlsx(x)
        _convenios_csv(c)
        nx, cols_x, hero_x, kpis_x = _demo_de(x, "OBRAS.xlsx")
        nc, cols_c, hero_c, kpis_c = _demo_de(c, "CONVÊNIOS.csv")
        assert nx == nc == 6, (nx, nc)                                         # total sem rótulo removido nos dois
        assert cols_x[:3] == cols_c[:3] == ["#", "MUNICIPIO", "OBJETO"], (cols_x, cols_c)   # cabeçalho mesclado C:D
        assert not any(n.startswith("Coluna") for n in cols_x), cols_x
        assert abs(hero_x - 17844204.64) < 0.01 and abs(hero_c - 17844204.64) < 0.01, (hero_x, hero_c)
        assert kpis_x == kpis_c, (kpis_x, kpis_c)
        k = dict(kpis_x)
        assert k["Total de CONVÊNIOS"] == 6, k   # a linha é o registro (não o processo nem o município)
        assert k["Média de % EXECUÇÃO"] == round((1 + 1 + 0 + 0 + 0.15) / 5, 4), k
        assert "Total de STATUS" not in k, k
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    # várias abas no mesmo xlsx: o usuário escolhe; só a escolhida é processada
    tmp = tempfile.mkdtemp()
    try:
        x = os.path.join(tmp, "OBRAS 2026.xlsx")
        _varias_abas(x)
        ch = sheet_choices([(x, "OBRAS 2026.xlsx")])
        assert [c["sheet"] for c in ch] == ["CONVÊNIOS", "CRECHES PRAZOS", "Cópia de CONVÊNIOS"], ch   # a vazia não entra
        assert [c["default"] for c in ch] == [True, False, False] and ch[2]["hidden"], ch
        assert ch[1]["columns"] == ["CRECHE", "PRAZO", "VALOR"], ch[1]
        csv_path = os.path.join(tmp, "a.csv")
        with open(csv_path, "w", encoding="utf-8") as fh:
            fh.write("A;B\n1;2\n3;4\n")
        assert sheet_choices([(csv_path, "a.csv")]) is None                     # CSV: nada a escolher
        assert sheet_choices([(csv_path, "a.csv"), (x, "o.xlsx")]) is not None  # o xlsx junto ainda pergunta
        did = pipeline.process(x, "OBRAS 2026.xlsx", only={(0, "CRECHES PRAZOS")})
        try:
            m = pipeline.load(did, "model")
            assert [t["name"] for t in m["tables"]] == ["CRECHES PRAZOS"], [t["name"] for t in m["tables"]]
            assert m["file_name"] == "OBRAS 2026.xlsx — CRECHES PRAZOS", m["file_name"]
        finally:
            pipeline.delete_dataset(did)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    # semântica: o número tem que ser conceitualmente certo, não só matematicamente
    from app.engine.dashboard import render_kpi
    tmp = tempfile.mkdtemp()
    try:
        x = os.path.join(tmp, "varejo.xlsx")
        _varejo(x)
        did, m, dash, planner = _render(x, ["Pagamentos"])          # estorno fora; parcelas uma vez por pedido
        try:
            cols = {c["name"]: c for c in m["tables"][0]["columns"]}
            assert cols["status_pagamento"]["profile"]["distinct"] == 2, cols["status_pagamento"]["profile"]  # Aprovado = aprovado
            assert cols["parcelas"].get("repeat_key"), cols["parcelas"]["evidence"]
            d = render_demo(planner, dash, {})
            k = {x["label"]: x["value"] for x in d["kpis"]}
            assert d["hero"]["value"] == 1010 and d["hero"]["note"] == "sem Estornado", d["hero"]    # 2010 − 1000 estornado
            assert k["Estornado"] == 1000 and k["parcelas"] == 9 and k["Total de Pedidos"] == 5, k     # 9 parcelas, não 21
        finally:
            pipeline.delete_dataset(did)
        did, m, dash, planner = _render(x, ["Devolucoes"])          # em devolução, efetivo = reembolsado
        try:
            d = render_demo(planner, dash, {})
            assert d["hero"]["value"] == 130, d["hero"]
            assert {x["label"]: x["value"] for x in d["kpis"]}["Em análise + Recusado"] == 115, d["kpis"]
        finally:
            pipeline.delete_dataset(did)
        did, m, dash, planner = _render(x, ["Vendas", "Metas"])     # valor derivado; meta só onde é comparável
        try:
            assert planner.tables[dash["primary"]]["name"] == "Vendas"
            main = next(mm for mm in dash["metrics"].values() if mm.get("main") and mm["fact"] == dash["primary"])
            assert main["short"] == "Valor vendido efetivo" and "frete" not in main["label"].lower(), main
            assert abs(planner.total(main) - (180 + 50 + 300 + 1000 + 500)) < 1e-6        # Qtd × Preço × (1 − desc), sem Cancelado
            sit = next(c for c in m["tables"][0]["columns"] if c["name"] == "Situação")
            assert sit["profile"]["distinct"] == 2, sit["profile"]                        # Concluído = Concluída
            kpi = next(render_kpi(planner, dash, kk, {}) for kk in dash["kpis"] if kk["metric"] == "target")
            # 2025 e só Loja/Site (Telefone não tem meta): realizado 180+50+300 = 530 de meta 4500
            assert abs(kpi["value"] - 530 / 4500) < 1e-9 and "Telefone sem meta" in kpi["sub"], kpi
        finally:
            pipeline.delete_dataset(did)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    print("ok: regressões passaram")


if __name__ == "__main__":
    main()
