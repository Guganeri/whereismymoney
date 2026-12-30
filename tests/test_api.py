from fastapi.testclient import TestClient

from wimm.api.main import app


def test_saude_sem_banco(cfg):
    cliente = TestClient(app)
    assert cliente.get("/saude").json()["banco_publicado"] is False
    assert cliente.get("/politicos").status_code == 503


def test_politicos_nao_expoe_hash(cfg):
    from wimm.db import conectar, publicar

    con = conectar(cfg)
    con.execute(
        "INSERT INTO pessoa VALUES ('pes_1', 'Fulana', 'FULANA', 'h', '456789', "
        "'***.456.789-**', 't', NULL, 'tse_candidatos', 1)"
    )
    con.execute("INSERT INTO politico (pessoa_id, nome_urna, fonte_id) VALUES ('pes_1', 'FU', 'x')")
    con.execute(
        "INSERT INTO mandato (mandato_id, pessoa_id, uf, esfera, poder, cargo, ano_eleicao, "
        "fonte_id) VALUES ('m1', 'pes_1', 'PB', 'federal', 'legislativo', 'senador', 2022, 'x')"
    )
    publicar(cfg, con)
    cliente = TestClient(app)
    dados = cliente.get("/politicos").json()
    assert dados[0]["cpf_mascarado"] == "***.456.789-**"
    assert "cpf_hash" not in dados[0] and "titulo_hash" not in dados[0]
    assert cliente.get("/resumo").json()["por_cargo"][0]["cargo"] == "senador"
    assert any(f["fonte_id"] == "tse_candidatos" for f in cliente.get("/fontes").json())
