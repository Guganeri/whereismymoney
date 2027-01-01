"""Receita Federal — CNPJ (dados abertos, fotografia mensal) → empresa, estabelecimento, socio.

A Receita publica cerca de 6 GB compactados por mês (10 partes de Empresas, Estabelecimentos e
Sócios). Guardamos só o que interessa:

* sócios PF cujo nome é igual ao de um político ou assessor carregado (regras A1, A3, M1);
* todos os sócios das empresas que receberam dinheiro de mandato — cota ou emenda (regra B1);
* empresas e estabelecimentos desses CNPJs.

Cada parte é baixada para um arquivo temporário, filtrada com DuckDB e apagada em seguida; o
resultado filtrado fica em ``staging/receita_cnpj/<AAAA-MM>/``. Se a coleta for interrompida, a
próxima execução pula as partes já filtradas e continua de onde parou.

Também calculamos, sobre todos os sócios PF do país, a frequência de cada sobrenome
(``sobrenome_frequencia``) e de cada nome completo dos alvos (``nome_socio_frequencia``).
"""

from __future__ import annotations

import logging
import re
import shutil
import tempfile
import zipfile
from datetime import date
from pathlib import Path

import duckdb
import httpx

from wimm.config import Config
from wimm.db import registrar_coleta
from wimm.fontes import fonte
from wimm.http import requisitar

log = logging.getLogger(__name__)

FONTE_ID = "receita_cnpj"
TOKEN_COMPARTILHAMENTO = "gn672Ad4CF8N6TK"  # link público da Receita (usuário do WebDAV)
PARTES = range(10)
_PASTA = re.compile(r"/CNPJ/(\d{4}-\d{2})/")

# Layouts sem cabeçalho (dicionário de dados da Receita).
COL_SOCIOS = [
    "cnpj_basico",
    "identificador",
    "nome",
    "doc",
    "qualificacao",
    "data_entrada",
    "pais",
    "representante_doc",
    "representante_nome",
    "representante_qualificacao",
    "faixa_etaria",
]
COL_EMPRESAS = [
    "cnpj_basico",
    "razao_social",
    "natureza_juridica",
    "qualificacao_responsavel",
    "capital_social",
    "porte",
    "ente_federativo",
]
COL_ESTAB = [
    "cnpj_basico",
    "cnpj_ordem",
    "cnpj_dv",
    "matriz_filial",
    "nome_fantasia",
    "situacao",
    "data_situacao",
    "motivo_situacao",
    "cidade_exterior",
    "pais",
    "data_abertura",
    "cnae_principal",
    "cnae_secundaria",
    "tipo_logradouro",
    "logradouro",
    "numero",
    "complemento",
    "bairro",
    "cep",
    "uf",
    "municipio",
    "ddd1",
    "telefone1",
    "ddd2",
    "telefone2",
    "ddd_fax",
    "fax",
    "email",
    "situacao_especial",
    "data_situacao_especial",
]
SITUACAO = {"01": "nula", "02": "ativa", "03": "suspensa", "04": "inapta", "08": "baixada"}
PORTE = {"00": "nao_informado", "01": "micro", "03": "pequeno", "05": "demais"}


def _sql_normalizar(coluna: str) -> str:
    """Mesmo resultado de ``normaliza.normalizar_nome`` em SQL (milhões de linhas)."""
    return (
        f"nullif(trim(regexp_replace(regexp_replace(upper(strip_accents({coluna})), "
        f"'[^A-Z]', ' ', 'g'), ' +', ' ', 'g')), '')"
    )


def _sql_data(coluna: str) -> str:
    return f"try_strptime(nullif(nullif({coluna}, ''), '00000000'), '%Y%m%d')::DATE"


def _ler_csv(caminho: Path, colunas: list[str]) -> str:
    nomes = ", ".join(f"'{c}': 'VARCHAR'" for c in colunas)
    return (
        f"read_csv('{caminho}', delim=';', quote='\"', header=false, encoding='latin-1', "
        f"columns={{{nomes}}}, ignore_errors=true, strict_mode=false)"
    )


# ----------------------------------------------------------------------------- remoto


def _auth() -> tuple[str, str]:
    return (TOKEN_COMPARTILHAMENTO, "")


def competencia_mais_recente(http: httpx.Client) -> str:
    raiz = fonte(FONTE_ID)["url_base"].format(competencia="").rstrip("/") + "/"
    resp = requisitar(http, "PROPFIND", raiz, headers={"Depth": "1"}, auth=_auth())
    pastas = sorted(set(_PASTA.findall(resp.text)))
    if not pastas:
        raise FileNotFoundError(f"nenhuma pasta AAAA-MM em {raiz}")
    return pastas[-1]


