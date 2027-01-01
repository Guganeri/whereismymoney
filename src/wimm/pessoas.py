"""Ligação de pessoas vindas de outras fontes (Câmara, Senado, CGU) aos políticos do TSE.

Ordem de tentativa, da mais forte para a mais fraca:
1. ``cpf_hash`` igual (Câmara traz o CPF do deputado);
2. id externo já gravado (``id_camara``/``cod_senado``);
3. nome civil normalizado igual a uma pessoa com mandato do mesmo grupo de cargos na UF;
4. nome parlamentar igual ao ``nome_urna`` do TSE no mesmo grupo de cargos.

Se nada casar (ex.: suplente que assumiu e não estava entre os eleitos), cria a pessoa e o
político com ``fonte_id`` da casa legislativa.
"""

from __future__ import annotations

import hashlib
from difflib import SequenceMatcher

import duckdb

from wimm.normaliza import normalizar_nome

CARGOS_CAMARA = ("deputado_federal",)
CARGOS_SENADO = ("senador", "suplente_senador")
CARGOS_ALPB = ("deputado_estadual",)
CARGOS_EXECUTIVO_ESTADUAL = ("governador", "vice_governador", "secretario_estadual")
COLUNA_ID = {"id_camara": "id_camara", "cod_senado": "cod_senado", "id_alpb": "id_alpb"}


def _unico(linhas: list[tuple]) -> str | None:
    ids = {linha[0] for linha in linhas}
    return ids.pop() if len(ids) == 1 else None


def encontrar_politico(
    con: duckdb.DuckDBPyConnection,
    uf: str,
    cargos: tuple[str, ...],
    *,
    nome_civil: str | None = None,
    nome_parlamentar: str | None = None,
    cpf_hash: str | None = None,
    coluna_id: str | None = None,
    id_externo: str | None = None,
) -> str | None:
    """Devolve o ``pessoa_id`` do político ou ``None`` (inclusive quando o nome é ambíguo)."""
    if cpf_hash:
        achado = _unico(
            con.execute("SELECT pessoa_id FROM pessoa WHERE cpf_hash = ?", [cpf_hash]).fetchall()
        )
        if achado:
            return achado
    if coluna_id and id_externo:
        col = COLUNA_ID[coluna_id]
        achado = _unico(
            con.execute(
                f"SELECT pessoa_id FROM politico WHERE {col} = ?", [str(id_externo)]
            ).fetchall()
        )
        if achado:
            return achado
    lista = list(cargos)
    if nome_civil and (n := normalizar_nome(nome_civil)):
        achado = _unico(
            con.execute(
                """SELECT DISTINCT p.pessoa_id FROM pessoa p JOIN mandato m USING (pessoa_id)
                   WHERE m.uf = ? AND list_contains(?, m.cargo) AND p.nome_normalizado = ?""",
                [uf, lista, n],
            ).fetchall()
        )
        if achado:
            return achado
    if nome_parlamentar and (n := normalizar_nome(nome_parlamentar)):
        linhas = con.execute(
            """SELECT DISTINCT p.pessoa_id, pol.nome_urna FROM pessoa p
               JOIN politico pol USING (pessoa_id) JOIN mandato m USING (pessoa_id)
               WHERE m.uf = ? AND list_contains(?, m.cargo)""",
            [uf, lista],
        ).fetchall()
        achado = _unico([(pid,) for pid, urna in linhas if normalizar_nome(urna) == n])
        if achado:
            return achado
    return None


_TITULOS = {
    "DR",
    "DRA",
    "DOUTOR",
    "DOUTORA",
    "DELEGADO",
    "DELEGADA",
    "CABO",
    "SARGENTO",
    "PROF",
    "PROFESSOR",
    "PROFESSORA",
    "PASTOR",
    "PASTORA",
    "CORONEL",
    "CAPITAO",
    "IRMAO",
    "IRMA",
}
_PARTICULAS = {"DA", "DE", "DO", "DAS", "DOS", "E", "D"}


def _partes(nome: str | None) -> list[str]:
    return [p for p in (normalizar_nome(nome) or "").split() if p not in _TITULOS | _PARTICULAS]


def nomes_compativeis(a: str | None, b: str | None) -> bool:
    """Mesmo nome com variação de grafia entre fontes: um contido no outro (≥ 2 palavras, mesma
    primeira palavra) ou quase igual letra a letra (≥ 0,92). Títulos (DR., DELEGADO) e partículas
    não contam.

    >>> nomes_compativeis("CAMILA ARAUJO TOSCANO DE MORAIS", "CAMILA ARAUJO TOSCANO")
    True
    >>> nomes_compativeis("DRA. PAULA", "DR. PAULA")
    True
    >>> nomes_compativeis("JOAO SILVA", "JOAO SOUZA")
    False
    """
    pa, pb = _partes(a), _partes(b)
    if not pa or not pb:
        return False
    if pa == pb:
        return True
    curto, longo = sorted((pa, pb), key=len)
    if len(curto) >= 2 and curto[0] == longo[0] and set(curto) <= set(longo):
        return True
    return SequenceMatcher(None, " ".join(pa), " ".join(pb)).ratio() >= 0.92


