from datetime import date

import polars as pl
import pytest
from conftest import cpf_ficticio, csv_tse, linha_tse, municipios_ibge, zip_tse

from wimm.conectores import ibge_municipios, tse_candidatos
from wimm.db import conectar, publicar
from wimm.fontes import fonte

URL_TSE = fonte("tse_candidatos")["url_base"]
URL_IBGE = fonte("ibge_municipios")["url_base"].format(uf="PB")

CPF_SEN, CPF_DEP, CPF_GOV, CPF_VER, CPF_ANTIGO, CPF_SEN14, CPF_PREF = (
    cpf_ficticio(i)
    for i in (111111112, 222222223, 333333334, 444444445, 555555556, 666666667, 777777778)
)


def _eleicoes() -> dict[int, list[dict]]:
    gerais = {"TP_ABRANGENCIA": "ESTADUAL", "SG_UE": "PB", "NM_UE": "PARAÍBA"}
    jp = {"SG_UE": "20516", "NM_UE": "JOÃO PESSOA"}
    return {
        2014: [
            linha_tse(
                ANO_ELEICAO=2014,
                DS_CARGO="DEPUTADO FEDERAL",
                SQ_CANDIDATO=1401,
                NM_CANDIDATO="Antigo Deputado",
                NR_CPF_CANDIDATO=CPF_ANTIGO,
                NR_TITULO_ELEITORAL_CANDIDATO="000000000101",
                DS_SIT_TOT_TURNO="ELEITO POR QP",
                **gerais,
            ),
            linha_tse(
                ANO_ELEICAO=2014,
                DS_CARGO="SENADOR",
                SQ_CANDIDATO=1402,
                NM_CANDIDATO="Senador Antigo",
                NR_CPF_CANDIDATO=CPF_SEN14,
                NR_TITULO_ELEITORAL_CANDIDATO="000000000102",
                DS_SIT_TOT_TURNO="ELEITO",
                **gerais,
            ),
        ],
        2018: [
            linha_tse(
                ANO_ELEICAO=2018,
                DS_CARGO="SENADOR",
                SQ_CANDIDATO=1801,
                NM_CANDIDATO="Senadora Exemplo",
                NM_URNA_CANDIDATO="SENADORA",
                NR_CPF_CANDIDATO=CPF_SEN,
                NR_TITULO_ELEITORAL_CANDIDATO="000000000201",
                DS_SIT_TOT_TURNO="ELEITO",
                **gerais,
            ),
            linha_tse(
                ANO_ELEICAO=2018,
                DS_CARGO="DEPUTADO FEDERAL",
                SQ_CANDIDATO=1802,
                NM_CANDIDATO="Deputado Exemplo",
                NR_CPF_CANDIDATO=CPF_DEP,
                NR_TITULO_ELEITORAL_CANDIDATO="000000000202",
                SG_PARTIDO="AAA",
                DS_SIT_TOT_TURNO="ELEITO POR MÉDIA",
                **gerais,
            ),
            linha_tse(
                ANO_ELEICAO=2018,
                DS_CARGO="GOVERNADOR",
                SQ_CANDIDATO=1803,
                NM_CANDIDATO="Governador Exemplo",
                NR_CPF_CANDIDATO=CPF_GOV,
                NR_TITULO_ELEITORAL_CANDIDATO="000000000203",
                DS_SIT_TOT_TURNO="ELEITO",
                **gerais,
            ),
        ],
        2020: [
            linha_tse(
                ANO_ELEICAO=2020,
                DS_CARGO="VEREADOR",
                SQ_CANDIDATO=2001,
                NM_CANDIDATO="Vereadora Conceição",
                NR_CPF_CANDIDATO=CPF_VER,
                NR_TITULO_ELEITORAL_CANDIDATO="000000000301",
                DS_SIT_TOT_TURNO="ELEITO POR QP",
                **jp,
            ),
            linha_tse(
                ANO_ELEICAO=2020,
                DS_CARGO="VEREADOR",
                SQ_CANDIDATO=2002,
                NM_CANDIDATO="Suplente Qualquer",
                NR_CPF_CANDIDATO=cpf_ficticio(888888889),
                NR_TITULO_ELEITORAL_CANDIDATO="000000000302",
                DS_SIT_TOT_TURNO="SUPLENTE",
                **jp,
            ),
            linha_tse(
                ANO_ELEICAO=2020,
                DS_CARGO="PREFEITO",
                SQ_CANDIDATO=2003,
                NM_TIPO_ELEICAO="ELEIÇÃO SUPLEMENTAR",
                DT_ELEICAO="06/06/2021",
                NM_CANDIDATO="Prefeito Suplementar",
                NR_CPF_CANDIDATO=CPF_PREF,
                NR_TITULO_ELEITORAL_CANDIDATO="000000000303",
                DS_SIT_TOT_TURNO="ELEITO",
                SG_UE="19461",
                NM_UE="CAMPINA GRANDE",
            ),
        ],
        2022: [
            linha_tse(
                ANO_ELEICAO=2022,
                DS_CARGO="DEPUTADO FEDERAL",
                SQ_CANDIDATO=2201,
                NM_CANDIDATO="Deputado Exemplo",
                NR_CPF_CANDIDATO=CPF_DEP,
                NR_TITULO_ELEITORAL_CANDIDATO="000000000202",
                SG_PARTIDO="BBB",
                DS_SIT_TOT_TURNO="ELEITO POR QP",
                **gerais,
            ),
        ],
        2024: [
            # 2024: TSE não divulga CPF ("-4"); a ligação com 2020 é pelo título de eleitor
            linha_tse(
                ANO_ELEICAO=2024,
                DS_CARGO="VEREADOR",
                SQ_CANDIDATO=2401,
                NM_CANDIDATO="Vereadora Conceição",
                NR_CPF_CANDIDATO="-4",
                NR_TITULO_ELEITORAL_CANDIDATO="000000000301",
                DS_SIT_TOT_TURNO="ELEITO",
                **jp,
            ),
        ],
    }


