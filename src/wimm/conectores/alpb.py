"""Assembleia Legislativa da Paraíba — folha (deputados e comissionados), VIAP e contratos.

A ALPB não tem API: as páginas do portal (WordPress) listam planilhas ODS por mês.

1. ``coletar_folha``: página ``remuneracoes?mes=&ano=`` → planilhas ELETIVOS (deputados) e
   COMISSIONADOS. Deputados em exercício são ligados ao TSE pelo nome civil; quem exerceu sem estar
   entre os eleitos (suplente) ganha mandato pelos meses em que aparece. Comissionados lotados em
   ``GAB DEP ...`` viram ``vinculo_funcional`` do deputado (sem CPF: a fonte não publica).
   Planilhas só existem de **novembro de 2021** em diante.
2. ``coletar_viap``: página ``viap-v2`` → lista de deputados do mês → planilha ODS por deputado
   com os itens da verba indenizatória (2022 em diante). CNPJ do fornecedor vem mascarado
   (``****41.486/000****``) e é guardado assim, com ``fornecedor_tipo_doc = 'cnpj_mascarado'``.
3. ``coletar_contratos``: página ``/contratos`` → "Relação dos contratos efetuados" por exercício.

Arquivos e páginas de meses fechados são relidos do bruto local; os ``MESES_ABERTOS`` mais
recentes são baixados de novo (a Casa publica com atraso e corrige).
"""

from __future__ import annotations

import hashlib
import logging
import re
import zipfile
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from urllib.parse import unquote, urlencode

import duckdb
import httpx

from wimm.camadas import gravar_bruto
from wimm.conectores.pb_dados import (
    COLUNAS_CONTRATACAO,
    COLUNAS_GASTO,
    COLUNAS_MANDATO,
    COLUNAS_VINCULO,
    _aberto,
    _fim_do_mes,
    _ids_unicos,
    _meses,
    _substituir,
    documento_fornecedor,
)
from wimm.config import Config
from wimm.db import registrar_coleta, ultima_coleta_ok
from wimm.fontes import fonte
from wimm.http import requisitar
from wimm.normaliza import normalizar_nome, remover_acentos
from wimm.ods import achar_cabecalho, ler_ods
from wimm.pessoas import (
    CARGOS_ALPB,
    encontrar_aproximado,
    encontrar_politico,
    garantir_politico,
)

log = logging.getLogger(__name__)

FONTE_FOLHA = "alpb_folha"
FONTE_VIAP = "alpb_viap"
FONTE_CONTRATOS = "alpb_contratos"
ORGAO = "ASSEMBLEIA LEGISLATIVA DA PARAIBA"
INICIO_FOLHA = date(2021, 1, 1)  # a coleta tenta 2021 inteiro: meses sem arquivo viram lacuna
INICIO_VIAP = date(2022, 1, 1)
_HREF_ODS = re.compile(r"""href=['"]([^'"]+?\.ods)['"]""", re.I)
_SRC_ODS = re.compile(r"""src=(https?%3A%2F%2F[^'"&]+?\.ods)""", re.I)
_SELECT_DEP = re.compile(r"""<select[^>]*name=['"]deputado['"][^>]*>(.*?)</select>""", re.S | re.I)
_OPCAO = re.compile(r"""<option[^>]*value=['"](\d+)['"][^>]*>([^<]+)</option>""", re.I)
_CNPJ_MASCARADO = re.compile(r"^\*{2,4}\d{1,2}\.\d{3}/\d{3,4}\*{2,4}$")


# ------------------------------------------------------------------ utilidades


def _baixar(
    cfg: Config,
    con,
    http: httpx.Client,
    fonte_id: str,
    parametro: str,
    url: str,
    nome_arquivo: str,
    reaproveitar: bool,
) -> tuple[bytes, int]:
    """GET com registro em ``coleta``; relê do bruto se ``reaproveitar`` e já houver coleta ok."""
    with registrar_coleta(con, fonte_id, parametro) as reg:
        reg.url_origem = url
        anterior = ultima_coleta_ok(con, fonte_id, parametro)
        arquivo = cfg.data_dir / anterior[2] if anterior else None
        if reaproveitar and arquivo and arquivo.exists():
            conteudo = arquivo.read_bytes()
            reg.arquivo_bruto, reg.status_final = anterior[2], "sem_mudanca"
        else:
            conteudo = requisitar(http, "GET", url).content
            reg.arquivo_bruto, reg.sha256_arquivo = gravar_bruto(
                cfg, fonte_id, nome_arquivo, conteudo
            )
        reg.sha256_arquivo = reg.sha256_arquivo or hashlib.sha256(conteudo).hexdigest()
        reg.qtd_linhas = 1
        return conteudo, reg.coleta_id


