"""Seção "Vínculos": indícios gerados pelo motor de cruzamento, com nível e evidências.

Indício não é acusação: o texto do aviso legal acompanha a resposta de ``/vinculos/regras``.
Nomes de assessores e sócios só aparecem aqui, ligados a um indício (LGPD: minimização).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from wimm.api.comum import UF, conexao, linhas
from wimm.cruzamento import VERSOES

router = APIRouter(prefix="/vinculos", tags=["vinculos"])

REGRAS = {
    "A1": {
        "nome": "Político é sócio de empresa",
        "nivel": "alto",
        "como": "Nome completo do político igual ao de um sócio no cadastro de CNPJ da Receita "
        "e os 6 dígitos centrais do CPF iguais (a Receita publica o CPF do sócio mascarado).",
    },
    "A2": {
        "nome": "Assessor é sócio de empresa (com CPF)",
        "nivel": "alto",
        "como": "Servidor de gabinete com CPF mascarado na folha do órgão (Governo do Estado) com "
        "nome completo igual ao de um sócio no cadastro de CNPJ e os mesmos 6 dígitos centrais do "
        "CPF.",
    },
    "A3": {
        "nome": "Empresa do político recebeu do próprio mandato",
        "nivel": "alto",
        "como": "Condição da regra A1 e a empresa aparece como fornecedora da cota/verba, "
        "favorecida de emenda ou contratada pelo órgão chefiado pelo mesmo político.",
    },
    "M1": {
        "nome": "Assessor tem o mesmo nome de um sócio",
        "nivel": "medio",
        "como": "Assessor do gabinete (Câmara, Senado e ALPB não publicam CPF) com nome completo de "
        "3 partes ou mais idêntico ao de um sócio de empresa, e esse nome corresponde a uma única "
        "pessoa no quadro de sócios do país. Pode ser homônimo.",
    },
    "M5": {
        "nome": "Fornecedor com CNPJ mascarado casa com empresa ligada",
        "nivel": "medio",
        "como": "A ALPB publica o CNPJ do fornecedor da verba indenizatória mascarado (8 dígitos "
        "visíveis). Os dígitos visíveis e o nome do fornecedor casam com uma empresa em que o "
        "político (A1) ou um assessor com CPF (A2) é sócio. Médio porque o dado de origem é "
        "incompleto.",
    },
    "B1": {
        "nome": "Sócio de fornecedor com o mesmo sobrenome",
        "nivel": "baixo",
        "como": "Um sócio de empresa que recebeu do mandato tem sobrenome igual ao do político; "
        "sobrenomes comuns são ignorados e a empresa tem estabelecimento na mesma UF. "
        "Sobrenome igual não indica parentesco.",
    },
    "B2": {
        "nome": "Fornecedor estava sancionado",
        "nivel": "sinal",
        "como": "O fornecedor ou favorecido estava no CEIS ou CNEP (CGU) na data do pagamento. "
        "É um sinal adicional, não um vínculo com o político.",
    },
}

AVISO_LEGAL = (
    "Indícios não são acusações. Esta seção mostra coincidências encontradas automaticamente "
    "entre bases públicas — por exemplo, um nome igual entre um sócio de empresa e um assessor. "
    "Coincidências podem ter explicação legítima, podem ser homônimos ou podem decorrer de erro "
    "nas bases originais. Nenhum indício aqui afirma que houve crime, irregularidade ou "
    "improbidade. O nível de confiança indica apenas quão forte é a coincidência entre os dados, "
    "não a gravidade de qualquer conduta."
)

ORDEM = """CASE WHEN i.regra = 'A3' THEN 0 ELSE 1 END,
           CASE i.nivel WHEN 'alto' THEN 1 WHEN 'medio' THEN 2 WHEN 'baixo' THEN 3 ELSE 4 END,
           i.valor_recebido_total DESC NULLS LAST, i.indicio_id"""


@router.get("/regras")
def regras() -> dict:
    return {
        "aviso_legal": AVISO_LEGAL,
        "regras": [{"regra": k, "versao": VERSOES[k], **v} for k, v in REGRAS.items()],
    }


@router.get("/resumo")
def resumo(uf: str = UF, con=Depends(conexao)) -> dict:
    por = linhas(
        con.execute(
            """SELECT regra, nivel, count(*) AS quantidade,
                      count(DISTINCT politico_pessoa_id) AS politicos, max(gerado_em) AS gerado_em
               FROM indicio WHERE uf = ? GROUP BY regra, nivel ORDER BY regra""",
            [uf.upper()],
        )
    )
    return {"uf": uf.upper(), "por_regra": por, "total": sum(p["quantidade"] for p in por)}


@router.get("")
def listar(
    uf: str = UF,
    nivel: str | None = Query(None, pattern="^(alto|medio|baixo|sinal)$"),
    regra: str | None = Query(None, pattern="^[A-Z][0-9]$"),
    pessoa_id: str | None = None,
    esfera: str | None = Query(None, pattern="^(federal|estadual|municipal)$"),
    limite: int = Query(100, ge=1, le=1000),
    pagina: int = Query(1, ge=1),
    con=Depends(conexao),
) -> dict:
    """Indícios da UF para verificação, do mais forte para o mais fraco (A3 sempre primeiro)."""
    filtro = """i.uf = $uf AND ($nivel IS NULL OR i.nivel = $nivel)
                AND ($regra IS NULL OR i.regra = $regra) AND ($p IS NULL OR i.politico_pessoa_id = $p)
                AND ($esfera IS NULL OR EXISTS (
                    SELECT 1 FROM mandato m WHERE m.pessoa_id = i.politico_pessoa_id
                      AND m.uf = i.uf AND m.esfera = $esfera))"""
    params = {"uf": uf.upper(), "nivel": nivel, "regra": regra, "p": pessoa_id, "esfera": esfera}
    total = con.execute(f"SELECT count(*) FROM indicio i WHERE {filtro}", params).fetchone()[0]
    itens = linhas(
        con.execute(
            f"""SELECT i.indicio_id, i.regra, i.nivel, i.tipo_ligacao, i.descricao,
                       i.politico_pessoa_id, p.nome AS politico_nome, pol.nome_urna,
                       pol.partido_atual, i.empresa_cnpj_basico, i.empresa_nome,
                       i.pessoa_ligada_nome, i.valor_recebido_total, i.periodo_inicio,
                       i.periodo_fim, i.versao_regra, i.gerado_em,
                       (SELECT count(*) FROM indicio_evidencia e
                        WHERE e.indicio_id = i.indicio_id) AS evidencias,
                       (SELECT list(DISTINCT e.fonte_id) FROM indicio_evidencia e
                        WHERE e.indicio_id = i.indicio_id) AS fontes
                FROM indicio i
                JOIN pessoa p ON p.pessoa_id = i.politico_pessoa_id
                LEFT JOIN politico pol ON pol.pessoa_id = i.politico_pessoa_id
                WHERE {filtro}
                ORDER BY {ORDEM}
                LIMIT $limite OFFSET $offset""",
            {**params, "limite": limite, "offset": (pagina - 1) * limite},
        )
    )
    return {"total": total, "pagina": pagina, "aviso_legal": AVISO_LEGAL, "itens": itens}


@router.get("/{indicio_id}")
def detalhe(indicio_id: str, con=Depends(conexao)) -> dict:
    """Um indício com todas as evidências (registro, fonte, link e data de coleta)."""
    achado = linhas(
        con.execute(
            """SELECT i.*, p.nome AS politico_nome, pol.nome_urna, pol.partido_atual
               FROM indicio i JOIN pessoa p ON p.pessoa_id = i.politico_pessoa_id
               LEFT JOIN politico pol ON pol.pessoa_id = i.politico_pessoa_id
               WHERE i.indicio_id = ?""",
            [indicio_id],
        )
    )
    if not achado:
        raise HTTPException(404, f"indício não encontrado: {indicio_id}")
    saida = achado[0]
    saida["regra_info"] = REGRAS.get(saida["regra"])
    saida["evidencias"] = linhas(
        con.execute(
            """SELECT e.ordem, e.tabela, e.chave_registro, e.fonte_id, f.nome AS fonte_nome,
                      f.url_pagina, e.url_origem, e.coletado_em, e.descricao
               FROM indicio_evidencia e LEFT JOIN fonte f USING (fonte_id)
               WHERE e.indicio_id = ? ORDER BY e.ordem""",
            [indicio_id],
        )
    )
    saida["aviso_legal"] = AVISO_LEGAL
    return saida
