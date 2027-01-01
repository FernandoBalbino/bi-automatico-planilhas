"""Regressões vindas de planilhas reais. Roda sem pytest:

    .venv/Scripts/python.exe -m tests.regressoes

Planilha exportada por sistema (Apache POI): título mesclado sobre a tabela, coluna "#" com número
repetido, valores em R$ que são fórmulas gravadas SEM o resultado. O openpyxl também grava fórmulas
sem resultado, então ele reproduz o caso sem precisar dos dados reais.
"""
import os
import re
import tempfile

import openpyxl

from app import pipeline
from app.engine.dashboard import render_demo, render_visual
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
    ws.merge_cells("A1:J1")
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


UNEAL = [  # #, construtora, processo, obra, valor, nota de empenho (coluna sem cabeçalho), fonte, setor/status
    (1, "DBN", "E:01800.0000009062/2026", "1º Medição - UNEAL SÃO MIGUEL DOS CAMPOS", 390437.26, "2025NE05756", "TESOURO", "SEDUC SUPCONP."),
    (2, "DBN", "E:01800.0000015757/2026", "2ª Medição - UNEAL SÃO MIGUEL DOS CAMPOS", 4480338.97, "2025NE05756", "TESOURO", "SEDUC SUPCONP."),
    (3, "DBN", "E:01800.0000028561/2026", "4ª Medição - UNEAL SÃO MIGUEL DOS CAMPOS", 1440329.30, "2026NE01640 ", "TESOURO", "SEDUC SUPCONP."),
    (4, "DBN", "E:01800.0000036781/2026", "6ª Medição - UNEAL SÃO MIGUEL DOS CAMPOS", 646354.29, "2026NE01640 ", "TESOURO", "SEDUC SUPCONP."),
    (5, "DBN", "E:01800.0000040243/2026", "7ª Medição - UNEAL SÃO MIGUEL DOS CAMPOS", 237769.03, "2026NE01640 ", "TESOURO", "GEFO (F/APROVAÇÃO)"),
]
UNEAL_MANUT = (None, "LÍDER ENGENHARIA", "E:01800.0000037308/2026", "7ª MEDIÇÃO", " R$ 7.869.790,34", None, "TESOURO", "SEDUC SUPCONP")