def links_ods(html: str) -> list[str]:
    """Links de planilhas numa página (diretos ou embrulhados no visualizador do Office)."""
    links = [unquote(m) for m in _SRC_ODS.findall(html)]
    links += [h for h in _HREF_ODS.findall(html) if "officeapps" not in h]
    vistos: list[str] = []
    for link in links:
        if link not in vistos:
            vistos.append(link)
    return vistos


def _nome_arquivo(url: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", url.rsplit("/", 1)[-1])[:120]


def _colunas(cabecalho: list) -> dict[str, int]:
    """Nome normalizado da coluna → índice (primeira ocorrência)."""
    saida: dict[str, int] = {}
    for i, c in enumerate(cabecalho):
        n = normalizar_nome(str(c)) if c is not None else None
        if n and n not in saida:
            saida[n] = i
    return saida


def _celula(linha: list, idx: int | None):
    return linha[idx] if idx is not None and idx < len(linha) else None


def _texto(valor) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, Decimal):
        valor = int(valor) if valor == valor.to_integral_value() else valor
    texto = str(valor).strip()
    return texto or None


def _data_br(valor) -> date | None:
    if isinstance(valor, date):
        return valor
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", str(valor or ""))
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def _gabinete(lotacao: str | None) -> str | None:
    """``GAB DEP ATAIDE MENDES - BRANCO`` → ``ATAIDE MENDES BRANCO`` (rótulo do gabinete)."""
    n = normalizar_nome(lotacao) or ""
    return n.removeprefix("GAB DEP ").strip() if n.startswith("GAB DEP ") else None


def doc_viap(valor) -> tuple[str | None, str | None, bool]:
    """Documento do fornecedor como a ALPB publica (CNPJ mascarado fica como está)."""
    texto = _texto(valor)
    if not texto:
        return None, None, False
    if _CNPJ_MASCARADO.match(texto.replace(" ", "")):
        return texto.replace(" ", ""), "cnpj_mascarado", True
    if "*" in texto:
        return texto, "cpf", True  # CPF parcialmente mascarado (ex.: ***.221.26***)
    return documento_fornecedor(texto)


def digitos_visiveis_cnpj(mascarado: str | None) -> tuple[str, str] | None:
    """``****41.486/000****`` → (``41486``, ``000``): dígitos 4–8 da raiz e 3 primeiros da ordem
    (o formato completo é ``12.345.678/0001-90``; a ALPB esconde ``12.3`` e ``1-90``)."""
    if not mascarado or len(mascarado) != 18:
        return None
    raiz, ordem = mascarado[4:10].replace(".", ""), mascarado[11:14]
    if len(raiz) == 5 and raiz.isdigit() and ordem.isdigit():
        return raiz, ordem
    return None


# ------------------------------------------------------------------ folha


def _ler_folha(conteudo: bytes) -> list[dict]:
    """Linhas de uma planilha de remunerações (ELETIVOS ou COMISSIONADOS)."""
    saida, achou = [], False
    for linhas in ler_ods(conteudo).values():
        i = achar_cabecalho(linhas, {"Nome", "Cargo", "Matricula"})
        if i is None:
            continue
        achou = True
        col = _colunas(linhas[i])
        # EFETIVOS_COMISSIONADOS tem duas colunas "Cargo" (efetivo e comissionado): vale a última
        col["CARGO"] = max(k for k, c in enumerate(linhas[i]) if normalizar_nome(str(c)) == "CARGO")
        for linha in linhas[i + 1 :]:
            nome = _texto(_celula(linha, col.get("NOME")))
            matricula = _texto(_celula(linha, col.get("MATRICULA")))
            if not nome or not matricula or not matricula.isdigit():
                continue  # subcabeçalho, totais, rodapé
            valor = _celula(linha, col.get("DO CARGO"))
            saida.append(
                {
                    "nome": nome,
                    "matricula": matricula,
                    "admissao": _data_br(_celula(linha, col.get("DATA DE ADMISSAO"))),
                    "lotacao": _texto(_celula(linha, col.get("LOTACAO"))),
                    "cargo": _texto(_celula(linha, col.get("CARGO"))),
                    "subsidio": valor if isinstance(valor, Decimal) else None,
                }
            )
    if not achou:  # planilha "AGUARDANDO ATUALIZAÇÃO" tem cabeçalho e nenhuma linha: tudo bem
        raise ValueError("planilha de remunerações da ALPB sem as colunas Nome/Matricula/Cargo")
    return saida