def _url(competencia: str, arquivo: str) -> str:
    return fonte(FONTE_ID)["url_base"].format(competencia=competencia) + arquivo


def _baixar_csv(http: httpx.Client, url: str, tmp: Path) -> Path:
    """Baixa o ZIP em streaming para ``tmp``, extrai o único CSV e apaga o ZIP."""
    zip_path = tmp / "parte.zip"
    with http.stream("GET", url, auth=_auth(), timeout=600) as resp:
        resp.raise_for_status()
        with zip_path.open("wb") as f:
            for bloco in resp.iter_bytes(1 << 20):
                f.write(bloco)
    with zipfile.ZipFile(zip_path) as z:
        membro = z.namelist()[0]
        destino = tmp / "parte.csv"
        with z.open(membro) as origem, destino.open("wb") as saida:
            shutil.copyfileobj(origem, saida, 1 << 20)
    zip_path.unlink()
    return destino


# ----------------------------------------------------------------------------- alvos


def preparar_alvos(con: duckdb.DuckDBPyConnection, uf: str) -> dict[str, int]:
    """Tabelas temporárias com os nomes e CNPJs de interesse (já carregados no banco)."""
    con.execute(
        """CREATE OR REPLACE TEMP TABLE receita_nome_alvo AS
           SELECT DISTINCT p.nome_normalizado AS nome FROM pessoa p
           JOIN mandato m USING (pessoa_id) WHERE m.uf = ? AND p.nome_normalizado IS NOT NULL
           UNION
           SELECT DISTINCT nome_normalizado FROM vinculo_funcional WHERE uf = ?""",
        [uf, uf],
    )
    con.execute(
        """CREATE OR REPLACE TEMP TABLE receita_cnpj_alvo AS
           SELECT DISTINCT substr(fornecedor_doc, 1, 8) AS cnpj_basico FROM gasto
           WHERE fornecedor_tipo_doc = 'cnpj' AND fornecedor_doc IS NOT NULL
           UNION
           SELECT DISTINCT substr(favorecido_doc, 1, 8) FROM emenda_favorecido
           WHERE favorecido_tipo_doc = 'cnpj' AND favorecido_doc IS NOT NULL
           UNION
           SELECT DISTINCT substr(fornecedor_doc, 1, 8) FROM contratacao
           WHERE fornecedor_tipo_doc = 'cnpj' AND fornecedor_doc IS NOT NULL"""
    )
    n_nomes = con.execute("SELECT count(*) FROM receita_nome_alvo").fetchone()[0]
    n_cnpj = con.execute("SELECT count(*) FROM receita_cnpj_alvo").fetchone()[0]
    return {"nomes_alvo": n_nomes, "cnpj_alvo": n_cnpj}


# ----------------------------------------------------------------------------- filtros


def filtrar_socios(con: duckdb.DuckDBPyConnection, csv: Path, pasta: Path, parte: int) -> None:
    """Grava ``socios{n}.parquet`` (linhas de interesse) e ``freq{n}.parquet`` (contagens)."""
    nome_norm = _sql_normalizar("nome")
    con.execute(
        f"""CREATE OR REPLACE TEMP TABLE receita_socio_bruto AS
            SELECT cnpj_basico, identificador, nome, doc, qualificacao, data_entrada,
                   {nome_norm} AS nome_normalizado
            FROM {_ler_csv(csv, COL_SOCIOS)}"""
    )
    con.execute(
        f"""COPY (
              SELECT s.* FROM receita_socio_bruto s
              WHERE s.cnpj_basico IN (SELECT cnpj_basico FROM receita_cnpj_alvo)
                 OR (s.identificador = '2'
                     AND s.nome_normalizado IN (SELECT nome FROM receita_nome_alvo))
            ) TO '{pasta / f"socios{parte}.parquet"}' (FORMAT parquet)"""
    )
    con.execute(
        f"""COPY (
              SELECT 'sobrenome' AS tipo, parte AS chave, count(*) AS qtd
              FROM (SELECT unnest(string_split(nome_normalizado, ' ')[2:]) AS parte
                    FROM receita_socio_bruto WHERE identificador = '2')
              WHERE length(parte) >= 3 GROUP BY parte
              UNION ALL
              SELECT 'nome', nome_normalizado, count(*) FROM receita_socio_bruto
              WHERE identificador = '2'
                AND nome_normalizado IN (SELECT nome FROM receita_nome_alvo)
              GROUP BY nome_normalizado
            ) TO '{pasta / f"freq{parte}.parquet"}' (FORMAT parquet)"""
    )
    con.execute("DROP TABLE receita_socio_bruto")


