"""Bloco C: conectores do Governo da PB (API Dados PB) e da ALPB (ODS), regras A2/M5 e API.

Tudo com servidores falsos: a API do Estado responde por caminho + parâmetros (com paginação) e o
portal da ALPB serve páginas HTML e planilhas ODS geradas aqui.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from urllib.parse import quote, urlencode

import httpx
import pytest

from wimm import cruzamento
from wimm.conectores import alpb, pb_dados
from wimm.db import conectar
from wimm.fontes import fonte
from wimm.normaliza import _dv_cnpj
from wimm.ods import achar_cabecalho, ler_ods, montar_ods

HOJE = date(2026, 12, 31)
SAUDE = "SECRETARIA DE ESTADO DA SAUDE"


def cnpj(base12: str) -> str:
    return base12 + _dv_cnpj(base12)


CNPJ_X = cnpj("112233440001")  # empresa do secretário, contratada pela Saúde (A1 + A3)
CNPJ_Y = cnpj("998877660001")  # empresa da chefe de gabinete (A2)
CNPJ_Z = cnpj("123456780001")  # empresa da deputada, fornecedora mascarada da VIAP (M5)
CNPJ_EMENDA = cnpj("409809140001")


# ------------------------------------------------------------------ servidores falsos


class ApiPBFalsa:
    """Responde ``/api/v1/<caminho>`` filtrando por parâmetros e paginando como a API real."""

    def __init__(self):
        self.dados: dict[tuple[str, frozenset], list[dict]] = {}
        self.requisicoes: list[str] = []

    def publicar(self, caminho: str, params: dict, itens: list[dict]):
        self.dados[(caminho, frozenset((k, str(v)) for k, v in params.items()))] = itens

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requisicoes.append(str(request.url))
        q = dict(request.url.params)
        pagina, por = int(q.pop("page", 1)), int(q.pop("per_page", 1000))
        caminho = request.url.path.removeprefix("/api/v1")
        itens = self.dados.get((caminho, frozenset(q.items())), [])
        fatia = itens[(pagina - 1) * por : pagina * por]
        total_paginas = max(1, -(-len(itens) // por))
        return httpx.Response(
            200,
            json={
                "dados": fatia,
                "paginacao": {"pagina": pagina, "total_paginas": total_paginas},
            },
        )


class Roteador:
    def __init__(self, api, portal):
        self.api, self.portal = api, portal

    def __call__(self, request):
        if request.url.host == "api.dados.pb.gov.br":
            return self.api(request)
        return self.portal(request)


@pytest.fixture
def api_pb():
    return ApiPBFalsa()


@pytest.fixture
def http_estadual(api_pb, servidor):
    transporte = httpx.MockTransport(Roteador(api_pb, servidor))
    with httpx.Client(transport=transporte, follow_redirects=True) as c:
        yield c


def servidor_folha(nome, cpf, cargo, orgao, unidade, matricula, bruto="20000.00"):
    return {
        "nomeServidor": nome,
        "cpfServidor": cpf,
        "matricula": matricula,
        "dataAdmissao": "2023-01-02",
        "nomeCargo": cargo,
        "situacaoServidor": "ATIVO",
        "orgaoLotacao": orgao,
        "nomeUnidadeTrabalho": unidade,
        "valorBruto": float(bruto),
    }


def publicar_api_pb(api: ApiPBFalsa):
    gov = servidor_folha(
        "JOAO GOVERNADOR SILVA",
        "***.111.222-**",
        "GOVERNADOR DO ESTADO",
        "SEC. EST. GOVERNO",
        "GAB DO GOVERNADOR DO ESTADO",
        "100",
        "30000",
    )
    pensao = servidor_folha(
        "VIUVA DE EX GOVERNADOR", "***.000.001-**", "PENSAO DE EX GOVERNADOR", "PENSAO", "P", "9"
    )
    sec = servidor_folha(
        "CARLOS SECRETARIO NUNES",
        "***.555.666-**",
        "SECRETARIO DE ESTADO",
        SAUDE,
        "GAB DO SECRETARIO",
        "200",
    )
    chefe = servidor_folha(
        "BEATRIZ ASSESSORA RAMOS",
        "***.777.888-**",
        "CHEFE DE GABINETE",
        SAUDE,
        "GAB DO SECRETARIO",
        "300",
        "9000",
    )
    assessor_gov = servidor_folha(
        "PAULO ASSESSOR VIEIRA",
        "***.121.212-**",
        "ASSESSOR DE GABINETE",
        "SEC. EST. GOVERNO",
        "GAB DO GOVERNADOR DO ESTADO",
        "400",
        "5000",
    )
    sem_titular = servidor_folha(
        "ORFA DE GABINETE", "***.343.434-**", "ASSISTENTE DE GABINETE", "AGEVISA", "AGEVISA", "500"
    )
    for mes in (3, 4):
        base = {"ano": 2023, "mes": mes}
        api.publicar("/remuneracao/servidor", {**base, "nomeCargo": "GOVERNADOR"}, [gov, pensao])
        api.publicar("/remuneracao/servidor", {**base, "nomeCargo": "SECRETARIO DE ESTADO"}, [sec])
        api.publicar(
            "/remuneracao/servidor",
            {**base, "nomeCargo": "GABINETE"},
            [chefe, assessor_gov, sem_titular],
        )
    api.publicar(
        "/remuneracao/diarias",
        {"ano": 2023, "mes": 3},
        [
            {
                "nomeCredor": "CARLOS SECRETARIO NUNES",
                "cpfCnpjCredor": "***.555.666-**",
                "numeroEmpenho": "708",
                "codigoOrgao": "250001",
                "nomeOrgao": SAUDE,
                "dataEmpenho": "2023-03-20",
                "destinoViagem": "BRASILIA/DF",
                "valorEmpenhado": 2700.0,
                "valorPago": 2700.0,
            },
            {
                "nomeCredor": "OUTRA PESSOA",
                "cpfCnpjCredor": "***.999.000-**",
                "numeroEmpenho": "709",
                "codigoOrgao": "250001",
                "valorPago": 100.0,
            },
        ],
    )
    contrato = {
        "registroCge": "23-0001",
        "numeroContrato": "0007/2023",
        "codigoOrgao": "250001",
        "nomeOrgao": "SECRETARIA DE ESTADO DA SAÚDE",
        "objeto": "SERVIÇO DE LOCAÇÃO",
        "objetoComplemento": "VEÍCULOS",
        "contratado": "XIS SERVICOS LTDA",
        "cnpjCpf": CNPJ_X,
        "dataAssinatura": "2023-03-10",
        "dataInicioVigencia": "2023-03-10",
        "dataTerminoVigencia": "2024-03-10",
        "valorTotal": 249600.0,
        "urlContrato": "https://cge.pb.gov.br/contrato.pdf",
    }
    hospital = {
        **contrato,
        "registroCge": "23-0002",
        "nomeOrgao": "HOSPITAL REGIONAL DE CAJAZEIRAS",
        "contratado": "OUTRA LTDA",
        "cnpjCpf": cnpj("777777770001"),
    }
    api.publicar("/compras/contratos", {"anoInicioVigencia": 2023}, [contrato, hospital])
    api.publicar(
        "/orcamento/listagem_emendas",
        {"ano": 2023},
        [
            {
                "ano": 2023,
                "emenda": "0534/2023",
                "nomeDeputado": "ANA LIMA",
                "tipo": "IMPOSITIVA",
                "secretaria": SAUDE,
                "objeto": f"Transferir para a FUNDACAO TESTE, CNPJ {CNPJ_EMENDA[:2]}."
                f"{CNPJ_EMENDA[2:5]}.{CNPJ_EMENDA[5:8]}/{CNPJ_EMENDA[8:12]}-{CNPJ_EMENDA[12:]}, "
                "para custeio",
                "valor": 300000.0,
                "dataEnvio": "2023-06-05",
            }
        ],
    )
    api.publicar(
        "/orcamento/execucao_emendas",
        {"ano": 2023},
        [
            {
                "emenda": "0534/2023",
                "funcao": "SAUDE",
                "valorEmpenhado": 200000.0,
                "valorLiquidado": 150000.0,
                "valorPago": 100000.0,
            },
            {
                "emenda": "0534/2023",
                "funcao": "SAUDE",
                "valorEmpenhado": 50000.0,
                "valorLiquidado": 50000.0,
                "valorPago": 50000.0,
            },
        ],
    )
    api.publicar(
        "/despesas/notas_empenho",
        {"ano": 2021, "mes": 6, "tipoPoder": "LEGISLATIVO"},
        [
            {
                "nomeOrgao": "ASSEMBLEIA LEGISLATIVA",
                "codigoOrgao": 10001,
                "numeroEmpenho": 1222,
                "dataEmpenho": "2021-06-30",
                "descricaoEmpenho": "Valor empenhado para pagamento de despesa referente a "
                "verba  indenizatoria de apoio parlamentar. Junho de 2021.",
                "nomeCredor": "ANA DEPUTADA COSTA LIMA",
                "cpfCnpj": "***.444.***-**",
                "valorEmpenhado": 31464.2,
                "valorPago": 31464.2,
            },
            {
                "nomeOrgao": "ASSEMBLEIA LEGISLATIVA",
                "codigoOrgao": 10001,
                "numeroEmpenho": 1223,
                "descricaoEmpenho": "tarifas bancarias",
                "nomeCredor": "BANCO",
                "valorPago": 10.0,
            },
        ],
    )


# ------------------------------------------------------------------ portal da ALPB

ALPB = "https://www.al.pb.leg.br/wp-content/uploads/2023/05/"


def _ods_folha(titulo: str, linhas: list[list]) -> bytes:
    cab = ["Referência", "Matricula", "Nome", "Data de Admissão", "Lotação", "Cargo", "Do cargo"]
    return montar_ods(
        {
            titulo: [
                ["ASSEMBLEIA LEGISLATIVA DA PARAIBA"],
                cab,
                [None, None, None, None, None, "Eletivo", "Eletivo"],
                *linhas,
                [None, None, "AGUARDANDO"],
            ]
        }
    )


def publicar_alpb(servidor):
    base_folha = fonte("alpb_folha")["url_base"]
    servidor.publicar(f"{base_folha}?{urlencode({'mes': 10, 'ano': 2021})}", b"<html>nada</html>")
    servidor.publicar(
        f"{base_folha}?{urlencode({'mes': 3, 'ano': 2023})}",
        f"<a href='{ALPB}202303-ELETIVOS-.ods'>x</a> <a href='{ALPB}202303-EFETIVOS.ods'>y</a>"
        f"<a href='{ALPB}202303-COMISSIONADOS.ods'>z</a>".encode(),
    )
    servidor.publicar(
        f"{ALPB}202303-ELETIVOS-.ods",
        _ods_folha(
            "Deputados",
            [
                [
                    "MARÇO/2023",
                    Decimal("1"),
                    "ANA DEPUTADA COSTA LIMA",
                    "01/02/2019",
                    "GAB DEP ANA LIMA",
                    "DEPUTADO",
                    Decimal("29469.99"),
                ],
                [
                    "MARÇO/2023",
                    Decimal("2"),
                    "JOSE SUPLENTE DE MELO",
                    "01/03/2023",
                    "GAB DEP ZE SUPLENTE",
                    "DEPUTADO",
                    Decimal("29469.99"),
                ],
            ],
        ),
    )
    servidor.publicar(
        f"{ALPB}202303-COMISSIONADOS.ods",
        _ods_folha(
            "COMISSIONADOS",
            [
                [
                    "MARÇO/2023",
                    Decimal("10"),
                    "MARCOS ASSESSOR DUARTE",
                    "01/02/2023",
                    "GAB DEP ANA LIMA",
                    "SECRETARIO PARLAMENTAR X",
                    Decimal("9870"),
                ],
                [
                    "MARÇO/2023",
                    Decimal("11"),
                    "FORA DE GABINETE",
                    "01/02/2023",
                    "COM DIREITOS DA MULHER",
                    "SECRETARIO PARLAMENTAR X",
                    Decimal("9870"),
                ],
            ],
        ),
    )
    base_viap = fonte("alpb_viap")["url_base"]
    params = {"tipo_viap": "deputados", "ano_viap": 2023, "mes_viap": 3}
    servidor.publicar(
        f"{base_viap}?{urlencode(params)}",
        b"<select name=\"deputado\" style='w'><option value='0'>Escolha</option>"
        b"<option  value='101'>Ana Lima</option></select>",
    )
    ods_viap = f"{ALPB}202303-ANA-DEPUTADA-COSTA-LIMA.ods"
    servidor.publicar(
        f"{base_viap}?{urlencode({**params, 'deputado': 101})}",
        f"<a href='https://view.officeapps.live.com/op/view.aspx?src={quote(ods_viap, safe='')}'"
        f" target='_blank'>planilha</a>".encode(),
    )
    cab = [
        "Competência",
        "DEPUTADO",
        "ITEM",
        "SUB_ITEM",
        "FORNECEDOR",
        "CPF_CNPJ",
        "DATA",
        "DOCUMENTO",
        "NUMERO",
        "Valor",
    ]
    dep = "ANA DEPUTADA COSTA LIMA - ANA LIMA"
    servidor.publicar(
        ods_viap,
        montar_ods(
            {
                "Plan1": [
                    ["VERBA INDENIZATÓRIA"],
                    cab,
                    [
                        "MARÇO de 2023",
                        dep,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        "Saldo Anterior",
                        Decimal("100"),
                    ],
                    [
                        "MARÇO de 2023",
                        dep,
                        "APOIO",
                        "Locação de Veículos",
                        "ZETA LOCACOES LTDA",
                        "****45.678/000****",
                        date(2023, 3, 8),
                        "REC",
                        None,
                        Decimal("7000"),
                    ],
                    [
                        "MARÇO de 2023",
                        dep,
                        "APOIO TÉCNICO",
                        "Contabilidade",
                        "JOSE CONTADOR",
                        "***.221.26***",
                        date(2023, 3, 9),
                        "REC",
                        None,
                        Decimal("6000"),
                    ],
                    [
                        "MARÇO de 2023",
                        dep,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        "Total",
                        Decimal("13000"),
                    ],
                ]
            }
        ),
    )
    base_contr = fonte("alpb_contratos")["url_base"]
    contratos = "https://www.al.pb.leg.br/wp-content/uploads/2024/01/"
    servidor.publicar(
        base_contr,
        f'<a href="{contratos}RELACAO-DOS-CONTRATOS-EFETUADOS-EXERCICIO-2023.ods">c</a>'
        f'<a href="{contratos}RELACAO-DOS-ADITIVOS-EFETUADOS-EXERCICIO-2023.ods">a</a>'.encode(),
    )
    servidor.publicar(
        f"{contratos}RELACAO-DOS-CONTRATOS-EFETUADOS-EXERCICIO-2023.ods",
        montar_ods(
            {
                "Plan1": [
                    ["RELAÇÃO DOS CONTRATOS EFETUADOS - EXERCÍCIO 2023"],
                    [
                        "NÚMERO DO CONTRATO",
                        "MODALIDADE DE LICITAÇÃO",
                        "OBJETO",
                        "VALOR TOTAL CONTRATADO",
                        "EMPRESA CONTRATADA",
                        "CPF/CNPJ",
                        "DATA DA ASSINATURA (INÍCIO DO CONTRATO)",
                    ],
                    [
                        "Nº 01/2023",
                        "PREGÃO",
                        "ALIMENTOS",
                        Decimal("67665.29"),
                        "BJ COMERCIO LTDA",
                        "07.227.808/0001-55",
                        date(2023, 1, 31),
                    ],
                ],
                # outras abas repetem anos anteriores e devem ser ignoradas
                "Plan3": [
                    ["NÚMERO DO CONTRATO", "OBJETO", "EMPRESA CONTRATADA"],
                    ["Nº 01/2021", "ELEVADORES", "CLAREON"],
                ],
            }
        ),
    )


# ------------------------------------------------------------------ banco


@pytest.fixture
def banco(cfg):
    con = conectar(cfg)
    pessoas = [
        ("pes_gov", "João Governador Silva", "JOAO GOVERNADOR SILVA", "111222", "JOAO GOV"),
        ("pes_ana", "Ana Deputada Costa Lima", "ANA DEPUTADA COSTA LIMA", "333444", "ANA LIMA"),
    ]
    for pid, nome, norm, meio6, urna in pessoas:
        con.execute(
            "INSERT INTO pessoa (pessoa_id, nome, nome_normalizado, cpf_hash, cpf_meio6, "
            "cpf_mascarado, fonte_id) VALUES (?, ?, ?, 'h', ?, ?, 'tse_candidatos')",
            [pid, nome, norm, meio6, f"***.{meio6[:3]}.{meio6[3:]}-**"],
        )
        con.execute(
            "INSERT INTO politico (pessoa_id, nome_urna, fonte_id) VALUES (?, ?, 'tse_candidatos')",
            [pid, urna],
        )
    for mid, pid, cargo, poder, ini, fim, ano in [
        ("m_gov", "pes_gov", "governador", "executivo", "2023-01-01", "2026-12-31", 2022),
        ("m_ana1", "pes_ana", "deputado_estadual", "legislativo", "2019-02-01", "2023-01-31", 2018),
        ("m_ana2", "pes_ana", "deputado_estadual", "legislativo", "2023-02-01", "2027-01-31", 2022),
    ]:
        con.execute(
            "INSERT INTO mandato (mandato_id, pessoa_id, uf, esfera, poder, cargo, inicio, fim, "
            "ano_eleicao, fonte_id, url_origem) VALUES (?, ?, 'PB', 'estadual', ?, ?, ?, ?, ?, "
            "'tse_candidatos', 'http://tse')",
            [mid, pid, poder, cargo, ini, fim, ano],
        )
    yield con
    con.close()


def carregar_tudo(cfg, banco, http):
    alpb.coletar_folha(cfg, banco, http, "PB", meses=[(2021, 10), (2023, 3)], hoje=HOJE)
    pb_dados.coletar_folha(cfg, banco, http, "PB", meses=[(2023, 3), (2023, 4)], hoje=HOJE)
    pb_dados.coletar_diarias(cfg, banco, http, "PB", meses=[(2023, 3)], hoje=HOJE)
    pb_dados.coletar_contratos(cfg, banco, http, "PB", anos=(2023,), hoje=HOJE)
    pb_dados.coletar_emendas(cfg, banco, http, "PB", anos=(2023,), hoje=HOJE)
    pb_dados.coletar_viap_2021(cfg, banco, http, "PB", hoje=HOJE)
    alpb.coletar_viap(cfg, banco, http, "PB", meses=[(2023, 3)], hoje=HOJE)
    alpb.coletar_contratos(cfg, banco, http, "PB")


def inserir_receita(con):
    """Quadro de sócios mínimo: secretário (X), chefe de gabinete (Y) e deputada (Z)."""
    for basico, razao, nome, meio6 in [
        (CNPJ_X[:8], "XIS SERVICOS LTDA", "CARLOS SECRETARIO NUNES", "555666"),
        (CNPJ_Y[:8], "YPSILON CONSULTORIA LTDA", "BEATRIZ ASSESSORA RAMOS", "777888"),
        (CNPJ_Z[:8], "ZETA LOCACOES LTDA", "ANA DEPUTADA COSTA LIMA", "333444"),
        # homônimo da chefe de gabinete com outro CPF: não pode virar A2 nem M1
        ("55554444", "HOMONIMO LTDA", "BEATRIZ ASSESSORA RAMOS", "000999"),
    ]:
        con.execute(
            "INSERT INTO empresa (cnpj_basico, razao_social, razao_normalizada, snapshot, "
            "fonte_id) VALUES (?, ?, ?, '2026-12', 'receita_cnpj')",
            [basico, razao, razao],
        )
        con.execute(
            "INSERT INTO socio (cnpj_basico, tipo_socio, nome_socio, nome_socio_normalizado, "
            "doc_socio_mascarado, cpf_meio6, qualificacao, data_entrada, snapshot, fonte_id) "
            "VALUES (?, 'PF', ?, ?, ?, ?, 'Sócio-Administrador', '2020-01-01', '2026-12', "
            "'receita_cnpj')",
            [basico, nome, nome, f"***{meio6}**", meio6],
        )


# ------------------------------------------------------------------ testes


def test_ods_ida_e_volta():
    abas = ler_ods(montar_ods({"A": [["Nome", "Valor"], ["X", Decimal("1.50")], [None]]}))
    assert abas == {"A": [["Nome", "Valor"], ["X", Decimal("1.50")]]}
    assert achar_cabecalho(abas["A"], {"nome", "VALOR"}) == 0


def test_casar_orgao_e_cnpj_mascarado():
    folha = [
        "SEC DE EST DA AGRICULTURA FAMILIAR DO DES DO SEMIARIDO",
        SAUDE,
        "SECRETARIA DE ESTADO DA EDUCACAO",
    ]
    assert (
        pb_dados.casar_orgao(
            "SECRETARIA DE ESTADO DA AGRICULTURA FAMILIAR E DO DESENVOLVIMENTO DO SEMIÁRIDO", folha
        )
        == folha[0]
    )
    assert pb_dados.casar_orgao("SECRETARIA DE ESTADO DA SAÚDE", folha) == SAUDE
    assert pb_dados.casar_orgao("HOSPITAL REGIONAL DE CAJAZEIRAS", folha) is None
    assert alpb.digitos_visiveis_cnpj("****41.486/000****") == ("41486", "000")
    assert alpb.doc_viap("****41.486/000****") == ("****41.486/000****", "cnpj_mascarado", True)
    assert alpb.separar_nome_deputado("EDJANE SILVA (JANE PANTA)") == ("EDJANE SILVA", "JANE PANTA")


def test_governo_pb(cfg, banco, http_estadual, api_pb, servidor):
    publicar_api_pb(api_pb)
    publicar_alpb(servidor)
    carregar_tudo(cfg, banco, http_estadual)

    cargos = dict(
        banco.execute(
            "SELECT p.nome_normalizado, list(DISTINCT m.cargo) FROM mandato m "
            "JOIN pessoa p USING (pessoa_id) GROUP BY 1"
        ).fetchall()
    )
    assert cargos["CARLOS SECRETARIO NUNES"] == ["secretario_estadual"]
    assert cargos["JOAO GOVERNADOR SILVA"] == ["governador"]  # usa o mandato do TSE
    sec = banco.execute(
        "SELECT pessoa_id, cpf_meio6, cpf_mascarado FROM pessoa "
        "WHERE nome_normalizado = 'CARLOS SECRETARIO NUNES'"
    ).fetchone()
    assert sec[1:] == ("555666", "***.555.666-**")
    inicio, fim = banco.execute(
        "SELECT inicio, fim FROM mandato WHERE cargo = 'secretario_estadual'"
    ).fetchone()
    assert (inicio, fim) == (date(2023, 3, 1), date(2023, 4, 30))

    # remuneração (2 meses) + diária; pensão de ex-governador não entra
    gastos = banco.execute(
        "SELECT tipo_gasto, count(*), sum(valor) FROM gasto WHERE politico_pessoa_id = ? "
        "GROUP BY 1 ORDER BY 1",
        [sec[0]],
    ).fetchall()
    assert gastos == [("diaria", 1, Decimal("2700.00")), ("subsidio", 2, Decimal("40000.00"))]
    assert (
        banco.execute(
            "SELECT count(*) FROM pessoa WHERE nome_normalizado LIKE 'VIUVA%'"
        ).fetchone()[0]
        == 0
    )

    # gabinete: chefe ligada ao secretário, assessor ao governador, órfão descartado (LGPD)
    vinc = dict(
        banco.execute(
            "SELECT nome_normalizado, politico_pessoa_id FROM vinculo_funcional "
            "WHERE fonte_id = 'pb_folha'"
        ).fetchall()
    )
    assert vinc == {"BEATRIZ ASSESSORA RAMOS": sec[0], "PAULO ASSESSOR VIEIRA": "pes_gov"}
    assert banco.execute(
        "SELECT DISTINCT cpf_meio6 FROM vinculo_funcional WHERE nome_normalizado LIKE 'BEATRIZ%'"
    ).fetchall() == [("777888",)]

    # contrato da Saúde ligado ao secretário; hospital fica só como contrato do órgão
    contratos = dict(
        banco.execute(
            "SELECT orgao_nome, politico_pessoa_id FROM contratacao WHERE fonte_id = 'pb_contratos'"
        ).fetchall()
    )
    assert contratos == {
        "SECRETARIA DE ESTADO DA SAÚDE": sec[0],
        "HOSPITAL REGIONAL DE CAJAZEIRAS": None,
    }

    # emenda estadual: autor ligado pelo nome parlamentar, valores somados, CNPJ do objeto
    emenda = banco.execute(
        "SELECT autor_pessoa_id, valor_indicado, valor_empenhado, valor_pago, funcao FROM emenda"
    ).fetchone()
    assert emenda == (
        "pes_ana",
        Decimal("300000.00"),
        Decimal("250000.00"),
        Decimal("150000.00"),
        "SAUDE",
    )
    assert banco.execute("SELECT favorecido_doc FROM emenda_favorecido").fetchone() == (
        CNPJ_EMENDA,
    )

    # VIAP 2021: total mensal pelo empenho (os itens não são publicados)
    viap21 = banco.execute(
        "SELECT valor, categoria FROM gasto WHERE fonte_id = 'pb_empenhos'"
    ).fetchall()
    assert len(viap21) == 1 and viap21[0][0] == Decimal("31464.20")
    assert "não publicados" in viap21[0][1]

    # url_origem de todo gasto aponta para a consulta pública
    assert (
        banco.execute(
            "SELECT count(*) FROM gasto WHERE url_origem IS NULL OR url_origem = ''"
        ).fetchone()[0]
        == 0
    )


def test_alpb(cfg, banco, http_estadual, api_pb, servidor):
    publicar_api_pb(api_pb)
    publicar_alpb(servidor)
    alpb_folha = alpb.coletar_folha(
        cfg, banco, http_estadual, "PB", meses=[(2021, 10), (2023, 3)], hoje=HOJE
    )
    assert alpb_folha["meses_sem_planilha"] == ["10/2021"]
    # suplente sem eleição no TSE ganha mandato pela folha; a titular continua com o do TSE
    suplente = banco.execute(
        "SELECT m.inicio, m.fim, m.fonte_id FROM mandato m JOIN pessoa p USING (pessoa_id) "
        "WHERE p.nome_normalizado = 'JOSE SUPLENTE DE MELO'"
    ).fetchall()
    assert suplente == [(date(2023, 3, 1), date(2023, 3, 31), "alpb_folha")]
    assert (
        banco.execute(
            "SELECT count(*) FROM mandato WHERE pessoa_id = 'pes_ana' AND fonte_id = 'alpb_folha'"
        ).fetchone()[0]
        == 0
    )
    assert banco.execute(
        "SELECT nome_normalizado, politico_pessoa_id, cpf_meio6 FROM vinculo_funcional"
    ).fetchall() == [("MARCOS ASSESSOR DUARTE", "pes_ana", None)]

    viap = alpb.coletar_viap(cfg, banco, http_estadual, "PB", meses=[(2023, 3)], hoje=HOJE)
    assert viap == {"planilhas": 1, "itens": 2}
    itens = banco.execute(
        "SELECT fornecedor_doc, fornecedor_tipo_doc, fornecedor_doc_mascarado, valor, categoria "
        "FROM gasto WHERE fonte_id = 'alpb_viap' ORDER BY valor DESC"
    ).fetchall()
    assert itens[0] == (
        "****45.678/000****",
        "cnpj_mascarado",
        True,
        Decimal("7000.00"),
        "Locação de Veículos",
    )
    assert itens[1][1:3] == ("cpf", True)
    assert banco.execute("SELECT id_alpb FROM politico WHERE pessoa_id = 'pes_ana'").fetchone() == (
        "101",
    )

    # segunda rodada: mês fechado é relido do bruto local, sem baixar de novo
    antes = len(servidor.requisicoes)
    alpb.coletar_viap(cfg, banco, http_estadual, "PB", meses=[(2023, 3)], hoje=HOJE)
    assert len(servidor.requisicoes) == antes

    contr = alpb.coletar_contratos(cfg, banco, http_estadual, "PB")
    assert contr == {"contratos": 1, "anos": [2023]}


def test_regras_estaduais(cfg, banco, http_estadual, api_pb, servidor):
    publicar_api_pb(api_pb)
    publicar_alpb(servidor)
    carregar_tudo(cfg, banco, http_estadual)
    inserir_receita(banco)
    contagem = cruzamento.cruzar(banco, "PB", top_comuns=1)
    achados = {
        (r[0], r[1], r[2], r[3])
        for r in banco.execute(
            "SELECT i.regra, i.nivel, i.empresa_cnpj_basico, p.nome_normalizado FROM indicio i "
            "JOIN pessoa p ON p.pessoa_id = i.politico_pessoa_id"
        ).fetchall()
    }
    assert ("A1", "alto", CNPJ_X[:8], "CARLOS SECRETARIO NUNES") in achados
    assert ("A3", "alto", CNPJ_X[:8], "CARLOS SECRETARIO NUNES") in achados  # via contrato
    assert ("A2", "alto", CNPJ_Y[:8], "CARLOS SECRETARIO NUNES") in achados
    assert ("A1", "alto", CNPJ_Z[:8], "ANA DEPUTADA COSTA LIMA") in achados
    assert ("M5", "medio", CNPJ_Z[:8], "ANA DEPUTADA COSTA LIMA") in achados
    # homônimo com outro CPF não dispara nada; assessora com CPF não cai na M1 (só nome)
    assert not any(a[2] == "55554444" for a in achados)
    assert contagem["M1"] == 0 and contagem["A2"] == 1 and contagem["M5"] == 1

    a3 = banco.execute("SELECT valor_recebido_total FROM indicio WHERE regra = 'A3'").fetchone()[0]
    assert a3 == Decimal("249600.00")
    m5 = banco.execute(
        "SELECT e.tabela, e.fonte_id, e.url_origem FROM indicio_evidencia e "
        "JOIN indicio i USING (indicio_id) WHERE i.regra = 'M5' ORDER BY e.ordem"
    ).fetchall()
    assert [t for t, _, _ in m5] == ["socio", "gasto"]
    assert m5[1][1] == "alpb_viap" and m5[1][2].endswith(".ods")


def test_api_estadual(cfg, banco, http_estadual, api_pb, servidor):
    from fastapi.testclient import TestClient

    from wimm.api.main import app
    from wimm.db import publicar

    publicar_api_pb(api_pb)
    publicar_alpb(servidor)
    carregar_tudo(cfg, banco, http_estadual)
    inserir_receita(banco)
    cruzamento.cruzar(banco, "PB", top_comuns=1)
    sec = banco.execute(
        "SELECT pessoa_id FROM pessoa WHERE nome_normalizado = 'CARLOS SECRETARIO NUNES'"
    ).fetchone()[0]
    publicar(cfg, banco)
    cliente = TestClient(app)

    lista = cliente.get("/gastos/politicos", params={"esfera": "estadual"}).json()
    por_id = {p["pessoa_id"]: p for p in lista}
    assert {"pes_gov", "pes_ana", sec} <= set(por_id)
    assert por_id[sec]["contratos"] == 1 and por_id[sec]["contratos_valor"] == 249600.0
    assert set(por_id["pes_ana"]["fontes"]) == {"alpb_folha", "alpb_viap", "pb_empenhos"}
    assert por_id["pes_ana"]["emendas"] == 1
    assert cliente.get("/gastos/politicos", params={"esfera": "federal"}).json() == []

    ficha = cliente.get(f"/gastos/politicos/{sec}").json()
    assert ficha["cpf_mascarado"] == "***.555.666-**"
    assert ficha["contratos_por_ano"][0]["contratos"] == 1
    assert {"pb_folha", "pb_diarias", "pb_contratos"} <= {x["fonte_id"] for x in ficha["lacunas"]}
    contratos = cliente.get(f"/gastos/politicos/{sec}/contratos").json()
    assert contratos["itens"][0]["fornecedor_doc"].count(".") == 2  # CNPJ formatado
    assert contratos["itens"][0]["url_documento"].endswith(".pdf")

    ana = cliente.get("/gastos/politicos/pes_ana").json()
    lacuna_viap = next(x for x in ana["lacunas"] if x["fonte_id"] == "alpb_viap")
    assert "2022" in lacuna_viap["lacuna"] and "mascarado" in lacuna_viap["lacuna"]
    emendas = cliente.get("/gastos/politicos/pes_ana/emendas").json()
    assert emendas[0]["objeto"].startswith("Transferir") and emendas[0]["favorecidos"]

    lacunas = cliente.get("/gastos/lacunas", params={"esfera": "estadual"}).json()
    assert {"alpb_viap", "alpb_folha", "pb_folha"} <= {x["fonte_id"] for x in lacunas}

    est = cliente.get("/vinculos", params={"esfera": "estadual"}).json()
    assert {i["regra"] for i in est["itens"]} == {"A1", "A2", "A3", "M5"}
    assert est["itens"][0]["regra"] == "A3"
    assert cliente.get("/vinculos", params={"esfera": "federal"}).json()["total"] == 0
    regras = {r["regra"] for r in cliente.get("/vinculos/regras").json()["regras"]}
    assert {"A2", "M5"} <= regras
    # nada de CPF completo ou hash na API
    texto = json.dumps(lista) + json.dumps(ficha) + json.dumps(est)
    assert "cpf_hash" not in texto
