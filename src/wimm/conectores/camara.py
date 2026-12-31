"""Câmara dos Deputados — deputados da UF, cota parlamentar (CEAP) e secretários de gabinete.

Três coletas, nesta ordem (as duas últimas dependem dos ids ligados na primeira):

1. ``coletar_deputados``: API ``/deputados?siglaUf=&idLegislatura=`` (56 e 57 cobrem 2021+) e
   ``/deputados/{id}`` (nome civil e CPF). Cada deputado é ligado ao político do TSE (por CPF,
   depois nome) e recebe ``politico.id_camara``. Suplentes que assumiram e não estão entre os
   eleitos do TSE ganham pessoa/político/mandato com ``fonte_id = camara_deputados``.
2. ``coletar_ceap``: CSV anual ``Ano-AAAA.csv.zip`` → staging (só deputados da UF) → ``gasto``.
3. ``coletar_assessores``: ``funcionarios.csv`` (fotografia atual dos gabinetes) →
   ``vinculo_funcional``, uma fotografia por dia de coleta (o histórico nasce das coletas semanais).

Sinal do valor: em 2026 a Câmara passou a publicar ``vlrLiquido`` com sinal invertido (despesa
negativa, compensação positiva), no CSV e na API. A convenção é detectada por arquivo (sinal da
maioria das linhas) e o ``gasto.valor`` fica sempre positivo para despesa e negativo para
compensação/estorno.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections import Counter
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

import duckdb
import httpx
import polars as pl

from wimm.camadas import gravar_bruto, gravar_staging
from wimm.config import Config, obter_sal
from wimm.db import registrar_coleta, ultima_coleta_ok
from wimm.fontes import fonte
from wimm.http import requisitar, versao_remota
from wimm.normaliza import (
    cpf_hash,
    cpf_mascarado,
    cpf_meio6,
    hash_linha,
    normalizar_documento,
    normalizar_nome,
)
from wimm.pessoas import CARGOS_CAMARA, encontrar_politico, garantir_politico

FONTE_DEPUTADOS = "camara_deputados"
FONTE_CEAP = "camara_ceap"
FONTE_FUNCIONARIOS = "camara_funcionarios"
LEGISLATURAS_PADRAO = (56, 57)
ANO_INICIAL = 2021
JSON = {"Accept": "application/json"}

COLUNAS_CEAP = [
    "uf",
    "ano",
    "id_camara",
    "nome_parlamentar",
    "partido",
    "legislatura",
    "num_subcota",
    "categoria",
    "especificacao",
    "fornecedor_nome",
    "fornecedor_doc",
    "fornecedor_tipo_doc",
    "fornecedor_doc_mascarado",
    "documento",
    "tipo_documento",
    "data",
    "competencia",
    "valor_documento",
    "valor_glosa",
    "valor_liquido_fonte",
    "valor",
    "parcela",
    "passageiro",
    "trecho",
    "ide_documento",
    "url_documento",
    "gasto_id",
    "fonte_id",
    "coleta_id",
    "url_origem",
    "coletado_em",
    "hash_linha",
]


def periodo_legislatura(legislatura: int) -> tuple[date, date]:
    """Legislatura 56 = 01/02/2019 a 31/01/2023; cada uma dura 4 anos."""
    ano = 1795 + 4 * legislatura
    return date(ano, 2, 1), date(ano + 4, 1, 31)


# ------------------------------------------------------------------ deputados


def _paginas(http: httpx.Client, url: str, params: dict) -> list[dict]:
    dados: list[dict] = []
    proxima: str | None = str(httpx.URL(url, params=params))
    while proxima:
        # sem ``params``: o httpx apagaria a query do link "next" se recebesse um dict vazio
        resp = requisitar(http, "GET", proxima, headers=JSON)
        corpo = resp.json()
        dados.extend(corpo.get("dados", []))
        proxima = next((lk["href"] for lk in corpo.get("links", []) if lk["rel"] == "next"), None)
    return dados


def coletar_deputados(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    legislaturas: tuple[int, ...] = LEGISLATURAS_PADRAO,
) -> dict[str, int]:
    """Liga os deputados da UF nas legislaturas aos políticos e cria mandatos de suplentes."""
    sal = obter_sal(cfg)
    base = fonte(FONTE_DEPUTADOS)["url_base"]
    url_lista = f"{base}/deputados"
    contagem: Counter[str] = Counter()
    with registrar_coleta(con, FONTE_DEPUTADOS, f"uf={uf} legislaturas={legislaturas}") as reg:
        reg.url_origem = url_lista
        coletado_em = datetime.now(UTC)
        listas: dict[int, list[dict]] = {}
        for leg in legislaturas:
            # a lista repete o deputado quando ele troca de partido: fica a última entrada
            pagina = _paginas(http, url_lista, {"siglaUf": uf, "idLegislatura": leg, "itens": 100})
            listas[leg] = list({str(d["id"]): d for d in pagina}.values())
        detalhes: dict[str, dict] = {}
        for deputados in listas.values():
            for d in deputados:
                ident = str(d["id"])
                if ident not in detalhes:
                    resp = requisitar(http, "GET", f"{base}/deputados/{ident}", headers=JSON)
                    detalhes[ident] = resp.json()["dados"]
        bruto = json.dumps({"listas": listas, "detalhes": detalhes}, ensure_ascii=False)
        reg.arquivo_bruto, reg.sha256_arquivo = gravar_bruto(
            cfg, FONTE_DEPUTADOS, f"deputados_{uf}.json", bruto.encode()
        )

        con.execute("DELETE FROM mandato WHERE fonte_id = ? AND uf = ?", [FONTE_DEPUTADOS, uf])
        ligados: dict[str, str] = {}
        for leg, deputados in listas.items():
            inicio, fim = periodo_legislatura(leg)
            ano_eleicao = inicio.year - 1
            for d in deputados:
                ident = str(d["id"])
                det = detalhes[ident]
                cpf = det.get("cpf")
                h = cpf_hash(cpf, sal)
                if ident not in ligados:
                    por_cpf = encontrar_politico(con, uf, CARGOS_CAMARA, cpf_hash=h) if h else None
                    pessoa_id, criado = garantir_politico(
                        con,
                        uf,
                        CARGOS_CAMARA,
                        fonte_id=FONTE_DEPUTADOS,
                        coleta_id=reg.coleta_id,
                        nome_civil=det.get("nomeCivil") or d["nome"],
                        nome_parlamentar=d.get("nome"),
                        partido=d.get("siglaPartido"),
                        cpf_hash=h,
                        cpf_meio6=cpf_meio6(cpf),
                        cpf_mascarado=cpf_mascarado(cpf),
                        coluna_id="id_camara",
                        id_externo=ident,
                    )
                    ligados[ident] = pessoa_id
                    contagem["criados" if criado else ("por_cpf" if por_cpf else "por_nome")] += 1
                pessoa_id = ligados[ident]
                tem_tse = con.execute(
                    """SELECT 1 FROM mandato WHERE pessoa_id = ? AND uf = ? AND
                           cargo = 'deputado_federal' AND ano_eleicao = ? AND fonte_id <> ?""",
                    [pessoa_id, uf, ano_eleicao, FONTE_DEPUTADOS],
                ).fetchone()
                if tem_tse:
                    continue
                mandato_id = f"camara_{leg}_{ident}"
                con.execute(
                    f"INSERT INTO mandato VALUES ({', '.join('?' * 21)})",
                    [
                        mandato_id,
                        pessoa_id,
                        uf,
                        "federal",
                        "legislativo",
                        "deputado_federal",
                        None,
                        None,
                        None,
                        inicio,
                        fim,
                        ano_eleicao,
                        d.get("siglaPartido"),
                        "EXERCEU MANDATO (CÂMARA)",
                        None,
                        f"Exerceu mandato na {leg}ª legislatura sem constar entre os eleitos do "
                        "TSE (suplente que assumiu); período exato de exercício na página da Câmara.",
                        FONTE_DEPUTADOS,
                        reg.coleta_id,
                        f"{base}/deputados/{ident}",
                        coletado_em,
                        hash_linha(mandato_id, pessoa_id, leg, d.get("siglaPartido")),
                    ],
                )
                contagem["mandatos_suplentes"] += 1
        reg.qtd_linhas = len(ligados)
    return {"deputados": len(ligados), **contagem}


def ids_camara(con: duckdb.DuckDBPyConnection, uf: str) -> dict[str, str]:
    """``id_camara`` → ``pessoa_id`` dos políticos da UF já ligados."""
    return dict(
        con.execute(
            """SELECT DISTINCT pol.id_camara, pol.pessoa_id FROM politico pol
               JOIN mandato m USING (pessoa_id)
               WHERE m.uf = ? AND pol.id_camara IS NOT NULL""",
            [uf],
        ).fetchall()
    )


# ------------------------------------------------------------------ cota parlamentar


def _decimal(valor: str | None) -> Decimal | None:
    if valor is None or str(valor).strip() == "":
        return None
    try:
        return Decimal(str(valor).strip())
    except InvalidOperation:
        return None


def _data_iso(valor: str | None) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(valor[:10])
    except ValueError:
        return None


def sinal_invertido(linhas: list[dict]) -> bool:
    """``True`` quando a maioria dos ``vlrLiquido`` não nulos é negativa (convenção de 2026)."""
    sinais = Counter()
    for r in linhas:
        v = _decimal(r.get("vlrLiquido"))
        if v:
            sinais[v < 0] += 1
    return sinais[True] > sinais[False]


def _fornecedor(doc: str | None) -> tuple[str | None, str | None, bool]:
    tipo, digitos = normalizar_documento(doc)
    if tipo == "cnpj":
        return digitos, "cnpj", False
    if tipo == "cpf":
        return cpf_mascarado(digitos), "cpf", True
    return None, None, False


def transformar_ceap(
    conteudo_csv: bytes,
    uf: str,
    ano: int,
    ids_uf: set[str],
    coleta_id: int,
    url_origem: str,
    coletado_em: datetime,
) -> tuple[pl.DataFrame, bool]:
    """CSV anual da cota (UTF-8 com BOM, ``;``) → staging dos deputados da UF, sem CPF.

    Devolve (DataFrame, sinal_invertido).
    """
    texto = conteudo_csv.decode("utf-8-sig")
    bruto = pl.read_csv(io.StringIO(texto), separator=";", infer_schema=False)
    esperadas = {"ideCadastro", "sgUF", "vlrLiquido", "txtDescricao", "txtCNPJCPF", "numAno"}
    if faltam := esperadas - set(bruto.columns):
        raise ValueError(f"layout inesperado da cota da Câmara: faltam {sorted(faltam)}")
    da_uf = [
        r
        for r in bruto.iter_rows(named=True)
        if r["sgUF"] == uf or (r["ideCadastro"] or "") in ids_uf
    ]
    invertido = sinal_invertido(da_uf)
    linhas = []
    vistos: Counter[str] = Counter()
    for r in da_uf:
        doc, tipo_doc, mascarado = _fornecedor(r.get("txtCNPJCPF"))
        liquido = _decimal(r.get("vlrLiquido"))
        documento_v = _decimal(r.get("vlrDocumento"))
        glosa = _decimal(r.get("vlrGlosa")) or Decimal(0)
        if liquido is None:
            valor = (documento_v or Decimal(0)) - glosa
        else:
            valor = -liquido if invertido else liquido
        mes = int(r["numMes"]) if (r.get("numMes") or "").isdigit() else None
        ano_linha = int(r["numAno"]) if (r.get("numAno") or "").isdigit() else ano
        ide = r.get("ideDocumento") or "0"
        if ide != "0":
            chave = f"{r['ideCadastro']}_{ide}_{r.get('numParcela') or 0}"
        else:  # sem id de documento (ex.: telefonia por ramal): hash do conteúdo
            chave = hash_linha(
                r["ideCadastro"],
                r.get("txtNumero"),
                r.get("numSubCota"),
                mes,
                r.get("vlrDocumento"),
            )[:16]
        vistos[chave] += 1
        if vistos[chave] > 1:
            chave = f"{chave}_{vistos[chave]}"
        linha = {
            "uf": uf,
            "ano": ano_linha,
            "id_camara": r["ideCadastro"],
            "nome_parlamentar": r.get("txNomeParlamentar"),
            "partido": r.get("sgPartido"),
            "legislatura": r.get("codLegislatura"),
            "num_subcota": r.get("numSubCota"),
            "categoria": (r.get("txtDescricao") or "").strip() or None,
            "especificacao": (r.get("txtDescricaoEspecificacao") or "").strip() or None,
            "fornecedor_nome": (r.get("txtFornecedor") or "").strip() or None,
            "fornecedor_doc": doc,
            "fornecedor_tipo_doc": tipo_doc,
            "fornecedor_doc_mascarado": mascarado,
            "documento": r.get("txtNumero"),
            "tipo_documento": r.get("indTipoDocumento"),
            "data": _data_iso(r.get("datEmissao")),
            "competencia": f"{ano_linha}{mes:02d}" if mes else None,
            "valor_documento": documento_v,
            "valor_glosa": glosa,
            "valor_liquido_fonte": liquido,
            "valor": valor,
            "parcela": r.get("numParcela"),
            "passageiro": (r.get("txtPassageiro") or "").strip() or None,
            "trecho": (r.get("txtTrecho") or "").strip() or None,
            "ide_documento": ide,
            "url_documento": (r.get("urlDocumento") or "").strip() or None,
            "gasto_id": f"{FONTE_CEAP}_{ano}_{chave}",
            "fonte_id": FONTE_CEAP,
            "coleta_id": coleta_id,
            "url_origem": url_origem,
            "coletado_em": coletado_em,
        }
        linha["hash_linha"] = hash_linha(*(linha[c] for c in COLUNAS_CEAP[:-5]))
        linhas.append(linha)
    esquema = {
        "valor_documento": pl.Decimal(14, 2),
        "valor_glosa": pl.Decimal(14, 2),
        "valor_liquido_fonte": pl.Decimal(14, 2),
        "valor": pl.Decimal(14, 2),
        "coleta_id": pl.Int64,
        "ano": pl.Int32,
        "data": pl.Date,
        "fornecedor_doc_mascarado": pl.Boolean,
    }
    if not linhas:
        return pl.DataFrame(schema={c: esquema.get(c, pl.String) for c in COLUNAS_CEAP}), invertido
    df = pl.DataFrame(linhas, schema_overrides=esquema, infer_schema_length=None)
    return df.select(COLUNAS_CEAP), invertido


def _mandatos_deputado(con, uf: str) -> dict[str, list[tuple[date, date, str]]]:
    saida: dict[str, list[tuple[date, date, str]]] = {}
    for pessoa_id, inicio, fim, mandato_id in con.execute(
        """SELECT pessoa_id, inicio, fim, mandato_id FROM mandato
           WHERE uf = ? AND cargo = 'deputado_federal' ORDER BY inicio""",
        [uf],
    ).fetchall():
        saida.setdefault(pessoa_id, []).append((inicio, fim, mandato_id))
    return saida


def coletar_ceap_ano(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    ano: int,
    forcar: bool = False,
) -> dict[str, int]:
    url = fonte(FONTE_CEAP)["url_base"].format(ano=ano)
    parametro = f"ano={ano} uf={uf}"
    ids = ids_camara(con, uf)
    if not ids:
        raise RuntimeError("nenhum deputado ligado à Câmara; rode coletar_deputados antes")
    with registrar_coleta(con, FONTE_CEAP, parametro) as reg:
        reg.url_origem = url
        versao = versao_remota(requisitar(http, "HEAD", url))
        anterior = ultima_coleta_ok(con, FONTE_CEAP, parametro)
        arquivo_anterior = cfg.data_dir / anterior[2] if anterior else None
        if (
            not forcar
            and anterior
            and anterior[1] == versao
            and arquivo_anterior
            and arquivo_anterior.exists()
        ):
            conteudo_zip = arquivo_anterior.read_bytes()
            reg.arquivo_bruto = anterior[2]
            reg.status_final = "sem_mudanca"
        else:
            conteudo_zip = requisitar(http, "GET", url).content
            reg.arquivo_bruto, _ = gravar_bruto(cfg, FONTE_CEAP, f"Ano-{ano}.csv.zip", conteudo_zip)
        reg.sha256_arquivo = hashlib.sha256(conteudo_zip).hexdigest()
        reg.versao_remota = versao
        with zipfile.ZipFile(io.BytesIO(conteudo_zip)) as z:
            membros = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if not membros:
                raise ValueError(f"ZIP da cota {ano} sem CSV: {z.namelist()}")
            conteudo = z.read(membros[0])
        df, invertido = transformar_ceap(
            conteudo, uf, ano, set(ids), reg.coleta_id, url, datetime.now(UTC)
        )
        reg.extras["sinal_invertido"] = invertido
        gravar_staging(cfg, FONTE_CEAP, uf, ano, "cota", df)

        mandatos = _mandatos_deputado(con, uf)
        linhas_gasto = []
        sem_politico = 0
        for r in df.iter_rows(named=True):
            pessoa_id = ids.get(r["id_camara"])
            if pessoa_id is None:
                sem_politico += 1
                continue
            referencia = r["data"] or (
                date(int(r["competencia"][:4]), int(r["competencia"][4:]), 1)
                if r["competencia"]
                else None
            )
            mandato_id = next(
                (
                    m
                    for ini, fim, m in mandatos.get(pessoa_id, [])
                    if referencia and ini <= referencia <= fim
                ),
                None,
            )
            linhas_gasto.append(
                (
                    r["gasto_id"],
                    uf,
                    pessoa_id,
                    mandato_id,
                    "cota_parlamentar",
                    r["categoria"],
                    r["data"],
                    r["competencia"],
                    r["ano"],
                    r["valor"],
                    "reembolsado",
                    r["fornecedor_doc"],
                    r["fornecedor_tipo_doc"],
                    r["fornecedor_doc_mascarado"],
                    r["fornecedor_nome"],
                    r["documento"],
                    r["url_documento"],
                    FONTE_CEAP,
                    reg.coleta_id,
                    url,
                    r["coletado_em"],
                    r["hash_linha"],
                )
            )
        con.execute("BEGIN")
        try:
            con.execute(
                "DELETE FROM gasto WHERE fonte_id = ? AND uf = ? AND gasto_id LIKE ?",
                [FONTE_CEAP, uf, f"{FONTE_CEAP}_{ano}_%"],
            )
            if linhas_gasto:
                con.executemany(f"INSERT INTO gasto VALUES ({', '.join('?' * 22)})", linhas_gasto)
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        reg.qtd_linhas = len(linhas_gasto)
    return {"gastos": len(linhas_gasto), "sem_politico": sem_politico}


def coletar_ceap(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    anos: tuple[int, ...] | None = None,
    forcar: bool = False,
) -> dict[str, int]:
    anos = anos or tuple(range(ANO_INICIAL, date.today().year + 1))
    resumo = {}
    for ano in anos:
        r = coletar_ceap_ano(cfg, con, http, uf, ano, forcar)
        resumo[f"gastos_{ano}"] = r["gastos"]
        if r["sem_politico"]:
            resumo[f"sem_politico_{ano}"] = r["sem_politico"]
    return resumo


# ------------------------------------------------------------------ assessores


def _id_lotacao(uri: str | None) -> str | None:
    if uri and "/deputados/" in uri:
        return uri.rstrip("/").rsplit("/", 1)[-1]
    return None


def _nome_gabinete(lotacao: str | None) -> str | None:
    """``GAB. 4/735 - AGUINALDO RIBEIRO`` → ``AGUINALDO RIBEIRO``."""
    if lotacao and lotacao.upper().startswith("GAB") and " - " in lotacao:
        return normalizar_nome(lotacao.split(" - ", 1)[1])
    return None


def coletar_assessores(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    fotografia: date | None = None,
) -> dict[str, int]:
    """Fotografia dos funcionários lotados nos gabinetes dos deputados da UF."""
    fotografia = fotografia or date.today()
    url = fonte(FONTE_FUNCIONARIOS)["url_base"]
    ids = ids_camara(con, uf)
    nomes = {
        normalizar_nome(urna): pid
        for pid, urna in con.execute(
            "SELECT pessoa_id, nome_urna FROM politico WHERE list_contains(?, pessoa_id)",
            [list(set(ids.values()))],
        ).fetchall()
        if urna
    }
    contagem: Counter[str] = Counter()
    with registrar_coleta(con, FONTE_FUNCIONARIOS, f"uf={uf} fotografia={fotografia}") as reg:
        reg.url_origem = url
        resp = requisitar(http, "GET", url)
        reg.versao_remota = versao_remota(resp)
        reg.arquivo_bruto, reg.sha256_arquivo = gravar_bruto(
            cfg, FONTE_FUNCIONARIOS, "funcionarios.csv", resp.content
        )
        bruto = pl.read_csv(
            io.StringIO(resp.content.decode("utf-8-sig")), separator=";", infer_schema=False
        )
        if not {"nome", "lotacao", "uriLotacao", "grupo"} <= set(bruto.columns):
            raise ValueError(f"layout inesperado de funcionários da Câmara: {bruto.columns}")
        coletado_em = datetime.now(UTC)
        linhas = []
        for r in bruto.iter_rows(named=True):
            if (r.get("grupo") or "").strip().lower() == "parlamentar":
                continue  # o próprio deputado
            pessoa_id = ids.get(_id_lotacao(r.get("uriLotacao")) or "")
            if pessoa_id:
                contagem["ligados_por_id"] += 1
            else:
                pessoa_id = nomes.get(_nome_gabinete(r.get("lotacao")) or "")
                if pessoa_id is None:
                    continue  # gabinete de deputado de outra UF ou lotação administrativa
                contagem["ligados_por_nome"] += 1
            nome = (r.get("nome") or "").strip()
            ponto = r.get("ponto") or hash_linha(nome, r.get("lotacao"))[:12]
            linhas.append(
                (
                    f"{FONTE_FUNCIONARIOS}_{ponto}_{fotografia.isoformat()}",
                    uf,
                    nome,
                    normalizar_nome(nome),
                    None,
                    FONTE_DEPUTADOS,
                    pessoa_id,
                    (r.get("funcao") or r.get("cargo") or "").strip() or None,
                    r.get("lotacao"),
                    _data_iso(r.get("dataInicioHistorico") or r.get("dataNomeacao")),
                    None,
                    r.get("grupo"),
                    fotografia,
                    FONTE_FUNCIONARIOS,
                    reg.coleta_id,
                    url,
                    coletado_em,
                )
            )
        con.execute(
            "DELETE FROM vinculo_funcional WHERE fonte_id = ? AND uf = ? AND fotografia = ?",
            [FONTE_FUNCIONARIOS, uf, fotografia],
        )
        if linhas:
            # o mesmo ponto pode aparecer em duas lotações; fica a primeira
            unicas = list({linha[0]: linha for linha in reversed(linhas)}.values())
            con.executemany(f"INSERT INTO vinculo_funcional VALUES ({', '.join('?' * 17)})", unicas)
            linhas = unicas
        reg.qtd_linhas = len(linhas)
    gabinetes = len({linha[6] for linha in linhas})
    return {"assessores": len(linhas), "gabinetes": gabinetes, **contagem}


# ------------------------------------------------------------------ tudo


def coletar(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    anos: tuple[int, ...] | None = None,
    forcar: bool = False,
) -> dict[str, dict[str, int]]:
    return {
        "deputados": coletar_deputados(cfg, con, http, uf),
        "cota": coletar_ceap(cfg, con, http, uf, anos, forcar),
        "assessores": coletar_assessores(cfg, con, http, uf),
    }
