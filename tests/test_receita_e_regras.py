"""Conector da Receita (servidor falso) + motor de cruzamento: regras A1, A3, M1, B1, B2."""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pytest

from wimm import cruzamento
from wimm.conectores import receita_cnpj
from wimm.db import conectar

COMP = "2026-12"
BASE = receita_cnpj.fonte(receita_cnpj.FONTE_ID)["url_base"]
RAIZ = BASE.format(competencia="").rstrip("/") + "/"

POLITICA = "Maria Joaquina Albuquerque Távora"
ASSESSOR = "José Carlos Brandão Ribamar"


def _zip(linhas: list[list[str]]) -> bytes:
    texto = "\n".join(";".join(f'"{c}"' for c in linha) for linha in linhas) + "\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("K3241.K03200Y0.D61213.CSV", texto.encode("latin-1"))
    return buf.getvalue()


def _socio(basico, ident, nome, doc, qualif="49", entrada="20190510"):
    return [basico, ident, nome, doc, qualif, entrada, "", "***000000**", "", "00", "5"]


def _empresa(basico, razao):
    return [basico, razao, "2062", "49", "10000,00", "01", ""]


def _estab(basico, uf="PB", municipio="2051"):
    linha = [
        basico,
        "0001",
        "91",
        "1",
        "",
        "02",
        "20200101",
        "00",
        "",
        "",
        "20150101",
        "4930202",
        "",
        "RUA",
        "DAS ACACIAS",
        "10",
        "",
        "CENTRO",
        "58000000",
        uf,
        municipio,
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
    ]
    return linha


def publicar_receita(servidor):
    servidor.publicar(
        RAIZ,
        f"<d:href>/public.php/webdav/Dados/Cadastros/CNPJ/{COMP}/</d:href>"
        "<d:href>/public.php/webdav/Dados/Cadastros/CNPJ/2026-11/</d:href>".encode(),
    )
    url = lambda arq: BASE.format(competencia=COMP) + arq  # noqa: E731
    servidor.publicar(url("Qualificacoes.zip"), _zip([["49", "Sócio-Administrador"]]))
    servidor.publicar(url("Municipios.zip"), _zip([["2051", "JOAO PESSOA"]]))
    socios = [
        _socio("11111111", "2", POLITICA.upper(), "***456789**"),  # A1/A3
        _socio("22222222", "2", "JOSE CARLOS BRANDAO RIBAMAR", "***111222**"),  # M1
        _socio("33333333", "2", "PEDRO HENRIQUE TAVORA", "***333444**"),  # B1
        _socio("99999999", "2", "FULANO QUALQUER DA SILVA", "***555666**"),  # descartado
        _socio("88888888", "2", "PEDRO ALVES TAVORA", "***777888**"),  # só conta frequência
    ]
    for n in range(10):
        servidor.publicar(url(f"Socios{n}.zip"), _zip(socios if n == 0 else socios[3:4]))
        servidor.publicar(
            url(f"Empresas{n}.zip"),
            _zip(
                [
                    _empresa(b, f"EMPRESA {b}")
                    for b in ("11111111", "22222222", "33333333", "44444444", "99999999")
                ]
                if n == 0
                else [_empresa("99999999", "X")]
            ),
        )
        servidor.publicar(
            url(f"Estabelecimentos{n}.zip"),
            _zip(
                [_estab(b) for b in ("11111111", "22222222", "33333333", "44444444", "99999999")]
                if n == 0
                else [_estab("99999999")]
            ),
        )