@pytest.fixture
def publicado(servidor):
    servidor.publicar(URL_IBGE, municipios_ibge())
    for ano, linhas in _eleicoes().items():
        servidor.publicar(
            URL_TSE.format(ano=ano), zip_tse(ano, {f"consulta_cand_{ano}_PB.csv": csv_tse(linhas)})
        )
    return servidor


def _coletar(cfg, http):
    con = conectar(cfg)
    ibge_municipios.coletar(cfg, con, http, "PB")
    resumo = tse_candidatos.coletar(cfg, con, http, "PB", (2014, 2018, 2020, 2022, 2024))
    return con, resumo


def test_coleta_completa_popula_nucleo(cfg, http, publicado):
    con, resumo = _coletar(cfg, http)

    assert resumo["staging_2020"] == 3
    # 2014 deputado (fim 2019) fica fora; suplente de vereador não é eleito
    assert resumo["mandatos"] == 8
    assert resumo["pessoas"] == 6
    assert resumo["municipios_sem_ibge"] == 0

    cargos = dict(con.execute("SELECT cargo, count(*) FROM mandato GROUP BY 1").fetchall())
    assert cargos == {
        "senador": 2,
        "deputado_federal": 2,
        "governador": 1,
        "vereador": 2,
        "prefeito": 1,
    }

    # mesma vereadora em 2020 (com CPF) e 2024 (sem CPF) → uma pessoa só, CPF preservado
    linhas = con.execute(
        """SELECT p.pessoa_id, p.cpf_mascarado, p.cpf_meio6, m.ano_eleicao, m.cod_ibge_municipio
           FROM mandato m JOIN pessoa p USING (pessoa_id) WHERE m.cargo = 'vereador'
           ORDER BY m.ano_eleicao"""
    ).fetchall()
    assert len({linha[0] for linha in linhas}) == 1
    assert linhas[0][1] == f"***.{CPF_VER[3:6]}.{CPF_VER[6:9]}-**"
    assert linhas[0][2] == CPF_VER[3:9]
    assert [linha[4] for linha in linhas] == ["2507507", "2507507"]

    # deputado reeleito: uma pessoa, partido atual = o mais recente
    assert con.execute(
        "SELECT partido_atual, len(sq_candidato_tse) FROM politico JOIN pessoa USING (pessoa_id) "
        "WHERE nome_normalizado = 'DEPUTADO EXEMPLO'"
    ).fetchone() == ("BBB", 2)

    # períodos
    assert con.execute(
        "SELECT inicio, fim, observacao IS NOT NULL FROM mandato WHERE cargo = 'prefeito'"
    ).fetchone() == (date(2021, 6, 6), date(2024, 12, 31), True)
    assert con.execute("SELECT inicio, fim FROM mandato WHERE cargo = 'governador'").fetchone() == (
        date(2019, 1, 1),
        date(2022, 12, 31),
    )

    # rastreio de fonte em todo mandato
    assert (
        con.execute(
            "SELECT count(*) FROM mandato WHERE fonte_id IS NULL OR coleta_id IS NULL "
            "OR url_origem IS NULL OR coletado_em IS NULL"
        ).fetchone()[0]
        == 0
    )
    status = con.execute("SELECT DISTINCT status FROM coleta").fetchall()
    assert status == [("ok",)]


