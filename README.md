# Where is my money

Site local de transparência sobre os gastos de políticos da Paraíba desde 2021, só com
**fontes oficiais** e com a origem de cada número visível. Duas seções separadas:

1. **Vínculos / indícios** — ligações entre políticos, assessores e empresas que recebem dinheiro
   público, sempre com nível de confiança e as evidências.
2. **Gastos por político** — cota parlamentar, verba indenizatória, gabinete, emendas, contratos.

A arquitetura é multi-estado: nada no esquema é específico da PB; outro estado entra cadastrando
fontes e conectores (ver `src/wimm/fontes.py`).

> Estado atual (Fase 2A): esqueleto, controle de coleta, normalização de identificadores e
> cadastro de políticos via TSE (pessoa, politico, mandato). A API e o site ainda são
> provisórios.

## Como rodar (Docker)

Pré-requisito: Docker com Compose v2. Cerca de 40 GB livres quando todas as fontes estiverem
ativas (hoje, com só o TSE, menos de 50 MB).

```bash
cp .env.example .env           # ajuste se quiser outra UF ou pasta de dados
docker compose up -d --build   # sobe coletor (cron), api (:8000) e web (:8080)

# primeira carga (não espera o domingo):
docker compose exec coletor wimm init
docker compose exec coletor wimm coletar tse
docker compose exec coletor wimm status
```

- Site: http://localhost:8080
- API: http://localhost:8000/docs

### Navegação do site

- **Início**: três agrupamentos — **Federal** (senadores, suplentes, deputados federais),
  **Estadual** (governador, vice, deputados estaduais) e **Municipal**.
- **Federal / Estadual**: ao clicar, a lista de nomes separada por cargo, com partido, período do
  mandato e link para o arquivo oficial do TSE.
- **Municipal**: lista dos 223 municípios com busca (ignora acentos); cada município abre uma
  página própria com prefeito, vice e vereadores, separados por eleição (2020 → mandato
  2021–2024; 2024 → mandato 2025–2028).

As páginas têm endereço próprio (ex.: `#/municipio/2507507` para João Pessoa), então dá para
guardar o link ou compartilhar.

### Endpoints da API

| Endpoint | O que devolve |
|---|---|
| `/esferas` | Federal, Estadual e Municipal com contagem de pessoas e mandatos por cargo |
| `/esferas/{federal\|estadual\|municipal}/mandatos` | um mandato por linha, ordenado por cargo |
| `/municipios` | os municípios da UF com quantos políticos municipais há em cada |
| `/municipios/{cod_ibge}/mandatos` | prefeito, vice e vereadores daquele município |
| `/politicos?esfera=&cargo=&cod_ibge=` | uma linha por pessoa, com a lista de mandatos |
| `/resumo`, `/fontes`, `/saude` | resumo por cargo, catálogo de fontes com última coleta, saúde |

Todos aceitam `?uf=PB` (padrão PB). Nenhum devolve CPF completo nem hash.

O contêiner `coletor` roda o `supercronic` com `docker/crontab`: **todo domingo às 03:00
(America/Fortaleza)** executa `wimm coletar semanal`.

## Como rodar sem Docker (desenvolvimento)