def encontrar_aproximado(
    con: duckdb.DuckDBPyConnection, uf: str, cargos: tuple[str, ...], nome: str | None
) -> str | None:
    """Último recurso: único político do grupo de cargos na UF com nome civil ou de urna
    compatível (ver ``nomes_compativeis``). Ambíguo → ``None``."""
    if not normalizar_nome(nome):
        return None
    achados = {
        pid
        for pid, civil, urna in con.execute(
            """SELECT DISTINCT p.pessoa_id, p.nome_normalizado, pol.nome_urna FROM pessoa p
               JOIN politico pol USING (pessoa_id) JOIN mandato m USING (pessoa_id)
               WHERE m.uf = ? AND list_contains(?, m.cargo)""",
            [uf, list(cargos)],
        ).fetchall()
        if nomes_compativeis(nome, civil) or nomes_compativeis(nome, urna)
    }
    return achados.pop() if len(achados) == 1 else None


def encontrar_por_meio6(
    con: duckdb.DuckDBPyConnection, uf: str, nome: str | None, meio6: str | None
) -> str | None:
    """Pessoa com o mesmo nome completo e os mesmos 6 dígitos centrais do CPF (fontes que mascaram
    o CPF, como a folha do Estado). Sem ``meio6``, aceita só quem tem mandato na UF e não tem
    ``cpf_meio6`` que contradiga."""
    n = normalizar_nome(nome)
    if not n:
        return None
    if meio6:
        achado = _unico(
            con.execute(
                "SELECT pessoa_id FROM pessoa WHERE nome_normalizado = ? AND cpf_meio6 = ?",
                [n, meio6],
            ).fetchall()
        )
        if achado:
            return achado
    return _unico(
        con.execute(
            """SELECT DISTINCT p.pessoa_id FROM pessoa p JOIN mandato m USING (pessoa_id)
               WHERE m.uf = ? AND p.nome_normalizado = ? AND p.cpf_meio6 IS NULL""",
            [uf, n],
        ).fetchall()
    )


def garantir_politico(
    con: duckdb.DuckDBPyConnection,
    uf: str,
    cargos: tuple[str, ...],
    *,
    fonte_id: str,
    coleta_id: int | None,
    nome_civil: str,
    nome_parlamentar: str | None = None,
    partido: str | None = None,
    cpf_hash: str | None = None,
    cpf_meio6: str | None = None,
    cpf_mascarado: str | None = None,
    coluna_id: str | None = None,
    id_externo: str | None = None,
) -> tuple[str, bool]:
    """Encontra ou cria o político e grava o id externo. Devolve (pessoa_id, criado_agora)."""
    pessoa_id = encontrar_politico(
        con,
        uf,
        cargos,
        nome_civil=nome_civil,
        nome_parlamentar=nome_parlamentar,
        cpf_hash=cpf_hash,
        coluna_id=coluna_id,
        id_externo=id_externo,
    )
    criado = False
    if pessoa_id is None:
        chave = f"{fonte_id}:{id_externo}" if id_externo else f"{fonte_id}:{nome_civil}"
        pessoa_id = "pes_" + hashlib.sha256(chave.encode()).hexdigest()[:16]
        existe = con.execute("SELECT 1 FROM pessoa WHERE pessoa_id = ?", [pessoa_id]).fetchone()
        if not existe:
            con.execute(
                """INSERT INTO pessoa (pessoa_id, nome, nome_normalizado, cpf_hash, cpf_meio6,
                       cpf_mascarado, fonte_id, coleta_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    pessoa_id,
                    nome_civil,
                    normalizar_nome(nome_civil),
                    cpf_hash,
                    cpf_meio6,
                    cpf_mascarado,
                    fonte_id,
                    coleta_id,
                ],
            )
            con.execute(
                """INSERT INTO politico (pessoa_id, nome_urna, partido_atual, fonte_id, coleta_id)
                   VALUES (?, ?, ?, ?, ?)""",
                [pessoa_id, nome_parlamentar, partido, fonte_id, coleta_id],
            )
            criado = True
    elif cpf_hash:
        # completa o CPF de quem só veio do TSE 2024 (sem CPF)
        con.execute(
            """UPDATE pessoa SET cpf_hash = coalesce(cpf_hash, ?), cpf_meio6 = coalesce(cpf_meio6, ?),
                   cpf_mascarado = coalesce(cpf_mascarado, ?) WHERE pessoa_id = ?""",
            [cpf_hash, cpf_meio6, cpf_mascarado, pessoa_id],
        )
    if coluna_id and id_externo:
        con.execute(
            f"UPDATE politico SET {COLUNA_ID[coluna_id]} = ? WHERE pessoa_id = ?",
            [str(id_externo), pessoa_id],
        )
    return pessoa_id, criado