def _uneal_xlsx(path):
    """Aba UNEAL (OBRAS SUENG 2026): título mesclado, coluna F sem cabeçalho, linhas de SEÇÃO mescladas de A a H
    ("ESCOLAS", "MANUTENÇÃO"), TOTAL da 1ª seção mesclado em A:D e um valor digitado como texto "R$ 7.869.790,34"."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "UNEAL"
    ws["A1"] = "UNEAL MEDIÇÕES PENDENTES"
    ws.merge_cells("A1:H1")
    ws.append(["#", "CONSTRUTORA", "PROCESSSO", "OBRA", "VALOR ", None, "FONTE", "SETOR/STATUS"])
    ws.append(["ESCOLAS"])
    ws.merge_cells("A3:H3")
    for r in UNEAL:
        ws.append(list(r))
        ws.cell(ws.max_row, 5).number_format = "[$R$]#,##0.00"
    ws.append(["TOTAL", None, None, None, 7195228.85])
    ws.merge_cells(f"A{ws.max_row}:D{ws.max_row}")
    ws.append(["MANUTENÇÃO"])
    ws.merge_cells(f"A{ws.max_row}:H{ws.max_row}")
    ws.append(list(UNEAL_MANUT))
    wb.save(path)


def _uneal_csv(path):
    """A mesma aba exportada em CSV pelo Google Sheets: a seção vira uma célula solta ("ESCOLAS,,,,,,,")."""
    import csv

    def brl(v):
        return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["UNEAL MEDIÇÕES PENDENTES"] + [""] * 7)
        w.writerow(["#", "CONSTRUTORA", "PROCESSSO", "OBRA", "VALOR ", "", "FONTE", "SETOR/STATUS"])
        w.writerow(["ESCOLAS"] + [""] * 7)
        for r in UNEAL:
            w.writerow([r[0], r[1], r[2], r[3], brl(r[4]), r[5], r[6], r[7]])
        w.writerow(["TOTAL", "", "", "", brl(7195228.85), "", "", ""])
        w.writerow(["MANUTENÇÃO"] + [""] * 7)
        w.writerow(["" if v is None else v for v in UNEAL_MANUT])


def _checa_uneal(path, nome):
    did = pipeline.process(path, nome)
    try:
        m = pipeline.load(did, "model")
        t = m["tables"][0]
        assert len(m["tables"]) == 1 and t["n_rows"] == 6, (len(m["tables"]), t["n_rows"])   # 5 escolas + 1 manutenção
        col = {c["name"]: c for c in t["columns"]}
        assert col["VALOR"]["dtype"] == "float" and col["VALOR"]["role"] == "medida_aditiva", col["VALOR"]["evidence"]
        assert col["#"]["role"] == "identificador" and col["PROCESSSO"]["role"] == "identificador", (col["#"], col["PROCESSSO"])
        assert "Nota de empenho" in col and "Coluna F" not in col, list(col)           # sem cabeçalho, nomeada pelo formato
        assert "Seção" in col and col["Seção"]["profile"]["distinct"] == 2, list(col)
        rem = t["lineage"]["removed_rows"]
        assert [r["reason"] for r in rem] == ["rótulo de seção", "linha de total/subtotal", "rótulo de seção"], rem
        chk = rem[1]["checks"][0]                                                       # TOTAL declarado = soma da seção
        assert chk["status"] == "ok" and chk["section"] == "ESCOLAS" and chk["rows"] == 5, chk
        dash = pipeline.load(did, "dashboard")
        _, planner = pipeline.get_planner(did)
        d = render_demo(planner, dash, {})
        assert abs(d["hero"]["value"] - 15065019.19) < 0.01, d["hero"]                   # 7.195.228,85 + 7.869.790,34
        assert d["title"] == "UNEAL MEDIÇÕES PENDENTES", d["title"]
        k = {x["label"]: x["value"] for x in d["kpis"]}
        assert k["Total de Medições"] == 6, k                                            # cada linha é uma medição, não uma obra
        sec = {"dims": [{"ref": {"table": "t0", "col": col["Seção"]["id"]}, "values": ["ESCOLAS"]}]}
        assert abs(render_demo(planner, dash, sec)["hero"]["value"] - 7195228.85) < 0.01   # bate com o TOTAL da planilha
        charts = d["charts"] + d["complex"] + [render_visual(planner, dash, v, {}) for v in dash["visuals"] + dash["more"]]
        assert not any(c["type"] == "heatmap" for c in charts), [c["title"] for c in charts]   # 6 registros: sem mapa
        for c in charts:
            xs = [p["x"] for p in c.get("data", []) if isinstance(p, dict)]
            assert not any(isinstance(x, str) and re.fullmatch(r"[\d.,]+", x) for x in xs), c["title"]   # valor nunca é categoria
            if c.get("metric_label", "").startswith(("Qtd", "Quantidade")):
                assert max((p["v"] or 0) for p in c["data"]) > 1, c["title"]              # contagem só de 1 não entra
        assert any("Seção" in c["title"] and "VALOR" in c["title"] for c in d["charts"]), [c["title"] for c in d["charts"]]
    finally:
        pipeline.delete_dataset(did)


def _tesouro_xlsx(path):
    """MEDIÇÕES TESOURO: cabeçalho separado dos dados por uma linha vazia mesclada, grupos por construtora com
    subtotal SEM rótulo (só o número) e total geral no fim; uma lista de rótulos soltos numa tabela ao lado."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "MEDIÇÕES  TESOURO"
    ws["A1"] = "MEDIÇÕES TESOURO"
    ws.merge_cells("A1:F1")
    ws.append(["CONSTRUTORA", "PROCESSSO", "OBRA", "VALOR ", "FONTE", "SETOR/STATUS"])
    ws.append([])
    ws.merge_cells("A3:F3")                                 # linha vazia mesclada entre cabeçalho e dados
    grupos = [("INOVAR", [275909.15, 75808.49]), ("CONSÓRCIO DAS CRECHES", [16841.81, 737793.15, 84779.73]),
              ("DBN SISTEMAS CONSTRUTIVOS", [829766.11, None, 264865.71])]
    n = 0
    for emp, vals in grupos:
        for v in vals:
            n += 1
            ws.append([emp, f"E:01800.00000{n:05d}/2026", f"{n}ª Obra {n}", v, "TESOURO", "SUPCONP"])
        ws.append([None, None, None, round(sum(x for x in vals if x), 2)])
        ws.merge_cells(f"A{ws.max_row}:C{ws.max_row}")
    ws.append([None, None, None, round(sum(x for _, vs in grupos for x in vs if x), 2)])
    wb.save(path)