def test_cpf_completo_nunca_sai_do_bruto(cfg, http, publicado):
    con, _ = _coletar(cfg, http)
    cpfs = [CPF_SEN, CPF_DEP, CPF_GOV, CPF_VER, CPF_SEN14, CPF_PREF]

    staging = pl.concat(
        [
            pl.read_parquet(p, hive_partitioning=False)
            for p in (cfg.staging_dir / "tse_candidatos").glob("**/*.parquet")
        ],
        how="diagonal_relaxed",
    )
    texto_staging = staging.cast(pl.Utf8, strict=False).write_csv()
    for tabela in ("pessoa", "politico", "mandato"):
        texto = con.execute(f"SELECT * FROM {tabela}").fetchall().__repr__()
        for cpf in cpfs:
            assert cpf not in texto, tabela
    for cpf in cpfs:
        assert cpf not in texto_staging
    # o bruto (só local) guarda o original
    brutos = list((cfg.bruto_dir / "tse_candidatos").glob("**/*.csv"))
    assert any(CPF_VER.encode() in b.read_bytes() for b in brutos)


def test_leitura_parcial_nao_baixa_zip_inteiro(cfg, http, publicado):
    _coletar(cfg, http)
    total_zips = sum(len(v) for k, v in publicado.arquivos.items() if k.endswith(".zip"))
    # cada ZIP tem ~3 MB de outra UF que não deve ser baixada
    assert publicado.bytes_enviados < total_zips / 4


def test_recoleta_sem_mudanca_nao_baixa_de_novo(cfg, http, publicado):
    con, primeiro = _coletar(cfg, http)
    publicado.bytes_enviados = 0
    resumo = tse_candidatos.coletar(cfg, con, http, "PB", (2020, 2024))
    assert publicado.bytes_enviados == 0
    assert resumo["mandatos"] == primeiro["mandatos"]
    ultimos = con.execute(
        "SELECT status FROM coleta WHERE fonte_id = 'tse_candidatos' ORDER BY coleta_id DESC LIMIT 2"
    ).fetchall()
    assert ultimos == [("sem_mudanca",), ("sem_mudanca",)]


def test_publicar_gera_copia_somente_leitura(cfg, http, publicado):
    import duckdb

    con, _ = _coletar(cfg, http)
    destino = publicar(cfg, con)
    leitura = duckdb.connect(str(destino), read_only=True)
    assert leitura.execute("SELECT count(*) FROM mandato").fetchone()[0] == 8
    leitura.close()


def test_falha_registra_erro(cfg, http, servidor):
    con = conectar(cfg)
    with pytest.raises(Exception):  # noqa: B017 - qualquer erro HTTP serve
        tse_candidatos.coletar_ano(cfg, con, http, 1999, "PB")
    status, erro = con.execute("SELECT status, erro FROM coleta").fetchone()
    assert status == "erro" and "404" in erro


@pytest.mark.parametrize(
    ("cargo", "ano", "inicio", "fim"),
    [
        ("vereador", 2024, date(2025, 1, 1), date(2028, 12, 31)),
        ("deputado_estadual", 2022, date(2023, 2, 1), date(2027, 1, 31)),
        ("senador", 2022, date(2023, 2, 1), date(2031, 1, 31)),
        ("governador", 2022, date(2023, 1, 1), date(2027, 1, 5)),
        ("governador", 2026, date(2027, 1, 6), date(2031, 1, 5)),
    ],
)
def test_periodo_mandato(cargo, ano, inicio, fim):
    assert tse_candidatos.periodo_mandato(cargo, ano, "ELEIÇÃO ORDINÁRIA", None)[:2] == (
        inicio,
        fim,
    )