Requer [uv](https://docs.astral.sh/uv/) (ele instala o Python 3.12 sozinho).

```bash
uv sync
uv run wimm init
uv run wimm coletar tse                 # anos padrão: 2014,2018,2020,2022,2024
uv run wimm coletar tse --anos 2024     # só um ano
uv run wimm status
uv run uvicorn wimm.api.main:app --reload
uv run pytest                           # testes (não acessam a internet)
uv run ruff check .                     # lint
```

Site em desenvolvimento: `cd web && npm install && npm run dev` (usa a API em `localhost:8000`);
testes do site: `npm test`.

## Camadas de dados

Tudo fica em `WIMM_DATA_DIR` (padrão `./data`, fora do Git):

| Camada | Onde | Conteúdo |
|---|---|---|
| bruto | `bruto/<fonte>/<AAAA-MM-DD>/` | arquivo original, intocado, com SHA-256 registrado em `coleta` |
| staging | `staging/<fonte>/uf=XX/ano=AAAA/*.parquet` | colunas padronizadas, **sem CPF completo** |
| núcleo | `trabalho/wimm.duckdb` | tabelas `fonte`, `coleta`, `municipio`, `pessoa`, `politico`, `mandato` |
| publicado | `publicado/wimm.duckdb` | cópia do núcleo trocada de forma atômica ao fim de cada coleta; é o que a API lê |

Esquema em `src/wimm/sql/*.sql` (aplicado em ordem). Cada coleta grava uma linha em `coleta` com
status (`ok`, `sem_mudanca`, `erro`), contagem, URL e versão remota (ETag/Last-Modified). Arquivos
remotos que não mudaram não são baixados de novo.

## Privacidade de CPF

- O CPF completo existe só no arquivo bruto local e em memória durante a transformação.
- Staging e núcleo guardam: `cpf_hash` (SHA-256 com **sal local**), `cpf_meio6` (6 dígitos
  centrais, para casar com fontes que mascaram, como a Receita) e `cpf_mascarado`
  (`***.456.789-**`, único formato exibível).
- O sal é gerado na primeira execução em `data/segredos/sal.txt` (permissão 600). Não versione e
  não troque depois: mudar o sal muda todos os hashes e ids de pessoa.
- A API nunca devolve `cpf_hash`/`titulo_hash`. O site nunca recebe CPF completo.

## Cadastro de políticos (TSE)

`wimm coletar tse` faz, para cada eleição:

1. Lê o ZIP nacional `consulta_cand_<ano>.zip` do TSE **por leitura parcial (HTTP Range)** e baixa
   só o CSV da UF (ex.: 0,4–6,5 MB em vez do ZIP inteiro).
2. Grava o CSV original em `bruto/` e a versão padronizada em `staging/`.
3. Monta o núcleo com os **eleitos** cujo mandato alcança 2021 ou depois
   (`WIMM_INICIO_PERIODO`), em todas as esferas: senador e suplentes, deputado federal,
   governador e vice, deputado estadual, prefeito e vice, vereador.
4. Liga o município ao código IBGE (API de localidades do IBGE).

Observações importantes:

- **Anos padrão 2014, 2018, 2020, 2022, 2024.** 2014 e 2018 entram porque mandatos de senador,
  deputado e governador eleitos nessas eleições estavam em curso em 2021–2022.
- **A partir de 2024 o TSE não divulga o CPF do candidato.** A mesma pessoa é reconhecida entre
  eleições pelo título de eleitor (também guardado só como hash com sal). Quem só aparece em 2024
  fica sem `cpf_hash` até ser casado por outra fonte (por exemplo, a Câmara).
- `fim` é o fim **previsto** do mandato. Cassação, renúncia, morte e posse de suplentes vêm das
  fontes de cada casa (Câmara, Senado, ALPB, TCE-PB) nos próximos blocos.
- Eleições suplementares têm início aproximado pela data da eleição (marcado em `observacao`).
- `orgao_id` ainda é nulo; a tabela de órgãos entra no Bloco B.

## Estrutura

```
src/wimm/
  config.py           configuração e sal local
  normaliza.py        nome, CPF, CNPJ, título de eleitor
  http.py             cliente com retry e leitura parcial de ZIP remoto
  camadas.py          gravação em bruto e staging
  db.py               esquema, catálogo de fontes, registro de coleta, publicação
  fontes.py           catálogo de fontes oficiais
  sql/                esquema DuckDB versionado
  conectores/         um módulo por fonte (tse_candidatos, ibge_municipios)
  api/main.py         FastAPI somente leitura
  cli.py              comando `wimm`
web/                  React + Vite (provisório)
docker/               Dockerfiles, crontab e nginx
tests/                testes (sem internet: servidor HTTP falso)
```

## Fontes

Catálogo completo, lacunas e riscos em `src/wimm/fontes.py` e na tabela `fonte`
(endpoint `/fontes`).
