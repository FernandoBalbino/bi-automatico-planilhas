# BI Automático (sem IA)

Sobe uma planilha e recebe um dashboard estilo Power BI, sem configuração e sem nenhuma IA:
o motor encontra as tabelas, entende o papel de cada coluna, descobre as relações entre abas
pelos **valores** (não pelos nomes) e só então monta os gráficos. O plano completo está em
[PLANO.md](PLANO.md).

## Rodar

- Windows: dê dois cliques em `iniciar.bat` (ou rode o comando abaixo) e abra http://localhost:8000
- Linux / VPS: `./iniciar.sh 8000`

```
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Por padrão o servidor escuta só em `127.0.0.1`. Para abrir na rede (VPS), defina uma senha — o navegador
pede usuário `admin` e a senha:

```
HOST=0.0.0.0 BI_SENHA='uma-senha-forte' ./iniciar.sh 8000
```

O `iniciar.sh` se recusa a escutar fora de `127.0.0.1` sem `BI_SENHA`. Não há contas por usuário ainda:
quem tem a senha vê todas as planilhas enviadas.

Requisitos: Python 3.11+. Sem banco, sem Redis, sem Docker, sem API externa. Os dados de cada upload
ficam em `data/<id>/` (arquivo original, Parquet normalizado e o modelo em JSON).

## Formatos aceitos

`.xlsx` `.xlsm` `.xls` `.ods` `.csv` `.tsv` — um arquivo ou **vários de uma vez**. No Google Sheets,
"Fazer download → CSV" exporta só a aba ativa: baixe uma aba por vez e envie todos os CSVs juntos, que
o motor relaciona as tabelas entre si (o prefixo "Planilha - " do nome é removido sozinho).
CSV no formato brasileiro (`;`, `1.234,56`, `R$`, `dd/mm/aaaa`, Windows-1252) é detectado sozinho.

Arquivo Excel com várias abas (o "Fazer download → xlsx" do Google Sheets traz todas): antes de processar, o
sistema lista as abas com dados — com as colunas de cada uma — e o usuário escolhe qual vira o dashboard
(a 1ª aba visível vem marcada; marque mais de uma só se as abas se relacionam). Abas vazias ficam de fora e
abas ocultas aparecem sinalizadas.

## O que tem em cada aba

- **Relatório** — KPIs com comparação ao período anterior, evolução, rankings, composição, Pareto,
  Realizado × Meta, filtros de período e de dimensões. Clicar numa barra filtra o resto. Tabela de
  detalhe com busca e exportação CSV.
- **Modelo** — diagrama das tabelas, relações aceitas/sugeridas/rejeitadas com o cartão de evidência
  ("100% dos 378 valores existem em Cad Prod; Código é único; …"). Sugeridas são confirmadas com 1 clique.
- **Qualidade** — tudo o que foi removido, convertido ou tolerado (linhas de total, nulos disfarçados,
  órfãos, chaves aproximadas, hierarquias com exceção). Cada total escrito na planilha é conferido com a soma
  calculada — do grupo, da seção, ou só das linhas que o rótulo filtra ("TOTAL FUNDEB") — e a divergência é
  apontada, inclusive quando a causa é um valor digitado como texto, que a SOMA do Excel ignora.

Estruturas que o normalizador entende sem configuração: linhas de **seção** que dividem a tabela ("ESCOLAS",
"MANUTENÇÃO", mescladas na largura ou célula solta no CSV) viram a coluna `Seção`; **subtotais sem rótulo** (só
o número da soma do grupo) saem dos dados; cabeçalho separado dos dados por uma linha vazia; coluna sem
cabeçalho nomeada pelo formato (nota de empenho, processo, CNPJ…).
- **Dados** — qualquer tabela normalizada, com busca e exportação.
- **Demonstração** — painel colorido no estilo Looker Studio: total em destaque, KPIs simples primeiro
  (totais de cada medida, entidades, status, distintos), barras e roscas, medidas lado a lado
  (previsto × executado), tabela agrupada e, por último, os cruzamentos.

## Planilhas de teste

`samples/` tem arquivos propositalmente sujos (gerados por `samples/gerar_exemplos.py`):
`Controle Vendas 2025.xlsx` (o exemplo da análise técnica), `vendas_lojas.csv` (CSV no formato BR),
`Orçamento 2025 (tabela cruzada).xlsx` e `csv_google_sheets/` (a mesma planilha como um CSV por aba).

Teste do motor sem interface: `.venv\Scripts\python.exe -m tests.smoke "samples/Controle Vendas 2025.xlsx"`

Regressões de planilhas reais (subtotais no meio, fórmulas sem resultado salvo, "SEM PREVISÃO" em datas,
numeração por grupo, demonstração, seções mescladas da aba UNEAL em xlsx e csv, subtotais sem rótulo,
totais filtrados/divergentes): `.venv\Scripts\python.exe -m tests.regressoes`

## Estrutura

```
app/main.py               API (FastAPI)
app/pipeline.py           fluxo do upload, persistência, relatório de qualidade
app/engine/reader.py      File Parser (calamine, CSV, PROCV/listas como evidência)
app/engine/normalizer.py  Table Normalizer (ilhas, cabeçalho, totais, despivotar, empilhar, tipos BR)
app/engine/profiler.py    Data Profiler
app/engine/semantic.py    papéis analíticos por regras + teste de derivação
app/engine/validators.py  CPF, CNPJ, CEP, UF, e-mail, telefone, placa, NF-e
app/engine/vocab.py       dicionário de abreviações e sinônimos (editável)
app/engine/grain.py       granularidade, tipo de tabela, dependências funcionais
app/engine/relationships.py  motor de relações (4 estágios) + validação cruzada + dimensão sintetizada
app/engine/planner.py     compilador de consultas DuckDB + invariantes
app/engine/dashboard.py   recomendador de gráficos e render
static/                   interface (HTML + JS + ECharts local)
```
