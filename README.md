# Where is my money

Site local de transparência sobre os gastos de políticos da Paraíba desde 2021, só com
**fontes oficiais** e com a origem de cada número visível. Duas seções separadas:

1. **Vínculos / indícios** — ligações entre políticos, assessores e empresas que recebem dinheiro
   público, sempre com nível de confiança e as evidências.
2. **Gastos por político** — cota parlamentar, verba indenizatória, gabinete, emendas, contratos.

A arquitetura é multi-estado: nada no esquema é específico da PB; outro estado entra cadastrando
fontes e conectores (ver `src/wimm/fontes.py`).

> Estado atual (Fase 2C): cadastro de políticos (TSE); deputados federais e senadores (cota,
> assessores, emendas CGU); **deputados estaduais** (verba indenizatória e folha da ALPB, emendas
> estaduais), **governador, vice e secretários de Estado** (remuneração, diárias e contratos do
> órgão, pela API Dados PB); empresas e sócios (Receita), sanções (CEIS/CNEP) e o motor de
> cruzamento com as regras A1, A2, A3, M1, M5, B1 e B2. Municípios entram na próxima fase.

## Como rodar (Docker)

Pré-requisito: Docker com Compose v2. Cerca de 40 GB livres quando todas as fontes estiverem
ativas. A carga federal ocupa poucos GB no fim, mas precisa de ~10 GB livres durante a Receita
(cada parte é baixada, filtrada e apagada).

```bash
cp .env.example .env           # ajuste se quiser outra UF ou pasta de dados
docker compose up -d --build   # sobe coletor (cron), api (:8000) e web (:8080)

# primeira carga (não espera o domingo):
docker compose exec coletor wimm init
docker compose exec coletor wimm coletar tse
docker compose exec coletor wimm coletar federal   # Câmara, Senado, CGU, Receita e cruzamento
docker compose exec coletor wimm status
```

Para a parte estadual (antes da Receita, que filtra pelo que já foi carregado):

```bash
docker compose exec coletor wimm coletar estadual   # ALPB + Governo PB + Receita + cruzamento
```

`wimm coletar estadual` também é demorado na primeira vez: a API do Estado responde em ~5 s por
página e a carga 2021+ faz cerca de 1.000 consultas (folha filtrada por cargo, diárias de todos os
meses, contratos, emendas e empenhos da Assembleia de 2021); a ALPB tem uma planilha por deputado
e por mês (~2.000 planilhas desde 2022). Conte com algumas horas; pode deixar rodando. Se cair,
rode de novo: meses já coletados são relidos do arquivo bruto local e só os 3 meses mais recentes
são consultados outra vez. Partes separadas: `wimm coletar alpb` e `wimm coletar pb`.

`wimm coletar federal` demora (a Receita sozinha baixa cerca de 6 GB). Se for interrompido,
rode de novo: as partes da Receita já filtradas ficam em `data/staging/receita_cnpj/AAAA-MM/` e
não são baixadas outra vez. Uma fonte com erro não impede as demais; `wimm status` mostra o que
falhou. Para recalcular só os indícios: `wimm cruzar`.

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

- **Gastos por político** (`#/gastos`, `#/gastos?esfera=estadual`): botões **Federal** e
  **Estadual**. Federal: deputados federais e senadores com a cota parlamentar por ano desde 2021.
  Estadual: deputados estaduais (verba indenizatória, subsídio), governador, vice e secretários
  (remuneração, diárias) e o valor dos contratos do órgão que cada secretário chefiava. Em ambos,
  emendas pagas e quantos indícios existem, e um quadro com as **lacunas conhecidas** das fontes. Cada político abre uma
  ficha (`#/gastos/<id>`) com total por ano e categoria (filtrável por ano), maiores
  fornecedores, emendas e a lista das fontes com os arquivos de origem e a data de coleta.
