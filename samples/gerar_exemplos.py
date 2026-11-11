"""Gera planilhas de teste propositalmente "sujas", baseadas no exemplo da análise técnica.

    python samples/gerar_exemplos.py
"""
import csv
import datetime as dt
import random
from pathlib import Path

import openpyxl
from openpyxl.styles import Font

OUT = Path(__file__).resolve().parent
rnd = random.Random(2025)


def cpf():
    n = [rnd.randint(0, 9) for _ in range(9)]
    for i in (9, 10):
        s = sum(n[j] * ((i + 1) - j) for j in range(i))
        d = (s * 10) % 11
        n.append(0 if d == 10 else d)
    s = "".join(map(str, n))
    return s


def cnpj():
    n = [rnd.randint(0, 9) for _ in range(8)] + [0, 0, 0, 1]
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6] + w1
    for w in (w1, w2):
        s = sum(n[i] * w[i] for i in range(len(w)))
        d = 11 - (s % 11)
        n.append(0 if d >= 10 else d)
    return "".join(map(str, n))


def mask(doc):
    if len(doc) == 11:
        return f"{doc[:3]}.{doc[3:6]}.{doc[6:9]}-{doc[9:]}"
    return f"{doc[:2]}.{doc[2:5]}.{doc[5:8]}/{doc[8:12]}-{doc[12:]}"


FIRST = ["Ana", "Bruno", "Carla", "Diego", "Eduarda", "Felipe", "Gabriela", "Henrique", "Isabela", "João", "Karina",
         "Lucas", "Mariana", "Nicolas", "Olívia", "Paulo", "Queila", "Rafael", "Sofia", "Tiago", "Ursula", "Vitor",
         "Wesley", "Yasmin", "Zeca", "Amanda", "Breno", "Cecília", "Danilo", "Elisa", "Fábio", "Giovana", "Hugo",
         "Ingrid", "Júlio", "Larissa", "Marcelo", "Natália", "Otávio", "Priscila", "Renato", "Sabrina", "Thiago",
         "Valéria", "William"]
LAST = ["Silva", "Souza", "Oliveira", "Santos", "Pereira", "Costa", "Rodrigues", "Almeida", "Nascimento", "Lima",
        "Araújo", "Fernandes", "Carvalho", "Gomes", "Martins", "Rocha", "Ribeiro", "Alves", "Monteiro", "Mendes"]
CITIES = [("São Paulo", "SP"), ("Campinas", "SP"), ("Santos", "SP"), ("Rio de Janeiro", "RJ"), ("Niterói", "RJ"),
          ("Belo Horizonte", "MG"), ("Uberlândia", "MG"), ("Curitiba", "PR"), ("Londrina", "PR"),
          ("Porto Alegre", "RS"), ("Florianópolis", "SC"), ("Salvador", "BA"), ("Recife", "PE"),
          ("Fortaleza", "CE"), ("Goiânia", "GO"), ("Brasília", "DF")]
CATS = {"Bebidas": (4, 25), "Mercearia": (3, 40), "Limpeza": (5, 35), "Higiene": (4, 50), "Hortifruti": (2, 15),
        "Padaria": (1, 20), "Frios": (8, 70), "Utilidades": (10, 120)}
PRODS = {"Bebidas": ["Refrigerante", "Suco", "Água Mineral", "Cerveja", "Energético"],
         "Mercearia": ["Arroz", "Feijão", "Macarrão", "Óleo", "Açúcar", "Café"],
         "Limpeza": ["Detergente", "Sabão em Pó", "Desinfetante", "Amaciante"],
         "Higiene": ["Shampoo", "Sabonete", "Creme Dental", "Desodorante"],
         "Hortifruti": ["Banana", "Tomate", "Batata", "Cebola", "Maçã"],
         "Padaria": ["Pão Francês", "Bolo", "Biscoito", "Torrada"],
         "Frios": ["Queijo", "Presunto", "Iogurte", "Manteiga"],
         "Utilidades": ["Pilha", "Lâmpada", "Vassoura", "Esponja"]}