def _cnpjs_de_interesse(con: duckdb.DuckDBPyConnection, pasta: Path) -> None:
    con.execute(
        f"""CREATE OR REPLACE TEMP TABLE receita_cnpj_final AS
            SELECT cnpj_basico FROM receita_cnpj_alvo
            UNION SELECT DISTINCT cnpj_basico FROM read_parquet('{pasta}/socios*.parquet')"""
    )


def filtrar_empresas(con: duckdb.DuckDBPyConnection, csv: Path, pasta: Path, parte: int) -> None:
    con.execute(
        f"""COPY (SELECT * FROM {_ler_csv(csv, COL_EMPRESAS)}
                  WHERE cnpj_basico IN (SELECT cnpj_basico FROM receita_cnpj_final))
            TO '{pasta / f"empresas{parte}.parquet"}' (FORMAT parquet)"""
    )


def filtrar_estabelecimentos(
    con: duckdb.DuckDBPyConnection, csv: Path, pasta: Path, parte: int
) -> None:
    con.execute(
        f"""COPY (SELECT * FROM {_ler_csv(csv, COL_ESTAB)}
                  WHERE cnpj_basico IN (SELECT cnpj_basico FROM receita_cnpj_final))
            TO '{pasta / f"estabelecimentos{parte}.parquet"}' (FORMAT parquet)"""
    )


def filtrar_tabela_codigos(
    con: duckdb.DuckDBPyConnection, csv: Path, pasta: Path, nome: str
) -> None:
    con.execute(
        f"""COPY (SELECT * FROM {_ler_csv(csv, ["codigo", "descricao"])})
            TO '{pasta / f"{nome}.parquet"}' (FORMAT parquet)"""
    )


# ----------------------------------------------------------------------------- carga final


def carregar(con: duckdb.DuckDBPyConnection, pasta: Path, snapshot: str, coleta_id: int) -> dict:
    """Substitui empresa/estabelecimento/socio e as frequências pelo conteúdo de ``pasta``."""
    p = str(pasta)
    qualif = f"read_parquet('{p}/qualificacoes.parquet')"
    munic = f"read_parquet('{p}/municipios.parquet')"
    nome_norm = _sql_normalizar("e.razao_social")
    endereco = _sql_normalizar(
        "concat_ws(' ', e.tipo_logradouro, e.logradouro, e.numero, e.bairro, mu.descricao)"
    )
    situacao = " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in SITUACAO.items())
    porte = " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in PORTE.items())
    con.execute("BEGIN")
    try:
        for tabela in ("socio", "estabelecimento", "empresa"):
            con.execute(f"DELETE FROM {tabela}")
        con.execute("DELETE FROM sobrenome_frequencia")
        con.execute("DELETE FROM nome_socio_frequencia")
        con.execute(
            f"""INSERT INTO empresa BY NAME
                SELECT e.cnpj_basico, any_value(trim(e.razao_social)) AS razao_social,
                       any_value({nome_norm}) AS razao_normalizada,
                       any_value(e.natureza_juridica) AS natureza_juridica,
                       any_value(try_cast(replace(e.capital_social, ',', '.') AS DECIMAL(18, 2)))
                           AS capital_social,
                       any_value(CASE e.porte {porte} ELSE e.porte END) AS porte,
                       '{snapshot}' AS snapshot, '{FONTE_ID}' AS fonte_id,
                       {coleta_id} AS coleta_id
                FROM read_parquet('{p}/empresas*.parquet') e GROUP BY e.cnpj_basico"""
        )
        con.execute(
            f"""INSERT INTO estabelecimento BY NAME
                SELECT e.cnpj_basico || e.cnpj_ordem || e.cnpj_dv AS cnpj, e.cnpj_basico,
                       e.matriz_filial = '1' AS matriz, nullif(trim(e.nome_fantasia), '')
                           AS nome_fantasia,
                       CASE e.situacao {situacao} ELSE e.situacao END AS situacao,
                       {_sql_data("e.data_situacao")} AS data_situacao,
                       {_sql_data("e.data_abertura")} AS data_abertura,
                       e.cnae_principal,
                       trim(concat_ws(' ', e.tipo_logradouro, e.logradouro)) AS logradouro,
                       e.numero, e.complemento, e.bairro, e.cep,
                       e.municipio AS cod_municipio_rf, mu.descricao AS municipio, e.uf,
                       {endereco} AS endereco_normalizado,
                       '{snapshot}' AS snapshot, '{FONTE_ID}' AS fonte_id,
                       {coleta_id} AS coleta_id
                FROM read_parquet('{p}/estabelecimentos*.parquet') e
                LEFT JOIN {munic} mu ON mu.codigo = e.municipio
                QUALIFY row_number() OVER (PARTITION BY cnpj) = 1"""
        )
        con.execute(
            f"""INSERT INTO socio BY NAME
                SELECT s.cnpj_basico,
                       CASE s.identificador WHEN '1' THEN 'PJ' WHEN '2' THEN 'PF'
                            ELSE 'estrangeiro' END AS tipo_socio,
                       trim(s.nome) AS nome_socio, s.nome_normalizado AS nome_socio_normalizado,
                       CASE WHEN s.identificador = '2' THEN s.doc END AS doc_socio_mascarado,
                       CASE WHEN s.identificador = '2'
                            THEN regexp_extract(s.doc, '^\\*{{3}}(\\d{{6}})\\*{{2}}$', 1) END
                           AS cpf_meio6,
                       q.descricao AS qualificacao,
                       {_sql_data("s.data_entrada")} AS data_entrada,
                       '{snapshot}' AS snapshot, '{FONTE_ID}' AS fonte_id,
                       {coleta_id} AS coleta_id
                FROM read_parquet('{p}/socios*.parquet') s
                LEFT JOIN {qualif} q ON q.codigo = s.qualificacao"""
        )
        con.execute("UPDATE socio SET cpf_meio6 = NULL WHERE cpf_meio6 = ''")
        con.execute(
            f"""INSERT INTO sobrenome_frequencia
                SELECT chave, sum(qtd), '{snapshot}' FROM read_parquet('{p}/freq*.parquet')
                WHERE tipo = 'sobrenome' GROUP BY chave"""
        )
        con.execute(
            f"""INSERT INTO nome_socio_frequencia
                SELECT chave, sum(qtd), '{snapshot}' FROM read_parquet('{p}/freq*.parquet')
                WHERE tipo = 'nome' GROUP BY chave"""
        )
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return {
        t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        for t in ("empresa", "estabelecimento", "socio")
    }