@pytest.fixture
def banco(cfg):
    con = conectar(cfg)
    con.execute(
        "INSERT INTO pessoa VALUES ('pes_1', ?, 'MARIA JOAQUINA ALBUQUERQUE TAVORA', 'h', "
        "'456789', '***.456.789-**', NULL, NULL, 'tse_candidatos', NULL)",
        [POLITICA],
    )
    con.execute(
        "INSERT INTO politico (pessoa_id, nome_urna, fonte_id) VALUES ('pes_1', 'MARIA', 'x')"
    )
    con.execute(
        "INSERT INTO mandato (mandato_id, pessoa_id, uf, esfera, poder, cargo, inicio, fim, "
        "ano_eleicao, fonte_id, url_origem) VALUES ('m1', 'pes_1', 'PB', 'federal', "
        "'legislativo', 'senador', '2019-02-01', '2027-01-31', 2018, 'tse_candidatos', 'http://tse')"
    )
    con.execute(
        "INSERT INTO vinculo_funcional (vinculo_id, uf, nome, nome_normalizado, orgao, "
        "politico_pessoa_id, cargo, fotografia, fonte_id, url_origem, coletado_em) VALUES "
        "('v1', 'PB', ?, 'JOSE CARLOS BRANDAO RIBAMAR', 'senado_federal', 'pes_1', 'Assessor', "
        "'2026-12-28', 'senado_servidores', 'http://senado', now())",
        [ASSESSOR],
    )
    for i, (cnpj, d) in enumerate(
        [
            ("11111111000191", "2022-05-01"),
            ("33333333000191", "2023-02-01"),
            ("44444444000191", "2022-03-10"),
        ]
    ):
        con.execute(
            "INSERT INTO gasto (gasto_id, uf, politico_pessoa_id, tipo_gasto, categoria, data, "
            "ano, valor, valor_tipo, fornecedor_doc, fornecedor_tipo_doc, fornecedor_nome, "
            "fonte_id, url_origem, coletado_em) VALUES (?, 'PB', 'pes_1', 'cota_parlamentar', "
            "'LOCOMOÇÃO', ?, ?, 1500.00, 'reembolsado', ?, 'cnpj', ?, 'senado_ceaps', "
            "'http://senado/ceaps', now())",
            [f"g{i}", d, int(d[:4]), cnpj, f"EMPRESA {cnpj[:8]}"],
        )
    con.execute(
        "INSERT INTO sancao (sancao_id, cadastro, doc, tipo_doc, nome, tipo_sancao, inicio, fim, "
        "fonte_id, url_origem, coletado_em) VALUES ('ceis_1', 'CEIS', '44444444000100', 'cnpj', "
        "'EMPRESA 44444444', 'Impedimento', '2022-01-01', '2024-01-01', 'cgu_ceis', 'http://cgu', "
        "now())"
    )
    yield con
    con.close()


def test_receita_filtra_e_carrega(cfg, banco, http, servidor):
    publicar_receita(servidor)
    resumo = receita_cnpj.coletar(cfg, banco, http, "PB")
    assert resumo["competencia"] == COMP
    basicos = {r[0] for r in banco.execute("SELECT DISTINCT cnpj_basico FROM socio").fetchall()}
    assert basicos == {"11111111", "22222222", "33333333"}  # 99999999 e 88888888 ficam de fora
    a1 = banco.execute(
        "SELECT cpf_meio6, doc_socio_mascarado, qualificacao, data_entrada FROM socio "
        "WHERE cnpj_basico = '11111111'"
    ).fetchone()
    assert a1 == ("456789", "***456789**", "Sócio-Administrador", date(2019, 5, 10))
    est = banco.execute(
        "SELECT cnpj, situacao, municipio, uf FROM estabelecimento WHERE cnpj_basico = '44444444'"
    ).fetchone()
    assert est == ("44444444000191", "ativa", "JOAO PESSOA", "PB")
    assert banco.execute("SELECT count(*) FROM empresa").fetchone()[0] == 4
    freq = dict(banco.execute("SELECT sobrenome, qtd FROM sobrenome_frequencia").fetchall())
    assert freq["TAVORA"] == 3 and freq["SILVA"] == 10
    nomes = dict(
        banco.execute("SELECT nome_normalizado, qtd FROM nome_socio_frequencia").fetchall()
    )
    assert nomes == {"MARIA JOAQUINA ALBUQUERQUE TAVORA": 1, "JOSE CARLOS BRANDAO RIBAMAR": 1}


def test_receita_retoma_sem_baixar_de_novo(cfg, banco, http, servidor):
    publicar_receita(servidor)
    receita_cnpj.coletar(cfg, banco, http, "PB")
    antes = len(servidor.requisicoes)
    receita_cnpj.coletar(cfg, banco, http, "PB")
    novas = servidor.requisicoes[antes:]
    assert all(not u.endswith(".zip") for _, u in novas)  # só a listagem
    assert not list((cfg.data_dir / "tmp").iterdir())  # temporários apagados


