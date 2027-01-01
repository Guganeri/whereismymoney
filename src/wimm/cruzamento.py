"""Motor de cruzamento v1: roda as regras em ``wimm/regras/*.sql`` e grava ``indicio``.

Cada regra é um arquivo SQL que devolve linhas com as colunas:
``regra, nivel, pessoa_id, cnpj_basico, empresa_nome, pessoa_ligada_nome, tipo_ligacao,
descricao, valor, periodo_inicio, periodo_fim, evidencias`` — onde ``evidencias`` é uma lista de
structs ``{tabela, chave, fonte_id, url_origem, coletado_em, descricao}`` apontando os registros
das fontes oficiais que sustentam o indício.

O resultado é recalculado por completo a cada execução (por UF): as regras são determinísticas e
mudar uma regra exige reprocessar tudo. ``versao_regra`` fica gravada em cada indício.

Princípios (documento de regras da Fase 1):
- nível nunca sobe por soma de baixos;
- todo indício tem evidências com link da fonte;
- B2 (sanção) é sinal adicional, não vínculo;
- A2 exige CPF mascarado do assessor (folha do Estado); M5 usa o CNPJ mascarado da ALPB.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from importlib import resources

import duckdb

VERSOES = {
    "A1": "A1-v1",
    "A2": "A2-v1",
    "A3": "A3-v2",  # v2: contratos do órgão chefiado pelo político entram como recebimento
    "M1": "M1-v2",  # v2: assessor com CPF mascarado fica com a A2
    "M5": "M5-v1",
    "B1": "B1-v2",
    "B2": "B2-v2",
}
NIVEIS = {"alto": 1, "medio": 2, "baixo": 3, "sinal": 4}
ESFERAS_PADRAO = ("federal", "estadual")
TOP_SOBRENOMES_COMUNS = 300


def _sql(nome: str) -> str:
    return (resources.files("wimm") / "regras" / nome).read_text(encoding="utf-8")


def arquivos_regras() -> list[str]:
    pasta = resources.files("wimm") / "regras"
    return sorted(
        p.name for p in pasta.iterdir() if p.name.endswith(".sql") and p.name[:2] in VERSOES
    )


def _sem_comentarios(sql: str) -> str:
    return "\n".join(linha for linha in sql.splitlines() if not linha.strip().startswith("--"))


def _parametros(sql: str, params: dict) -> dict:
    return {k: v for k, v in params.items() if re.search(rf"\${k}\b", sql)}


def _executar_script(con, sql: str, params: dict) -> None:
    for comando in _sem_comentarios(sql).split(";"):
        if comando.strip():
            con.execute(comando, _parametros(comando, params))


def _id_indicio(uf: str, regra: str, pessoa_id: str, cnpj: str | None, ligado: str | None) -> str:
    chave = f"{uf}|{regra}|{pessoa_id}|{cnpj or ''}|{ligado or ''}"
    return f"ind_{hashlib.sha256(chave.encode()).hexdigest()[:20]}"


def cruzar(
    con: duckdb.DuckDBPyConnection,
    uf: str,
    esferas: tuple[str, ...] = ESFERAS_PADRAO,
    top_comuns: int = TOP_SOBRENOMES_COMUNS,
) -> dict[str, int]:
    """Recalcula os indícios da UF para as esferas dadas. Devolve contagem por regra."""
    params = {"uf": uf, "esferas": list(esferas), "top_comuns": top_comuns}
    _executar_script(con, _sql("000_bases.sql"), params)

    gerado_em = datetime.now(UTC).replace(tzinfo=None)
    indicios: list[tuple] = []
    evidencias: list[tuple] = []
    contagem: dict[str, int] = {}
    for arquivo in arquivos_regras():
        sql = _sem_comentarios(_sql(arquivo)).strip().rstrip(";")
        cur = con.execute(sql, _parametros(sql, params))
        colunas = [d[0] for d in cur.description]
        for valores in cur.fetchall():
            r = dict(zip(colunas, valores, strict=True))
            regra = r["regra"]
            indicio_id = _id_indicio(
                uf, regra, r["pessoa_id"], r["cnpj_basico"], r["pessoa_ligada_nome"]
            )
            indicios.append(
                (
                    indicio_id,
                    uf,
                    regra,
                    r["nivel"],
                    r["pessoa_id"],
                    r["cnpj_basico"],
                    r["empresa_nome"],
                    r["pessoa_ligada_nome"],
                    r["tipo_ligacao"],
                    r["descricao"],
                    r["valor"],
                    r["periodo_inicio"],
                    r["periodo_fim"],
                    VERSOES[regra],
                    gerado_em,
                )
            )
            for ordem, ev in enumerate(r["evidencias"] or [], start=1):
                evidencias.append(
                    (
                        indicio_id,
                        ordem,
                        ev["tabela"],
                        str(ev["chave"]),
                        ev["fonte_id"],
                        ev["url_origem"],
                        ev["coletado_em"],
                        ev["descricao"],
                    )
                )
            contagem[regra] = contagem.get(regra, 0) + 1

    # um mesmo id pode surgir duas vezes se a regra devolver linhas repetidas: fica a primeira
    unicos = {i[0]: i for i in reversed(indicios)}
    ids_validos = set(unicos)
    vistos: set[tuple[str, int]] = set()
    evid_unicas = []
    for e in evidencias:
        if e[0] in ids_validos and (e[0], e[1]) not in vistos:
            vistos.add((e[0], e[1]))
            evid_unicas.append(e)

    con.execute("BEGIN")
    try:
        con.execute(
            "DELETE FROM indicio_evidencia WHERE indicio_id IN "
            "(SELECT indicio_id FROM indicio WHERE uf = ?)",
            [uf],
        )
        con.execute("DELETE FROM indicio WHERE uf = ?", [uf])
        if unicos:
            con.executemany(
                f"INSERT INTO indicio VALUES ({', '.join('?' * 15)})", list(unicos.values())
            )
        if evid_unicas:
            con.executemany(
                f"INSERT INTO indicio_evidencia VALUES ({', '.join('?' * 8)})", evid_unicas
            )
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return {regra: contagem.get(regra, 0) for regra in VERSOES}
