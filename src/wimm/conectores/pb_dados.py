"""Governo da Paraíba — API Dados PB (https://api.dados.pb.gov.br/api/v1).

1. ``coletar_folha``: remuneração mensal filtrada **no servidor** por cargo (governador, vice,
   secretário de Estado e cargos de gabinete). Não carrega a folha inteira (~128 mil linhas/mês).
   - governador, vice e secretários viram políticos (CPF mascarado → ``cpf_meio6``), com mandato
     ``secretario_estadual`` inferido pelos meses em que aparecem, e gasto ``subsidio`` mensal;
   - cargos de gabinete viram ``vinculo_funcional`` ligado ao titular do órgão naquele mês, **com**
     ``cpf_meio6`` (base da regra A2).
2. ``coletar_diarias``: diárias pagas aos políticos acima (nome completo + 6 dígitos do CPF).
3. ``coletar_contratos``: contratos do Executivo → ``contratacao``; ligados ao secretário que
   chefiava o órgão na data da assinatura quando o nome do órgão casa com o da folha.
4. ``coletar_emendas``: emendas de deputados estaduais (listagem + execução) → ``emenda`` e,
   quando o objeto traz um CNPJ, ``emenda_favorecido``.
5. ``coletar_viap_2021``: total mensal da verba indenizatória de 2021 por deputado, pelos
   empenhos da Assembleia (a ALPB não publica os itens de 2021).

Coleta incremental: um mês (ou ano) já coletado com sucesso é relido do arquivo bruto local, a não
ser que esteja entre os ``MESES_ABERTOS`` mais recentes (órgãos corrigem dados).
"""

from __future__ import annotations

import gzip
import json
import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

import duckdb
import httpx

from wimm.camadas import gravar_bruto
from wimm.config import Config
from wimm.db import registrar_coleta, ultima_coleta_ok
from wimm.fontes import fonte
from wimm.http import requisitar
from wimm.normaliza import (
    cpf_mascarado,
    meio6_de_mascarado,
    normalizar_cnpj,
    normalizar_documento,
    normalizar_nome,
)
from wimm.pessoas import (
    CARGOS_ALPB,
    encontrar_aproximado,
    encontrar_politico,
    encontrar_por_meio6,
    garantir_politico,
)

FONTE_FOLHA = "pb_folha"
FONTE_DIARIAS = "pb_diarias"
FONTE_CONTRATOS = "pb_contratos"
FONTE_EMENDAS = "pb_emendas"
FONTE_EMPENHOS = "pb_empenhos"
ANO_INICIAL = 2021
MESES_ABERTOS = 3
POR_PAGINA = 1000
# filtro do servidor (busca por trecho do nome do cargo) → cargos guardados
FILTROS_FOLHA = ("GOVERNADOR", "SECRETARIO DE ESTADO", "GABINETE")
CARGO_TITULAR = {
    "GOVERNADOR DO ESTADO": "governador",
    "GOVERNADOR": "governador",
    "VICE GOVERNADOR": "vice_governador",
    "VICE-GOVERNADOR": "vice_governador",
    "VICE GOVERNADORA": "vice_governador",
    "SECRETARIO DE ESTADO": "secretario_estadual",
    "SECRETARIA DE ESTADO": "secretario_estadual",
    "SECRETARIO CHEFE": "secretario_estadual",
    "SECRETARIO-CHEFE": "secretario_estadual",
}
_CNPJ_TEXTO = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")


# ------------------------------------------------------------------ utilidades


def _meses(inicio: date, fim: date) -> list[tuple[int, int]]:
    saida, a, m = [], inicio.year, inicio.month
    while (a, m) <= (fim.year, fim.month):
        saida.append((a, m))
        a, m = (a + 1, 1) if m == 12 else (a, m + 1)
    return saida


def _aberto(ano: int, mes: int, hoje: date) -> bool:
    """Mês recente demais para confiar na coleta anterior."""
    return (hoje.year - ano) * 12 + (hoje.month - mes) < MESES_ABERTOS


def _fim_do_mes(ano: int, mes: int) -> date:
    prox = date(ano + 1, 1, 1) if mes == 12 else date(ano, mes + 1, 1)
    return prox - timedelta(days=1)


def _data(valor) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def _dec(valor) -> Decimal | None:
    if valor is None or valor == "":
        return None
    try:
        return Decimal(str(valor)).quantize(Decimal("0.01"))
    except ArithmeticError:
        return None


def _paginacao(pag: dict) -> int:
    """A API usa dois formatos: ``{pages}`` e ``{total_paginas}``."""
    return int(pag.get("pages") or pag.get("total_paginas") or 1)


def url_consulta(fonte_id: str, params: dict, caminho: str = "") -> str:
    """URL pública da consulta (vai para ``url_origem``: o cidadão pode abrir e conferir)."""
    base = fonte(fonte_id)["url_base"] + caminho
    return f"{base}?{urlencode(params)}"


