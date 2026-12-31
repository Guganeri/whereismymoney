"""CGU — Emendas parlamentares (download aberto, sem chave) → emenda, emenda_favorecido.

O ZIP único da CGU (~48 MB) traz todas as emendas do país desde 2014. O filtro é pelo **autor**
(a UF do arquivo é o local de aplicação do recurso, não a do parlamentar):

- parlamentares com mandato federal na UF (deputado federal, senador, suplente de senador),
  casados pelo nome do autor na CGU (nome parlamentar em maiúsculas, sem acento);
- a bancada da UF (ex.: ``BANCADA DA PARAIBA``), com ``autor_pessoa_id`` nulo.

Valores: ``valor_pago`` soma o pago no exercício e os restos a pagar pagos (o que de fato saiu),
como o Portal da Transparência mostra no total da emenda.
"""

from __future__ import annotations

import hashlib
import io
import logging
import zipfile
from datetime import UTC, date, datetime

import duckdb
import httpx
import polars as pl

from wimm.camadas import gravar_bruto, gravar_staging
from wimm.config import Config
from wimm.db import registrar_coleta, ultima_coleta_ok
from wimm.fontes import fonte
from wimm.http import requisitar, versao_remota
from wimm.normaliza import (
    meio6_de_mascarado,
    normalizar_cnpj,
    normalizar_nome,
    remover_acentos,
)
from wimm.pessoas import encontrar_politico

log = logging.getLogger(__name__)

FONTE_ID = "cgu_emendas"
ARQ_EMENDAS = "EmendasParlamentares.csv"
ARQ_FAVORECIDOS = "EmendasParlamentares_PorFavorecido.csv"
CARGOS_FEDERAIS = ("deputado_federal", "senador", "suplente_senador")
# palavras que não ajudam a distinguir nomes
_VAZIAS = {"DA", "DE", "DO", "DAS", "DOS", "E", "DR", "DRA"}

UF_NOME = {
    "AC": "ACRE",
    "AL": "ALAGOAS",
    "AP": "AMAPA",
    "AM": "AMAZONAS",
    "BA": "BAHIA",
    "CE": "CEARA",
    "DF": "DISTRITO FEDERAL",
    "ES": "ESPIRITO SANTO",
    "GO": "GOIAS",
    "MA": "MARANHAO",
    "MT": "MATO GROSSO",
    "MS": "MATO GROSSO DO SUL",
    "MG": "MINAS GERAIS",
    "PA": "PARA",
    "PB": "PARAIBA",
    "PR": "PARANA",
    "PE": "PERNAMBUCO",
    "PI": "PIAUI",
    "RJ": "RIO DE JANEIRO",
    "RN": "RIO GRANDE DO NORTE",
    "RS": "RIO GRANDE DO SUL",
    "RO": "RONDONIA",
    "RR": "RORAIMA",
    "SC": "SANTA CATARINA",
    "SP": "SAO PAULO",
    "SE": "SERGIPE",
    "TO": "TOCANTINS",
}
_SIGLA_POR_NOME = {v: k for k, v in UF_NOME.items()}


# ------------------------------------------------------------------ casamento de autores


def _tokens(nome: str | None) -> set[str]:
    n = normalizar_nome(nome)
    return {t for t in n.split() if t not in _VAZIAS} if n else set()


def e_bancada_da_uf(autor: str | None, uf: str) -> bool:
    """``BANCADA DA PARAIBA`` / ``BANCADA DO RIO GRANDE DO NORTE`` → True para a UF certa."""
    n = normalizar_nome(autor) or ""
    if not n.startswith("BANCADA "):
        return False
    resto = n.removeprefix("BANCADA ")
    for artigo in ("DA ", "DO ", "DE ", "DOS ", "DAS "):
        resto = resto.removeprefix(artigo)
    return resto == UF_NOME.get(uf.upper())


