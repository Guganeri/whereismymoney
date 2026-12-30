import pytest

from wimm import normaliza as n

# CPF/CNPJ fictícios com dígitos verificadores válidos (gerados para teste, não pertencem a ninguém
# conhecido): base 123456789 → 12345678909; CNPJ base 112223330001 → 11222333000181.
CPF = "12345678909"
CNPJ = "11222333000181"


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("José da Silva", "JOSE DA SILVA"),
        ("  joão   PEREIRA  ", "JOAO PEREIRA"),
        ("Maria d'Ávila-Neto", "MARIA D AVILA NETO"),
        ("ÇÃÕÉÍÚÜ ñ", "CAOEIUU N"),
        ("Dr. Fulano 2", "DR FULANO"),
        ("", None),
        (None, None),
        ("#NULO#", None),
        ("123", None),
    ],
)
def test_normalizar_nome(entrada, esperado):
    assert n.normalizar_nome(entrada) == esperado


def test_cpf_valido_e_normalizacao():
    assert n.cpf_valido(CPF)
    assert n.cpf_valido("123.456.789-09")
    assert not n.cpf_valido("12345678900")  # dígito verificador errado
    assert not n.cpf_valido("11111111111")  # repetido
    assert n.normalizar_cpf("123.456.789-09") == CPF
    assert n.normalizar_cpf(None) is None
    assert n.normalizar_cpf("-4") is None  # código "não divulgável" do TSE
    assert n.normalizar_cpf("#NULO") is None
    assert n.normalizar_cpf("123456789012") is None  # 12 dígitos


def test_cpf_com_zero_a_esquerda_perdido():
    # 00000000191 é válido; fontes que gravam como número devolvem "191"
    assert n.normalizar_cpf("191") == "00000000191"


def test_cpf_hash_usa_sal_e_e_estavel():
    h1 = n.cpf_hash(CPF, "sal-a")
    assert h1 == n.cpf_hash("123.456.789-09", "sal-a")
    assert h1 != n.cpf_hash(CPF, "sal-b")
    assert len(h1) == 64 and CPF not in h1
    assert n.cpf_hash("invalido", "sal-a") is None


def test_cpf_hash_exige_sal():
    with pytest.raises(ValueError):
        n.cpf_hash(CPF, "")


def test_cpf_meio6_e_mascarado():
    assert n.cpf_meio6(CPF) == "456789"
    assert n.cpf_mascarado(CPF) == "***.456.789-**"
    assert n.cpf_meio6("x") is None and n.cpf_mascarado(None) is None


@pytest.mark.parametrize(
    ("mascarado", "meio"),
    [("***.456.789-**", "456789"), ("***456789**", "456789"), ("456789", None), (None, None)],
)
def test_meio6_de_fontes_mascaradas(mascarado, meio):
    assert n.meio6_de_mascarado(mascarado) == meio


def test_meio6_casa_com_mascarado_da_receita():
    # o que permite casar o CPF completo do TSE com o sócio mascarado da Receita
    assert n.cpf_meio6(CPF) == n.meio6_de_mascarado("***456789**")


def test_cnpj():
    assert n.cnpj_valido(CNPJ)
    assert n.cnpj_valido("11.222.333/0001-81")
    assert not n.cnpj_valido("11222333000180")
    assert not n.cnpj_valido("00000000000000")
    assert n.normalizar_cnpj("11.222.333/0001-81") == CNPJ
    assert n.normalizar_cnpj("-1") is None
    assert n.cnpj_basico(CNPJ) == "11222333"
    assert n.formatar_cnpj(CNPJ) == "11.222.333/0001-81"


def test_cnpj_com_zero_a_esquerda_perdido():
    cnpj = "00000000000191"  # Banco do Brasil (CNPJ público de órgão)
    assert n.normalizar_cnpj("191") == cnpj
    assert n.cnpj_basico("191") == "00000000"


def test_normalizar_documento():
    assert n.normalizar_documento("123.456.789-09") == ("cpf", CPF)
    assert n.normalizar_documento("11.222.333/0001-81") == ("cnpj", CNPJ)
    assert n.normalizar_documento("lixo") == (None, None)


def test_titulo():
    assert n.normalizar_titulo("023227491244") == "023227491244"
    assert n.normalizar_titulo("23227491244") == "023227491244"
    assert n.normalizar_titulo("-4") is None
    h = n.titulo_hash("023227491244", "s")
    assert h == n.titulo_hash("23227491244", "s") and "023227491244" not in h


def test_hash_linha():
    assert n.hash_linha("a", None, 1) == n.hash_linha("a", None, 1)
    assert n.hash_linha("a", "b") != n.hash_linha("ab", "")