def baixar_paginas(http: httpx.Client, url: str, params: dict) -> list[dict]:
    """Todas as páginas de uma consulta da API (``dados`` + ``paginacao``)."""
    itens: list[dict] = []
    pagina = 1
    while True:
        resp = requisitar(
            http, "GET", url, params={**params, "page": pagina, "per_page": POR_PAGINA}
        )
        corpo = resp.json()
        if not isinstance(corpo, dict) or "dados" not in corpo:
            raise ValueError(f"resposta inesperada de {url}: {str(corpo)[:200]}")
        itens.extend(corpo["dados"] or [])
        if pagina >= _paginacao(corpo.get("paginacao") or {}):
            return itens
        pagina += 1


def _obter(
    cfg: Config,
    con,
    http: httpx.Client,
    reg,
    fonte_id: str,
    caminho: str,
    params: dict,
    parametro: str,
    nome_arquivo: str,
    reaproveitar: bool,
) -> list[dict]:
    """Baixa (ou relê do bruto, se ``reaproveitar`` e já houver coleta ok) uma consulta."""
    reg.url_origem = url_consulta(fonte_id, params, caminho)
    anterior = ultima_coleta_ok(con, fonte_id, parametro)
    arquivo = cfg.data_dir / anterior[2] if anterior else None
    if reaproveitar and arquivo and arquivo.exists():
        itens = json.loads(gzip.decompress(arquivo.read_bytes()))
        if itens:  # mês que veio vazio (ainda não publicado) é consultado de novo
            reg.arquivo_bruto, reg.status_final = anterior[2], "sem_mudanca"
            return itens
    itens = baixar_paginas(http, fonte(fonte_id)["url_base"] + caminho, params)
    conteudo = gzip.compress(json.dumps(itens, ensure_ascii=False).encode(), mtime=0)
    reg.arquivo_bruto, reg.sha256_arquivo = gravar_bruto(cfg, fonte_id, nome_arquivo, conteudo)
    return itens


def _substituir(con, tabela: str, where: str, params: list, colunas: list[str], linhas: list):
    con.execute("BEGIN")
    try:
        con.execute(f"DELETE FROM {tabela} WHERE {where}", params)
        if linhas:
            con.executemany(
                f"INSERT INTO {tabela} ({', '.join(colunas)}) "
                f"VALUES ({', '.join('?' * len(colunas))})",
                linhas,
            )
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def _ids_unicos(linhas: list[tuple]) -> list[tuple]:
    """Mesmo id duas vezes na fonte (ex.: empenho repetido): acrescenta sufixo."""
    vistos: Counter[str] = Counter()
    saida = []
    for linha in linhas:
        vistos[linha[0]] += 1
        if vistos[linha[0]] > 1:
            linha = (f"{linha[0]}_{vistos[linha[0]]}", *linha[1:])
        saida.append(linha)
    return saida


COLUNAS_GASTO = [
    "gasto_id",
    "uf",
    "politico_pessoa_id",
    "mandato_id",
    "tipo_gasto",
    "categoria",
    "data",
    "competencia",
    "ano",
    "valor",
    "valor_tipo",
    "fornecedor_doc",
    "fornecedor_tipo_doc",
    "fornecedor_doc_mascarado",
    "fornecedor_nome",
    "documento",
    "url_documento",
    "fonte_id",
    "coleta_id",
    "url_origem",
    "coletado_em",
]

COLUNAS_MANDATO = [
    "mandato_id",
    "pessoa_id",
    "uf",
    "esfera",
    "poder",
    "cargo",
    "orgao_id",
    "inicio",
    "fim",
    "ano_eleicao",
    "observacao",
    "fonte_id",
    "url_origem",
    "coletado_em",
]

COLUNAS_VINCULO = [
    "vinculo_id",
    "uf",
    "nome",
    "nome_normalizado",
    "cpf_meio6",
    "orgao",
    "politico_pessoa_id",
    "cargo",
    "lotacao_texto",
    "inicio",
    "fim",
    "situacao",
    "fotografia",
    "fonte_id",
    "coleta_id",
    "url_origem",
    "coletado_em",
]

COLUNAS_CONTRATACAO = [
    "contratacao_id",
    "uf",
    "orgao_codigo",
    "orgao_nome",
    "politico_pessoa_id",
    "numero",
    "modalidade",
    "objeto",
    "fornecedor_doc",
    "fornecedor_tipo_doc",
    "fornecedor_doc_mascarado",
    "fornecedor_nome",
    "valor",
    "data",
    "inicio_vigencia",
    "fim_vigencia",
    "ano",
    "situacao",
    "url_documento",
    "fonte_id",
    "coleta_id",
    "url_origem",
    "coletado_em",
]


def documento_fornecedor(valor) -> tuple[str | None, str | None, bool]:
    """CNPJ completo → (14 dígitos, 'cnpj', False); CPF (completo ou mascarado pela fonte) →
    (``***.999.999-**``, 'cpf', True)."""
    if valor is None or not str(valor).strip():
        return None, None, False
    texto = str(valor).strip()
    if "*" in texto:
        meio = meio6_de_mascarado(texto)
        if meio:
            return f"***.{meio[:3]}.{meio[3:]}-**", "cpf", True
        return texto, "outro", True
    tipo, digitos = normalizar_documento(texto)
    if tipo == "cnpj":
        return digitos, "cnpj", False
    if tipo == "cpf":
        return cpf_mascarado(digitos), "cpf", True
    return None, None, False


