"""TSE — candidatos eleitos → pessoa, politico, mandato.

Fluxo por ano de eleição:
1. Leitura parcial do ZIP nacional ``consulta_cand_<ano>.zip``: baixa só o CSV da UF.
2. Bruto: grava o CSV original (contém CPF completo; fica só na máquina local).
3. Staging: Parquet ``uf=XX/ano=AAAA`` com todos os candidatos, já sem CPF completo.
4. Núcleo: só os eleitos cujo mandato alcança o período do projeto (padrão: a partir de 2021).

Identidade da pessoa: o título de eleitor (com sal) liga candidaturas de anos diferentes, inclusive
2024, quando o TSE deixou de divulgar o CPF. Grupos que compartilham CPF também são unidos.
"""

from __future__ import annotations

import hashlib
import io
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import httpx
import polars as pl

from wimm.camadas import gravar_bruto, gravar_staging, ler_staging
from wimm.config import Config, obter_sal
from wimm.db import registrar_coleta, ultima_coleta_ok
from wimm.fontes import fonte
from wimm.http import extrair_membro_zip_remoto, requisitar, versao_remota
from wimm.normaliza import (
    cpf_hash,
    cpf_mascarado,
    cpf_meio6,
    hash_linha,
    normalizar_nome,
    titulo_hash,
)

FONTE_ID = "tse_candidatos"
# 2014 e 2018: mandatos de senador/deputado/governador que ainda estavam em curso em 2021–2022.
ANOS_PADRAO = (2014, 2018, 2020, 2022, 2024)
SITUACOES_ELEITO = {"ELEITO", "ELEITO POR QP", "ELEITO POR MÉDIA", "ELEITO POR MEDIA"}

# DS_CARGO do TSE → (cargo, esfera, poder)
CARGOS: dict[str, tuple[str, str, str]] = {
    "DEPUTADO FEDERAL": ("deputado_federal", "federal", "legislativo"),
    "SENADOR": ("senador", "federal", "legislativo"),
    "1º SUPLENTE": ("suplente_senador", "federal", "legislativo"),
    "2º SUPLENTE": ("suplente_senador", "federal", "legislativo"),
    "GOVERNADOR": ("governador", "estadual", "executivo"),
    "VICE-GOVERNADOR": ("vice_governador", "estadual", "executivo"),
    "DEPUTADO ESTADUAL": ("deputado_estadual", "estadual", "legislativo"),
    "DEPUTADO DISTRITAL": ("deputado_distrital", "estadual", "legislativo"),
    "PREFEITO": ("prefeito", "municipal", "executivo"),
    "VICE-PREFEITO": ("vice_prefeito", "municipal", "executivo"),
    "VEREADOR": ("vereador", "municipal", "legislativo"),
}

COLUNAS_STAGING = [
    "uf",
    "ano_eleicao",
    "cd_eleicao",
    "ds_eleicao",
    "tipo_eleicao",
    "dt_eleicao",
    "turno",
    "sg_ue",
    "nm_ue",
    "nm_ue_normalizado",
    "ds_cargo",
    "sq_candidato",
    "nr_candidato",
    "nome",
    "nome_normalizado",
    "nome_urna",
    "cpf_hash",
    "cpf_meio6",
    "cpf_mascarado",
    "titulo_hash",
    "data_nascimento",
    "sg_partido",
    "situacao_totalizacao",
    "eleito",
    "fonte_id",
    "coleta_id",
    "url_origem",
    "coletado_em",
    "hash_linha",
]


# ------------------------------------------------------------------ staging


def _data_br(valor: str | None) -> date | None:
    if not valor or valor.startswith("#"):
        return None
    try:
        return datetime.strptime(valor, "%d/%m/%Y").date()
    except ValueError:
        return None