- **Vínculos** (`#/vinculos`): indícios para verificação, do mais forte para o mais fraco, com
  nível de confiança (alto, médio, baixo, sinal), filtro por esfera e por nível e explicação de
  cada regra.
  Cada indício abre as evidências (`#/vinculo/<id>`), com link da fonte e data de coleta.
- Aviso legal fixo no rodapé de todas as páginas; CPF sempre mascarado.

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
| `/gastos/politicos?esfera=federal` | políticos com total por ano, emendas, indícios e fontes |
| `/gastos/politicos/{id}` | ficha: por ano e categoria, maiores fornecedores, emendas, fontes |
| `/gastos/politicos/{id}/documentos` | notas/recibos um a um, com link do comprovante |
| `/gastos/politicos/{id}/emendas` | emendas de autoria, com os maiores favorecidos |
| `/gastos/politicos/{id}/contratos` | contratos do órgão enquanto o político o chefiava |
| `/gastos/lacunas?esfera=` | lacunas conhecidas das fontes daquela esfera |
| `/vinculos?esfera=&nivel=&regra=&pessoa_id=` | indícios com nível, regra e fontes (aviso legal incluído) |
| `/vinculos/{id}`, `/vinculos/regras` | evidências de um indício; como cada regra funciona |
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

## Estadual (Fase 2C)

| O quê | Fonte | Como |
|---|---|---|
| Deputados estaduais em exercício, subsídio e assessores de gabinete | ALPB — remunerações (ODS por mês) | planilhas ELETIVOS e COMISSIONADOS; assessor ligado pela lotação `GAB DEP ...` |
| Verba indenizatória (VIAP) 2022+ | ALPB — VIAP (ODS por deputado e mês) | item a item, fornecedor com CNPJ mascarado como publicado |
| VIAP 2021 | Governo PB — notas de empenho do Legislativo | só o total mensal por deputado (a ALPB não publica os itens de 2021) |
| Governador, vice, secretários e pessoal de gabinete | Governo PB — folha (filtrada por cargo no servidor) | CPF mascarado → 6 dígitos centrais; mandato de secretário pelos meses na folha |
| Diárias | Governo PB — diárias | ligadas por nome completo + 6 dígitos do CPF |
| Contratos | Governo PB — contratos; ALPB — relação de contratos | contrato ligado ao secretário que chefiava o órgão na data da assinatura |
| Emendas estaduais | Governo PB — listagem + execução de emendas | autor pelo nome parlamentar; CNPJ do beneficiário extraído do objeto |

Lacunas exibidas no site: VIAP itemizada só de 2022 em diante; folha da ALPB publicada só a partir
de nov/2021 (e há meses com layout diferente, sem a coluna de lotação); CNPJ do fornecedor da VIAP
mascarado; folha do Estado só do Executivo; período de secretário inferido pela folha.

Regras novas: **A2** (assessor com CPF mascarado na folha do Estado é sócio: nome completo + 6
dígitos, alto) e **M5** (CNPJ mascarado da ALPB + nome casam com empresa do político ou de assessor
ligada por A1/A2, médio). A A3 passa a contar também contratos do órgão chefiado pelo político.

Decisão padrão (pode mudar): a folha completa do Executivo (~9 milhões de linhas) **não** é
carregada; ficam só governador, vice, secretários e cargos de gabinete.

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
  ods.py              leitura de planilhas ODS (ALPB) só com a biblioteca padrão
  conectores/         um módulo por fonte (tse, ibge, camara, senado, cgu, receita, alpb, pb_dados)
  regras/             regras de cruzamento em SQL (A1, A2, A3, M1, M5, B1, B2)
  api/main.py         FastAPI somente leitura
  cli.py              comando `wimm`
web/                  React + Vite (provisório)
docker/               Dockerfiles, crontab e nginx
tests/                testes (sem internet: servidor HTTP falso)
```

## Fontes

Catálogo completo, lacunas e riscos em `src/wimm/fontes.py` e na tabela `fonte`
(endpoint `/fontes`).
