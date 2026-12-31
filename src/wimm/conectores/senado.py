"""Senado Federal — senadores da UF, CEAPS (cota) e servidores de gabinete.

1. ``coletar_senadores``: lista de senadores por legislatura (dados abertos legislativos, JSON).
   Liga cada um ao político do TSE (``cod_senado``) e cria mandatos ``senado_senadores`` para os
   **períodos de exercício** de suplentes (o TSE só sabe quem foi eleito suplente) e para titulares
   sem mandato de senador no TSE.
2. ``coletar_ceaps``: despesas da CEAPS por ano (API administrativa, JSON) → staging e ``gasto``.
   O documento do fornecedor vai como CNPJ completo; CPF de pessoa física só mascarado.
3. ``coletar_assessores``: servidores lotados em "Gabinete do(a) Senador(a) X" ou "Escritório de
   Apoio ... Senador(a) X" → ``vinculo_funcional`` (fotografia do dia; as anteriores ficam).
   A fonte não traz CPF nem datas de entrada/saída; servidores desligados vêm sem lotação, então só
   é possível ligar quem está ativo (ou aposentado/desligado com lotação preenchida).
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime

import duckdb
import httpx
import polars as pl

from wimm.camadas import gravar_bruto, gravar_staging
from wimm.config import Config
from wimm.db import registrar_coleta, ultima_coleta_ok
from wimm.fontes import fonte
from wimm.http import requisitar, versao_remota
from wimm.normaliza import cpf_mascarado, hash_linha, normalizar_documento, normalizar_nome
from wimm.pessoas import CARGOS_SENADO, garantir_politico

FONTE_SENADORES = "senado_senadores"
FONTE_CEAPS = "senado_ceaps"
FONTE_SERVIDORES = "senado_servidores"
LEGISLATURAS_PADRAO = (56, 57)
ANO_INICIAL = 2021
JSON = {"Accept": "application/json"}


def _lista(valor) -> list:
    if valor is None:
        return []
    return valor if isinstance(valor, list) else [valor]


def _data(valor) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def _baixar(
    cfg: Config, con, http: httpx.Client, reg, fonte_id: str, url: str, nome: str, parametro: str
) -> bytes:
    """GET com reaproveitamento: mesma versão remota (ou mesmo SHA-256) → ``sem_mudanca``."""
    reg.url_origem = url
    anterior = ultima_coleta_ok(con, fonte_id, parametro)
    arquivo_anterior = cfg.data_dir / anterior[2] if anterior else None
    try:
        versao = versao_remota(requisitar(http, "HEAD", url, headers=JSON))
    except httpx.HTTPError:
        versao = None
    if (
        versao
        and anterior
        and anterior[1] == versao
        and arquivo_anterior
        and arquivo_anterior.exists()
    ):
        conteudo = arquivo_anterior.read_bytes()
        reg.arquivo_bruto, reg.status_final = anterior[2], "sem_mudanca"
    else:
        resp = requisitar(http, "GET", url, headers=JSON)
        conteudo = resp.content
        versao = versao or versao_remota(resp)
        sha = hashlib.sha256(conteudo).hexdigest()
        if (
            arquivo_anterior
            and arquivo_anterior.exists()
            and hashlib.sha256(arquivo_anterior.read_bytes()).hexdigest() == sha
        ):
            reg.arquivo_bruto, reg.status_final = anterior[2], "sem_mudanca"
        else:
            reg.arquivo_bruto, _ = gravar_bruto(cfg, fonte_id, nome, conteudo)
    reg.versao_remota = versao
    reg.sha256_arquivo = hashlib.sha256(conteudo).hexdigest()
    return conteudo


# ------------------------------------------------------------------ senadores


def _parlamentares(conteudo: bytes) -> list[dict]:
    dados = json.loads(conteudo)
    raiz = dados.get("ListaParlamentarLegislatura") or {}
    return _lista((raiz.get("Parlamentares") or {}).get("Parlamentar"))


def coletar_senadores(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    legislaturas: tuple[int, ...] = LEGISLATURAS_PADRAO,
) -> dict[str, int]:
    """Liga os senadores da UF que exerceram mandato no período e cria mandatos de exercício."""
    inicio_periodo = date.fromisoformat(cfg.inicio_periodo)
    agora = datetime.now(UTC)
    vistos: dict[str, dict] = {}  # código do parlamentar → dados + mandatos
    urls: dict[str, str] = {}
    for leg in legislaturas:
        url = fonte(FONTE_SENADORES)["url_base"].format(legislatura=leg) + f"?uf={uf}"
        parametro = f"legislatura={leg} uf={uf}"
        with registrar_coleta(con, FONTE_SENADORES, parametro) as reg:
            conteudo = _baixar(
                cfg, con, http, reg, FONTE_SENADORES, url, f"senadores_{leg}_{uf}.json", parametro
            )
            parlamentares = _parlamentares(conteudo)
            reg.qtd_linhas = len(parlamentares)
        for p in parlamentares:
            ident = p.get("IdentificacaoParlamentar") or {}
            codigo = str(ident.get("CodigoParlamentar") or "")
            if not codigo:
                continue
            item = vistos.setdefault(codigo, {"ident": ident, "mandatos": {}, "url": url})
            for m in _lista((p.get("Mandatos") or {}).get("Mandato")):
                if (m.get("UfParlamentar") or ident.get("UfParlamentar")) != uf:
                    continue
                item["mandatos"][str(m.get("CodigoMandato"))] = m
            urls[codigo] = url

    ligados = criados = 0
    mandatos: list[tuple] = []
    for codigo, item in vistos.items():
        ident = item["ident"]
        periodos = []  # (mandato, exercicio | None, inicio, fim)
        for m in item["mandatos"].values():
            leg1 = m.get("PrimeiraLegislaturaDoMandato") or {}
            leg2 = m.get("SegundaLegislaturaDoMandato") or {}
            ini_m = _data(leg1.get("DataInicio"))
            fim_m = _data(leg2.get("DataFim")) or _data(leg1.get("DataFim"))
            for ex in _lista((m.get("Exercicios") or {}).get("Exercicio")):
                ini, fim = _data(ex.get("DataInicio")), _data(ex.get("DataFim")) or fim_m
                if ini and (fim is None or fim >= inicio_periodo):
                    periodos.append((m, ex, ini, fim, ini_m))
        if not periodos:
            continue  # nunca exerceu no período (ex.: suplente que não assumiu)
        pessoa_id, novo = garantir_politico(
            con,
            uf,
            CARGOS_SENADO,
            fonte_id=FONTE_SENADORES,
            coleta_id=None,
            nome_civil=ident.get("NomeCompletoParlamentar") or ident.get("NomeParlamentar"),
            nome_parlamentar=ident.get("NomeParlamentar"),
            partido=ident.get("SiglaPartidoParlamentar"),
            coluna_id="cod_senado",
            id_externo=codigo,
        )
        ligados += 1
        criados += int(novo)
        tem_tse_titular = con.execute(
            "SELECT count(*) FROM mandato WHERE pessoa_id = ? AND cargo = 'senador' "
            "AND fonte_id = 'tse_candidatos'",
            [pessoa_id],
        ).fetchone()[0]
        for m, ex, ini, fim, ini_m in periodos:
            participacao = (m.get("DescricaoParticipacao") or "").strip()
            titular = participacao.lower() == "titular"
            if titular and tem_tse_titular:
                continue
            ano_eleicao = (ini_m.year - 1) if ini_m else ini.year
            if titular:
                obs = "Mandato de titular registrado pelo Senado (sem correspondência no TSE)."
            else:
                tit = (m.get("Titular") or {}).get("NomeParlamentar") or "titular"
                causa = ex.get("DescricaoCausaAfastamento")
                obs = f"{participacao} em exercício no lugar de {tit}." + (
                    f" Fim do exercício: {causa}." if causa else ""
                )
            mandato_id = f"senado_{codigo}_{ex.get('CodigoExercicio') or ini.isoformat()}"
            linha = (
                mandato_id,
                pessoa_id,
                uf,
                "federal",
                "legislativo",
                "senador",
                None,
                None,
                None,
                ini,
                fim,
                ano_eleicao,
                ident.get("SiglaPartidoParlamentar"),
                f"EXERCÍCIO ({participacao.upper()})",
                None,
                obs,
                FONTE_SENADORES,
                None,
                urls[codigo],
                agora,
            )
            mandatos.append((*linha, hash_linha(*linha[:16])))

    con.execute("DELETE FROM mandato WHERE fonte_id = ? AND uf = ?", [FONTE_SENADORES, uf])
    if mandatos:
        con.executemany(f"INSERT INTO mandato VALUES ({', '.join('?' * 21)})", mandatos)
    return {
        "senadores_ligados": ligados,
        "senadores_criados": criados,
        "mandatos_exercicio": len(mandatos),
    }


def senadores_da_uf(con: duckdb.DuckDBPyConnection, uf: str) -> dict[str, str]:
    """``cod_senado`` → ``pessoa_id`` dos senadores ligados com mandato na UF."""
    return dict(
        con.execute(
            """SELECT DISTINCT pol.cod_senado, pol.pessoa_id FROM politico pol
               JOIN mandato m USING (pessoa_id)
               WHERE pol.cod_senado IS NOT NULL AND m.uf = ?
                 AND m.cargo IN ('senador', 'suplente_senador')""",
            [uf],
        ).fetchall()
    )


# ------------------------------------------------------------------ CEAPS

COLUNAS_CEAPS = [
    "gasto_id",
    "uf",
    "ano",
    "mes",
    "cod_senador",
    "nome_senador",
    "tipo_documento",
    "categoria",
    "data",
    "valor",
    "fornecedor_doc",
    "fornecedor_tipo_doc",
    "fornecedor_doc_mascarado",
    "fornecedor_nome",
    "documento",
    "detalhamento",
    "fonte_id",
    "coleta_id",
    "url_origem",
    "coletado_em",
    "hash_linha",
]


_CPF_MASCARADO_SENADO = re.compile(r"\d{3}\.\*{3}\.\*{3}-\d{2}")


def _fornecedor(valor) -> tuple[str | None, str, bool]:
    """(documento exibível, tipo, mascarado). CPF nunca sai completo.

    O Senado já publica CPF de pessoa física mascarado (``999.***.***-99``): fica como veio.
    """
    if valor and _CPF_MASCARADO_SENADO.fullmatch(str(valor).strip()):
        return str(valor).strip(), "cpf", True
    tipo, doc = normalizar_documento(valor)
    if tipo == "cnpj":
        return doc, "cnpj", False
    if tipo == "cpf":
        return cpf_mascarado(doc), "cpf", True
    return None, "outro", False


def transformar_ceaps(
    registros: list[dict],
    codigos: set[str],
    uf: str,
    coleta_id: int,
    url_origem: str,
    coletado_em: datetime,
) -> pl.DataFrame:
    linhas = []
    for r in registros:
        cod = str(r.get("codSenador") or "")
        if cod not in codigos:
            continue
        ano = int(r["ano"])
        data = _data(r.get("data"))
        if data and not (1990 <= data.year <= coletado_em.year + 1):
            data = None  # a fonte tem datas digitadas erradas (ex.: 0023-05-02)
        doc, tipo, mascarado = _fornecedor(r.get("cpfCnpj"))
        linha = {
            "gasto_id": f"{FONTE_CEAPS}_{r['id']}",
            "uf": uf,
            "ano": ano,
            "mes": int(r["mes"]) if r.get("mes") else None,
            "cod_senador": cod,
            "nome_senador": r.get("nomeSenador"),
            "tipo_documento": r.get("tipoDocumento"),
            "categoria": (r.get("tipoDespesa") or "").strip() or "Não informado pela fonte",
            "data": data,
            "valor": float(r.get("valorReembolsado") or 0),
            "fornecedor_doc": doc,
            "fornecedor_tipo_doc": tipo,
            "fornecedor_doc_mascarado": mascarado,
            "fornecedor_nome": (r.get("fornecedor") or "").strip() or None,
            "documento": r.get("documento"),
            "detalhamento": r.get("detalhamento"),
            "fonte_id": FONTE_CEAPS,
            "coleta_id": coleta_id,
            "url_origem": url_origem,
            "coletado_em": coletado_em,
        }
        linha["hash_linha"] = hash_linha(*(linha[c] for c in COLUNAS_CEAPS[:16]))
        linhas.append(linha)
    if not linhas:
        return pl.DataFrame(schema={c: pl.Utf8 for c in COLUNAS_CEAPS})
    return pl.DataFrame(linhas, schema_overrides={"coleta_id": pl.Int64}).select(COLUNAS_CEAPS)


def _mandato_do_dia(mandatos: list[tuple], dia: date | None) -> str | None:
    if dia is None:
        return None
    for mandato_id, ini, fim in mandatos:
        if (ini is None or ini <= dia) and (fim is None or dia <= fim):
            return mandato_id
    return None


def coletar_ceaps(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    anos: tuple[int, ...] | None = None,
) -> dict[str, float]:
    """Despesas da CEAPS dos senadores ligados da UF, por ano → staging + ``gasto``."""
    anos = anos or tuple(range(ANO_INICIAL, date.today().year + 1))
    senadores = senadores_da_uf(con, uf)
    codigos = set(senadores)
    # mandatos de exercício (Senado) primeiro: são mais precisos que o período previsto do TSE
    mandatos_por_pessoa: dict[str, list[tuple]] = {}
    for pessoa_id, mandato_id, ini, fim in con.execute(
        """SELECT pessoa_id, mandato_id, inicio, fim FROM mandato
           WHERE uf = ? AND cargo = 'senador'
           ORDER BY (fonte_id = 'senado_senadores') DESC, inicio""",
        [uf],
    ).fetchall():
        mandatos_por_pessoa.setdefault(pessoa_id, []).append((mandato_id, ini, fim))
    resumo: dict[str, float] = {}
    for ano in anos:
        url = fonte(FONTE_CEAPS)["url_base"].format(ano=ano)
        parametro = f"ano={ano} uf={uf}"
        with registrar_coleta(con, FONTE_CEAPS, parametro) as reg:
            conteudo = _baixar(
                cfg, con, http, reg, FONTE_CEAPS, url, f"despesas_ceaps_{ano}.json", parametro
            )
            registros = json.loads(conteudo)
            if not isinstance(registros, list):
                raise ValueError(f"CEAPS {ano}: esperava lista, veio {type(registros).__name__}")
            agora = datetime.now(UTC)
            df = transformar_ceaps(registros, codigos, uf, reg.coleta_id, url, agora)
            gravar_staging(cfg, FONTE_CEAPS, uf, ano, "despesas", df)
            linhas = []
            for r in df.iter_rows(named=True):
                pessoa_id = senadores[r["cod_senador"]]
                dia = r["data"] or (date(ano, r["mes"], 1) if r["mes"] else None)
                linhas.append(
                    (
                        r["gasto_id"],
                        uf,
                        pessoa_id,
                        _mandato_do_dia(mandatos_por_pessoa.get(pessoa_id, []), dia),
                        "cota_parlamentar",
                        r["categoria"],
                        r["data"],
                        f"{ano}{r['mes']:02d}" if r["mes"] else None,
                        ano,
                        r["valor"],
                        "reembolsado",
                        r["fornecedor_doc"],
                        r["fornecedor_tipo_doc"],
                        r["fornecedor_doc_mascarado"],
                        r["fornecedor_nome"],
                        r["documento"],
                        None,
                        FONTE_CEAPS,
                        reg.coleta_id,
                        url,
                        agora,
                        r["hash_linha"],
                    )
                )
            con.execute(
                "DELETE FROM gasto WHERE fonte_id = ? AND uf = ? AND ano = ?",
                [FONTE_CEAPS, uf, ano],
            )
            if linhas:
                con.executemany(
                    """INSERT INTO gasto (gasto_id, uf, politico_pessoa_id, mandato_id, tipo_gasto,
                           categoria, data, competencia, ano, valor, valor_tipo, fornecedor_doc,
                           fornecedor_tipo_doc, fornecedor_doc_mascarado, fornecedor_nome,
                           documento, url_documento, fonte_id, coleta_id, url_origem, coletado_em,
                           hash_linha)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    linhas,
                )
            reg.qtd_linhas = len(linhas)
        resumo[f"ceaps_{ano}_linhas"] = len(linhas)
        resumo[f"ceaps_{ano}_valor"] = round(sum(linha[9] for linha in linhas), 2)
    return resumo


