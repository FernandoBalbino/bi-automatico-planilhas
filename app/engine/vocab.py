"""Vocabulário determinístico: abreviações brasileiras, sinônimos e dicas de papel.

Substitui o que o LLM fazia no plano original (entender "Vl Liq", "Resp.", "Cód Cli").
É um arquivo editável: acrescente abreviações e sinônimos aqui conforme o uso.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


# abreviação -> palavra completa (sem acento, minúscula)
ABBREV = {
    "cod": "codigo", "cd": "codigo", "codigo": "codigo", "cods": "codigo",
    "cli": "cliente", "clie": "cliente", "clt": "cliente",
    "vend": "vendedor", "vdd": "vendedor", "vdr": "vendedor",
    "prod": "produto", "prd": "produto", "produt": "produto",
    "qtd": "quantidade", "qtde": "quantidade", "qt": "quantidade", "quant": "quantidade", "qnt": "quantidade",
    "#": "numero", "n": "numero", "no": "numero", "nº": "numero", "n°": "numero", "num": "numero", "nro": "numero", "nr": "numero",
    "dt": "data", "dta": "data",
    "vl": "valor", "vlr": "valor", "val": "valor", "vr": "valor",
    "liq": "liquido", "brt": "bruto", "bto": "bruto",
    "desc": "descricao", "descr": "descricao", "dsc": "desconto", "desct": "desconto",
    "resp": "responsavel", "mat": "matricula", "matr": "matricula",
    "func": "funcionario", "colab": "colaborador",
    "forn": "fornecedor", "fornec": "fornecedor",
    "cat": "categoria", "categ": "categoria",
    "emp": "empresa", "fil": "filial", "ped": "pedido",
    "nf": "nota_fiscal", "nfe": "nota_fiscal", "nfs": "nota_fiscal",
    "cid": "cidade", "mun": "municipio", "munic": "municipio",
    "dep": "departamento", "depto": "departamento", "dpto": "departamento",
    "tel": "telefone", "fone": "telefone", "cel": "celular",
    "end": "endereco", "obs": "observacao",
    "pct": "percentual", "perc": "percentual", "porc": "percentual", "%": "percentual",
    "unit": "unitario", "unitar": "unitario", "unid": "unidade", "und": "unidade", "un": "unidade",
    "tot": "total", "sld": "saldo", "est": "estoque", "estq": "estoque",
    "prc": "preco", "pr": "preco",
    "reg": "regional", "sup": "supervisor", "ger": "gerente", "rep": "representante",
    "fat": "faturamento", "rec": "receita", "cst": "custo", "mrg": "margem",
    "orc": "orcamento", "ref": "referencia", "pgto": "pagamento", "pag": "pagamento",
    "venc": "vencimento", "emis": "emissao", "comp": "competencia",
    "tx": "taxa", "med": "media", "mes": "mes", "ano": "ano",
    "loj": "loja", "reg.": "regional", "seg": "segmento",
}

# palavra -> conceito (sinônimos de domínio, usados só como reforço no sinal de nome)
CONCEPTS = {
    "cliente": "cliente", "consumidor": "cliente", "comprador": "cliente", "sacado": "cliente",
    "produto": "produto", "item": "produto", "sku": "produto", "mercadoria": "produto", "material": "produto",
    "vendedor": "pessoa", "funcionario": "pessoa", "colaborador": "pessoa", "equipe": "pessoa",
    "responsavel": "pessoa", "atendente": "pessoa", "representante": "pessoa", "consultor": "pessoa",
    "tecnico": "pessoa", "operador": "pessoa", "matricula": "pessoa", "gerente": "pessoa",
    "supervisor": "pessoa", "time": "pessoa", "staff": "pessoa", "pessoal": "pessoa",
    "loja": "loja", "filial": "loja", "unidade": "loja", "pdv": "loja",
    "fornecedor": "fornecedor",
    "categoria": "categoria", "grupo": "categoria", "familia": "categoria", "linha": "categoria",
    "cidade": "cidade", "municipio": "cidade",
    "estado": "uf", "uf": "uf",
    "pedido": "pedido", "ordem": "pedido",
    "departamento": "departamento", "setor": "departamento", "area": "departamento",
    "regional": "regiao", "regiao": "regiao",
    "aluno": "aluno", "estudante": "aluno", "turma": "turma", "curso": "curso",
}

# tokens que aparecem em toda aba e não provam nada
GENERIC = {
    "id", "codigo", "numero", "chave", "cadastro", "cad", "de", "do", "da", "dos", "das", "e", "a", "o",
    "tabela", "lista", "base", "dados", "registro", "geral", "nome", "descricao", "planilha", "aba",
    "controle", "relatorio", "info", "informacao",
}

ID_HINTS = {
    "id", "codigo", "matricula", "cpf", "cnpj", "sku", "ean", "chave", "referencia", "nota_fiscal",
    "pedido", "protocolo", "chamado", "ordem", "os", "placa", "registro", "rg", "cep", "contrato",
    "documento", "doc", "ticket", "cupom", "nis", "pis", "renavam", "chassi",
}
ID_WITH_NUMERO = True  # "Nº Pedido" -> numero + pedido

MEASURE_ADD = {
    "valor", "total", "quantidade", "receita", "faturamento", "custo", "venda", "vendido", "lucro",
    "desconto", "frete", "imposto", "peso", "volume", "horas", "hora_extra", "minutos", "km", "litros",
    "pontos", "comissao", "bruto", "liquido", "despesa", "gasto", "pagamento", "pago", "recebido",
    "montante", "soma", "meta", "orcamento", "realizado", "previsto", "juros", "multa", "acrescimo",
    "metragem", "salario", "bonus", "premio", "producao", "consumo", "investimento", "credito", "debito",
    "entrada", "saida", "unidades", "itens", "pecas", "caixas", "ocorrencias", "faltas", "atendimentos",
}
MEASURE_NONADD = {
    "preco", "unitario", "percentual", "taxa", "media", "nota", "indice", "margem", "cotacao",
    "aliquota", "idade", "temperatura", "avaliacao", "score", "rating", "razao", "proporcao", "cambio",
    "nps", "satisfacao", "markup", "rentabilidade", "variacao", "crescimento", "frequencia",   # "conversoes" é contagem
}
MEASURE_SEMI = {
    "saldo", "estoque", "efetivo", "headcount", "posicao", "inventario", "balanco", "patrimonio",
    "carteira", "backlog", "ativos", "contingente",
}
NOT_MEASURE = {"latitude", "longitude", "lat", "lon", "lng", "telefone", "celular", "cep", "ddd", "ramal"}
TIME_HINTS = {
    "data", "mes", "ano", "periodo", "competencia", "semana", "trimestre", "dia", "vencimento",
    "emissao", "dt", "datahora", "quando", "date", "month", "year", "semestre", "bimestre",
}
REVENUE_HINTS = ["receita", "faturamento", "venda", "vendido", "valor total", "valor", "total", "liquido", "bruto"]
COST_HINTS = ["custo", "cmv", "cpv", "despesa", "gasto"]
ORDER_HINTS = {"pedido", "nota_fiscal", "cupom", "venda", "ordem", "ticket", "protocolo", "chamado", "contrato"}
TARGET_HINTS = {"meta", "metas", "orcamento", "objetivo", "previsto", "budget", "target", "planejado"}

FLAG_PAIRS = [
    {"sim", "nao"}, {"s", "n"}, {"true", "false"}, {"verdadeiro", "falso"}, {"ativo", "inativo"},
    {"x", ""}, {"yes", "no"}, {"y", "n"}, {"ok", "nok"}, {"pago", "pendente"}, {"aprovado", "reprovado"},
    {"1", "0"}, {"v", "f"}, {"on", "off"},
]

MONTHS = {
    "jan": 1, "janeiro": 1, "fev": 2, "fevereiro": 2, "mar": 3, "marco": 3, "abr": 4, "abril": 4,
    "mai": 5, "maio": 5, "jun": 6, "junho": 6, "jul": 7, "julho": 7, "ago": 8, "agosto": 8,
    "set": 9, "setembro": 9, "out": 10, "outubro": 10, "nov": 11, "novembro": 11, "dez": 12, "dezembro": 12,
    "feb": 2, "apr": 4, "may": 5, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "dec": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}
MONTH_LABELS = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]

UF_NAMES = {
    "AC": "ACRE", "AL": "ALAGOAS", "AP": "AMAPA", "AM": "AMAZONAS", "BA": "BAHIA", "CE": "CEARA",
    "DF": "DISTRITO FEDERAL", "ES": "ESPIRITO SANTO", "GO": "GOIAS", "MA": "MARANHAO", "MT": "MATO GROSSO",
    "MS": "MATO GROSSO DO SUL", "MG": "MINAS GERAIS", "PA": "PARA", "PB": "PARAIBA", "PR": "PARANA",
    "PE": "PERNAMBUCO", "PI": "PIAUI", "RJ": "RIO DE JANEIRO", "RN": "RIO GRANDE DO NORTE",
    "RS": "RIO GRANDE DO SUL", "RO": "RONDONIA", "RR": "RORAIMA", "SC": "SANTA CATARINA", "SP": "SAO PAULO",
    "SE": "SERGIPE", "TO": "TOCANTINS",
}
UF_BY_NAME = {v: k for k, v in UF_NAMES.items()}


def _singular(w: str) -> str:
    if len(w) <= 3:
        return w
    if w.endswith("oes"):
        return w[:-3] + "ao"
    if w.endswith("aes"):
        return w[:-3] + "ao"
    if w.endswith("res") or w.endswith("zes"):
        return w[:-2]
    if w.endswith("is") and len(w) > 4:
        return w[:-2] + "l"
    if w.endswith("ns"):
        return w[:-2] + "m"
    if w.endswith("s") and not w.endswith(("ss", "us")):   # status, bônus, ônibus já são singulares
        return w[:-1]
    return w


@lru_cache(maxsize=4096)
def tokens(name: str) -> tuple[str, ...]:
    """'CodCli' -> ('codigo','cliente'); 'Vlr. Total' -> ('valor','total'); 'Nº Pedido' -> ('numero','pedido')."""
    if not name:
        return ()
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(name))
    s = s.replace("º", "º ").replace("°", "° ")
    s = strip_accents(s).lower()
    s = s.replace("%", " % ").replace("#", " # ")
    raw = re.findall(r"[a-z0-9º°%#]+", s)
    out = []
    for w in raw:
        w2 = ABBREV.get(w, w)
        if w2 == w:
            w2 = _singular(w)
            w2 = ABBREV.get(w2, w2)
        out.append(w2)
    # "nota fiscal" -> nota_fiscal
    joined = " ".join(out)
    joined = joined.replace("nota fiscal", "nota_fiscal").replace("hora extra", "hora_extra")
    return tuple(joined.split())


def concepts(name: str) -> set[str]:
    return {CONCEPTS.get(t, t) for t in tokens(name)}


def has_any(name: str, vocab: set[str]) -> bool:
    return any(t in vocab for t in tokens(name))


def name_similarity(n_col: str, one_col: str, one_table: str) -> float:
    """Fração dos tokens significativos da coluna N que aparecem na coluna/tabela do lado 1."""
    tn = concepts(n_col) - GENERIC
    t1 = (concepts(one_col) | concepts(one_table)) - GENERIC
    if not tn:
        return 0.0
    return len(tn & t1) / len(tn)


def norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", strip_accents(str(s)).upper().strip())
