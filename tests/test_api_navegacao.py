"""Navegação por esfera (federal/estadual) e por município, sobre os dados de exemplo do TSE."""

import pytest
from fastapi.testclient import TestClient
from test_tse_candidatos import _coletar, publicado  # noqa: F401 - fixture reaproveitada

from wimm.api.main import app
from wimm.db import publicar


@pytest.fixture
def cliente(cfg, http, publicado):  # noqa: F811
    con, _ = _coletar(cfg, http)
    publicar(cfg, con)
    return TestClient(app)


def test_esferas_agrupam_por_cargo(cliente):
    dados = {e["esfera"]: e for e in cliente.get("/esferas").json()}
    assert list(dados) == ["federal", "estadual", "municipal"]
    assert [c["cargo"] for c in dados["federal"]["cargos"]] == ["senador", "deputado_federal"]
    assert dados["federal"]["pessoas"] == 3  # 2 senadores + 1 deputado reeleito
    assert dados["estadual"]["cargos"] == [{"cargo": "governador", "pessoas": 1, "mandatos": 1}]
    assert dados["municipal"]["municipios"] == 2
    assert dados["municipal"]["mandatos"] == 3


def test_mandatos_da_esfera_lista_nomes(cliente):
    linhas = cliente.get("/esferas/federal/mandatos").json()
    assert [linha["cargo"] for linha in linhas] == [
        "senador",
        "senador",
        "deputado_federal",
        "deputado_federal",
    ]
    assert {linha["nome"] for linha in linhas} == {
        "Senadora Exemplo",
        "Senador Antigo",
        "Deputado Exemplo",
    }
    # rastreio da fonte e CPF só mascarado
    assert all(linha["url_origem"] and linha["fonte_id"] == "tse_candidatos" for linha in linhas)
    assert all("cpf_hash" not in linha and "titulo_hash" not in linha for linha in linhas)
    assert cliente.get("/esferas/galactica/mandatos").status_code == 404


def test_municipios_com_contagem(cliente):
    municipios = {m["nome"]: m for m in cliente.get("/municipios").json()}
    assert municipios["João Pessoa"] == {
        "cod_ibge": "2507507",
        "nome": "João Pessoa",
        "pessoas": 1,
        "mandatos": 2,
    }
    assert municipios["Campina Grande"]["pessoas"] == 1


def test_mandatos_do_municipio(cliente):
    jp = cliente.get("/municipios/2507507/mandatos").json()
    assert jp["nome"] == "João Pessoa"
    assert [(m["cargo"], m["ano_eleicao"]) for m in jp["mandatos"]] == [
        ("vereador", 2024),
        ("vereador", 2020),
    ]
    assert {m["nome"] for m in jp["mandatos"]} == {"Vereadora Conceição"}
    assert cliente.get("/municipios/0000000/mandatos").status_code == 404


def test_politicos_filtra_por_municipio_e_esfera(cliente):
    cg = cliente.get("/politicos", params={"cod_ibge": "2504009"}).json()
    assert [p["nome"] for p in cg] == ["Prefeito Suplementar"]
    estaduais = cliente.get("/politicos", params={"esfera": "estadual"}).json()
    assert [p["nome"] for p in estaduais] == ["Governador Exemplo"]