# ------------------------------------------------------------------ assessores

_GABINETE = re.compile(r"\b(?:SENADORA|SENADOR|SEN)\b\s+(.+)$")


def titular_da_lotacao(lotacao: str | None) -> str | None:
    """'Escritório de Apoio 1 da Senadora Daniella Ribeiro' → 'DANIELLA RIBEIRO'."""
    n = normalizar_nome(lotacao)
    if not n or not ("GABINETE" in n or "ESCRITORIO" in n):
        return None
    m = _GABINETE.search(n)
    return m.group(1).strip() if m else None


def coletar_assessores(
    cfg: Config, con: duckdb.DuckDBPyConnection, http: httpx.Client, uf: str
) -> dict[str, int]:
    """Servidores de gabinete/escritório dos senadores da UF → ``vinculo_funcional`` (hoje)."""
    nomes: dict[str, str] = {}
    for pessoa_id, urna, nome in con.execute(
        """SELECT DISTINCT pol.pessoa_id, pol.nome_urna, p.nome FROM politico pol
           JOIN pessoa p USING (pessoa_id) JOIN mandato m USING (pessoa_id)
           WHERE pol.cod_senado IS NOT NULL AND m.uf = ?""",
        [uf],
    ).fetchall():
        for n in (urna, nome):
            if normalizar_nome(n):
                nomes[normalizar_nome(n)] = pessoa_id
    # nome parlamentar do Senado (pode diferir do nome de urna do TSE)
    for pessoa_id, n in _nomes_parlamentares_senado(cfg, con, uf):
        nomes[n] = pessoa_id

    url = fonte(FONTE_SERVIDORES)["url_base"]
    hoje = date.today()
    with registrar_coleta(con, FONTE_SERVIDORES, f"uf={uf}") as reg:
        conteudo = _baixar(
            cfg, con, http, reg, FONTE_SERVIDORES, url, "servidores.json", f"uf={uf}"
        )
        servidores = json.loads(conteudo)
        if not isinstance(servidores, list) or not servidores:
            raise ValueError("lista de servidores do Senado vazia ou em formato inesperado")
        agora = datetime.now(UTC)
        linhas = []
        gabinetes_sem_dono: set[str] = set()
        for s in servidores:
            lotacao = (s.get("lotacao") or {}).get("nome")
            titular = titular_da_lotacao(lotacao)
            if titular is None:
                continue
            pessoa_id = nomes.get(titular)
            if pessoa_id is None:
                gabinetes_sem_dono.add(titular)
                continue
            nome = (s.get("nome") or "").strip()
            if not normalizar_nome(nome):
                continue
            cargo = (s.get("funcao") or {}).get("nome") or (s.get("cargo") or {}).get("nome")
            vinculo = s.get("vinculo")
            linhas.append(
                (
                    f"{FONTE_SERVIDORES}_{s.get('sequencial')}_{hoje.isoformat()}",
                    uf,
                    nome,
                    normalizar_nome(nome),
                    None,
                    "senado_federal",
                    pessoa_id,
                    " — ".join(x for x in (vinculo, cargo) if x) or None,
                    lotacao,
                    date(int(s["ano_admissao"]), 1, 1) if s.get("ano_admissao") else None,
                    None,
                    s.get("situacao"),
                    hoje,
                    FONTE_SERVIDORES,
                    reg.coleta_id,
                    url,
                    agora,
                )
            )
        con.execute(
            "DELETE FROM vinculo_funcional WHERE fonte_id = ? AND uf = ? AND fotografia = ?",
            [FONTE_SERVIDORES, uf, hoje],
        )
        if linhas:
            con.executemany(f"INSERT INTO vinculo_funcional VALUES ({', '.join('?' * 17)})", linhas)
        reg.qtd_linhas = len(linhas)
    return {
        "assessores_senado": len(linhas),
        "assessores_senado_ativos": sum(1 for linha in linhas if linha[11] == "ATIVO"),
        "senadores_com_assessores": len({linha[6] for linha in linhas}),
    }


