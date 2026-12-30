"""Configuração por variáveis de ambiente.

Camadas de dados (todas dentro de ``WIMM_DATA_DIR``):

- ``bruto/<fonte_id>/<AAAA-MM-DD>/``  arquivo original, intocado (pode conter CPF completo;
  nunca é lido pela API).
- ``staging/<fonte_id>/uf=XX/ano=AAAA/``  Parquet com colunas padronizadas, sem CPF completo.
- ``trabalho/wimm.duckdb``  banco de trabalho do coletor (controle + núcleo).
- ``publicado/wimm.duckdb``  cópia publicada por troca atômica; é o que a API lê.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    data_dir: Path
    uf: str
    inicio_periodo: str  # mandatos que terminam antes disso são ignorados

    @property
    def bruto_dir(self) -> Path:
        return self.data_dir / "bruto"

    @property
    def staging_dir(self) -> Path:
        return self.data_dir / "staging"

    @property
    def db_trabalho(self) -> Path:
        return self.data_dir / "trabalho" / "wimm.duckdb"

    @property
    def db_publicado(self) -> Path:
        return self.data_dir / "publicado" / "wimm.duckdb"

    @property
    def arquivo_sal(self) -> Path:
        return Path(os.environ.get("WIMM_SAL_FILE", self.data_dir / "segredos" / "sal.txt"))


def carregar_config() -> Config:
    return Config(
        data_dir=Path(os.environ.get("WIMM_DATA_DIR", "data")).resolve(),
        uf=os.environ.get("WIMM_UF", "PB").upper(),
        inicio_periodo=os.environ.get("WIMM_INICIO_PERIODO", "2021-01-01"),
    )


def obter_sal(cfg: Config) -> str:
    """Sal local usado nos hashes de CPF/título. Gerado na primeira execução e nunca versionado.

    Trocar o sal muda todos os hashes e ids de pessoa: só faça isso recriando o banco.
    """
    if env := os.environ.get("WIMM_SAL"):
        return env
    caminho = cfg.arquivo_sal
    if caminho.exists():
        return caminho.read_text().strip()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    sal = secrets.token_hex(32)
    caminho.write_text(sal + "\n")
    caminho.chmod(0o600)
    return sal
