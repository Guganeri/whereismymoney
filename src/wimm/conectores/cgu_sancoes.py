"""CGU — CEIS e CNEP (empresas e pessoas sancionadas) → sancao.

Os arquivos são fotografias diárias publicadas em
``download-de-dados/{ceis|cnep}/AAAAMMDD``. A data mais recente vem da própria página de
download (``arquivos.push({"ano": ..., "mes": ..., "dia": ...})``); se a página mudar, tenta os
últimos dias até achar um arquivo existente.

O CEIS traz o CPF completo de pessoas físicas sancionadas: ele fica só no arquivo bruto local. Em
``sancao`` e no staging o CPF é gravado mascarado (``***.456.789-**``).
"""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from datetime import UTC, date, datetime, timedelta

import duckdb
import httpx
import polars as pl

from wimm.camadas import gravar_bruto, gravar_staging
from wimm.config import Config
from wimm.db import registrar_coleta, ultima_coleta_ok
from wimm.fontes import fonte
from wimm.http import requisitar, versao_remota
from wimm.normaliza import cpf_mascarado, meio6_de_mascarado, normalizar_cnpj

CADASTROS = {"CEIS": "cgu_ceis", "CNEP": "cgu_cnep"}
_DATA_PAGINA = re.compile(
    r'"ano"\s*:\s*"(\d{4})"\s*,\s*"mes"\s*:\s*"(\d{1,2})"\s*,\s*"dia"\s*:\s*"(\d{1,2})"'
)
DIAS_PARA_TRAS = 10

COLUNAS = [
    "sancao_id",
    "cadastro",
    "doc",
    "tipo_doc",
    "nome",
    "tipo_sancao",
    "orgao_sancionador",
    "uf_orgao",
    "inicio",
    "fim",
    "fundamentacao",
    "processo",
    "fonte_id",
    "coleta_id",
    "url_origem",
    "coletado_em",
]


def _url(cadastro: str, data: str) -> str:
    return fonte(CADASTROS[cadastro])["url_base"].format(data=data)


def _existe(http: httpx.Client, url: str) -> bool:
    try:
        requisitar(http, "HEAD", url, tentativas=2)
        return True
    except httpx.HTTPStatusError:
        return False


def data_mais_recente(http: httpx.Client, cadastro: str, hoje: date | None = None) -> str:
    """AAAAMMDD do arquivo mais recente publicado para o cadastro."""
    pagina = _url(cadastro, "").rstrip("/")
    try:
        html = requisitar(http, "GET", pagina, tentativas=2).text
        datas = sorted(f"{a}{int(m):02d}{int(d):02d}" for a, m, d in _DATA_PAGINA.findall(html))
        if datas and _existe(http, _url(cadastro, datas[-1])):
            return datas[-1]
    except httpx.HTTPError:
        pass
    hoje = hoje or date.today()
    for atras in range(DIAS_PARA_TRAS + 1):
        data = (hoje - timedelta(days=atras)).strftime("%Y%m%d")
        if _existe(http, _url(cadastro, data)):
            return data
    raise FileNotFoundError(f"nenhum arquivo do {cadastro} nos últimos {DIAS_PARA_TRAS} dias")