# ----------------------------------------------------------------------------- orquestração


def etapas() -> list[tuple[str, str]]:
    """(nome do arquivo no servidor, nome do resultado) na ordem de processamento."""
    lista = [("Qualificacoes.zip", "qualificacoes"), ("Municipios.zip", "municipios")]
    lista += [(f"Socios{n}.zip", f"socios{n}") for n in PARTES]
    lista += [(f"Empresas{n}.zip", f"empresas{n}") for n in PARTES]
    lista += [(f"Estabelecimentos{n}.zip", f"estabelecimentos{n}") for n in PARTES]
    return lista


def processar_parte(con: duckdb.DuckDBPyConnection, csv: Path, pasta: Path, resultado: str) -> None:
    m = re.fullmatch(r"([a-z]+)(\d?)", resultado)
    tipo, parte = m.group(1), int(m.group(2) or 0)
    if tipo == "socios":
        filtrar_socios(con, csv, pasta, parte)
    elif tipo == "empresas":
        filtrar_empresas(con, csv, pasta, parte)
    elif tipo == "estabelecimentos":
        filtrar_estabelecimentos(con, csv, pasta, parte)
    else:
        filtrar_tabela_codigos(con, csv, pasta, tipo)


def coletar(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    competencia: str | None = None,
) -> dict:
    with registrar_coleta(con, FONTE_ID, uf) as reg:
        competencia = competencia or competencia_mais_recente(http)
        reg.url_origem = _url(competencia, "")
        reg.versao_remota = competencia
        pasta = cfg.staging_dir / FONTE_ID / competencia
        pasta.mkdir(parents=True, exist_ok=True)
        resumo = preparar_alvos(con, uf)
        tmp_raiz = cfg.data_dir / "tmp"
        tmp_raiz.mkdir(parents=True, exist_ok=True)
        for arquivo, resultado in etapas():
            if resultado.startswith("empresas") and resultado.endswith("0"):
                _cnpjs_de_interesse(con, pasta)
            pronto = pasta / f"{resultado}.ok"
            if pronto.exists():
                continue
            log.info("Receita %s: %s", competencia, arquivo)
            with tempfile.TemporaryDirectory(dir=tmp_raiz) as tmp:
                csv = _baixar_csv(http, _url(competencia, arquivo), Path(tmp))
                processar_parte(con, csv, pasta, resultado)
            pronto.write_text(date.today().isoformat())
        resumo |= carregar(con, pasta, competencia, reg.coleta_id)
        reg.qtd_linhas = resumo["socio"]
    return {"competencia": competencia, **resumo}
