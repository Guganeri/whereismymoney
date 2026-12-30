"""Fixtures: servidor HTTP falso (httpx.MockTransport) com suporte a HEAD e Range."""

from __future__ import annotations

import io
import json
import zipfile

import httpx
import pytest

from wimm.config import Config
from wimm.normaliza import _dv_cpf

COLUNAS_TSE = [
    "DT_GERACAO",
    "HH_GERACAO",
    "ANO_ELEICAO",
    "CD_TIPO_ELEICAO",
    "NM_TIPO_ELEICAO",
    "NR_TURNO",
    "CD_ELEICAO",
    "DS_ELEICAO",
    "DT_ELEICAO",
    "TP_ABRANGENCIA",
    "SG_UF",
    "SG_UE",
    "NM_UE",
    "CD_CARGO",
    "DS_CARGO",
    "SQ_CANDIDATO",
    "NR_CANDIDATO",
    "NM_CANDIDATO",
    "NM_URNA_CANDIDATO",
    "NM_SOCIAL_CANDIDATO",
    "NR_CPF_CANDIDATO",
    "NR_CNPJ_CANDIDATO",
    "DS_EMAIL",
    "CD_SITUACAO_CANDIDATURA",
    "DS_SITUACAO_CANDIDATURA",
    "TP_AGREMIACAO",
    "NR_PARTIDO",
    "SG_PARTIDO",
    "NM_PARTIDO",
    "NR_FEDERACAO",
    "NM_FEDERACAO",
    "SG_FEDERACAO",
    "DS_COMPOSICAO_FEDERACAO",
    "SQ_COLIGACAO",
    "NM_COLIGACAO",
    "DS_COMPOSICAO_COLIGACAO",
    "SG_UF_NASCIMENTO",
    "DT_NASCIMENTO",
    "NR_TITULO_ELEITORAL_CANDIDATO",
    "CD_GENERO",
    "DS_GENERO",
    "CD_GRAU_INSTRUCAO",
    "DS_GRAU_INSTRUCAO",
    "CD_ESTADO_CIVIL",
    "DS_ESTADO_CIVIL",
    "CD_COR_RACA",
    "DS_COR_RACA",
    "CD_OCUPACAO",
    "DS_OCUPACAO",
    "CD_SIT_TOT_TURNO",
    "DS_SIT_TOT_TURNO",
]


def cpf_ficticio(base: int) -> str:
    b = f"{base:09d}"
    return b + _dv_cpf(b)


def linha_tse(**campos) -> dict:
    padrao = {c: "#NULO" for c in COLUNAS_TSE}
    padrao.update(
        NM_TIPO_ELEICAO="ELEIÇÃO ORDINÁRIA",
        NR_TURNO="1",
        SG_UF="PB",
        DT_NASCIMENTO="01/01/1970",
        SG_PARTIDO="PTX",
    )
    padrao.update({k: str(v) for k, v in campos.items()})
    return padrao


def csv_tse(linhas: list[dict]) -> bytes:
    saida = io.StringIO()
    saida.write(";".join(f'"{c}"' for c in COLUNAS_TSE) + "\n")
    for linha in linhas:
        saida.write(";".join(f'"{linha[c]}"' for c in COLUNAS_TSE) + "\n")
    return saida.getvalue().encode("latin-1")


def zip_tse(ano: int, csvs: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("leiame.pdf", b"%PDF-1.4 " + b"x" * 50_000)
        # arquivo de outra UF grande, para provar que não é baixado
        z.writestr(f"consulta_cand_{ano}_SP.csv", b"y" * 3_000_000, zipfile.ZIP_STORED)
        for nome, conteudo in csvs.items():
            z.writestr(nome, conteudo)
    return buf.getvalue()


class ServidorFalso:
    def __init__(self):
        self.arquivos: dict[str, bytes] = {}
        self.etags: dict[str, str] = {}
        self.bytes_enviados = 0
        self.requisicoes: list[tuple[str, str]] = []

    def publicar(self, url: str, conteudo: bytes, etag: str = '"v1"'):
        self.arquivos[url] = conteudo
        self.etags[url] = etag

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requisicoes.append((request.method, url))
        if url not in self.arquivos:
            return httpx.Response(404)
        dados = self.arquivos[url]
        cab = {"accept-ranges": "bytes", "etag": self.etags[url]}
        if request.method == "HEAD":
            return httpx.Response(200, headers={**cab, "content-length": str(len(dados))})
        faixa = request.headers.get("range")
        if faixa:
            ini, fim = faixa.removeprefix("bytes=").split("-")
            pedaco = dados[int(ini) : int(fim) + 1]
            self.bytes_enviados += len(pedaco)
            return httpx.Response(206, headers=cab, content=pedaco)
        self.bytes_enviados += len(dados)
        return httpx.Response(200, headers=cab, content=dados)


@pytest.fixture
def servidor() -> ServidorFalso:
    return ServidorFalso()


@pytest.fixture
def http(servidor):
    with httpx.Client(transport=httpx.MockTransport(servidor), follow_redirects=True) as c:
        yield c


@pytest.fixture
def cfg(tmp_path, monkeypatch) -> Config:
    monkeypatch.setenv("WIMM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("WIMM_SAL", "sal-de-teste")
    return Config(data_dir=tmp_path / "data", uf="PB", inicio_periodo="2021-01-01")


def municipios_ibge() -> bytes:
    return json.dumps(
        [{"id": 2507507, "nome": "João Pessoa"}, {"id": 2504009, "nome": "Campina Grande"}]
    ).encode()