def _data_br(valor: str | None) -> date | None:
    if not valor:
        return None
    try:
        return datetime.strptime(valor.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def _documento(tipo_pessoa: str | None, valor: str | None) -> tuple[str | None, str | None]:
    tipo = (tipo_pessoa or "").strip().upper()
    if tipo == "J":
        c = normalizar_cnpj(valor)
        return (c, "cnpj") if c else (None, None)
    if tipo == "F":
        m = cpf_mascarado(valor)
        if m is None and (m6 := meio6_de_mascarado(valor)):
            m = f"***.{m6[:3]}.{m6[3:]}-**"
        return (m, "cpf") if m else (None, None)
    return None, None


def transformar_csv(
    conteudo: bytes, cadastro: str, coleta_id: int, url_origem: str, coletado_em: datetime
) -> pl.DataFrame:
    bruto = pl.read_csv(io.BytesIO(conteudo), separator=";", infer_schema=False, encoding="latin1")
    obrigatorias = {"CÓDIGO DA SANÇÃO", "TIPO DE PESSOA", "CPF OU CNPJ DO SANCIONADO"}
    if faltam := obrigatorias - set(bruto.columns):
        raise ValueError(f"layout inesperado do {cadastro}, faltam {faltam}")
    linhas = []
    vistos: dict[str, int] = {}
    for r in bruto.iter_rows(named=True):
        codigo = (r.get("CÓDIGO DA SANÇÃO") or "").strip()
        chave = f"{cadastro.lower()}_{codigo}"
        vistos[chave] = vistos.get(chave, 0) + 1
        if vistos[chave] > 1:  # código repetido: mantém as duas linhas
            chave = f"{chave}_{vistos[chave]}"
        doc, tipo_doc = _documento(r.get("TIPO DE PESSOA"), r.get("CPF OU CNPJ DO SANCIONADO"))
        nome = r.get("RAZÃO SOCIAL - CADASTRO RECEITA") or r.get("NOME DO SANCIONADO")
        linhas.append(
            {
                "sancao_id": chave,
                "cadastro": cadastro,
                "doc": doc,
                "tipo_doc": tipo_doc,
                "nome": (nome or "").strip() or None,
                "tipo_sancao": r.get("CATEGORIA DA SANÇÃO"),
                "orgao_sancionador": r.get("ÓRGÃO SANCIONADOR"),
                "uf_orgao": (r.get("UF ÓRGÃO SANCIONADOR") or "").strip() or None,
                "inicio": _data_br(r.get("DATA INÍCIO SANÇÃO")),
                "fim": _data_br(r.get("DATA FINAL SANÇÃO")),
                "fundamentacao": r.get("FUNDAMENTAÇÃO LEGAL"),
                "processo": r.get("NÚMERO DO PROCESSO"),
                "fonte_id": CADASTROS[cadastro],
                "coleta_id": coleta_id,
                "url_origem": url_origem,
                "coletado_em": coletado_em,
            }
        )
    return pl.DataFrame(
        linhas,
        schema_overrides={
            "coleta_id": pl.Int64,
            "inicio": pl.Date,
            "fim": pl.Date,
            "doc": pl.String,
            "tipo_doc": pl.String,
        },
        infer_schema_length=None,
    ).select(COLUNAS)


def coletar_cadastro(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    cadastro: str,
    forcar: bool = False,
) -> int:
    fonte_id = CADASTROS[cadastro]
    with registrar_coleta(con, fonte_id, cadastro) as reg:
        data = data_mais_recente(http, cadastro)
        url = _url(cadastro, data)
        reg.url_origem = url
        versao = f"{data}|{versao_remota(requisitar(http, 'HEAD', url))}"
        reg.versao_remota = versao
        anterior = ultima_coleta_ok(con, fonte_id, cadastro)
        arquivo_anterior = cfg.data_dir / anterior[2] if anterior else None
        if not forcar and anterior and anterior[1] == versao and arquivo_anterior.exists():
            conteudo_zip = arquivo_anterior.read_bytes()
            reg.arquivo_bruto = anterior[2]
            reg.sha256_arquivo = hashlib.sha256(conteudo_zip).hexdigest()
            reg.status_final = "sem_mudanca"
        else:
            conteudo_zip = requisitar(http, "GET", url).content
            reg.arquivo_bruto, reg.sha256_arquivo = gravar_bruto(
                cfg, fonte_id, f"{data}_{cadastro}.zip", conteudo_zip
            )
        with zipfile.ZipFile(io.BytesIO(conteudo_zip)) as z:
            csvs = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if not csvs:
                raise FileNotFoundError(f"ZIP do {cadastro} sem CSV: {z.namelist()}")
            conteudo = z.read(csvs[0])
        df = transformar_csv(conteudo, cadastro, reg.coleta_id, url, datetime.now(UTC))
        if df.height == 0:
            raise ValueError(f"{cadastro} sem linhas")
        arquivo = gravar_staging(cfg, fonte_id, "BR", None, cadastro.lower(), df)
        con.execute("BEGIN")
        try:
            con.execute("DELETE FROM sancao WHERE cadastro = ?", [cadastro])
            con.execute(
                "INSERT INTO sancao BY NAME SELECT * FROM read_parquet(?, hive_partitioning = false)",
                [str(arquivo)],
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        reg.qtd_linhas = df.height
    return df.height


def coletar(
    cfg: Config, con: duckdb.DuckDBPyConnection, http: httpx.Client, forcar: bool = False
) -> dict[str, int]:
    return {c.lower(): coletar_cadastro(cfg, con, http, c, forcar) for c in CADASTROS}