def test_regras_federais(cfg, banco, http, servidor):
    publicar_receita(servidor)
    receita_cnpj.coletar(cfg, banco, http, "PB")
    # base de teste minúscula: só SILVA (o mais frequente) conta como sobrenome comum
    contagem = cruzamento.cruzar(banco, "PB", top_comuns=1)
    achados = {
        (r[0], r[1], r[2])
        for r in banco.execute(
            "SELECT regra, nivel, empresa_cnpj_basico FROM indicio ORDER BY regra"
        ).fetchall()
    }
    assert ("A1", "alto", "11111111") in achados
    assert ("A3", "alto", "11111111") in achados
    assert ("M1", "medio", "22222222") in achados
    assert ("B1", "baixo", "33333333") in achados
    assert ("B2", "sinal", "44444444") in achados
    assert contagem["A1"] == 1 and contagem["B2"] == 1
    # toda evidência tem origem e nunca expõe CPF completo
    sem_fonte = banco.execute(
        "SELECT count(*) FROM indicio_evidencia WHERE url_origem IS NULL OR fonte_id IS NULL"
    ).fetchone()[0]
    assert sem_fonte == 0
    descricoes = " ".join(r[0] for r in banco.execute("SELECT descricao FROM indicio").fetchall())
    assert "456789" not in descricoes.replace("***456789**", "")


def test_b1_ignora_sobrenome_comum(cfg, banco):
    banco.execute("UPDATE pessoa SET nome_normalizado = 'MARIA JOAQUINA DA SILVA'")
    banco.execute(
        "INSERT INTO socio (cnpj_basico, tipo_socio, nome_socio, nome_socio_normalizado, "
        "snapshot, fonte_id) VALUES ('33333333', 'PF', 'PEDRO SILVA', 'PEDRO SILVA', ?, "
        "'receita_cnpj')",
        [COMP],
    )
    cruzamento.cruzar(banco, "PB")
    assert banco.execute("SELECT count(*) FROM indicio WHERE regra = 'B1'").fetchone()[0] == 0


def test_a1_exige_cpf_igual(cfg, banco):
    banco.execute(
        "INSERT INTO socio (cnpj_basico, tipo_socio, nome_socio, nome_socio_normalizado, "
        "doc_socio_mascarado, cpf_meio6, snapshot, fonte_id) VALUES ('11111111', 'PF', ?, "
        "'MARIA JOAQUINA ALBUQUERQUE TAVORA', '***000111**', '000111', ?, 'receita_cnpj')",
        [POLITICA.upper(), COMP],
    )
    cruzamento.cruzar(banco, "PB")
    assert banco.execute("SELECT count(*) FROM indicio WHERE regra = 'A1'").fetchone()[0] == 0


def test_api_gastos_e_vinculos(cfg, banco, http, servidor):
    from fastapi.testclient import TestClient

    from wimm.api.main import app
    from wimm.db import publicar

    publicar_receita(servidor)
    receita_cnpj.coletar(cfg, banco, http, "PB")
    cruzamento.cruzar(banco, "PB", top_comuns=1)
    publicar(cfg, banco)
    cliente = TestClient(app)

    lista = cliente.get("/gastos/politicos", params={"uf": "PB", "esfera": "federal"}).json()
    assert [p["pessoa_id"] for p in lista] == ["pes_1"]
    assert float(lista[0]["total_gastos"]) == 4500.0
    assert lista[0]["fontes"] == ["senado_ceaps"] and lista[0]["indicios"]["alto"] == 2

    ficha = cliente.get("/gastos/politicos/pes_1").json()
    assert ficha["cpf_mascarado"] == "***.456.789-**"
    assert {a["ano"] for a in ficha["por_ano"]} == {2022, 2023}
    assert ficha["maiores_fornecedores"][0]["fornecedor_doc"].count(".") == 2  # CNPJ formatado
    assert ficha["fontes"][0]["urls_origem"] == ["http://senado/ceaps"]

    vinculos = cliente.get("/vinculos", params={"uf": "PB"}).json()
    assert vinculos["total"] == 5 and vinculos["itens"][0]["regra"] == "A3"
    assert "não são acusações" in vinculos["aviso_legal"]
    detalhe = cliente.get(f"/vinculos/{vinculos['itens'][0]['indicio_id']}").json()
    assert all(e["url_origem"] and e["coletado_em"] for e in detalhe["evidencias"])
    medio = cliente.get("/vinculos", params={"uf": "PB", "nivel": "medio"}).json()
    assert [i["regra"] for i in medio["itens"]] == ["M1"]