def baixar_folha(
    cfg: Config, con, http: httpx.Client, meses: list[tuple[int, int]], hoje: date
) -> tuple[list[tuple], list[tuple[int, int]], list[str]]:
    """[(ano, mes, tipo, linhas, coleta_id, url)], meses sem planilha e planilhas fora do layout."""
    base = fonte(FONTE_FOLHA)["url_base"]
    dados, sem_arquivo, fora_do_layout = [], [], []
    for ano, mes in meses:
        reaproveitar = not _aberto(ano, mes, hoje)
        url_pagina = f"{base}?{urlencode({'mes': mes, 'ano': ano})}"
        html, _ = _baixar(
            cfg,
            con,
            http,
            FONTE_FOLHA,
            f"pagina ano={ano} mes={mes}",
            url_pagina,
            f"remuneracoes_{ano}{mes:02d}.html",
            reaproveitar,
        )
        links = [
            u
            for u in links_ods(html.decode("utf-8", "replace"))
            if re.search(r"ELETIVOS|COMISSIONADOS", u.rsplit("/", 1)[-1], re.I)
        ]
        if not links:
            sem_arquivo.append((ano, mes))
            continue
        for url in links:
            tipo = "eletivos" if "ELETIVOS" in url.upper().rsplit("/", 1)[-1] else "comissionados"
            conteudo, coleta_id = _baixar(
                cfg,
                con,
                http,
                FONTE_FOLHA,
                f"ano={ano} mes={mes} arquivo={url.rsplit('/', 1)[-1]}",
                url,
                _nome_arquivo(url),
                reaproveitar=True,  # o nome do arquivo muda quando a Casa republica
            )
            try:
                linhas = _ler_folha(conteudo)
            except (ValueError, KeyError, zipfile.BadZipFile) as exc:
                # layout muda sem aviso: a planilha fica registrada como fora do padrão, sem
                # derrubar a coleta dos outros meses
                log.warning("planilha da ALPB fora do layout esperado (%s): %s", url, exc)
                fora_do_layout.append(url.rsplit("/", 1)[-1])
                continue
            if linhas and not any(r["lotacao"] for r in linhas):
                fora_do_layout.append(f"{url.rsplit('/', 1)[-1]} (sem coluna Lotação)")
            dados.append((ano, mes, tipo, linhas, coleta_id, url))
    return dados, sem_arquivo, fora_do_layout


