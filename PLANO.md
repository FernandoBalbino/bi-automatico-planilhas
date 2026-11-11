# Plano revisado — Motor de BI automático **sem IA**

Base: *Análise técnica — Motor de BI automático a partir de planilhas* (11/11/2026).
Mudança: **nenhum LLM, nenhum embedding, nenhuma API externa.** Tudo roda num único
processo Python, sem GPU, numa VPS comum ou na máquina local.

O princípio central do documento original continua valendo, e fica até mais forte:
**a decisão vem dos valores, não dos nomes.** No plano original a IA já era só
"reforço e desempate, nunca prova". Sem ela, o desempate passa a ser **abster-se e
pedir um clique ao usuário** — que é exatamente o comportamento seguro que o documento
recomenda para os casos indecidíveis.

---

## 1. O que a IA fazia e o que entra no lugar

| Tarefa | No plano original (LLM) | Sem IA (determinístico) |
|---|---|---|
| Cabeçalho críptico ("Vl Liq", "Resp.", "Cód Cli") | Propunha significado | **Dicionário de abreviações BR** (cód, cli, vend, prod, qtd, nº, dt, vl, liq, resp, mat…) + tokens + validadores |
| Papel da coluna (chave, medida, tempo…) | Propunha papel e conceito | **Regras de nome + perfil + testes de derivação** (Preço ≈ Valor ÷ Qtd em ≥95% das linhas) |
| Tipo semântico | Reforço | **Validadores com dígito verificador** (CPF, CNPJ) + padrões (CEP, UF, e-mail, telefone, placa, %, moeda, meses) |
| Desempate de relações ambíguas | Feature extra no score | **Abstenção**: vira "relação sugerida", fora dos cálculos, confirmada com um clique |
| Cardinalidade semântica | Informava | **Tipo da tabela** (fato/dimensão pela heurística de granularidade) + dados; usa a mais restritiva |
| Transformações ("Filial 03 - Centro" ↔ 3) | Propunha a transformação | **Escada fixa de normalizações**: exata → espaços/caixa/acentos → numérica canônica → só dígitos → prefixo antes de " - " → dicionário (UF ↔ nome) |
| Resolução de entidades ("SP" ↔ "São Paulo") | LLM + embeddings | **Dicionários fixos** (UFs, meses) + normalização de grafia; casos fora disso ficam como sugestão |
| KPIs do domínio | Sugeria ("parece varejo") | **Catálogo fixo de derivadas**, ativadas só quando os ingredientes existem: ticket médio, preço médio, margem, % da meta |
| Títulos e resumos | Escrevia | **Templates em português** preenchidos com os números já calculados (zero risco de número inventado) |
| Similaridade entre tabelas | Embeddings + pgvector | **Removido.** Sinal de nome por tokens normalizados, com peso baixo |

Consequência prática: o sistema fica 100% reproduzível (mesmo arquivo → mesmo modelo,
sempre), sem custo por upload e sem nenhum dado saindo do servidor (LGPD resolvida por
construção).

---

## 2. Pipeline (9 componentes, 3 estágios) — versão sem IA

**Entender os dados**
1. **File Parser** — `python-calamine` para valores (xlsx, xlsm, xls, ods); `openpyxl` só para
   ler fórmulas PROCV/VLOOKUP/PROCX/XLOOKUP como *evidência declarada* de relação.
   CSV: detecção de codificação (UTF-8 → Windows-1252) e delimitador (`;` `,` tab `|`).
2. **Table Normalizer** — ilhas de células (várias tabelas na aba), cabeçalho fora da linha 1,
   cabeçalho em 2 linhas (propaga mesclas), linhas de total/subtotal removidas e registradas,
   tabela cruzada (meses/anos como colunas) despivotada, abas com o mesmo layout empilhadas
   com a coluna de origem, nulos disfarçados ("-", "N/A", "#N/D", "#REF!"…), números e datas
   no formato BR. Saída: Parquet + linhagem (aba, intervalo, transformações).
3. **Data Profiler** — DuckDB: tipo, % nulos, distintos, unicidade, mín/máx, comprimento,
   mais frequentes, assinatura de formato ("PRD-00931" → "LLL-DDDDD"), sinais de código
   (zeros à esquerda, comprimento fixo, sequência).
4. **Semantic Engine (regras)** — validadores + dicionário + perfil → papel analítico
   (identificador, atributo, tempo, medida aditiva/semiaditiva/não aditiva, flag, texto livre)
   e lista de evidências por coluna.