def transformar_csv(
    conteudo: bytes, sal: str, coleta_id: int, url_origem: str, coletado_em: datetime
) -> pl.DataFrame:
    """CSV ``consulta_cand`` (latin-1, ``;``) → DataFrame de staging, sem CPF nem título em claro."""
    texto = conteudo.decode("latin-1")
    bruto = pl.read_csv(io.StringIO(texto), separator=";", infer_schema=False, quote_char='"')
    if "NR_CPF_CANDIDATO" not in bruto.columns or "SQ_CANDIDATO" not in bruto.columns:
        raise ValueError(f"layout inesperado do TSE: {bruto.columns[:8]}…")
    linhas = []
    for r in bruto.iter_rows(named=True):
        cpf = r.get("NR_CPF_CANDIDATO")
        situacao = (r.get("DS_SIT_TOT_TURNO") or "").strip()
        linha = {
            "uf": r["SG_UF"],
            "ano_eleicao": int(r["ANO_ELEICAO"]),
            "cd_eleicao": r.get("CD_ELEICAO"),
            "ds_eleicao": r.get("DS_ELEICAO"),
            "tipo_eleicao": r.get("NM_TIPO_ELEICAO"),
            "dt_eleicao": _data_br(r.get("DT_ELEICAO")),
            "turno": int(r.get("NR_TURNO") or 1),
            "sg_ue": r.get("SG_UE"),
            "nm_ue": r.get("NM_UE"),
            "nm_ue_normalizado": normalizar_nome(r.get("NM_UE")),
            "ds_cargo": (r.get("DS_CARGO") or "").strip().upper(),
            "sq_candidato": r["SQ_CANDIDATO"],
            "nr_candidato": r.get("NR_CANDIDATO"),
            "nome": (r.get("NM_CANDIDATO") or "").strip(),
            "nome_normalizado": normalizar_nome(r.get("NM_CANDIDATO")),
            "nome_urna": (r.get("NM_URNA_CANDIDATO") or "").strip() or None,
            "cpf_hash": cpf_hash(cpf, sal),
            "cpf_meio6": cpf_meio6(cpf),
            "cpf_mascarado": cpf_mascarado(cpf),
            "titulo_hash": titulo_hash(r.get("NR_TITULO_ELEITORAL_CANDIDATO"), sal),
            "data_nascimento": _data_br(r.get("DT_NASCIMENTO")),
            "sg_partido": r.get("SG_PARTIDO"),
            "situacao_totalizacao": situacao,
            "eleito": situacao.upper() in SITUACOES_ELEITO,
            "fonte_id": FONTE_ID,
            "coleta_id": coleta_id,
            "url_origem": url_origem,
            "coletado_em": coletado_em,
        }
        linha["hash_linha"] = hash_linha(*(linha[c] for c in COLUNAS_STAGING[:-5]))
        linhas.append(linha)
    return pl.DataFrame(linhas, schema_overrides={"coleta_id": pl.Int64}).select(COLUNAS_STAGING)


# ------------------------------------------------------------------ coleta


def coletar_ano(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    ano: int,
    uf: str,
    forcar: bool = False,
) -> int:
    """Baixa (se mudou) o CSV da UF para o ano e regrava a partição de staging. Devolve nº de linhas."""
    sal = obter_sal(cfg)
    url = fonte(FONTE_ID)["url_base"].format(ano=ano)
    membro_esperado = f"consulta_cand_{ano}_{uf}.csv".lower()
    parametro = f"ano={ano} uf={uf}"
    with registrar_coleta(con, FONTE_ID, parametro) as reg:
        reg.url_origem = url
        versao = versao_remota(requisitar(http, "HEAD", url))
        anterior = ultima_coleta_ok(con, FONTE_ID, parametro)
        arquivo_anterior = cfg.data_dir / anterior[2] if anterior else None
        if (
            not forcar
            and anterior
            and anterior[1] == versao
            and arquivo_anterior
            and arquivo_anterior.exists()
        ):
            conteudo = arquivo_anterior.read_bytes()
            reg.arquivo_bruto = anterior[2]
            reg.sha256_arquivo = hashlib.sha256(conteudo).hexdigest()
            reg.status_final = "sem_mudanca"
        else:
            nome, conteudo, remoto = extrair_membro_zip_remoto(
                http, url, lambda n: Path(n).name.lower() == membro_esperado
            )
            reg.arquivo_bruto, reg.sha256_arquivo = gravar_bruto(
                cfg, FONTE_ID, Path(nome).name, conteudo
            )
            reg.extras["bytes_baixados"] = remoto.bytes_baixados
        reg.versao_remota = versao
        df = transformar_csv(conteudo, sal, reg.coleta_id, url, datetime.now(UTC))
        if df.height == 0:
            raise ValueError(f"arquivo do TSE {ano}/{uf} sem linhas")
        gravar_staging(cfg, FONTE_ID, uf, ano, "candidatos", df)
        reg.qtd_linhas = df.height
    return df.height


# ------------------------------------------------------------------ núcleo