# ------------------------------------------------------------------ folha


def _cargo_titular(nome_cargo: str | None) -> str | None:
    return CARGO_TITULAR.get(normalizar_nome(nome_cargo) or "")


def _eh_gabinete(nome_cargo: str | None) -> bool:
    return "GABINETE" in (normalizar_nome(nome_cargo) or "")


def baixar_folha_mes(
    cfg: Config, con, http: httpx.Client, ano: int, mes: int, hoje: date
) -> tuple[list[dict], int | None, str]:
    """Linhas da folha do mês só dos cargos de interesse. Devolve (linhas, coleta_id, url).

    Uma consulta por filtro de cargo (o servidor busca por trecho do nome do cargo)."""
    linhas: dict[str, dict] = {}
    coleta_id = None
    for filtro in FILTROS_FOLHA:
        params = {"ano": ano, "mes": mes, "nomeCargo": filtro}
        parametro = f"ano={ano} mes={mes} nomeCargo={filtro}"
        with registrar_coleta(con, FONTE_FOLHA, parametro) as reg:
            itens = _obter(
                cfg,
                con,
                http,
                reg,
                FONTE_FOLHA,
                "",
                params,
                parametro,
                f"folha_{ano}{mes:02d}_{filtro.replace(' ', '_')}.json.gz",
                reaproveitar=not _aberto(ano, mes, hoje),
            )
            reg.qtd_linhas = len(itens)
            coleta_id = reg.coleta_id
        for r in itens:
            if not (_cargo_titular(r.get("nomeCargo")) or _eh_gabinete(r.get("nomeCargo"))):
                continue  # ex.: "PENSAO DE EX GOVERNADOR", "VICE DIRETOR ESCOLAR"
            chave = f"{r.get('matricula')}_{r.get('nomeCargo')}_{r.get('orgaoLotacao')}"
            linhas[chave] = r
    return list(linhas.values()), coleta_id, url_consulta(FONTE_FOLHA, {"ano": ano, "mes": mes})


def _ligar_titular(con, uf: str, nome: str, meio6: str | None, cargo: str, coleta_id: int) -> str:
    """Encontra (ou cria) o político titular pela folha e completa o ``cpf_meio6``."""
    pessoa_id = encontrar_por_meio6(con, uf, nome, meio6)
    if pessoa_id is None and cargo in ("governador", "vice_governador"):
        pessoa_id = encontrar_politico(con, uf, (cargo,), nome_civil=nome)
    if pessoa_id is None:
        pessoa_id, _ = garantir_politico(
            con,
            uf,
            ("secretario_estadual",),
            fonte_id=FONTE_FOLHA,
            coleta_id=coleta_id,
            nome_civil=nome,
            cpf_meio6=meio6,
            cpf_mascarado=f"***.{meio6[:3]}.{meio6[3:]}-**" if meio6 else None,
            id_externo=f"{normalizar_nome(nome)}:{meio6 or ''}",
        )
    if meio6:
        con.execute(
            """UPDATE pessoa SET cpf_meio6 = coalesce(cpf_meio6, ?),
                   cpf_mascarado = coalesce(cpf_mascarado, ?) WHERE pessoa_id = ?""",
            [meio6, f"***.{meio6[:3]}.{meio6[3:]}-**", pessoa_id],
        )
    return pessoa_id


