"""Banco DuckDB: criação do esquema, catálogo de fontes, registro de coleta e publicação."""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import duckdb

from wimm.config import Config
from wimm.fontes import FONTES


def arquivos_sql() -> list[str]:
    pasta = resources.files("wimm") / "sql"
    nomes = sorted(p.name for p in pasta.iterdir() if p.name.endswith(".sql"))
    return [(pasta / n).read_text(encoding="utf-8") for n in nomes]


def criar_esquema(con: duckdb.DuckDBPyConnection) -> None:
    for sql in arquivos_sql():
        con.execute(sql)
    sincronizar_fontes(con)


def sincronizar_fontes(con: duckdb.DuckDBPyConnection) -> None:
    colunas = [
        "fonte_id",
        "nome",
        "orgao_responsavel",
        "uf",
        "url_base",
        "url_pagina",
        "tipo_acesso",
        "licenca",
        "frequencia",
        "observacoes_lacunas",
    ]
    lista = ", ".join(colunas)
    marcadores = ", ".join("?" for _ in colunas)
    atualiza = ", ".join(f"{c} = excluded.{c}" for c in colunas[1:])
    for f in FONTES:
        con.execute(
            f"INSERT INTO fonte ({lista}) VALUES ({marcadores}) "
            f"ON CONFLICT (fonte_id) DO UPDATE SET {atualiza}, atualizado_em = now()",
            [f.get(c) for c in colunas],
        )


def conectar(cfg: Config) -> duckdb.DuckDBPyConnection:
    """Abre o banco de trabalho do coletor (leitura e escrita) com o esquema garantido."""
    cfg.db_trabalho.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(cfg.db_trabalho))
    criar_esquema(con)
    return con


def publicar(cfg: Config, con: duckdb.DuckDBPyConnection | None = None) -> Path:
    """Copia o banco de trabalho para ``publicado/`` com troca atômica (a API nunca vê meio-arquivo)."""
    if con is not None:
        con.execute("CHECKPOINT")
    destino = cfg.db_publicado
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.with_suffix(".duckdb.novo")
    if con is not None:
        con.close()
    shutil.copyfile(cfg.db_trabalho, temporario)
    os.replace(temporario, destino)
    return destino


@dataclass
class RegistroColeta:
    coleta_id: int
    fonte_id: str
    qtd_linhas: int | None = None
    url_origem: str | None = None
    versao_remota: str | None = None
    arquivo_bruto: str | None = None
    sha256_arquivo: str | None = None
    status_final: str = "ok"
    extras: dict = field(default_factory=dict)


@contextmanager
def registrar_coleta(
    con: duckdb.DuckDBPyConnection, fonte_id: str, parametro: str | None = None
) -> Iterator[RegistroColeta]:
    """Cria a linha em ``coleta`` e a fecha com ``ok``/``sem_mudanca``/``erro`` ao sair."""
    coleta_id = con.execute(
        "INSERT INTO coleta (fonte_id, parametro, status) VALUES (?, ?, 'em_andamento') "
        "RETURNING coleta_id",
        [fonte_id, parametro],
    ).fetchone()[0]
    reg = RegistroColeta(coleta_id=coleta_id, fonte_id=fonte_id)
    try:
        yield reg
    except BaseException as exc:
        _fechar(con, reg, "erro", f"{type(exc).__name__}: {exc}"[:2000])
        raise
    _fechar(con, reg, reg.status_final, None)


def _fechar(con, reg: RegistroColeta, status: str, erro: str | None) -> None:
    con.execute(
        """UPDATE coleta SET terminado_em = current_timestamp, status = ?, qtd_linhas = ?,
               url_origem = ?, versao_remota = ?, arquivo_bruto = ?, sha256_arquivo = ?, erro = ?
           WHERE coleta_id = ?""",
        [
            status,
            reg.qtd_linhas,
            reg.url_origem,
            reg.versao_remota,
            reg.arquivo_bruto,
            reg.sha256_arquivo,
            erro,
            reg.coleta_id,
        ],
    )


def ultima_coleta_ok(con, fonte_id: str, parametro: str) -> tuple | None:
    """Última coleta bem-sucedida da fonte/parâmetro: (coleta_id, versao_remota, arquivo_bruto)."""
    return con.execute(
        """SELECT coleta_id, versao_remota, arquivo_bruto FROM coleta
           WHERE fonte_id = ? AND parametro = ? AND status IN ('ok', 'sem_mudanca')
             AND arquivo_bruto IS NOT NULL
           ORDER BY coleta_id DESC LIMIT 1""",
        [fonte_id, parametro],
    ).fetchone()