def periodo_mandato(
    cargo: str, ano: int, tipo_eleicao: str | None, dt_eleicao: date | None
) -> tuple[date, date, str | None]:
    """Início e fim previstos do mandato. Cassações/renúncias não são conhecidas pelo TSE."""
    obs = None
    if cargo in ("prefeito", "vice_prefeito", "vereador"):
        inicio, fim = date(ano + 1, 1, 1), date(ano + 4, 12, 31)
    elif cargo in ("governador", "vice_governador"):
        # EC 111/2021: eleitos a partir de 2026 tomam posse em 6/jan; o mandato eleito em 2022
        # termina em 5/jan/2027.
        inicio = date(ano + 1, 1, 6) if ano >= 2026 else date(ano + 1, 1, 1)
        fim = date(ano + 5, 1, 5) if ano >= 2022 else date(ano + 4, 12, 31)
    elif cargo in ("senador", "suplente_senador"):
        inicio, fim = date(ano + 1, 2, 1), date(ano + 9, 1, 31)
        if cargo == "suplente_senador":
            obs = "Eleito como suplente; o exercício efetivo do mandato vem dos dados do Senado."
    else:  # deputados
        inicio, fim = date(ano + 1, 2, 1), date(ano + 5, 1, 31)
    if tipo_eleicao and "SUPLEMENTAR" in tipo_eleicao.upper() and dt_eleicao:
        inicio = max(inicio, dt_eleicao)
        obs = "Eleição suplementar: início aproximado pela data da eleição."
    return inicio, fim, obs


def _id(prefixo: str, chave: str) -> str:
    return f"{prefixo}_{hashlib.sha256(chave.encode()).hexdigest()[:16]}"


def _agrupar_pessoas(eleitos: list[dict]) -> dict[int, str]:
    """Une candidaturas da mesma pessoa (mesmo título OU mesmo CPF). Devolve índice → chave."""
    pai = list(range(len(eleitos)))

    def raiz(i: int) -> int:
        while pai[i] != i:
            pai[i] = pai[pai[i]]
            i = pai[i]
        return i

    vistos: dict[tuple[str, str], int] = {}
    for i, e in enumerate(eleitos):
        for campo in ("titulo_hash", "cpf_hash"):
            valor = e.get(campo)
            if not valor:
                continue
            if (campo, valor) in vistos:
                pai[raiz(i)] = raiz(vistos[(campo, valor)])
            else:
                vistos[(campo, valor)] = i
    chaves: dict[int, str] = {}
    grupos: dict[int, list[int]] = {}
    for i in range(len(eleitos)):
        grupos.setdefault(raiz(i), []).append(i)
    for membros in grupos.values():
        # chave estável: menor identificador disponível no grupo
        candidatos = sorted(
            f"t:{eleitos[m]['titulo_hash']}" for m in membros if eleitos[m].get("titulo_hash")
        ) or sorted(f"c:{eleitos[m]['cpf_hash']}" for m in membros if eleitos[m].get("cpf_hash"))
        chave = candidatos[0] if candidatos else f"sq:{eleitos[membros[0]]['sq_candidato']}"
        for m in membros:
            chaves[m] = chave
    return chaves