def processar_folha(con: duckdb.DuckDBPyConnection, uf: str, dados: list[tuple]) -> dict:
    coletado_em = datetime.now(UTC).replace(tzinfo=None)
    # deputados: nome → meses, gabinete e linhas
    deputados: dict[str, dict] = {}
    for ano, mes, tipo, linhas, coleta_id, url in dados:
        if tipo != "eletivos":
            continue
        for r in linhas:
            if not _gabinete(r["lotacao"]) and "DEPUTAD" not in (normalizar_nome(r["cargo"]) or ""):
                continue
            d = deputados.setdefault(
                normalizar_nome(r["nome"]), {"nome": r["nome"], "linhas": [], "gab": set()}
            )
            d["linhas"].append((ano, mes, r, coleta_id, url))
            if g := _gabinete(r["lotacao"]):
                d["gab"].add(g)

    resumo: Counter[str] = Counter()
    gabinete_de: dict[tuple[str, int, int], str] = {}
    gabinete_qualquer: dict[str, str] = {}
    mandatos, gastos = [], []
    # o mesmo deputado pode vir com o nome escrito de dois jeitos em meses diferentes
    descobertos_de: dict[str, list] = defaultdict(list)
    url_de: dict[str, str] = {}
    for d in deputados.values():
        rotulo = sorted(d["gab"])[0] if d["gab"] else None
        pid = encontrar_politico(
            con, uf, CARGOS_ALPB, nome_civil=d["nome"], nome_parlamentar=rotulo
        ) or encontrar_aproximado(con, uf, CARGOS_ALPB, d["nome"])
        if pid is None:
            pid, _ = garantir_politico(
                con,
                uf,
                CARGOS_ALPB,
                fonte_id=FONTE_FOLHA,
                coleta_id=d["linhas"][0][3],
                nome_civil=d["nome"],
                nome_parlamentar=rotulo.title() if rotulo else None,
                id_externo=d["linhas"][0][2]["matricula"],
            )
            resumo["deputados_criados"] += 1
        tse = con.execute(
            "SELECT inicio, fim FROM mandato WHERE pessoa_id = ? AND cargo = 'deputado_estadual' "
            "AND fonte_id <> ?",
            [pid, FONTE_FOLHA],
        ).fetchall()
        descobertos = descobertos_de[pid]
        url_de[pid] = d["linhas"][-1][4]
        for ano, mes, r, coleta_id, url in d["linhas"]:
            ref = date(ano, mes, 15)
            coberto = any(ini and fim and ini <= ref <= fim for ini, fim in tse)
            if not coberto:
                descobertos.append((ano, mes))
            if g := _gabinete(r["lotacao"]):
                gabinete_de[(g, ano, mes)] = pid
                gabinete_qualquer.setdefault(g, pid)
            if r["subsidio"]:
                gastos.append(
                    (
                        f"{FONTE_FOLHA}_{r['matricula']}_{ano}{mes:02d}",
                        uf,
                        pid,
                        None,
                        "subsidio",
                        f"Subsídio — {r['cargo'] or 'DEPUTADO'}",
                        date(ano, mes, 1),
                        f"{ano}{mes:02d}",
                        ano,
                        r["subsidio"],
                        "pago",
                        None,
                        None,
                        False,
                        None,
                        f"Folha {mes:02d}/{ano}",
                        None,
                        FONTE_FOLHA,
                        coleta_id,
                        url,
                        coletado_em,
                    )
                )
    for pid, descobertos in descobertos_de.items():
        if descobertos:
            ini, fim = min(descobertos), max(descobertos)
            mandatos.append(
                (
                    f"{FONTE_FOLHA}_{pid}",
                    pid,
                    uf,
                    "estadual",
                    "legislativo",
                    "deputado_estadual",
                    ORGAO,
                    date(*ini, 1),
                    _fim_do_mes(*fim),
                    ini[0],
                    "Exercício registrado pela folha da Assembleia (sem eleição correspondente "
                    "entre os eleitos do TSE): provável suplente que assumiu.",
                    FONTE_FOLHA,
                    url_de[pid],
                    coletado_em,
                )
            )
    resumo["deputados"] = len(descobertos_de)

    vinculos = []
    for ano, mes, tipo, linhas, coleta_id, url in dados:
        if tipo != "comissionados":
            continue
        for r in linhas:
            g = _gabinete(r["lotacao"])
            if not g:
                continue
            pid = gabinete_de.get((g, ano, mes)) or gabinete_qualquer.get(g)
            if pid is None:
                resumo["gabinete_sem_deputado"] += 1
                continue
            vinculos.append(
                (
                    f"{FONTE_FOLHA}_{r['matricula']}_{ano}{mes:02d}",
                    uf,
                    r["nome"],
                    normalizar_nome(r["nome"]),
                    None,
                    "alpb",
                    pid,
                    r["cargo"],
                    r["lotacao"],
                    r["admissao"],
                    None,
                    None,
                    date(ano, mes, 1),
                    FONTE_FOLHA,
                    coleta_id,
                    url,
                    coletado_em,
                )
            )

    con.execute("BEGIN")
    try:
        con.execute("DELETE FROM mandato WHERE fonte_id = ? AND uf = ?", [FONTE_FOLHA, uf])
        if mandatos:
            con.executemany(
                f"INSERT INTO mandato ({', '.join(COLUNAS_MANDATO)}) "
                f"VALUES ({', '.join('?' * len(COLUNAS_MANDATO))})",
                mandatos,
            )
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    _substituir(
        con,
        "gasto",
        "fonte_id = ? AND uf = ?",
        [FONTE_FOLHA, uf],
        COLUNAS_GASTO,
        list({g[0]: g for g in gastos}.values()),
    )
    _substituir(
        con,
        "vinculo_funcional",
        "fonte_id = ? AND uf = ?",
        [FONTE_FOLHA, uf],
        COLUNAS_VINCULO,
        list({v[0]: v for v in vinculos}.values()),
    )
    resumo["mandatos_por_folha"] = len(mandatos)
    resumo["gastos_subsidio"] = len(gastos)
    resumo["assessores"] = len(vinculos)
    return dict(resumo)