**Relacionar**
5. **Grain Detector** — menor combinação (1 a 3 colunas) que identifica cada linha, com poda;
   chaves aproximadas (≤0,5% de violações, sempre reportadas); tipo da tabela; dependências
   funcionais (produto → categoria, cidade → UF).
6. **Relationship Engine** — 4 estágios, exatamente como no original, sem a feature do LLM:
   candidatos → evidências (contenção, cobertura, unicidade, uso, surpresa, aleatoriedade,
   especificidade, formato, tipo semântico, nome, direção, PROCV declarado) → score logístico
   com pesos à mão → coerência global (uma coluna aponta para uma tabela só; um caminho
   ativo entre duas tabelas; fato nunca liga direto em fato).
   Política: ≥0,90 aceita · 0,60–0,90 sugerida · <0,60 rejeitada (fica no log).
7. **Modelo semântico** — métricas, dimensões, relações e regra de agregação de cada medida.

**Mostrar**
8. **Query Planner** — intenção (métrica × dimensões × filtros) → SQL DuckDB gerado pelo
   compilador. Regras anti-erro: agregação no grão do fato, navegação só N → 1, LEFT JOIN com
   "(não encontrado)", não aditiva como razão de somas, semiaditiva com último valor no tempo,
   contagem distinta recalculada. Invariantes: preservação de linhas, reconciliação de totais,
   partes somam o todo, sanidade de domínio. Consulta que falha não vira gráfico.
9. **Chart Recommender + Dashboard Builder** — moldes universais (evolução, ranking,
   composição, Pareto, distribuição, dispersão, cruzamento), pontuação estatística
   (eta², Mann-Kendall, Gini, Spearman), penalidades (nulos, grupos < 5, quase constante),
   diversidade (MMR). Layout estilo Power BI: cards de KPI no topo → evolução → rankings e
   composições → tabela de detalhe com busca e exportação. Clique num gráfico filtra os outros.

---

## 3. Arquitetura enxuta (roda local e na VPS do trabalho)

| Peça | Original | Agora | Quando evoluir |
|---|---|---|---|
| Frontend | Next.js + React | HTML + JS puro servido pelo próprio backend, ECharts local | Quando houver login, várias páginas, edição |
| Gráficos | ECharts | ECharts 5.6 (arquivo local, sem CDN) | — |
| API | FastAPI | FastAPI + Uvicorn | — |
| Motor | Python + Polars + DuckDB | Python + Polars + DuckDB embarcado | — |
| Banco da aplicação | PostgreSQL + pgvector | **Arquivos JSON por dataset** | Postgres quando houver usuários/organizações |
| Fila de jobs | Redis + Arq | **Processamento síncrono no upload** | Arq/Dramatiq quando arquivos levarem > 30 s |
| Arquivos | S3 / MinIO | **Pasta `data/` local** (original + Parquet) | MinIO/R2 com vários servidores |
| IA | API de LLM | **Nenhuma** | — |

Requisitos para rodar: Python 3.11+ e ~200 MB de disco. Sem Docker, sem serviços externos.

---

## 4. Fases (com portões de qualidade)

1. **Agora (este MVP)** — tabela única bem feita + relações entre abas + dashboard automático
   + relatório de qualidade + cartões de evidência. Tudo funcional, design simples.
2. **Benchmark com gabarito** — planilhas sintéticas a partir de Northwind/AdventureWorks
   "sujadas" de propósito; medir precisão de relações (meta ≥95%) e "nenhum código somado".
3. **Calibração** — ajustar os pesos do score com o benchmark (regressão logística + isotônica).
4. **Persistência e multiusuário** — Postgres, login, memória por organização
   ("aqui, Resp. = Matrícula") a partir das confirmações de relação.
5. **Escala** — fila de jobs, object storage, cache de consultas por (versão do modelo, intenção).

---

## 5. O que muda nos riscos

- **Relações indecidíveis** (Produtos.Código e Lojas.Código ambos 1–500): sem IA para
  desempatar, a regra é sempre abster-se e sugerir. Risco igual ao original.
- **Nomes crípticos fora do dicionário**: o nome tem peso baixo no score; o que decide são os
  valores. O dicionário cresce com o uso (é um arquivo editável em `app/engine/vocab.py`).
- **Custo e variação do LLM**: risco eliminado.
- **Textos menos "naturais"**: títulos por template são mais secos, porém sempre corretos.
