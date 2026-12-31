"""Peças comuns da API: conexão somente leitura com o banco publicado e conversão de linhas."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal

import duckdb
from fastapi import HTTPException, Query

from wimm.config import carregar_config


def conexao() -> Iterator[duckdb.DuckDBPyConnection]:
    caminho = carregar_config().db_publicado
    if not caminho.exists():
        raise HTTPException(503, "banco ainda não publicado: rode `wimm init` e a coleta")
    con = duckdb.connect(str(caminho), read_only=True)
    try:
        yield con
    finally:
        con.close()


def _json(valor):
    """Valores monetários (DECIMAL) viram número no JSON, inclusive dentro de listas/structs."""
    if isinstance(valor, Decimal):
        return float(valor)
    if isinstance(valor, list):
        return [_json(v) for v in valor]
    if isinstance(valor, dict):
        return {k: _json(v) for k, v in valor.items()}
    return valor


def linhas(cur: duckdb.DuckDBPyConnection) -> list[dict]:
    colunas = [d[0] for d in cur.description]
    return [{c: _json(v) for c, v in zip(colunas, linha, strict=True)} for linha in cur.fetchall()]


UF = Query("PB", min_length=2, max_length=2)