def coletar_folha(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    meses: list[tuple[int, int]] | None = None,
    hoje: date | None = None,
) -> dict:
    hoje = hoje or date.today()
    meses = meses or _meses(INICIO_FOLHA, hoje)
    dados, sem_arquivo, fora_do_layout = baixar_folha(cfg, con, http, meses, hoje)
    resumo = processar_folha(con, uf, dados)
    resumo["meses_sem_planilha"] = [f"{m:02d}/{a}" for a, m in sem_arquivo]
    resumo["planilhas_fora_do_layout"] = fora_do_layout
    return resumo


# ------------------------------------------------------------------ VIAP


def deputados_da_pagina(html: str) -> dict[str, str]:
    """Opções do seletor "Gabinete Parlamentar": id ALPB → nome exibido."""
    m = _SELECT_DEP.search(html)
    if not m:
        return {}
    return {v: n.strip() for v, n in _OPCAO.findall(m.group(1)) if v != "0"}


def separar_nome_deputado(texto: str | None) -> tuple[str | None, str | None]:
    """``JACI SEVERINO DE SOUZA - GALEGO SOUZA`` / ``EDJANE ... PANTA (JANE PANTA)`` →
    (nome civil, nome parlamentar). A planilha às vezes corta o nome parlamentar."""
    if not texto:
        return None, None
    m = re.match(r"^(.*?)\s*\((.*?)\)?\s*$", texto) if "(" in texto else None
    if m:
        return m.group(1).strip(), m.group(2).strip() or None
    if " - " in texto:
        civil, apelido = texto.split(" - ", 1)
        return civil.strip(), apelido.strip() or None
    return texto.strip(), None


def ler_viap(conteudo: bytes) -> tuple[str | None, list[dict]]:
    """Planilha de prestação de contas da VIAP → (nome do deputado, itens de despesa)."""
    for linhas in ler_ods(conteudo).values():
        i = achar_cabecalho(linhas, {"DEPUTADO", "FORNECEDOR", "CPF_CNPJ", "Valor"})
        if i is None:
            continue
        col = _colunas(linhas[i])
        deputado, itens = None, []
        for linha in linhas[i + 1 :]:
            deputado = deputado or _texto(_celula(linha, col.get("DEPUTADO")))
            valor = _celula(linha, col.get("VALOR"))
            item = _texto(_celula(linha, col.get("ITEM")))
            sub = _texto(_celula(linha, col.get("SUB ITEM")))
            if not isinstance(valor, Decimal) or not (item or sub):
                continue  # saldo anterior, crédito, totais
            itens.append(
                {
                    "item": item,
                    "subitem": sub,
                    "fornecedor": _texto(_celula(linha, col.get("FORNECEDOR"))),
                    "doc": _celula(linha, col.get("CPF CNPJ")),
                    "data": _data_br(_celula(linha, col.get("DATA"))),
                    "documento": " ".join(
                        t
                        for t in (
                            _texto(_celula(linha, col.get("DOCUMENTO"))),
                            _texto(_celula(linha, col.get("NUMERO"))),
                        )
                        if t
                    )
                    or None,
                    "valor": valor,
                }
            )
        return deputado, itens
    raise ValueError("planilha da VIAP sem as colunas DEPUTADO/FORNECEDOR/CPF_CNPJ/Valor")