def _totais_xlsx(path):
    """EMPENHO / REAJUSTES / ESCOLAS INAUGURADAS: total filtrado ("TOTAL FUNDEB"), total que diverge da soma e
    total que deixa de fora um valor digitado como texto (a SOMA do Excel ignora texto)."""
    wb = openpyxl.Workbook()
    a = wb.active
    a.title = "EMPENHO"
    a.append(["#", "OBJETO", "FONTE", "VALOR"])
    for r in ((1, "ESCOLAS DO CORAÇÃO", "FUNDEB", 9666201.45), (2, "CRECHE CRIA", "FUNDEF", 28631938.41),
              (3, "CRECHE CRIA", "FUNDEF", 54259119.70)):
        a.append(list(r))
    a.append(["TOTAL FUNDEB", None, None, 9666201.45])
    a.append(["TOTAL FUNDEF", None, None, 82891058.11])
    a.append(["TOTAL", None, None, 92557259.56])
    b = wb.create_sheet("REAJUSTES")
    b.append(["#", "CIDADE", "FONTE", "VALOR"])
    for i in range(1, 7):
        b.append([i, f"Cidade {i}", "FUNDEF", 642107.52])
    b.append(["TOTAL", None, None, round(4 * 642107.52, 2)])         # SOMA com intervalo curto: 4 de 6 parcelas
    c = wb.create_sheet("INAUGURADAS")
    c.append(["#", "ESCOLA", "VALOR DO CONTRATO"])
    for i, v in enumerate((1000.0, 2000.0, "R$  3.000,00", 4000.0), 1):
        c.append([i, f"Escola {i}", v])
    c.append(["TOTAL", None, 7000.0])                                # o Excel não somou o "R$ 3.000,00" em texto
    wb.save(path)


def _grupos_xlsx(path):
    """Planilha "visual" feita à mão (dados inventados): grupos separados por linha vazia, rótulos de grupo,
    subtotais com =SOMA do grupo, nome mesclado em linha de dados (B:D e B:F), coluna oculta preenchida até o fim
    da aba, linha oculta com registro, código de contrato que o Sheets transformou em data, % digitado errado,
    prazo misturando data e texto, conta solta abaixo da tabela e coluna "#"."""
    import datetime as dt
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "OBRAS"
    ws["A1"] = "RESUMO OBRAS"
    ws.merge_cells("A1:J1")
    ws.append(["#", "OBJETO", "MUNICÍPIO", "EMPRESA", "Nº CONTRATO", "STATUS", "VALOR", "% EXECUTADO", "PRAZO", "VALOR MEDIDO"])
    d = dt.date
    ws.append([None, None, "PROGRAMA A"])
    ws.append([None, None, "GRUPO 1"])
    ws.append([1, None, "ALFA", "EMP X", "10/2025", "EM ANDAMENTO", 100.0, 0.5, d(2026, 3, 1), 50.0])
    ws.append([2, None, None, None, d(2024, 6, 1), "CONCLUÍDA", 200.0, 1.0, "1ª QUINZENA DE MAIO", 200.0])
    ws.merge_cells("B6:D6")
    ws["B6"] = "BETA (CENTRO)"
    ws.append([3, None, "GAMA", "EMP X", "11/2025", "AGUARDANDO TERRENO", 300.0, 7.5, d(2026, 4, 10), 0.0])
    ws.append([None, None, "TOTAL GRUPO 1", None, None, None, "=SUM(G5:G7)"])
    ws.append([])
    ws.append([None, None, "GRUPO 2"])
    ws.append([4, None, "DELTA", "EMP Y", "12/2025", "EM ANDAMENTO", 400.0, 0.25, d(2026, 5, 2), 100.0])
    ws.append([5, None, None, None, None, None, None, 0.9, d(2026, 6, 1), 10.0])
    ws.merge_cells("B12:F12")
    ws["B12"] = "EPSILON (NORTE)"
    ws.append([6, None, "ZETA", "EMP Y", d(2025, 3, 1), "CONCLUÍDA", 500.0, 1.0, "2ª QUINZENA DE JUNHO", 500.0])
    ws.append([None, None, "TOTAL GRUPO 2", None, None, None, "=SUM(G11:G13)"])
    ws.append([])
    ws.append([None, None, "TOTAL GERAL", None, None, None, "=SUM(G5:G7)+SUM(G11:G13)"])
    for r in range(17, 41):
        ws.cell(r, 2, "ESCOLA")                 # coluna oculta arrastada até o fim da aba
    ws["G20"] = 99999                           # conta solta abaixo da tabela
    ws.column_dimensions["B"].hidden = True
    ws.row_dimensions[13].hidden = True
    for r in range(5, 14):
        ws.cell(r, 8).number_format = "0.00%"
    # status de pagamento: aqui "aguardando" é valor a confirmar (fica fora do efetivo)
    w2 = wb.create_sheet("PAGAMENTOS")
    w2.append(["CLIENTE", "STATUS", "VALOR"])
    for i, st in enumerate(["Pago", "Pago", "Aguardando pagamento", "Cancelado", "Pago", "Aguardando pagamento"]):
        w2.append([f"Cliente {i % 3}", st, 100.0 * (i + 1)])
    # contrato repetido: valor médio por contrato (não "ticket médio", que é de venda)
    w3 = wb.create_sheet("CONTRATOS")
    w3.append(["Nº CONTRATO", "MUNICÍPIO", "VALOR"])
    for i, (ct, mu) in enumerate([("01/2025", "A"), ("01/2025", "B"), ("02/2025", "A"), ("03/2025", "C"), ("03/2025", "B"), ("04/2025", "A")]):
        w3.append([ct, mu, 10.0 * (i + 1)])
    wb.save(path)