def _nomes_parlamentares_senado(cfg: Config, con, uf: str) -> list[tuple[str, str]]:
    """Nomes parlamentares do último JSON de senadores coletado (ex.: 'Veneziano Vital do Rêgo')."""
    saida = []
    for (arquivo,) in con.execute(
        """SELECT arquivo_bruto FROM coleta WHERE fonte_id = ? AND parametro LIKE ?
             AND status IN ('ok', 'sem_mudanca') AND arquivo_bruto IS NOT NULL
           QUALIFY row_number() OVER (PARTITION BY parametro ORDER BY coleta_id DESC) = 1""",
        [FONTE_SENADORES, f"% uf={uf}"],
    ).fetchall():
        saida.append(arquivo)
    pares = []
    base = cfg.data_dir
    for arquivo in saida:
        caminho = base / arquivo
        if not caminho.exists():
            continue
        for p in _parlamentares(caminho.read_bytes()):
            ident = p.get("IdentificacaoParlamentar") or {}
            cod = str(ident.get("CodigoParlamentar") or "")
            pid = con.execute(
                "SELECT pessoa_id FROM politico WHERE cod_senado = ?", [cod]
            ).fetchone()
            n = normalizar_nome(ident.get("NomeParlamentar"))
            if pid and n:
                pares.append((pid[0], n))
    return pares


# ------------------------------------------------------------------ tudo


def coletar(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    anos: tuple[int, ...] | None = None,
) -> dict:
    resumo: dict = {}
    resumo.update(coletar_senadores(cfg, con, http, uf))
    resumo.update(coletar_ceaps(cfg, con, http, uf, anos))
    resumo.update(coletar_assessores(cfg, con, http, uf))
    return resumo
