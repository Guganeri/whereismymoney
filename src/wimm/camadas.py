"""Gravação nas camadas bruto e staging."""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

import polars as pl

from wimm.config import Config


def gravar_bruto(cfg: Config, fonte_id: str, nome_arquivo: str, conteudo: bytes) -> tuple[str, str]:
    """Grava o arquivo original em ``bruto/<fonte>/<AAAA-MM-DD>/``. Devolve (caminho relativo, sha256)."""
    pasta = cfg.bruto_dir / fonte_id / date.today().isoformat()
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / nome_arquivo
    caminho.write_bytes(conteudo)
    return str(caminho.relative_to(cfg.data_dir)), hashlib.sha256(conteudo).hexdigest()


def caminho_staging(cfg: Config, fonte_id: str, uf: str, ano: int | None, nome: str) -> Path:
    pasta = cfg.staging_dir / fonte_id / f"uf={uf}"
    if ano is not None:
        pasta = pasta / f"ano={ano}"
    return pasta / f"{nome}.parquet"


def gravar_staging(
    cfg: Config, fonte_id: str, uf: str, ano: int | None, nome: str, df: pl.DataFrame
) -> Path:
    """Grava (substituindo) a partição ``uf=/ano=`` da fonte em Parquet."""
    destino = caminho_staging(cfg, fonte_id, uf, ano, nome)
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.with_suffix(".parquet.novo")
    df.write_parquet(temporario, compression="zstd")
    temporario.replace(destino)
    return destino


def ler_staging(cfg: Config, fonte_id: str, uf: str) -> pl.DataFrame:
    pasta = cfg.staging_dir / fonte_id / f"uf={uf}"
    arquivos = sorted(pasta.glob("**/*.parquet"))
    if not arquivos:
        return pl.DataFrame()
    return pl.concat(
        [pl.read_parquet(a, hive_partitioning=False) for a in arquivos], how="diagonal_relaxed"
    )