def controle_vendas():
    wb = openpyxl.Workbook()
    # ---------------- Cad Prod
    ws = wb.active
    ws.title = "Cad Prod"
    ws.append(["Código", "Descrição", "Categoria", "Preço"])
    prods = []
    for code in range(1001, 1501):
        cat = rnd.choice(list(CATS))
        lo, hi = CATS[cat]
        name = f"{rnd.choice(PRODS[cat])} {rnd.choice(['', 'Premium ', 'Light ', 'Tradicional '])}{rnd.choice(['500g', '1kg', '2L', '350ml', 'un', 'pct', '1L', '200g'])}".replace("  ", " ")
        price = round(rnd.uniform(lo, hi), 2)
        prods.append((code, f"{name} #{code}", cat, price))
        ws.append([code, f"{name} #{code}", cat, price])
    # ---------------- Equipe
    ws = wb.create_sheet("Equipe")
    ws.append(["Matrícula", "Nome", "Regional"])
    team = []
    for i in range(45):
        nome = f"{FIRST[i]} {LAST[i % len(LAST)]}"
        reg = ["Sul", "Sudeste", "Nordeste", "Centro-Oeste", "Capital"][i % 5]
        team.append((i + 1, nome, reg))
        ws.append([i + 1, nome, reg])
    # ---------------- Clientes (CPF/CNPJ com máscara)
    ws = wb.create_sheet("Clientes")
    ws.append(["CPF/CNPJ", "Razão Social", "Cidade", "UF"])
    clients = []
    for i in range(1200):
        doc = cpf() if rnd.random() < 0.7 else cnpj()
        city, uf = rnd.choice(CITIES)
        if len(doc) == 11:
            rs = f"{rnd.choice(FIRST)} {rnd.choice(LAST)} {rnd.choice(LAST)}"
        else:
            rs = f"{rnd.choice(['Mercado', 'Comercial', 'Distribuidora', 'Empório', 'Atacado'])} {rnd.choice(LAST)} {rnd.choice(['Ltda', 'ME', 'EIRELI', 'S/A'])}"
        clients.append(doc)
        ws.append([mask(doc), rs, city, uf])
    # ---------------- Base (fato) com preâmbulo, total e sujeiras
    ws = wb.create_sheet("Base", 0)
    ws.append(["Controle de Vendas 2025"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Gerado em 05/01/2026 pelo sistema"])
    ws.append([])
    ws.append(["Data", "Cód", "Vend.", "Qtd", "Vlr Total", "Cliente"])
    used_prods = rnd.sample(prods, 380)
    weights = [1 / (i + 1) ** 0.8 for i in range(len(used_prods))]
    team_used = team[:44]
    client_pool = rnd.sample(clients, 900)
    orphans = [cpf() for _ in range(30)]
    total = 0.0
    start = dt.date(2025, 1, 1)
    for i in range(4312):
        d = start + dt.timedelta(days=int(rnd.triangular(0, 364, 300)))
        p = rnd.choices(used_prods, weights=weights)[0]
        seller = rnd.choices(team_used, weights=[1 + (j % 7) for j in range(44)])[0]
        q = rnd.randint(1, 40)
        v = round(q * p[3] * (rnd.uniform(0.85, 0.97) if rnd.random() < 0.03 else 1), 2)
        cli = rnd.choice(orphans) if rnd.random() < 0.008 else rnd.choice(client_pool)
        if rnd.random() < 0.004:
            cli = "-"
        total += v
        ws.append([d, p[0], seller[1], q, v, cli])
    for row in ws.iter_rows(min_row=5, min_col=1, max_col=1):
        for c in row:
            c.number_format = "DD/MM/YYYY"
    ws.append(["Total", None, None, None, round(total, 2), None])
    # ---------------- Metas (mês × vendedor)
    ws = wb.create_sheet("Metas")
    ws.append(["Mês", "Vendedor", "Meta"])
    for m in range(1, 13):
        for (_mat, nome, _reg) in team:
            ws.append([dt.date(2025, m, 1), nome, round(rnd.uniform(1500, 6000), -1)])
    for row in ws.iter_rows(min_row=2, min_col=1, max_col=1):
        for c in row:
            c.number_format = "MMM/YYYY"
    path = OUT / "Controle Vendas 2025.xlsx"
    wb.save(path)
    return path


def vendas_csv():
    path = OUT / "vendas_lojas.csv"
    lojas = ["Loja Centro", "Loja Shopping", "Loja Norte", "Loja Sul", "Quiosque Praia"]
    rows = []
    for i in range(2500):
        d = dt.date(2024, 1, 1) + dt.timedelta(days=rnd.randint(0, 540))
        cat = rnd.choice(list(CATS))
        prod = rnd.choice(PRODS[cat])
        q = rnd.randint(1, 12)
        pu = round(rnd.uniform(*CATS[cat]), 2)
        tot = round(q * pu, 2)
        pago = rnd.choice(["Sim", "Sim", "Sim", "Não"])
        fmt = lambda x: f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        rows.append([d.strftime("%d/%m/%Y"), rnd.choice(lojas), prod, cat, q, "R$ " + fmt(pu), fmt(tot), pago,
                     rnd.choice(["N/A", "", "Cliente pediu nota", "-"]) if rnd.random() < 0.3 else ""])
    with open(path, "w", newline="", encoding="cp1252") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Data da Venda", "Loja", "Produto", "Categoria", "Qtde", "Valor Unitário", "Valor Total", "Pago", "Obs"])
        w.writerows(rows)
    return path


def orcamento_cruzado():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Orçamento"
    ws.append(["Orçamento de Despesas 2025"])
    ws.append([])
    meses = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]
    ws.append(["Departamento", "Conta"] + meses + ["Total"])
    for dep in ["Comercial", "Financeiro", "TI", "RH", "Logística", "Marketing"]:
        for conta in ["Pessoal", "Viagens", "Serviços de terceiros", "Material"]:
            vals = [round(rnd.uniform(2000, 30000), 2) for _ in meses]
            ws.append([dep, conta] + vals + [round(sum(vals), 2)])
    ws.append(["Total geral", None] + [None] * 13)
    path = OUT / "Orçamento 2025 (tabela cruzada).xlsx"
    wb.save(path)
    return path


if __name__ == "__main__":
    for fn in (controle_vendas, vendas_csv, orcamento_cruzado):
        print("gerado:", fn())
