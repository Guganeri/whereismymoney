"""API somente leitura sobre o banco publicado.

Abre uma conexão ``read_only`` por requisição sobre ``publicado/wimm.duckdb``; como o coletor
publica por troca atômica de arquivo, a API sempre vê uma versão completa.

Nunca expõe ``cpf_hash``/``titulo_hash``; o CPF só aparece mascarado.
"""

from __future__ import annotations

from collections.abc import Iterator

import duckdb
from fastapi import Depends, FastAPI, HTTPException, Query

from wimm import __version__
from wimm.config import carregar_config

app = FastAPI(title="Where is my money — API", version=__version__)


def conexao() -> Iterator[duckdb.DuckDBPyConnection]:
    caminho = carregar_config().db_publicado
    if not caminho.exists():
        raise HTTPException(503, "banco ainda não publicado: rode `wimm init` e a coleta")
    con = duckdb.connect(str(caminho), read_only=True)
    try:
        yield con
    finally:
        con.close()


def _linhas(cur: duckdb.DuckDBPyConnection) -> list[dict]:
    colunas = [d[0] for d in cur.description]
    return [dict(zip(colunas, linha, strict=True)) for linha in cur.fetchall()]


@app.get("/saude")
def saude() -> dict:
    caminho = carregar_config().db_publicado
    return {"status": "ok", "versao": __version__, "banco_publicado": caminho.exists()}


@app.get("/fontes")
def fontes(con=Depends(conexao)) -> list[dict]:
    return _linhas(
        con.execute(
            """SELECT f.fonte_id, f.nome, f.orgao_responsavel, f.url_pagina, f.observacoes_lacunas,
                      max(c.terminado_em) FILTER (WHERE c.status IN ('ok','sem_mudanca'))
                          AS ultima_coleta_ok,
                      arg_max(c.status, c.coleta_id) AS status_ultima_coleta
               FROM fonte f LEFT JOIN coleta c USING (fonte_id)
               GROUP BY ALL ORDER BY f.fonte_id"""
        )
    )


UF = Query("PB", min_length=2, max_length=2)
ESFERAS = ("federal", "estadual", "municipal")
# ordem de exibição dos cargos dentro de cada agrupamento
ORDEM_CARGO = (
    "senador",
    "suplente_senador",
    "deputado_federal",
    "governador",
    "vice_governador",
    "deputado_estadual",
    "deputado_distrital",
    "prefeito",
    "vice_prefeito",
    "vereador",
)


@app.get("/politicos")
def politicos(
    uf: str = UF,
    cargo: str | None = None,
    esfera: str | None = None,
    cod_ibge: str | None = None,
    limite: int = Query(100, ge=1, le=5000),
    pagina: int = Query(1, ge=1),
    con=Depends(conexao),
) -> list[dict]:
    """Uma linha por pessoa, com a lista de mandatos (filtros opcionais)."""
    return _linhas(
        con.execute(
            """SELECT p.pessoa_id, p.nome, pol.nome_urna, pol.partido_atual, p.cpf_mascarado,
                      list({'cargo': m.cargo, 'esfera': m.esfera, 'municipio': m.nome_municipio,
                            'cod_ibge_municipio': m.cod_ibge_municipio, 'inicio': m.inicio,
                            'fim': m.fim, 'ano_eleicao': m.ano_eleicao,
                            'fonte_id': m.fonte_id, 'url_origem': m.url_origem,
                            'coletado_em': m.coletado_em} ORDER BY m.inicio) AS mandatos
               FROM pessoa p
               JOIN politico pol USING (pessoa_id)
               JOIN mandato m USING (pessoa_id)
               WHERE m.uf = ? AND (? IS NULL OR m.cargo = ?) AND (? IS NULL OR m.esfera = ?)
                 AND (? IS NULL OR m.cod_ibge_municipio = ?)
               GROUP BY p.pessoa_id, p.nome, p.nome_normalizado, pol.nome_urna,
                        pol.partido_atual, p.cpf_mascarado
               ORDER BY p.nome_normalizado
               LIMIT ? OFFSET ?""",
            [
                uf.upper(),
                cargo,
                cargo,
                esfera,
                esfera,
                cod_ibge,
                cod_ibge,
                limite,
                (pagina - 1) * limite,
            ],
        )
    )