def coletar_viap(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    meses: list[tuple[int, int]] | None = None,
    hoje: date | None = None,
) -> dict:
    hoje = hoje or date.today()
    meses = meses or _meses(INICIO_VIAP, hoje)
    base = fonte(FONTE_VIAP)["url_base"]
    coletado_em = datetime.now(UTC).replace(tzinfo=None)
    resumo: Counter[str] = Counter()
    ligacao: dict[str, str | None] = {}
    for ano, mes in meses:
        reaproveitar = not _aberto(ano, mes, hoje)
        params = {"tipo_viap": "deputados", "ano_viap": ano, "mes_viap": mes}
        html, _ = _baixar(
            cfg,
            con,
            http,
            FONTE_VIAP,
            f"lista ano={ano} mes={mes}",
            f"{base}?{urlencode(params)}",
            f"viap_{ano}{mes:02d}.html",
            reaproveitar,
        )
        for dep_id, dep_nome in deputados_da_pagina(html.decode("utf-8", "replace")).items():
            url_dep = f"{base}?{urlencode({**params, 'deputado': dep_id})}"
            pagina, _ = _baixar(
                cfg,
                con,
                http,
                FONTE_VIAP,
                f"pagina ano={ano} mes={mes} deputado={dep_id}",
                url_dep,
                f"viap_{ano}{mes:02d}_{dep_id}.html",
                reaproveitar,
            )
            links = links_ods(pagina.decode("utf-8", "replace"))
            if not links:
                resumo["sem_planilha"] += 1
                continue
            url_ods = links[0]
            conteudo, coleta_id = _baixar(
                cfg,
                con,
                http,
                FONTE_VIAP,
                f"ano={ano} mes={mes} deputado={dep_id}",
                url_ods,
                _nome_arquivo(url_ods),
                reaproveitar,
            )
            try:
                nome_planilha, itens = ler_viap(conteudo)
            except (ValueError, KeyError, zipfile.BadZipFile) as exc:
                log.warning("planilha da VIAP fora do layout esperado (%s): %s", url_ods, exc)
                resumo["planilhas_fora_do_layout"] += 1
                continue
            chave = f"{dep_id}|{nome_planilha}"
            if chave not in ligacao:
                nome_civil, apelido = separar_nome_deputado(nome_planilha)
                ligacao[chave] = encontrar_politico(
                    con,
                    uf,
                    CARGOS_ALPB,
                    nome_civil=nome_civil,
                    nome_parlamentar=apelido or dep_nome,
                    coluna_id="id_alpb",
                    id_externo=dep_id,
                ) or encontrar_aproximado(con, uf, CARGOS_ALPB, nome_civil)
                if ligacao[chave]:
                    con.execute(
                        "UPDATE politico SET id_alpb = ? WHERE pessoa_id = ?",
                        [dep_id, ligacao[chave]],
                    )
            pid = ligacao[chave]
            if pid is None:
                resumo["deputado_sem_ligacao"] += 1
                continue
            linhas = []
            for n, it in enumerate(itens, start=1):
                doc, tipo_doc, mascarado = doc_viap(it["doc"])
                linhas.append(
                    (
                        f"{FONTE_VIAP}_{dep_id}_{ano}{mes:02d}_{n}",
                        uf,
                        pid,
                        None,
                        "verba_indenizatoria",
                        it["subitem"] or it["item"],
                        it["data"],
                        f"{ano}{mes:02d}",
                        ano,
                        it["valor"],
                        "reembolsado",
                        doc,
                        tipo_doc,
                        mascarado,
                        it["fornecedor"],
                        it["documento"],
                        None,
                        FONTE_VIAP,
                        coleta_id,
                        url_ods,
                        coletado_em,
                    )
                )
            _substituir(
                con,
                "gasto",
                "fonte_id = ? AND starts_with(gasto_id, ?)",
                [FONTE_VIAP, f"{FONTE_VIAP}_{dep_id}_{ano}{mes:02d}_"],
                COLUNAS_GASTO,
                linhas,
            )
            resumo["planilhas"] += 1
            resumo["itens"] += len(linhas)
    return dict(resumo)


# ------------------------------------------------------------------ contratos


def _coluna_com(col: dict[str, int], *trechos: str) -> int | None:
    for nome, idx in col.items():
        if all(t in nome for t in trechos):
            return idx
    return None