def processar_folha(
    con: duckdb.DuckDBPyConnection, uf: str, meses: list[tuple[int, int, list[dict], int, str]]
) -> dict[str, int]:
    """Transforma a folha filtrada (todos os meses) em políticos, mandatos, gastos e vínculos."""
    coletado_em = datetime.now(UTC).replace(tzinfo=None)
    # 1. titulares: (nome, meio6, cargo, órgão) → meses
    titulares: dict[tuple, dict] = {}
    for ano, mes, linhas, coleta_id, url in meses:
        for r in linhas:
            cargo = _cargo_titular(r.get("nomeCargo"))
            if not cargo:
                continue
            nome = (r.get("nomeServidor") or "").strip()
            meio6 = meio6_de_mascarado(r.get("cpfServidor"))
            orgao = (r.get("orgaoLotacao") or "").strip()
            chave = (normalizar_nome(nome), meio6, cargo, orgao)
            t = titulares.setdefault(
                chave, {"nome": nome, "meses": [], "linhas": [], "coleta_id": coleta_id}
            )
            t["meses"].append((ano, mes))
            t["linhas"].append((ano, mes, r, coleta_id, url))

    pessoa_de: dict[tuple, str] = {}
    mandatos, gastos = [], []
    for chave, t in titulares.items():
        nome_n, meio6, cargo, orgao = chave
        pessoa_id = pessoa_de.get((nome_n, meio6, cargo))
        if pessoa_id is None:
            pessoa_id = _ligar_titular(con, uf, t["nome"], meio6, cargo, t["coleta_id"])
            pessoa_de[(nome_n, meio6, cargo)] = pessoa_id
        primeiro, ultimo = min(t["meses"]), max(t["meses"])
        inicio, fim = date(*primeiro, 1), _fim_do_mes(*ultimo)
        mandato_id = None
        if cargo == "secretario_estadual":
            mandato_id = f"pbfolha_{pessoa_id}_{normalizar_nome(orgao) or 'orgao'}"[:120]
            mandatos.append(
                (
                    mandato_id,
                    pessoa_id,
                    uf,
                    "estadual",
                    "executivo",
                    "secretario_estadual",
                    orgao,
                    inicio,
                    fim,
                    inicio.year,
                    f"Cargo de livre nomeação. Período inferido pela folha do Estado: primeiro e "
                    f"último mês em que aparece como secretário(a) ({inicio:%m/%Y} a {fim:%m/%Y}).",
                    FONTE_FOLHA,
                    t["linhas"][-1][4],
                    coletado_em,
                )
            )
        else:
            existe = con.execute(
                "SELECT mandato_id FROM mandato WHERE pessoa_id = ? AND cargo = ? "
                "AND inicio <= ? AND fim >= ? ORDER BY inicio LIMIT 1",
                [pessoa_id, cargo, fim, inicio],
            ).fetchone()
            mandato_id = existe[0] if existe else None
            if mandato_id is None:  # titular sem eleição correspondente no TSE carregado
                mandato_id = f"pbfolha_{pessoa_id}_{cargo}"
                mandatos.append(
                    (
                        mandato_id,
                        pessoa_id,
                        uf,
                        "estadual",
                        "executivo",
                        cargo,
                        orgao,
                        inicio,
                        fim,
                        inicio.year,
                        "Exercício registrado pela folha do Estado (sem eleição correspondente "
                        "nos arquivos do TSE carregados).",
                        FONTE_FOLHA,
                        t["linhas"][-1][4],
                        coletado_em,
                    )
                )
        for ano, mes, r, coleta_id, url in t["linhas"]:
            valor = _dec(r.get("valorBruto"))
            if valor is None:
                continue
            gastos.append(
                (
                    f"{FONTE_FOLHA}_{r.get('matricula')}_{ano}{mes:02d}_{cargo}",
                    uf,
                    pessoa_id,
                    mandato_id,
                    "subsidio",
                    f"Remuneração bruta — {(r.get('nomeCargo') or '').strip()}",
                    date(ano, mes, 1),
                    f"{ano}{mes:02d}",
                    ano,
                    valor,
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

    # 2. titular de cada órgão por mês (para ligar o pessoal de gabinete e os contratos)
    titular_mes: dict[tuple, str] = {}
    papel: dict[str, str] = {}
    for (nome_n, meio6, cargo, orgao), t in titulares.items():
        pid = pessoa_de[(nome_n, meio6, cargo)]
        for ano, mes in t["meses"]:
            if cargo == "secretario_estadual":
                titular_mes.setdefault((orgao, ano, mes), pid)
            else:
                papel[f"{cargo}_{ano}_{mes}"] = pid

    vinculos = []
    sem_titular = 0
    for ano, mes, linhas, coleta_id, url in meses:
        for r in linhas:
            if _cargo_titular(r.get("nomeCargo")) or not _eh_gabinete(r.get("nomeCargo")):
                continue
            unidade = normalizar_nome(r.get("nomeUnidadeTrabalho")) or ""
            orgao = (r.get("orgaoLotacao") or "").strip()
            if "VICE GOVERNADOR" in unidade:
                pid = papel.get(f"vice_governador_{ano}_{mes}")
            elif "GOVERNADOR" in unidade:
                pid = papel.get(f"governador_{ano}_{mes}")
            else:
                pid = titular_mes.get((orgao, ano, mes))
            if pid is None:
                sem_titular += 1
                continue  # LGPD: não guardamos quem não se liga a um político
            nome = (r.get("nomeServidor") or "").strip()
            vinculos.append(
                (
                    f"{FONTE_FOLHA}_{r.get('matricula')}_{ano}{mes:02d}",
                    uf,
                    nome,
                    normalizar_nome(nome),
                    meio6_de_mascarado(r.get("cpfServidor")),
                    "governo_pb",
                    pid,
                    (r.get("nomeCargo") or "").strip() or None,
                    f"{orgao} — {(r.get('nomeUnidadeTrabalho') or '').strip()}",
                    _data(r.get("dataAdmissao")),
                    None,
                    r.get("situacaoServidor"),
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
    _substituir(con, "gasto", "fonte_id = ? AND uf = ?", [FONTE_FOLHA, uf], COLUNAS_GASTO, gastos)
    _substituir(
        con,
        "vinculo_funcional",
        "fonte_id = ? AND uf = ?",
        [FONTE_FOLHA, uf],
        COLUNAS_VINCULO,
        list({v[0]: v for v in vinculos}.values()),
    )
    return {
        "titulares": len(set(pessoa_de.values())),
        "mandatos_secretario": sum(1 for m in mandatos if m[5] == "secretario_estadual"),
        "gastos_subsidio": len(gastos),
        "vinculos_gabinete": len(vinculos),
        "gabinete_sem_titular": sem_titular,
    }


def coletar_folha(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    meses: list[tuple[int, int]] | None = None,
    hoje: date | None = None,
) -> dict[str, int]:
    hoje = hoje or date.today()
    meses = meses or _meses(date(ANO_INICIAL, 1, 1), hoje)
    dados = []
    vazios = 0
    for ano, mes in meses:
        linhas, coleta_id, url = baixar_folha_mes(cfg, con, http, ano, mes, hoje)
        if not linhas:
            vazios += 1  # mês ainda não publicado
            continue
        dados.append((ano, mes, linhas, coleta_id, url))
    resumo = processar_folha(con, uf, dados)
    resumo["meses_sem_dados"] = vazios
    return resumo


def politicos_executivo(con, uf: str) -> dict[tuple[str, str], str]:
    """(nome normalizado, cpf_meio6) → pessoa_id dos governadores, vices e secretários."""
    return {
        (n, m): pid
        for pid, n, m in con.execute(
            """SELECT DISTINCT p.pessoa_id, p.nome_normalizado, p.cpf_meio6
               FROM pessoa p JOIN mandato m USING (pessoa_id)
               WHERE m.uf = ? AND m.cargo IN ('governador', 'vice_governador',
                                             'secretario_estadual')
                 AND p.cpf_meio6 IS NOT NULL""",
            [uf],
        ).fetchall()
    }


# ------------------------------------------------------------------ diárias


def coletar_diarias(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    meses: list[tuple[int, int]] | None = None,
    hoje: date | None = None,
) -> dict[str, int]:
    hoje = hoje or date.today()
    meses = meses or _meses(date(ANO_INICIAL, 1, 1), hoje)
    alvos = politicos_executivo(con, uf)
    if not alvos:
        raise RuntimeError("nenhum governador/secretário com CPF mascarado; rode a folha antes")
    coletado_em = datetime.now(UTC).replace(tzinfo=None)
    total = 0
    for ano, mes in meses:
        params = {"ano": ano, "mes": mes}
        parametro = f"ano={ano} mes={mes}"
        with registrar_coleta(con, FONTE_DIARIAS, parametro) as reg:
            itens = _obter(
                cfg,
                con,
                http,
                reg,
                FONTE_DIARIAS,
                "",
                params,
                parametro,
                f"diarias_{ano}{mes:02d}.json.gz",
                reaproveitar=not _aberto(ano, mes, hoje),
            )
            linhas = []
            for r in itens:
                chave = (
                    normalizar_nome(r.get("nomeCredor")),
                    meio6_de_mascarado(r.get("cpfCnpjCredor")),
                )
                pessoa_id = alvos.get(chave)
                if pessoa_id is None:
                    continue
                pago, empenhado = _dec(r.get("valorPago")), _dec(r.get("valorEmpenhado"))
                valor, tipo = (pago, "pago") if pago else (empenhado, "empenhado")
                if not valor:
                    continue
                destino = (r.get("destinoViagem") or "").strip()
                linhas.append(
                    (
                        f"{FONTE_DIARIAS}_{ano}_{r.get('codigoOrgao')}_{r.get('numeroEmpenho')}",
                        uf,
                        pessoa_id,
                        None,
                        "diaria",
                        "Diárias" + (f" — {destino}" if destino else ""),
                        _data(r.get("dataEmpenho")) or date(ano, mes, 1),
                        f"{ano}{mes:02d}",
                        ano,
                        valor,
                        tipo,
                        None,
                        None,
                        False,
                        None,
                        f"Empenho {r.get('numeroEmpenho')} — {(r.get('nomeOrgao') or '').strip()}",
                        None,
                        FONTE_DIARIAS,
                        reg.coleta_id,
                        reg.url_origem,
                        coletado_em,
                    )
                )
            _substituir(
                con,
                "gasto",
                "fonte_id = ? AND uf = ? AND competencia = ?",
                [FONTE_DIARIAS, uf, f"{ano}{mes:02d}"],
                COLUNAS_GASTO,
                _ids_unicos(linhas),
            )
            reg.qtd_linhas = len(linhas)
            total += len(linhas)
    return {"diarias": total}


# ------------------------------------------------------------------ contratos


_ABREVIACOES = {
    "SEC": "SECRETARIA",
    "SECRETARIO": "SECRETARIA",
    "EST": "ESTADO",
    "DES": "DESENVOLVIMENTO",
    "DESENV": "DESENVOLVIMENTO",
    "TEC": "TECNOLOGIA",
    "ADM": "ADMINISTRACAO",
}
_VAZIAS = {"DE", "DA", "DO", "DAS", "DOS", "E", "SECRETARIA", "ESTADO", "PARAIBA", "PB"}


def tokens_orgao(nome: str | None) -> frozenset[str]:
    """Palavras significativas do nome de um órgão, com abreviações da folha expandidas.

    >>> sorted(tokens_orgao("SEC DE EST DA AGRICULTURA FAMILIAR DO DES DO SEMIARIDO"))
    ['AGRICULTURA', 'DESENVOLVIMENTO', 'FAMILIAR', 'SEMIARIDO']
    """
    partes = (normalizar_nome(nome) or "").split()
    return frozenset(
        p for p in (_ABREVIACOES.get(x, x) for x in partes) if p not in _VAZIAS and len(p) > 1
    )


def casar_orgao(nome_contrato: str, orgaos_folha: list[str]) -> str | None:
    """Órgão da folha com o mesmo conjunto de palavras significativas (ou contido, com pelo menos
    2 palavras e sem empate). Nomes de unidades (hospitais, fundações) não casam com secretarias."""
    alvo = tokens_orgao(nome_contrato)
    if not alvo or not (normalizar_nome(nome_contrato) or "").startswith("SECRETARIA"):
        return None
    exatos = [o for o in orgaos_folha if tokens_orgao(o) == alvo]
    if len(exatos) == 1:
        return exatos[0]
    contidos = [
        o
        for o in orgaos_folha
        if len(tokens_orgao(o)) >= 2 and (tokens_orgao(o) <= alvo or alvo <= tokens_orgao(o))
    ]
    return contidos[0] if len(contidos) == 1 else None


def _secretarios(con, uf: str) -> dict[str, list[tuple[date, date, str]]]:
    saida: dict[str, list] = defaultdict(list)
    for orgao, inicio, fim, pid in con.execute(
        "SELECT orgao_id, inicio, fim, pessoa_id FROM mandato "
        "WHERE uf = ? AND cargo = 'secretario_estadual' AND orgao_id IS NOT NULL",
        [uf],
    ).fetchall():
        saida[orgao].append((inicio, fim, pid))
    return saida


def coletar_contratos(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    anos: tuple[int, ...] | None = None,
    hoje: date | None = None,
) -> dict[str, int]:
    hoje = hoje or date.today()
    anos = anos or tuple(range(ANO_INICIAL, hoje.year + 1))
    secretarios = _secretarios(con, uf)
    orgaos = list(secretarios)
    cache_orgao: dict[str, str | None] = {}
    coletado_em = datetime.now(UTC).replace(tzinfo=None)
    total = ligados = 0
    for ano in anos:
        params = {"anoInicioVigencia": ano}
        parametro = f"anoInicioVigencia={ano}"
        with registrar_coleta(con, FONTE_CONTRATOS, parametro) as reg:
            itens = _obter(
                cfg,
                con,
                http,
                reg,
                FONTE_CONTRATOS,
                "",
                params,
                parametro,
                f"contratos_{ano}.json.gz",
                reaproveitar=ano < hoje.year - 1,
            )
            linhas = []
            for r in itens:
                nome_orgao = (r.get("nomeOrgao") or "").strip()
                if nome_orgao not in cache_orgao:
                    cache_orgao[nome_orgao] = casar_orgao(nome_orgao, orgaos)
                assinatura = _data(r.get("dataAssinatura")) or _data(r.get("dataInicioVigencia"))
                pid = None
                if (orgao := cache_orgao[nome_orgao]) and assinatura:
                    pid = next(
                        (p for ini, fim, p in secretarios[orgao] if ini <= assinatura <= fim), None
                    )
                ligados += pid is not None
                doc, tipo_doc, mascarado = documento_fornecedor(r.get("cnpjCpf"))
                objeto = " — ".join(
                    t.strip() for t in (r.get("objeto"), r.get("objetoComplemento")) if t
                )
                ident = r.get("registroCge") or f"{r.get('codigoOrgao')}_{r.get('numeroContrato')}"
                linhas.append(
                    (
                        f"{FONTE_CONTRATOS}_{ident}",
                        uf,
                        str(r.get("codigoOrgao") or "") or None,
                        nome_orgao or "Governo do Estado",
                        pid,
                        r.get("numeroContrato"),
                        "emergencial" if (r.get("emergencial") or "").upper() == "SIM" else None,
                        objeto or None,
                        doc,
                        tipo_doc,
                        mascarado,
                        (r.get("contratado") or "").strip() or None,
                        _dec(r.get("valorTotal")) or _dec(r.get("valorOriginal")),
                        assinatura,
                        _data(r.get("dataInicioVigencia")),
                        _data(r.get("dataTerminoVigencia")),
                        (assinatura.year if assinatura else ano),
                        None,
                        r.get("urlContrato"),
                        FONTE_CONTRATOS,
                        reg.coleta_id,
                        reg.url_origem,
                        coletado_em,
                    )
                )
            linhas = _ids_unicos(linhas)
            _substituir(
                con,
                "contratacao",
                "fonte_id = ? AND uf = ? AND url_origem = ?",
                [FONTE_CONTRATOS, uf, reg.url_origem],
                COLUNAS_CONTRATACAO,
                linhas,
            )
            reg.qtd_linhas = len(linhas)
            total += len(linhas)
    return {"contratos": total, "contratos_ligados_a_secretario": ligados}


# ------------------------------------------------------------------ emendas


def cnpjs_no_texto(texto: str | None) -> list[str]:
    saida = []
    for m in _CNPJ_TEXTO.findall(texto or ""):
        c = normalizar_cnpj(m)
        if c and c not in saida:
            saida.append(c)
    return saida


def _autor(con, uf: str, nome: str | None, cache: dict) -> str | None:
    if nome not in cache:
        cache[nome] = encontrar_politico(
            con, uf, CARGOS_ALPB, nome_civil=nome, nome_parlamentar=nome
        ) or encontrar_aproximado(con, uf, CARGOS_ALPB, nome)
    return cache[nome]


def coletar_emendas(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    anos: tuple[int, ...] | None = None,
    hoje: date | None = None,
) -> dict[str, int]:
    hoje = hoje or date.today()
    anos = anos or tuple(range(ANO_INICIAL, hoje.year + 1))
    coletado_em = datetime.now(UTC).replace(tzinfo=None)
    cache: dict = {}
    resumo: Counter[str] = Counter()
    for ano in anos:
        reaproveitar = ano < hoje.year - 1
        with registrar_coleta(con, FONTE_EMENDAS, f"execucao ano={ano}") as reg:
            execucao = _obter(
                cfg,
                con,
                http,
                reg,
                FONTE_EMENDAS,
                "/execucao_emendas",
                {"ano": ano},
                f"execucao ano={ano}",
                f"execucao_emendas_{ano}.json.gz",
                reaproveitar,
            )
            reg.qtd_linhas = len(execucao)
        valores: dict[str, dict] = defaultdict(lambda: Counter())
        info: dict[str, dict] = {}
        for r in execucao:
            num = (r.get("emenda") or "").strip()
            for campo in ("valorEmpenhado", "valorLiquidado", "valorPago"):
                valores[num][campo] += _dec(r.get(campo)) or Decimal(0)
            info.setdefault(num, r)
        with registrar_coleta(con, FONTE_EMENDAS, f"listagem ano={ano}") as reg:
            listagem = _obter(
                cfg,
                con,
                http,
                reg,
                FONTE_EMENDAS,
                "/listagem_emendas",
                {"ano": ano},
                f"listagem ano={ano}",
                f"listagem_emendas_{ano}.json.gz",
                reaproveitar,
            )
            emendas, favorecidos = [], []
            for r in listagem:
                num = (r.get("emenda") or "").strip()
                if not num:
                    continue
                autor_nome = (r.get("nomeDeputado") or "").strip()
                pid = _autor(con, uf, autor_nome, cache)
                resumo["autor_ligado" if pid else "autor_sem_ligacao"] += 1
                exe = info.get(num, {})
                v = valores.get(num)
                emenda_id = f"pb_{ano}_{num}"
                objeto = r.get("retificacaoObjeto") or r.get("objeto")
                emendas.append(
                    {
                        "emenda_id": emenda_id,
                        "uf": uf,
                        "autor_pessoa_id": pid,
                        "autor_nome": autor_nome or "não informado",
                        "ano": ano,
                        "numero": num,
                        "tipo": r.get("tipo"),
                        "funcao": exe.get("funcao"),
                        "subfuncao": exe.get("subfuncao"),
                        "localidade": r.get("secretaria"),
                        "uf_aplicacao": uf,
                        "valor_empenhado": v["valorEmpenhado"] if v else None,
                        "valor_liquidado": v["valorLiquidado"] if v else None,
                        "valor_pago": v["valorPago"] if v else None,
                        "objeto": objeto,
                        "valor_indicado": _dec(r.get("valor")),
                        "fonte_id": FONTE_EMENDAS,
                        "coleta_id": reg.coleta_id,
                        "url_origem": reg.url_origem,
                        "coletado_em": coletado_em,
                    }
                )
                cnpjs = cnpjs_no_texto(f"{objeto or ''} {r.get('beneficiarioFinal') or ''}")
                for c in cnpjs[:1]:  # o primeiro CNPJ citado é o beneficiário
                    favorecidos.append(
                        (
                            emenda_id,
                            c,
                            "cnpj",
                            (r.get("beneficiarioFinal") or "").strip() or None,
                            None,
                            uf,
                            _dec(r.get("valor")),
                            f"{ano}{(_data(r.get('dataEnvio')) or date(ano, 1, 1)).month:02d}",
                            FONTE_EMENDAS,
                            reg.coleta_id,
                            reg.url_origem,
                            coletado_em,
                        )
                    )
            # mesma emenda listada duas vezes (prioridades diferentes): fica a última
            emendas = list({e["emenda_id"]: e for e in emendas}.values())
            colunas = list(emendas[0]) if emendas else []
            con.execute("BEGIN")
            try:
                con.execute(
                    "DELETE FROM emenda_favorecido WHERE fonte_id = ? AND emenda_id LIKE ?",
                    [FONTE_EMENDAS, f"pb_{ano}_%"],
                )
                con.execute(
                    "DELETE FROM emenda WHERE fonte_id = ? AND uf = ? AND ano = ?",
                    [FONTE_EMENDAS, uf, ano],
                )
                if emendas:
                    con.executemany(
                        f"INSERT INTO emenda ({', '.join(colunas)}) "
                        f"VALUES ({', '.join('?' * len(colunas))})",
                        [tuple(e[c] for c in colunas) for e in emendas],
                    )
                if favorecidos:
                    con.executemany(
                        f"INSERT INTO emenda_favorecido VALUES ({', '.join('?' * 12)})",
                        list({(f[0], f[1]): f for f in favorecidos}.values()),
                    )
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
            reg.qtd_linhas = len(emendas)
            resumo[f"emendas_{ano}"] = len(emendas)
            resumo["favorecidos_com_cnpj"] += len(favorecidos)
    return dict(resumo)


# ------------------------------------------------------------------ VIAP 2021 (empenhos)


_MESES = {
    m: i
    for i, m in enumerate(
        [
            "JANEIRO",
            "FEVEREIRO",
            "MARCO",
            "ABRIL",
            "MAIO",
            "JUNHO",
            "JULHO",
            "AGOSTO",
            "SETEMBRO",
            "OUTUBRO",
            "NOVEMBRO",
            "DEZEMBRO",
        ],
        start=1,
    )
}


def _eh_viap(r: dict) -> bool:
    """Verba indenizatória de apoio parlamentar (a Assembleia também paga verba indenizatória
    militar, que não é de deputado)."""
    texto = normalizar_nome(r.get("descricaoEmpenho")) or ""
    return "INDENIZ" in texto and "APOIO" in texto and "PARLAMENTAR" in texto


def _mes_referencia(r: dict, padrao: int) -> int:
    """Mês citado no histórico ("... Maio de 2021."); o empenho às vezes sai no mês seguinte."""
    texto = normalizar_nome(r.get("descricaoEmpenho")) or ""
    for nome, numero in _MESES.items():
        if f"{nome} DE 2021" in texto:
            return numero
    return padrao


def coletar_viap_2021(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    hoje: date | None = None,
) -> dict[str, int]:
    """Totais mensais da VIAP de 2021 por deputado (empenhos da Assembleia no Estado)."""
    hoje = hoje or date.today()
    coletado_em = datetime.now(UTC).replace(tzinfo=None)
    cache: dict = {}
    sem_deputado = 0
    todas: list[tuple] = []
    for ano, mes in _meses(date(2021, 1, 1), date(2021, 12, 1)):
        params = {"ano": ano, "mes": mes, "tipoPoder": "LEGISLATIVO"}
        parametro = f"ano={ano} mes={mes} tipoPoder=LEGISLATIVO"
        with registrar_coleta(con, FONTE_EMPENHOS, parametro) as reg:
            itens = _obter(
                cfg,
                con,
                http,
                reg,
                FONTE_EMPENHOS,
                "",
                params,
                parametro,
                f"empenhos_legislativo_{ano}{mes:02d}.json.gz",
                reaproveitar=True,
            )
            linhas = []
            for r in itens:
                ref = _mes_referencia(r, mes)
                if "ASSEMBLEIA" not in (normalizar_nome(r.get("nomeOrgao")) or ""):
                    continue
                if not _eh_viap(r):
                    continue
                pid = _autor(con, uf, (r.get("nomeCredor") or "").strip(), cache)
                if pid is None:
                    sem_deputado += 1
                    continue
                pago, empenhado = _dec(r.get("valorPago")), _dec(r.get("valorEmpenhado"))
                valor, tipo = (pago, "pago") if pago else (empenhado, "empenhado")
                if not valor:
                    continue
                linhas.append(
                    (
                        f"{FONTE_EMPENHOS}_{ano}_{r.get('codigoOrgao')}_{r.get('numeroEmpenho')}",
                        uf,
                        pid,
                        None,
                        "verba_indenizatoria",
                        "Total mensal da verba indenizatória (VIAP) — itens de 2021 não "
                        "publicados pela ALPB",
                        _data(r.get("dataEmpenho")) or date(ano, mes, 1),
                        f"{ano}{ref:02d}",
                        ano,
                        valor,
                        tipo,
                        None,
                        None,
                        False,
                        None,
                        f"Empenho {r.get('numeroEmpenho')}",
                        None,
                        FONTE_EMPENHOS,
                        reg.coleta_id,
                        reg.url_origem,
                        coletado_em,
                    )
                )
            reg.qtd_linhas = len(linhas)
            todas.extend(linhas)
    # competência vem do histórico (pode ser de outro mês): troca o ano inteiro de uma vez
    todas = _ids_unicos(todas)
    _substituir(con, "gasto", "fonte_id = ? AND uf = ?", [FONTE_EMPENHOS, uf], COLUNAS_GASTO, todas)
    total = len(todas)
    return {"viap_2021_totais": total, "viap_2021_sem_deputado": sem_deputado}


def coletar(cfg: Config, con, http: httpx.Client, uf: str) -> dict:
    """Ordem: folha (cria secretários e cpf_meio6) → diárias e contratos (dependem dela) →
    emendas e VIAP 2021 (dependem dos deputados estaduais já ligados pela ALPB)."""
    return {
        "folha": coletar_folha(cfg, con, http, uf),
        "diarias": coletar_diarias(cfg, con, http, uf),
        "contratos": coletar_contratos(cfg, con, http, uf),
        "emendas": coletar_emendas(cfg, con, http, uf),
        "viap_2021": coletar_viap_2021(cfg, con, http, uf),
    }