def _checa_grupos(path):
    sheets, _ = read_file(path, {"OBRAS"})
    tables, _ = normalize(sheets, "grupos.xlsx")
    assert len(tables) == 1, [(t.name, t.range) for t in tables]       # os grupos são uma tabela só
    t = tables[0]
    col = {c.name: c for c in t.columns}
    assert col["MUNICÍPIO"].values == ["ALFA", "BETA (CENTRO)", "GAMA", "DELTA", "EPSILON (NORTE)", "ZETA"], col["MUNICÍPIO"].values
    assert col["EMPRESA"].values == ["EMP X", None, "EMP X", "EMP Y", None, "EMP Y"], col["EMPRESA"].values   # mescla não espalha
    assert col["STATUS"].values[4] is None, col["STATUS"].values
    assert col["Nº CONTRATO"].dtype == "text" and col["Nº CONTRATO"].flags.get("dates_as_codes") == 2, col["Nº CONTRATO"].flags
    assert col["Nº CONTRATO"].values == ["10/2025", "06/2024", "11/2025", "12/2025", None, "03/2025"], col["Nº CONTRATO"].values
    assert col["% EXECUTADO"].values[2] is None and col["% EXECUTADO"].flags["out_of_range"]["count"] == 1, col["% EXECUTADO"].flags
    assert col["PRAZO"].flags.get("mostly_dates"), col["PRAZO"].flags
    assert abs(sum(v for v in col["VALOR"].values if v) - 1500.0) < 1e-9, col["VALOR"].values       # sem a conta solta
    assert col["Linha oculta na planilha"].values == ["Não"] * 5 + ["Sim"], col["Linha oculta na planilha"].values
    assert "OBJETO" not in col, col.keys()    # oculta só com o nome mesclado e o valor arrastado: sobra vazia e sai
    reasons = [r["reason"] for r in t.lineage["removed_rows"]]
    assert reasons.count("abaixo do total geral (fora da tabela)") >= 20, reasons    # TOTAL GERAL fecha a tabela
    assert any(r["row"] == 20 for r in t.lineage["removed_rows"]), reasons           # conta solta não é registro

    # sem total geral: número sozinho, sem rótulo, abaixo dos registros = conta solta; linha só em coluna oculta sai
    from app.engine.reader import Sheet
    rows = [["CIDADE", "EMPRESA", "STATUS", "VALOR"], ["A", "X", "OK", 10.0], ["B", "Y", "OK", 20.0],
            ["C", "X", "OK", 30.0], [None, None, None, 5000.0], ["D", "Y", "OK", 40.0]]
    tl, _ = normalize([Sheet("Solto", rows)], "s.xlsx")
    assert tl[0].n_rows == 4 and abs(sum(tl[0].col("c3").values) - 100.0) < 1e-9, tl[0].col("c3").values
    assert [r["reason"] for r in tl[0].lineage["removed_rows"]] == ["número solto sem identificação (conta fora da tabela)"]
    rows = [["CIDADE", "EMPRESA", "STATUS", "VALOR", "AUX"], ["A", "X", "OK", 10.0, None], ["B", "Y", "OK", 20.0, None],
            ["C", "X", "OK", 30.0, None], [None, None, None, None, "lixo"], ["D", "Y", "OK", 40.0, None]]
    sh = Sheet("Oculta", rows)
    sh.hidden_cols = {4}
    tl, _ = normalize([sh], "o.xlsx")
    assert tl[0].n_rows == 4 and [r["reason"] for r in tl[0].lineage["removed_rows"]] == ["valor só em coluna oculta da planilha"]
    # "TOTAL" depois de subtotais e igual à soma de tudo também fecha a tabela; um "TOTAL" de grupo não
    rows = [["FONTE", "OBJETO", "VALOR"], ["F1", "a", 1.0], ["F2", "b", 2.0], ["TOTAL F1", None, 1.0], ["TOTAL F2", None, 2.0],
            ["TOTAL", None, 3.0], [None, None, None], [None, None, 7.0], [None, None, 8.0], ["FALTA", None, 99.0]]
    tl, _ = normalize([Sheet("Fecha", rows)], "f.xlsx")
    assert tl[0].n_rows == 2 and "abaixo do total geral (fora da tabela)" in [r["reason"] for r in tl[0].lineage["removed_rows"]], tl[0].lineage["removed_rows"]
    sub = [c for r in t.lineage["removed_rows"] for c in r.get("checks", []) if r["preview"].startswith("TOTAL GRUPO")]
    assert [c["status"] for c in sub] == ["ok", "ok"] and all(c.get("formula") for c in sub), sub   # grupo = intervalo da SOMA
    secs = " | ".join(v or "" for v in col["Seção"].values)
    assert secs.count("GRUPO 1") == 3 and secs.count("GRUPO 2") == 3, secs

    did = pipeline.process(path, "grupos.xlsx", only={(0, "OBRAS"), (0, "PAGAMENTOS"), (0, "CONTRATOS")})
    try:
        m = pipeline.load(did, "model")
        dash = pipeline.load(did, "dashboard")
        tb = {x["name"]: x for x in m["tables"]}
        obras = tb["RESUMO OBRAS"] if "RESUMO OBRAS" in tb else next(x for x in m["tables"] if x["sheet"] == "OBRAS")
        hashc = next(c for c in obras["columns"] if c["name"] == "#")
        assert hashc.get("row_number"), hashc                                   # numeração não é chave
        assert not any((r["from_table"], r["from_col"]) == (obras["id"], hashc["id"])
                       or (r["to_table"], r["to_col"]) == (obras["id"], hashc["id"]) for r in m["relationships"])
        mids = list(dash["metrics"])
        assert obras["id"] in dash["facts"], (obras["type"], dash["facts"])
        assert not any(k.startswith(obras["id"] + ":") and k.endswith(":eff") for k in mids), mids   # etapa de obra
        pag = next(x for x in m["tables"] if x["sheet"] == "PAGAMENTOS")
        assert any(k.startswith(pag["id"] + ":") and k.endswith(":eff") for k in mids), mids         # pagamento
        con = next(x for x in m["tables"] if x["sheet"] == "CONTRATOS")
        tk = [v for k, v in dash["metrics"].items() if k.startswith(con["id"] + ":") and v["kind"] == "ticket"]
        assert next(c for c in con["columns"] if c["name"] == "Nº CONTRATO")["dtype"] == "text"   # 01/2025 é código
        assert tk and tk[0]["label"] == "VALOR médio por contrato", tk
        _, planner = pipeline.get_planner(did)
        for v in dash["visuals"]:                                               # gráfico de outra tabela diz qual é
            if v.get("fact") and v["fact"] != dash["primary"] and v["type"] not in ("target", "target_time"):
                assert "·" in v["title"], v["title"]
        q = [i["title"] for i in pipeline.load(did, "quality")["items"]]
        assert any("linhas ocultas" in s for s in q) and any("voltaram a ser código" in s for s in q), q
    finally:
        pipeline.delete_dataset(did)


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

    # UNEAL: seções mescladas não são registros; o valor é medida, não categoria; o mesmo em xlsx e csv
    tmp = tempfile.mkdtemp()
    try:
        x, c = os.path.join(tmp, "OBRAS SUENG 2026.xlsx"), os.path.join(tmp, "UNEAL.csv")
        _uneal_xlsx(x)
        _uneal_csv(c)
        _checa_uneal(x, "OBRAS SUENG 2026.xlsx")
        _checa_uneal(c, "UNEAL.csv")

        # cabeçalho separado por linha vazia + subtotais sem rótulo + total geral
        x = os.path.join(tmp, "tesouro.xlsx")
        _tesouro_xlsx(x)
        sheets, _ = read_file(x)
        tables, _ = normalize(sheets, "tesouro.xlsx")
        assert len(tables) == 1, [t.name for t in tables]
        t = tables[0]
        assert [c.name for c in t.columns] == ["CONSTRUTORA", "PROCESSSO", "OBRA", "VALOR", "FONTE", "SETOR/STATUS"], [c.name for c in t.columns]
        assert t.n_rows == 8, t.n_rows                                                     # 4 linhas de soma fora
        assert abs(sum(v for v in t.col("c3").values if v) - 2285764.15) < 0.01
        reasons = [r["reason"] for r in t.lineage["removed_rows"]]
        assert reasons.count("subtotal sem rótulo (soma do grupo acima)") == 2 and reasons.count("linha igual à soma das anteriores") == 2, reasons

        # lista de rótulos soltos em sequência é uma coluna, não seções
        from app.engine.reader import Sheet
        rows = [["NOME", "TIPO", "VALOR", "STATUS"], ["A", "X", 1.0, "OK"], ["B", "Y", 2.0, "OK"], ["C", "X", 3.0, "OK"]]
        rows += [["ESCOLA 12 SALAS"], ["ESCOLA 04 SALAS"], ["ESCOLA 06 SALAS"], ["ESCOLA 08 SALAS"], ["ESCOLA 10 SALAS"]]
        tl, _ = normalize([Sheet("Lista", [r + [None] * (4 - len(r)) for r in rows])], "l.xlsx")
        assert "Seção" not in [c.name for c in tl[0].columns] and tl[0].n_rows == 8, ([c.name for c in tl[0].columns], tl[0].n_rows)

        # conferência dos totais declarados: filtrado, divergente e com valor em texto
        x = os.path.join(tmp, "totais.xlsx")
        _totais_xlsx(x)
        sheets, _ = read_file(x)
        tables, _ = normalize(sheets, "totais.xlsx")
        tb = {t.sheet: t for t in tables}
        chk = [r["checks"][0] for r in tb["EMPENHO"].lineage["removed_rows"]]
        assert [c["status"] for c in chk] == ["ok", "ok", "ok"] and chk[0]["filter"] == "FONTE = FUNDEB", chk
        assert tb["EMPENHO"].n_rows == 3
        div = tb["REAJUSTES"].lineage["removed_rows"][0]["checks"][0]
        assert div["status"] == "diverge" and abs(div["computed"] - 6 * 642107.52) < 0.01, div
        txt = tb["INAUGURADAS"].lineage["removed_rows"][0]["checks"][0]
        assert txt["status"] == "texto" and txt["as_text"][0]["row"] == 4 and txt["computed"] == 10000.0, txt
        did = pipeline.process(x, "totais.xlsx", only={(0, "REAJUSTES")})
        try:
            titulos = [i["title"] for i in pipeline.load(did, "quality")["items"]]
            assert any(s.startswith("Total declarado diverge da soma: VALOR") for s in titulos), titulos
        finally:
            pipeline.delete_dataset(did)

        # planilha "visual": grupos, mesclas em linha de dados, coluna/linha ocultas, códigos virados data…
        x = os.path.join(tmp, "grupos.xlsx")
        _grupos_xlsx(x)
        _checa_grupos(x)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    print("ok: regressões passaram")


if __name__ == "__main__":
    main()