def casar_autores(
    con: duckdb.DuckDBPyConnection, uf: str, autores: list[str]
) -> dict[str, str | None]:
    """Nome do autor na CGU → ``pessoa_id`` (ou ``None``).

    1. igualdade exata de nome civil ou nome de urna (``pessoas.encontrar_politico``);
    2. todas as palavras (≥2) do nome da CGU contidas no nome civil + nome de urna de um único
       político federal da UF (ex.: ``DAMIAO FELICIANO`` → ``DAMIÃO FELICIANO DA SILVA``).
    """
    federais = con.execute(
        """SELECT DISTINCT p.pessoa_id, p.nome, pol.nome_urna FROM pessoa p
           JOIN politico pol USING (pessoa_id) JOIN mandato m USING (pessoa_id)
           WHERE m.uf = ? AND list_contains(?, m.cargo)""",
        [uf, list(CARGOS_FEDERAIS)],
    ).fetchall()
    palavras = {pid: _tokens(nome) | _tokens(urna) for pid, nome, urna in federais}
    saida: dict[str, str | None] = {}
    for autor in autores:
        pid = encontrar_politico(con, uf, CARGOS_FEDERAIS, nome_civil=autor, nome_parlamentar=autor)
        if pid is None:
            t = _tokens(autor)
            if len(t) >= 2:
                achados = [p for p, ws in palavras.items() if t <= ws]
                pid = achados[0] if len(achados) == 1 else None
        saida[autor] = pid
    return saida


# ------------------------------------------------------------------ transformação


def _valor(col: str) -> pl.Expr:
    """``"1.234,56"`` → Decimal(16,2); vazio → 0."""
    return (
        pl.col(col)
        .fill_null("0")
        .str.replace_all(r"\.", "")
        .str.replace(",", ".")
        .str.strip_chars()
        .replace("", "0")
        .cast(pl.Decimal(16, 2), strict=False)
        .fill_null(0)
    )


def _ler_csv(conteudo_zip: bytes, nome: str) -> pl.DataFrame:
    with zipfile.ZipFile(io.BytesIO(conteudo_zip)) as z:
        membro = next((n for n in z.namelist() if n.lower() == nome.lower()), None)
        if membro is None:
            raise FileNotFoundError(f"{nome} não está no ZIP da CGU: {z.namelist()}")
        dados = z.read(membro)
    return pl.read_csv(
        io.BytesIO(dados), separator=";", infer_schema=False, encoding="latin1", quote_char='"'
    )


def _sigla_uf(nome_uf: str | None) -> str | None:
    n = normalizar_nome(nome_uf)
    return _SIGLA_POR_NOME.get(n, nome_uf) if n else None


def _doc_favorecido(codigo: str | None, tipo: str | None) -> tuple[str | None, str | None]:
    """CNPJ completo (14), CPF já mascarado pela CGU ou outro código (UG, inscrição genérica)."""
    if not codigo or codigo.strip() in ("-8", "-3", "-1", ""):
        return None, None
    t = remover_acentos(tipo or "").upper()
    if "JURIDICA" in t:
        c = normalizar_cnpj(codigo)
        return (c, "cnpj") if c else (codigo.strip(), "outro")
    if "FISICA" in t:
        m6 = meio6_de_mascarado(codigo)
        # nunca grava CPF completo, mesmo que a fonte mude e passe a publicá-lo
        return (f"***.{m6[:3]}.{m6[3:]}-**", "cpf") if m6 else (None, "cpf")
    return codigo.strip(), "outro"


def _juntar_distintos(col: str) -> pl.Expr:
    return pl.col(col).drop_nulls().unique(maintain_order=True).str.join(" | ")


def ler_zip(conteudo_zip: bytes) -> tuple[pl.DataFrame, pl.DataFrame]:
    """ZIP da CGU → (emendas, favorecidos) brutos, todas as colunas como texto."""
    return _ler_csv(conteudo_zip, ARQ_EMENDAS), _ler_csv(conteudo_zip, ARQ_FAVORECIDOS)


def autores_no_periodo(bruto: pl.DataFrame, ano_inicio: int) -> list[str]:
    return (
        bruto.filter(pl.col("Ano da Emenda").cast(pl.Int32, strict=False) >= ano_inicio)[
            "Nome do Autor da Emenda"
        ]
        .drop_nulls()
        .unique()
        .sort()
        .to_list()
    )