def _mandatos(con, uf: str, esfera: str | None = None, cod_ibge: str | None = None) -> list[dict]:
    """Uma linha por mandato, já ordenada por cargo, eleição mais recente e nome."""
    ordem = ", ".join(f"'{c}'" for c in ORDEM_CARGO)
    return _linhas(
        con.execute(
            f"""SELECT m.mandato_id, m.cargo, m.esfera, m.ano_eleicao, m.inicio, m.fim,
                       m.partido_eleicao, m.situacao_eleicao, m.observacao,
                       m.nome_municipio, m.cod_ibge_municipio,
                       m.fonte_id, m.url_origem, m.coletado_em,
                       p.pessoa_id, p.nome, pol.nome_urna, p.cpf_mascarado
                FROM mandato m
                JOIN pessoa p USING (pessoa_id)
                JOIN politico pol USING (pessoa_id)
                WHERE m.uf = ? AND (? IS NULL OR m.esfera = ?)
                  AND (? IS NULL OR m.cod_ibge_municipio = ?)
                ORDER BY coalesce(list_position([{ordem}], m.cargo), 99),
                         m.ano_eleicao DESC, p.nome_normalizado""",
            [uf.upper(), esfera, esfera, cod_ibge, cod_ibge],
        )
    )


@app.get("/esferas")
def esferas(uf: str = UF, con=Depends(conexao)) -> list[dict]:
    """Agrupamentos Federal / Estadual / Municipal com contagem por cargo."""
    linhas = _linhas(
        con.execute(
            """SELECT esfera, cargo, count(DISTINCT pessoa_id) AS pessoas, count(*) AS mandatos,
                      count(DISTINCT cod_ibge_municipio) AS municipios
               FROM mandato WHERE uf = ? GROUP BY esfera, cargo""",
            [uf.upper()],
        )
    )
    saida = []
    for esfera in ESFERAS:
        cargos = sorted(
            (linha for linha in linhas if linha["esfera"] == esfera),
            key=lambda linha: (
                ORDEM_CARGO.index(linha["cargo"]) if linha["cargo"] in ORDEM_CARGO else 99
            ),
        )
        total = con.execute(
            "SELECT count(DISTINCT pessoa_id), count(*), count(DISTINCT cod_ibge_municipio) "
            "FROM mandato WHERE uf = ? AND esfera = ?",
            [uf.upper(), esfera],
        ).fetchone()
        saida.append(
            {
                "esfera": esfera,
                "pessoas": total[0],
                "mandatos": total[1],
                "municipios": total[2],
                "cargos": [{k: c[k] for k in ("cargo", "pessoas", "mandatos")} for c in cargos],
            }
        )
    return saida


@app.get("/esferas/{esfera}/mandatos")
def mandatos_da_esfera(esfera: str, uf: str = UF, con=Depends(conexao)) -> list[dict]:
    """Todos os mandatos de uma esfera (para municipal, prefira /municipios/{cod}/mandatos)."""
    if esfera not in ESFERAS:
        raise HTTPException(404, f"esfera desconhecida: {esfera}")
    return _mandatos(con, uf, esfera=esfera)


@app.get("/municipios")
def municipios(uf: str = UF, con=Depends(conexao)) -> list[dict]:
    """Municípios da UF com quantos políticos municipais (prefeito, vice, vereadores) há em cada."""
    return _linhas(
        con.execute(
            """SELECT mu.cod_ibge, mu.nome,
                      count(DISTINCT m.pessoa_id) AS pessoas, count(m.mandato_id) AS mandatos
               FROM municipio mu
               LEFT JOIN mandato m
                 ON m.cod_ibge_municipio = mu.cod_ibge AND m.esfera = 'municipal'
               WHERE mu.uf = ?
               GROUP BY mu.cod_ibge, mu.nome, mu.nome_normalizado
               ORDER BY mu.nome_normalizado""",
            [uf.upper()],
        )
    )


@app.get("/municipios/{cod_ibge}/mandatos")
def mandatos_do_municipio(cod_ibge: str, con=Depends(conexao)) -> dict:
    """Prefeito, vice e vereadores registrados no município (todas as eleições no período)."""
    linha = con.execute(
        "SELECT cod_ibge, nome, uf FROM municipio WHERE cod_ibge = ?", [cod_ibge]
    ).fetchone()
    if linha is None:
        raise HTTPException(404, f"município não encontrado: {cod_ibge}")
    return {
        "cod_ibge": linha[0],
        "nome": linha[1],
        "uf": linha[2],
        "mandatos": _mandatos(con, linha[2], esfera="municipal", cod_ibge=cod_ibge),
    }


@app.get("/resumo")
def resumo(uf: str = Query("PB", min_length=2, max_length=2), con=Depends(conexao)) -> dict:
    por_cargo = _linhas(
        con.execute(
            "SELECT cargo, count(DISTINCT pessoa_id) AS pessoas, count(*) AS mandatos "
            "FROM mandato WHERE uf = ? GROUP BY cargo ORDER BY mandatos DESC",
            [uf.upper()],
        )
    )
    return {"uf": uf.upper(), "por_cargo": por_cargo}