def ler_contratos(conteudo: bytes) -> list[dict]:
    saida = []
    for linhas in ler_ods(conteudo).values():
        i = next(
            (
                k
                for k, linha in enumerate(linhas)
                if any("EMPRESA CONTRATADA" in (normalizar_nome(str(c)) or "") for c in linha)
            ),
            None,
        )
        if i is None:
            continue
        col = _colunas(linhas[i])
        idx = {
            "numero": _coluna_com(col, "NUMERO", "CONTRATO"),
            "modalidade": _coluna_com(col, "MODALIDADE"),
            "objeto": _coluna_com(col, "OBJETO"),
            "valor": _coluna_com(col, "VALOR", "TOTAL"),
            "empresa": _coluna_com(col, "EMPRESA"),
            "doc": _coluna_com(col, "CPF") or _coluna_com(col, "CNPJ"),
            "assinatura": _coluna_com(col, "ASSINATURA"),
            "fim": _coluna_com(col, "VENCIMENTO"),
            "situacao": _coluna_com(col, "SITUACAO"),
        }
        for linha in linhas[i + 1 :]:
            empresa = _texto(_celula(linha, idx["empresa"]))
            if not empresa:
                continue
            valor = _celula(linha, idx["valor"])
            saida.append(
                {
                    "numero": _texto(_celula(linha, idx["numero"])),
                    "modalidade": _texto(_celula(linha, idx["modalidade"])),
                    "objeto": _texto(_celula(linha, idx["objeto"])),
                    "valor": valor if isinstance(valor, Decimal) else None,
                    "empresa": empresa,
                    "doc": _celula(linha, idx["doc"]),
                    "assinatura": _data_br(_celula(linha, idx["assinatura"])),
                    "fim": _data_br(_celula(linha, idx["fim"])),
                    "situacao": _texto(_celula(linha, idx["situacao"])),
                }
            )
        # as outras abas repetem planilhas de anos anteriores: vale só a primeira
        return saida
    return saida


def coletar_contratos(
    cfg: Config, con: duckdb.DuckDBPyConnection, http: httpx.Client, uf: str
) -> dict:
    url_pagina = fonte(FONTE_CONTRATOS)["url_base"]
    html, _ = _baixar(
        cfg, con, http, FONTE_CONTRATOS, "pagina", url_pagina, "contratos.html", False
    )
    coletado_em = datetime.now(UTC).replace(tzinfo=None)
    por_ano: dict[int, list] = defaultdict(list)
    for url in links_ods(html.decode("utf-8", "replace")):
        arquivo = remover_acentos(unquote(url.rsplit("/", 1)[-1])).upper()
        m = re.search(r"CONTRATOS-EFETUADOS.*?(20\d{2})", arquivo)
        if not m or int(m.group(1)) < 2021:
            continue
        ano = int(m.group(1))
        conteudo, coleta_id = _baixar(
            cfg,
            con,
            http,
            FONTE_CONTRATOS,
            f"arquivo={url.rsplit('/', 1)[-1]}",
            url,
            _nome_arquivo(url),
            reaproveitar=ano < date.today().year - 1,
        )
        try:
            contratos = ler_contratos(conteudo)
        except (ValueError, KeyError, zipfile.BadZipFile) as exc:
            log.warning("planilha de contratos fora do layout esperado (%s): %s", url, exc)
            continue
        for n, c in enumerate(contratos, start=1):
            doc, tipo_doc, mascarado = documento_fornecedor(c["doc"])
            por_ano[ano].append(
                (
                    f"{FONTE_CONTRATOS}_{ano}_{c['numero'] or n}",
                    uf,
                    "10001",
                    ORGAO,
                    None,
                    c["numero"],
                    c["modalidade"],
                    c["objeto"],
                    doc,
                    tipo_doc,
                    mascarado,
                    c["empresa"],
                    c["valor"],
                    c["assinatura"],
                    c["assinatura"],
                    c["fim"],
                    c["assinatura"].year if c["assinatura"] else ano,
                    c["situacao"],
                    None,
                    FONTE_CONTRATOS,
                    coleta_id,
                    url,
                    coletado_em,
                )
            )
    linhas = _ids_unicos([linha for ano in sorted(por_ano) for linha in por_ano[ano]])
    _substituir(
        con,
        "contratacao",
        "fonte_id = ? AND uf = ?",
        [FONTE_CONTRATOS, uf],
        COLUNAS_CONTRATACAO,
        linhas,
    )
    return {"contratos": len(linhas), "anos": sorted(por_ano)}


def coletar(cfg: Config, con, http: httpx.Client, uf: str) -> dict:
    """Folha primeiro (liga deputados e suplentes), depois VIAP e contratos."""
    return {
        "folha": coletar_folha(cfg, con, http, uf),
        "viap": coletar_viap(cfg, con, http, uf),
        "contratos": coletar_contratos(cfg, con, http, uf),
    }