def transformar(
    bruto: pl.DataFrame,
    fav: pl.DataFrame,
    uf: str,
    autores: dict[str, str | None],
    ano_inicio: int,
    coleta_id: int,
    url_origem: str,
    coletado_em: datetime,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Tabelas brutas da CGU → (emendas, favorecidos) já filtrados pelos autores da UF."""
    esperadas = {"Código da Emenda", "Ano da Emenda", "Nome do Autor da Emenda", "Valor Pago"}
    if faltam := esperadas - set(bruto.columns):
        raise ValueError(f"layout inesperado das emendas da CGU, faltam {faltam}")
    mapa = pl.DataFrame(
        {"autor_nome": list(autores), "autor_pessoa_id": list(autores.values())},
        schema={"autor_nome": pl.String, "autor_pessoa_id": pl.String},
    )
    emendas = (
        bruto.rename({"Nome do Autor da Emenda": "autor_nome"})
        .with_columns(pl.col("Ano da Emenda").cast(pl.Int32, strict=False).alias("ano"))
        .filter(pl.col("ano") >= ano_inicio)
        .filter(pl.col("Código da Emenda").str.contains(r"^\d+$"))
        .join(mapa, on="autor_nome", how="inner")
        .with_columns(
            _valor("Valor Empenhado").alias("valor_empenhado"),
            _valor("Valor Liquidado").alias("valor_liquidado"),
            (_valor("Valor Pago") + _valor("Valor Restos A Pagar Pagos")).alias("valor_pago"),
            pl.col("UF")
            .map_elements(_sigla_uf, return_dtype=pl.String)
            .alias("uf_aplicacao_sigla"),
        )
        # algumas emendas têm mais de uma linha (tipos/ações diferentes): soma os valores
        .group_by("Código da Emenda", maintain_order=True)
        .agg(
            pl.col("autor_pessoa_id").first(),
            pl.col("autor_nome").first(),
            pl.col("ano").first(),
            pl.col("Número da emenda").first().alias("numero"),
            _juntar_distintos("Tipo de Emenda").alias("tipo"),
            _juntar_distintos("Nome Função").alias("funcao"),
            _juntar_distintos("Nome Subfunção").alias("subfuncao"),
            _juntar_distintos("Localidade de aplicação do recurso").alias("localidade"),
            _juntar_distintos("uf_aplicacao_sigla").alias("uf_aplicacao"),
            pl.col("valor_empenhado").sum(),
            pl.col("valor_liquidado").sum(),
            pl.col("valor_pago").sum(),
        )
        .rename({"Código da Emenda": "emenda_id"})
        .with_columns(
            pl.lit(uf).alias("uf"),
            pl.lit(FONTE_ID).alias("fonte_id"),
            pl.lit(coleta_id, dtype=pl.Int64).alias("coleta_id"),
            pl.lit(url_origem).alias("url_origem"),
            pl.lit(coletado_em).alias("coletado_em"),
        )
    )

    fav = fav.filter(pl.col("Código da Emenda").is_in(emendas["emenda_id"].implode()))
    docs = [
        _doc_favorecido(c, t)
        for c, t in zip(fav["Código do Favorecido"], fav["Tipo Favorecido"], strict=True)
    ]
    favorecidos = pl.DataFrame(
        {
            "emenda_id": fav["Código da Emenda"],
            "favorecido_doc": [d[0] for d in docs],
            "favorecido_tipo_doc": [d[1] for d in docs],
            "favorecido_nome": fav["Favorecido"],
            "municipio": fav["Município Favorecido"],
            "uf_favorecido": fav["UF Favorecido"],
            "valor": fav.select(_valor("Valor Recebido"))["Valor Recebido"],
            "competencia": fav["Ano/Mês"],
        },
        schema_overrides={"favorecido_doc": pl.String, "favorecido_tipo_doc": pl.String},
    ).with_columns(
        pl.lit(FONTE_ID).alias("fonte_id"),
        pl.lit(coleta_id, dtype=pl.Int64).alias("coleta_id"),
        pl.lit(url_origem).alias("url_origem"),
        pl.lit(coletado_em).alias("coletado_em"),
    )
    return emendas, favorecidos


# ------------------------------------------------------------------ coleta


def _baixar(cfg: Config, con, http: httpx.Client, url: str, parametro: str, reg, forcar: bool):
    versao = versao_remota(requisitar(http, "HEAD", url))
    anterior = ultima_coleta_ok(con, FONTE_ID, parametro)
    arquivo_anterior = cfg.data_dir / anterior[2] if anterior else None
    reg.versao_remota = versao
    if not forcar and anterior and anterior[1] == versao and arquivo_anterior.exists():
        conteudo = arquivo_anterior.read_bytes()
        reg.arquivo_bruto = anterior[2]
        reg.sha256_arquivo = hashlib.sha256(conteudo).hexdigest()
        reg.status_final = "sem_mudanca"
        return conteudo
    conteudo = requisitar(http, "GET", url).content
    reg.arquivo_bruto, reg.sha256_arquivo = gravar_bruto(
        cfg, FONTE_ID, "EmendasParlamentares.zip", conteudo
    )
    return conteudo


def coletar(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    forcar: bool = False,
) -> dict:
    """Baixa (se mudou) o ZIP da CGU e recria as emendas dos parlamentares da UF."""
    uf = uf.upper()
    url = fonte(FONTE_ID)["url_base"]
    ano_inicio = date.fromisoformat(cfg.inicio_periodo).year
    parametro = f"UNICO uf={uf}"
    with registrar_coleta(con, FONTE_ID, parametro) as reg:
        reg.url_origem = url
        conteudo = _baixar(cfg, con, http, url, parametro, reg, forcar)
        bruto, fav = ler_zip(conteudo)
        nomes = autores_no_periodo(bruto, ano_inicio)
        casados = casar_autores(con, uf, nomes)
        autores = {
            a: pid for a, pid in casados.items() if pid is not None or e_bancada_da_uf(a, uf)
        }
        emendas, favorecidos = transformar(
            bruto, fav, uf, autores, ano_inicio, reg.coleta_id, url, datetime.now(UTC)
        )
        # o núcleo é carregado a partir do Parquet de staging (DuckDB lê direto)
        arq_emendas = gravar_staging(cfg, FONTE_ID, uf, None, "emendas", emendas)
        arq_fav = gravar_staging(cfg, FONTE_ID, uf, None, "favorecidos", favorecidos)

        con.execute("BEGIN")
        try:
            con.execute(
                "DELETE FROM emenda_favorecido WHERE emenda_id IN "
                "(SELECT emenda_id FROM emenda WHERE uf = ? AND fonte_id = ?)",
                [uf, FONTE_ID],
            )
            con.execute("DELETE FROM emenda WHERE uf = ? AND fonte_id = ?", [uf, FONTE_ID])
            con.execute(
                "INSERT INTO emenda BY NAME SELECT * FROM read_parquet(?, hive_partitioning = false)",
                [str(arq_emendas)],
            )
            con.execute(
                "INSERT INTO emenda_favorecido BY NAME SELECT * FROM read_parquet(?, hive_partitioning = false)",
                [str(arq_fav)],
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        reg.qtd_linhas = emendas.height

    federais = con.execute(
        """SELECT DISTINCT coalesce(pol.nome_urna, p.nome) FROM pessoa p
           JOIN politico pol USING (pessoa_id) JOIN mandato m USING (pessoa_id)
           WHERE m.uf = ? AND list_contains(?, m.cargo)
             AND m.fim >= ? AND m.cargo <> 'suplente_senador'
             AND pessoa_id NOT IN (SELECT autor_pessoa_id FROM emenda
                                   WHERE uf = ? AND autor_pessoa_id IS NOT NULL)""",
        [uf, list(CARGOS_FEDERAIS), cfg.inicio_periodo, uf],
    ).fetchall()
    sem_emenda = sorted(n for (n,) in federais)
    if sem_emenda:
        log.info("parlamentares federais de %s sem emenda casada: %s", uf, sem_emenda)
    return {
        "emendas": emendas.height,
        "favorecidos": favorecidos.height,
        "autores_casados": sorted(a for a, pid in autores.items() if pid),
        "autores_bancada": sorted(a for a, pid in autores.items() if pid is None),
        "parlamentares_sem_emenda": sem_emenda,
    }
