"""IBGE — lista oficial de municípios por UF (código IBGE de 7 dígitos)."""

from __future__ import annotations

import json

import duckdb
import httpx

from wimm.camadas import gravar_bruto
from wimm.config import Config
from wimm.db import registrar_coleta
from wimm.fontes import fonte
from wimm.http import requisitar
from wimm.normaliza import normalizar_nome

FONTE_ID = "ibge_municipios"


def coletar(cfg: Config, con: duckdb.DuckDBPyConnection, http: httpx.Client, uf: str) -> int:
    url = fonte(FONTE_ID)["url_base"].format(uf=uf)
    with registrar_coleta(con, FONTE_ID, f"uf={uf}") as reg:
        reg.url_origem = url
        resp = requisitar(http, "GET", url)
        reg.arquivo_bruto, reg.sha256_arquivo = gravar_bruto(
            cfg, FONTE_ID, f"municipios_{uf}.json", resp.content
        )
        municipios = json.loads(resp.content)
        if len(municipios) < 1:
            raise ValueError("IBGE devolveu lista vazia")
        linhas = [
            (str(m["id"]), m["nome"], normalizar_nome(m["nome"]), uf, FONTE_ID, reg.coleta_id)
            for m in municipios
        ]
        con.execute("DELETE FROM municipio WHERE uf = ?", [uf])
        con.executemany(
            "INSERT INTO municipio (cod_ibge, nome, nome_normalizado, uf, fonte_id, coleta_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            linhas,
        )
        reg.qtd_linhas = len(linhas)
    return len(linhas)
