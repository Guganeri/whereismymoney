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


@app.get("/politicos")
def politicos(
    uf: str = Query("PB", min_length=2, max_length=2),
    cargo: str | None = None,
    limite: int = Query(100, ge=1, le=1000),
    pagina: int = Query(1, ge=1),
    con=Depends(conexao),
) -> list[dict]:
    return _linhas(
        con.execute(
            """SELECT p.pessoa_id, p.nome, pol.nome_urna, pol.partido_atual, p.cpf_mascarado,
                      list({'cargo': m.cargo, 'municipio': m.nome_municipio,
                            'cod_ibge_municipio': m.cod_ibge_municipio, 'inicio': m.inicio,
                            'fim': m.fim, 'ano_eleicao': m.ano_eleicao,
                            'fonte_id': m.fonte_id, 'url_origem': m.url_origem,
                            'coletado_em': m.coletado_em} ORDER BY m.inicio) AS mandatos
               FROM pessoa p
               JOIN politico pol USING (pessoa_id)
               JOIN mandato m USING (pessoa_id)
               WHERE m.uf = ? AND (? IS NULL OR m.cargo = ?)
               GROUP BY p.pessoa_id, p.nome, p.nome_normalizado, pol.nome_urna,
                        pol.partido_atual, p.cpf_mascarado
               ORDER BY p.nome_normalizado
               LIMIT ? OFFSET ?""",
            [uf.upper(), cargo, cargo, limite, (pagina - 1) * limite],
        )
    )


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