def montar_nucleo(cfg: Config, con: duckdb.DuckDBPyConnection, uf: str) -> dict[str, int]:
    """Reconstrói pessoa/politico/mandato da UF a partir de todo o staging do TSE."""
    staging = ler_staging(cfg, FONTE_ID, uf)
    if staging.is_empty():
        raise RuntimeError(f"sem staging do TSE para {uf}; rode a coleta antes")
    municipios = dict(
        con.execute(
            "SELECT nome_normalizado, cod_ibge FROM municipio WHERE uf = ?", [uf]
        ).fetchall()
    )
    inicio_periodo = date.fromisoformat(cfg.inicio_periodo)

    eleitos = []
    for r in staging.filter(pl.col("eleito")).sort(["ano_eleicao", "turno"]).iter_rows(named=True):
        mapeado = CARGOS.get(r["ds_cargo"])
        if mapeado is None:
            continue
        cargo, esfera, poder = mapeado
        inicio, fim, obs = periodo_mandato(
            cargo, r["ano_eleicao"], r["tipo_eleicao"], r["dt_eleicao"]
        )
        if fim < inicio_periodo:
            continue
        eleitos.append(
            {
                **r,
                "cargo": cargo,
                "esfera": esfera,
                "poder": poder,
                "inicio": inicio,
                "fim": fim,
                "obs": obs,
            }
        )

    chaves = _agrupar_pessoas(eleitos)
    pessoas: dict[str, dict] = {}
    politicos: dict[str, dict] = {}
    mandatos: dict[str, tuple] = {}
    sem_ibge: set[str] = set()
    cod_tse: dict[str, str] = {}
    for i, e in enumerate(eleitos):  # ordenado por ano: o último sobrescreve (dado mais recente)
        pessoa_id = _id("pes", chaves[i])
        p = pessoas.setdefault(
            pessoa_id,
            {"cpf_hash": None, "cpf_meio6": None, "cpf_mascarado": None, "titulo_hash": None},
        )
        p.update(
            nome=e["nome"],
            nome_normalizado=e["nome_normalizado"],
            data_nascimento=e["data_nascimento"] or p.get("data_nascimento"),
            coleta_id=e["coleta_id"],
        )
        if e["cpf_hash"]:
            p.update(
                cpf_hash=e["cpf_hash"], cpf_meio6=e["cpf_meio6"], cpf_mascarado=e["cpf_mascarado"]
            )
        if e["titulo_hash"]:
            p["titulo_hash"] = e["titulo_hash"]
        pol = politicos.setdefault(pessoa_id, {"sq": []})
        pol.update(nome_urna=e["nome_urna"], partido=e["sg_partido"], coleta_id=e["coleta_id"])
        pol["sq"].append(e["sq_candidato"])

        cod_ibge = nome_mun = None
        if e["esfera"] == "municipal":
            nome_mun = e["nm_ue"]
            cod_ibge = municipios.get(e["nm_ue_normalizado"])
            if cod_ibge is None:
                sem_ibge.add(e["nm_ue"])
        mandato_id = f"tse_{e['ano_eleicao']}_{e['sq_candidato']}"
        mandatos[mandato_id] = (
            mandato_id,
            pessoa_id,
            e["uf"],
            e["esfera"],
            e["poder"],
            e["cargo"],
            cod_ibge,
            nome_mun,
            None,
            e["inicio"],
            e["fim"],
            e["ano_eleicao"],
            e["sg_partido"],
            e["situacao_totalizacao"],
            e["sq_candidato"],
            e["obs"],
            FONTE_ID,
            e["coleta_id"],
            e["url_origem"],
            e["coletado_em"],
            e["hash_linha"],
        )
        if cod_ibge and e["sg_ue"]:
            cod_tse[cod_ibge] = e["sg_ue"]

    con.execute("BEGIN")
    try:
        con.execute("DELETE FROM mandato WHERE fonte_id = ? AND uf = ?", [FONTE_ID, uf])
        ids = list(pessoas)
        con.execute("DELETE FROM politico WHERE list_contains(?, pessoa_id)", [ids])
        con.execute("DELETE FROM pessoa WHERE list_contains(?, pessoa_id)", [ids])
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    if cod_tse:  # vazio quando só eleições gerais (sem municipais) foram carregadas
        con.executemany(
            "UPDATE municipio SET cod_tse = ? WHERE cod_ibge = ?",
            [(tse, ibge) for ibge, tse in cod_tse.items()],
        )
    con.executemany(
        """INSERT INTO pessoa (pessoa_id, nome, nome_normalizado, cpf_hash, cpf_meio6,
               cpf_mascarado, titulo_hash, data_nascimento, fonte_id, coleta_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                pid,
                p["nome"],
                p["nome_normalizado"],
                p["cpf_hash"],
                p["cpf_meio6"],
                p["cpf_mascarado"],
                p["titulo_hash"],
                p["data_nascimento"],
                FONTE_ID,
                p["coleta_id"],
            )
            for pid, p in pessoas.items()
        ],
    )
    con.executemany(
        """INSERT INTO politico (pessoa_id, nome_urna, partido_atual, sq_candidato_tse,
               fonte_id, coleta_id) VALUES (?, ?, ?, ?, ?, ?)""",
        [
            (pid, p["nome_urna"], p["partido"], p["sq"], FONTE_ID, p["coleta_id"])
            for pid, p in politicos.items()
        ],
    )
    con.executemany(f"INSERT INTO mandato VALUES ({', '.join('?' * 21)})", list(mandatos.values()))
    return {
        "pessoas": len(pessoas),
        "politicos": len(politicos),
        "mandatos": len(mandatos),
        "municipios_sem_ibge": len(sem_ibge),
    }


def coletar(
    cfg: Config,
    con: duckdb.DuckDBPyConnection,
    http: httpx.Client,
    uf: str,
    anos: tuple[int, ...] = ANOS_PADRAO,
    forcar: bool = False,
) -> dict[str, int]:
    linhas = {f"staging_{ano}": coletar_ano(cfg, con, http, ano, uf, forcar) for ano in anos}
    return {**linhas, **montar_nucleo(cfg, con, uf)}
