"""Seção "Gastos por político": totais, categorias, fornecedores, documentos e emendas.

Todo número volta acompanhado de ``fonte_id``, URL de origem e data de coleta. Documentos de
fornecedor pessoa física já estão mascarados no banco (``***.999.999-**``).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from wimm.api.comum import UF, conexao, linhas
from wimm.normaliza import formatar_cnpj

router = APIRouter(prefix="/gastos", tags=["gastos"])
ESFERA = Query("federal", pattern="^(federal|estadual|municipal)$")

# fontes cujas lacunas conhecidas valem para todo político do cargo, mesmo antes de haver dados
FONTES_POR_CARGO = {
    "deputado_federal": ["camara_ceap", "camara_funcionarios", "cgu_emendas"],
    "senador": ["senado_ceaps", "senado_servidores", "cgu_emendas"],
    "suplente_senador": ["senado_ceaps", "senado_servidores"],
    "deputado_estadual": ["alpb_viap", "pb_empenhos", "alpb_folha", "pb_emendas"],
    "governador": ["pb_folha", "pb_diarias"],
    "vice_governador": ["pb_folha", "pb_diarias"],
    "secretario_estadual": ["pb_folha", "pb_diarias", "pb_contratos"],
}


def _lacunas(con, fontes: set[str]) -> list[dict]:
    if not fontes:
        return []
    return linhas(
        con.execute(
            """SELECT fonte_id, nome, orgao_responsavel, url_pagina,
                      observacoes_lacunas AS lacuna
               FROM fonte WHERE list_contains(?, fonte_id) AND observacoes_lacunas IS NOT NULL
               ORDER BY fonte_id""",
            [sorted(fontes)],
        )
    )


@router.get("/lacunas")
def lacunas(esfera: str = ESFERA, con=Depends(conexao)) -> list[dict]:
    """Lacunas conhecidas das fontes usadas pelos políticos da esfera (exibidas no site)."""
    cargos = {
        "federal": ["deputado_federal", "senador", "suplente_senador"],
        "estadual": ["deputado_estadual", "governador", "vice_governador", "secretario_estadual"],
        "municipal": [],
    }[esfera]
    return _lacunas(con, {f for c in cargos for f in FONTES_POR_CARGO.get(c, [])})


def _doc_exibicao(
    registros: list[dict], campo: str = "fornecedor_doc", tipo: str = "fornecedor_tipo_doc"
):
    for r in registros:
        if r.get(tipo) == "cnpj" and r.get(campo):
            r[campo] = formatar_cnpj(r[campo]) or r[campo]
    return registros


@router.get("/politicos")
def politicos(uf: str = UF, esfera: str = ESFERA, con=Depends(conexao)) -> list[dict]:
    """Todos os políticos da esfera na UF, com total de gastos por ano, emendas e indícios.

    Suplentes de senador só entram se exerceram o mandato (o Senado registra o exercício)."""
    uf = uf.upper()
    return linhas(
        con.execute(
            """WITH alvo AS (
                   SELECT pessoa_id, list(DISTINCT cargo ORDER BY cargo) AS cargos,
                          min(inicio) AS inicio, max(fim) AS fim
                   FROM mandato WHERE uf = $uf AND esfera = $esfera GROUP BY pessoa_id
                   -- suplente que nunca assumiu não exerceu mandato: fica fora da lista
                   HAVING bool_or(cargo <> 'suplente_senador')),
               por_ano AS (
                   SELECT politico_pessoa_id AS pessoa_id, ano, sum(valor) AS valor, count(*) AS n
                   FROM gasto WHERE uf = $uf GROUP BY ALL),
               g AS (
                   SELECT pessoa_id, sum(valor) AS total_gastos, sum(n) AS documentos,
                          list({'ano': ano, 'valor': valor, 'documentos': n} ORDER BY ano) AS por_ano
                   FROM por_ano GROUP BY pessoa_id),
               gf AS (
                   SELECT politico_pessoa_id AS pessoa_id, list(DISTINCT fonte_id) AS fontes,
                          max(coletado_em) AS coletado_em
                   FROM gasto WHERE uf = $uf GROUP BY 1),
               e AS (
                   SELECT autor_pessoa_id AS pessoa_id, count(*) AS emendas,
                          sum(valor_empenhado) AS emendas_empenhado, sum(valor_pago) AS emendas_pago
                   FROM emenda WHERE uf = $uf AND autor_pessoa_id IS NOT NULL GROUP BY 1),
               c AS (
                   SELECT politico_pessoa_id AS pessoa_id, count(*) AS contratos,
                          sum(valor) AS contratos_valor
                   FROM contratacao WHERE uf = $uf AND politico_pessoa_id IS NOT NULL
                   GROUP BY 1),
               i AS (
                   SELECT politico_pessoa_id AS pessoa_id,
                          count(*) FILTER (WHERE nivel = 'alto') AS alto,
                          count(*) FILTER (WHERE nivel = 'medio') AS medio,
                          count(*) FILTER (WHERE nivel = 'baixo') AS baixo,
                          count(*) FILTER (WHERE nivel = 'sinal') AS sinal
                   FROM indicio WHERE uf = $uf GROUP BY 1)
               SELECT p.pessoa_id, p.nome, pol.nome_urna, pol.partido_atual, a.cargos,
                      a.inicio, a.fim, coalesce(g.total_gastos, 0) AS total_gastos,
                      coalesce(g.documentos, 0) AS documentos, coalesce(g.por_ano, []) AS por_ano,
                      coalesce(gf.fontes, []) AS fontes, gf.coletado_em,
                      coalesce(e.emendas, 0) AS emendas, e.emendas_empenhado, e.emendas_pago,
                      coalesce(c.contratos, 0) AS contratos, c.contratos_valor,
                      {'alto': coalesce(i.alto, 0), 'medio': coalesce(i.medio, 0),
                       'baixo': coalesce(i.baixo, 0), 'sinal': coalesce(i.sinal, 0)} AS indicios
               FROM alvo a
               JOIN pessoa p USING (pessoa_id)
               JOIN politico pol USING (pessoa_id)
               LEFT JOIN g USING (pessoa_id)
               LEFT JOIN gf USING (pessoa_id)
               LEFT JOIN e USING (pessoa_id)
               LEFT JOIN c USING (pessoa_id)
               LEFT JOIN i USING (pessoa_id)
               ORDER BY coalesce(pol.nome_urna, p.nome_normalizado)""",
            {"uf": uf, "esfera": esfera},
        )
    )


def _politico(con, pessoa_id: str) -> dict:
    cab = linhas(
        con.execute(
            """SELECT p.pessoa_id, p.nome, pol.nome_urna, pol.partido_atual, p.cpf_mascarado,
                      pol.id_camara, pol.cod_senado, pol.id_alpb
               FROM pessoa p JOIN politico pol USING (pessoa_id) WHERE p.pessoa_id = ?""",
            [pessoa_id],
        )
    )
    if not cab:
        raise HTTPException(404, f"político não encontrado: {pessoa_id}")
    return cab[0]


@router.get("/politicos/{pessoa_id}")
def detalhe(pessoa_id: str, con=Depends(conexao)) -> dict:
    """Ficha do político: mandatos, total por ano e categoria, maiores fornecedores, fontes."""
    saida = _politico(con, pessoa_id)
    saida["mandatos"] = linhas(
        con.execute(
            """SELECT mandato_id, uf, esfera, cargo, inicio, fim, ano_eleicao, partido_eleicao,
                      observacao, fonte_id, url_origem, coletado_em
               FROM mandato WHERE pessoa_id = ? ORDER BY inicio""",
            [pessoa_id],
        )
    )
    saida["por_ano_categoria"] = linhas(
        con.execute(
            """SELECT ano, tipo_gasto, categoria, sum(valor) AS valor, count(*) AS documentos,
                      list(DISTINCT fonte_id) AS fontes
               FROM gasto WHERE politico_pessoa_id = ?
               GROUP BY ano, tipo_gasto, categoria ORDER BY ano, valor DESC""",
            [pessoa_id],
        )
    )
    saida["por_ano"] = linhas(
        con.execute(
            """SELECT ano, sum(valor) AS valor, count(*) AS documentos
               FROM gasto WHERE politico_pessoa_id = ? GROUP BY ano ORDER BY ano""",
            [pessoa_id],
        )
    )
    saida["maiores_fornecedores"] = _doc_exibicao(
        linhas(
            con.execute(
                """SELECT fornecedor_doc, fornecedor_tipo_doc,
                          bool_or(fornecedor_doc_mascarado) AS fornecedor_doc_mascarado,
                          mode(fornecedor_nome) AS fornecedor_nome, sum(valor) AS valor,
                          count(*) AS documentos, min(data) AS primeira, max(data) AS ultima
                   FROM gasto WHERE politico_pessoa_id = ? AND fornecedor_doc IS NOT NULL
                   GROUP BY fornecedor_doc, fornecedor_tipo_doc
                   ORDER BY valor DESC LIMIT 20""",
                [pessoa_id],
            )
        )
    )
    saida["fontes"] = linhas(
        con.execute(
            """SELECT g.fonte_id, f.nome, f.orgao_responsavel, f.url_pagina,
                      list(DISTINCT g.url_origem ORDER BY g.url_origem) AS urls_origem,
                      max(g.coletado_em) AS coletado_em, sum(g.valor) AS valor,
                      count(*) AS documentos
               FROM gasto g JOIN fonte f USING (fonte_id)
               WHERE g.politico_pessoa_id = ? GROUP BY ALL ORDER BY g.fonte_id""",
            [pessoa_id],
        )
    )
    saida["emendas_por_ano"] = linhas(
        con.execute(
            """SELECT ano, count(*) AS emendas, sum(valor_empenhado) AS empenhado,
                      sum(valor_liquidado) AS liquidado, sum(valor_pago) AS pago,
                      any_value(url_origem) AS url_origem, max(coletado_em) AS coletado_em,
                      any_value(fonte_id) AS fonte_id
               FROM emenda WHERE autor_pessoa_id = ? GROUP BY ano ORDER BY ano""",
            [pessoa_id],
        )
    )
    saida["indicios"] = linhas(
        con.execute(
            """SELECT nivel, count(*) AS quantidade FROM indicio
               WHERE politico_pessoa_id = ? GROUP BY nivel""",
            [pessoa_id],
        )
    )
    saida["contratos_por_ano"] = linhas(
        con.execute(
            """SELECT ano, orgao_nome, count(*) AS contratos, sum(valor) AS valor,
                      any_value(fonte_id) AS fonte_id, max(coletado_em) AS coletado_em
               FROM contratacao WHERE politico_pessoa_id = ?
               GROUP BY ano, orgao_nome ORDER BY ano, valor DESC NULLS LAST""",
            [pessoa_id],
        )
    )
    usadas = {
        f
        for (f,) in con.execute(
            """SELECT fonte_id FROM gasto WHERE politico_pessoa_id = $p
               UNION SELECT fonte_id FROM contratacao WHERE politico_pessoa_id = $p
               UNION SELECT fonte_id FROM emenda WHERE autor_pessoa_id = $p
               UNION SELECT fonte_id FROM vinculo_funcional WHERE politico_pessoa_id = $p
               UNION SELECT fonte_id FROM mandato WHERE pessoa_id = $p""",
            {"p": pessoa_id},
        ).fetchall()
    }
    for m in saida["mandatos"]:
        usadas.update(FONTES_POR_CARGO.get(m["cargo"], []))
    saida["lacunas"] = _lacunas(con, usadas)
    return saida


@router.get("/politicos/{pessoa_id}/contratos")
def contratos(
    pessoa_id: str,
    ano: int | None = None,
    limite: int = Query(50, ge=1, le=500),
    pagina: int = Query(1, ge=1),
    con=Depends(conexao),
) -> dict:
    """Contratos assinados pelo órgão enquanto o político o chefiava (secretários de Estado)."""
    _politico(con, pessoa_id)
    filtro = "politico_pessoa_id = $p AND ($ano IS NULL OR ano = $ano)"
    params = {"p": pessoa_id, "ano": ano}
    total = con.execute(
        f"SELECT count(*), coalesce(sum(valor), 0) FROM contratacao WHERE {filtro}", params
    ).fetchone()
    itens = linhas(
        con.execute(
            f"""SELECT contratacao_id, ano, data, orgao_nome, numero, modalidade, objeto,
                       fornecedor_doc, fornecedor_tipo_doc, fornecedor_doc_mascarado,
                       fornecedor_nome, valor, inicio_vigencia, fim_vigencia, url_documento,
                       fonte_id, url_origem, coletado_em
                FROM contratacao WHERE {filtro}
                ORDER BY valor DESC NULLS LAST, contratacao_id
                LIMIT $limite OFFSET $offset""",
            {**params, "limite": limite, "offset": (pagina - 1) * limite},
        )
    )
    return {
        "total": total[0],
        "valor_total": float(total[1]),
        "pagina": pagina,
        "itens": _doc_exibicao(itens),
    }


@router.get("/politicos/{pessoa_id}/documentos")
def documentos(
    pessoa_id: str,
    ano: int | None = None,
    categoria: str | None = None,
    fornecedor: str | None = Query(None, description="CNPJ (só dígitos) ou documento mascarado"),
    limite: int = Query(50, ge=1, le=500),
    pagina: int = Query(1, ge=1),
    con=Depends(conexao),
) -> dict:
    """Documentos (notas/recibos) um a um, com link do comprovante e do arquivo de origem."""
    _politico(con, pessoa_id)
    filtro = """politico_pessoa_id = $p AND ($ano IS NULL OR ano = $ano)
                AND ($cat IS NULL OR categoria = $cat)
                AND ($forn IS NULL OR fornecedor_doc = $forn)"""
    params = {
        "p": pessoa_id,
        "ano": ano,
        "cat": categoria,
        "forn": "".join(c for c in fornecedor if c.isdigit())
        if fornecedor and "*" not in fornecedor
        else fornecedor,
    }
    total = con.execute(
        f"SELECT count(*), coalesce(sum(valor), 0) FROM gasto WHERE {filtro}", params
    ).fetchone()
    itens = linhas(
        con.execute(
            f"""SELECT gasto_id, data, competencia, ano, tipo_gasto, categoria, valor, valor_tipo,
                       fornecedor_doc, fornecedor_tipo_doc, fornecedor_doc_mascarado,
                       fornecedor_nome, documento, url_documento, fonte_id, url_origem, coletado_em
                FROM gasto WHERE {filtro}
                ORDER BY data DESC NULLS LAST, gasto_id
                LIMIT $limite OFFSET $offset""",
            {**params, "limite": limite, "offset": (pagina - 1) * limite},
        )
    )
    return {
        "total": total[0],
        "valor_total": float(total[1]),
        "pagina": pagina,
        "itens": _doc_exibicao(itens),
    }


@router.get("/politicos/{pessoa_id}/emendas")
def emendas(pessoa_id: str, ano: int | None = None, con=Depends(conexao)) -> list[dict]:
    """Emendas de autoria do político, com os maiores favorecidos de cada uma."""
    _politico(con, pessoa_id)
    itens = linhas(
        con.execute(
            """SELECT e.emenda_id, e.ano, e.numero, e.tipo, e.funcao, e.subfuncao, e.localidade,
                      e.uf_aplicacao, e.valor_empenhado, e.valor_liquidado, e.valor_pago,
                      e.objeto, e.valor_indicado, e.fonte_id, e.url_origem, e.coletado_em,
                      list({'doc': f.favorecido_doc, 'tipo_doc': f.favorecido_tipo_doc,
                            'nome': f.favorecido_nome, 'municipio': f.municipio,
                            'uf': f.uf_favorecido, 'valor': f.valor}
                           ORDER BY f.valor DESC) FILTER (WHERE f.emenda_id IS NOT NULL)
                          AS favorecidos
               FROM emenda e
               LEFT JOIN (
                   SELECT emenda_id, favorecido_doc, favorecido_tipo_doc,
                          any_value(favorecido_nome) AS favorecido_nome,
                          any_value(municipio) AS municipio,
                          any_value(uf_favorecido) AS uf_favorecido, sum(valor) AS valor
                   FROM emenda_favorecido GROUP BY emenda_id, favorecido_doc, favorecido_tipo_doc
               ) f USING (emenda_id)
               WHERE e.autor_pessoa_id = ? AND (? IS NULL OR e.ano = ?)
               GROUP BY ALL ORDER BY e.ano DESC, e.valor_pago DESC NULLS LAST""",
            [pessoa_id, ano, ano],
        )
    )
    for e in itens:
        favs = (e["favorecidos"] or [])[:10]
        for f in favs:
            if f["tipo_doc"] == "cnpj" and f["doc"]:
                f["doc"] = formatar_cnpj(f["doc"]) or f["doc"]
        e["favorecidos"] = favs
    return itens
