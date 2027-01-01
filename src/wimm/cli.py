"""Linha de comando do coletor.

wimm init                         cria o banco, o sal local e o catálogo de fontes
wimm coletar tse [--anos ...]     municípios (IBGE) + candidatos eleitos (TSE) → núcleo
wimm coletar camara               deputados, cota parlamentar (CEAP) e secretários parlamentares
wimm coletar senado               senadores, CEAPS e servidores de gabinete
wimm coletar cgu                  emendas parlamentares e sanções (CEIS/CNEP)
wimm coletar receita              CNPJ (empresas, estabelecimentos, sócios) — fotografia mensal
wimm coletar federal              camara + senado + cgu + receita + cruzamento
wimm coletar alpb                 Assembleia: folha (deputados, gabinetes), VIAP 2022+, contratos
wimm coletar pb                   Governo PB: folha de cargos de interesse, diárias, contratos,
                                  emendas estaduais e totais da VIAP 2021 (empenhos)
wimm coletar estadual             alpb + pb + receita + cruzamento
wimm coletar semanal              tudo (usado pelo cron); uma fonte com erro não para as outras
wimm cruzar                       recalcula os indícios (regras A1, A2, A3, M1, M5, B1, B2)
wimm status                       resumo das tabelas e das últimas coletas
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from wimm import cruzamento
from wimm.conectores import (
    alpb,
    camara,
    cgu_emendas,
    cgu_sancoes,
    ibge_municipios,
    pb_dados,
    receita_cnpj,
    senado,
    tse_candidatos,
)
from wimm.config import carregar_config, obter_sal
from wimm.db import conectar, publicar
from wimm.http import cliente

log = logging.getLogger("wimm")


def _anos(texto: str) -> tuple[int, ...]:
    return tuple(int(a) for a in texto.split(",") if a.strip())


def cmd_init(args) -> int:
    cfg = carregar_config()
    obter_sal(cfg)
    con = conectar(cfg)
    publicar(cfg, con)
    print(f"banco pronto em {cfg.db_trabalho} (publicado em {cfg.db_publicado})")
    return 0


def _coletar_tse(cfg, con, http, uf: str, anos, forcar: bool) -> dict:
    n_mun = ibge_municipios.coletar(cfg, con, http, uf)
    resumo = tse_candidatos.coletar(cfg, con, http, uf, anos, forcar)
    return {"municipios_ibge": n_mun, **resumo}


def _etapas_federais(cfg, con, http, uf: str, forcar: bool) -> list[tuple[str, object]]:
    """Ordem importa: Câmara/Senado ligam suplentes antes da CGU casar autores de emendas, e a
    Receita usa fornecedores, favorecidos e assessores já carregados para filtrar o que guarda."""
    return [
        ("camara", lambda: camara.coletar(cfg, con, http, uf)),
        ("senado", lambda: senado.coletar(cfg, con, http, uf)),
        ("cgu_emendas", lambda: cgu_emendas.coletar(cfg, con, http, uf, forcar=forcar)),
        ("cgu_sancoes", lambda: cgu_sancoes.coletar(cfg, con, http, forcar=forcar)),
        ("receita", lambda: receita_cnpj.coletar(cfg, con, http, uf)),
        ("cruzamento", lambda: cruzamento.cruzar(con, uf)),
    ]


def _etapas_estaduais(cfg, con, http, uf: str) -> list[tuple[str, object]]:
    """A folha da ALPB liga os deputados estaduais (e suplentes) antes de a API do Estado casar
    autores de emendas e credores da VIAP 2021; a folha do Executivo cria os secretários antes das
    diárias e contratos (ver ``pb_dados.coletar``)."""
    return [
        ("alpb_folha", lambda: alpb.coletar_folha(cfg, con, http, uf)),
        ("pb", lambda: pb_dados.coletar(cfg, con, http, uf)),
        ("alpb_viap", lambda: alpb.coletar_viap(cfg, con, http, uf)),
        ("alpb_contratos", lambda: alpb.coletar_contratos(cfg, con, http, uf)),
    ]


def _rodar(etapas, parar_no_erro: bool) -> tuple[dict, list[str]]:
    resumo, erros = {}, []
    for nome, etapa in etapas:
        try:
            resumo[nome] = etapa()
        except Exception as exc:  # a linha em `coleta` já registra o erro da fonte
            if parar_no_erro:
                raise
            log.exception("etapa %s falhou; seguindo com as demais", nome)
            resumo[nome] = {"erro": f"{type(exc).__name__}: {exc}"[:500]}
            erros.append(nome)
    return resumo, erros


def cmd_coletar(args) -> int:
    cfg = carregar_config()
    uf = (args.uf or cfg.uf).upper()
    con = conectar(cfg)
    erros: list[str] = []
    with cliente() as http:
        federais = dict(_etapas_federais(cfg, con, http, uf, args.forcar))
        if args.alvo == "tse":
            resumo = _coletar_tse(cfg, con, http, uf, _anos(args.anos), args.forcar)
        elif args.alvo == "camara":
            resumo = federais["camara"]()
        elif args.alvo == "senado":
            resumo = federais["senado"]()
        elif args.alvo == "cgu":
            resumo = {"emendas": federais["cgu_emendas"](), "sancoes": federais["cgu_sancoes"]()}
        elif args.alvo == "receita":
            resumo = federais["receita"]()
        elif args.alvo == "federal":
            resumo, erros = _rodar(_etapas_federais(cfg, con, http, uf, args.forcar), False)
        elif args.alvo == "alpb":
            etapas = [e for e in _etapas_estaduais(cfg, con, http, uf) if e[0].startswith("alpb")]
            resumo, erros = _rodar(etapas, False)
        elif args.alvo == "pb":
            resumo = pb_dados.coletar(cfg, con, http, uf)
        elif args.alvo == "estadual":
            etapas = _etapas_estaduais(cfg, con, http, uf) + [
                ("receita", federais["receita"]),
                ("cruzamento", federais["cruzamento"]),
            ]
            resumo, erros = _rodar(etapas, False)
        elif args.alvo == "semanal":
            # federais sem receita/cruzamento, depois estaduais, e só então Receita (que filtra
            # pelo que já foi carregado) e cruzamento
            federais_sem_fim = _etapas_federais(cfg, con, http, uf, False)[:-2]
            etapas = (
                [
                    (
                        "tse",
                        lambda: _coletar_tse(cfg, con, http, uf, tse_candidatos.ANOS_PADRAO, False),
                    )
                ]
                + federais_sem_fim
                + _etapas_estaduais(cfg, con, http, uf)
                + [("receita", federais["receita"]), ("cruzamento", federais["cruzamento"])]
            )
            resumo, erros = _rodar(etapas, False)
        else:  # pragma: no cover - argparse já restringe
            raise SystemExit(f"alvo desconhecido: {args.alvo}")
    publicar(cfg, con)
    print(json.dumps(resumo, ensure_ascii=False, indent=2, default=str))
    if erros:
        print(f"etapas com erro: {', '.join(erros)} (veja `wimm status`)", file=sys.stderr)
    return 1 if erros else 0


def cmd_cruzar(args) -> int:
    cfg = carregar_config()
    uf = (args.uf or cfg.uf).upper()
    con = conectar(cfg)
    resumo = cruzamento.cruzar(con, uf)
    publicar(cfg, con)
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0


def cmd_status(args) -> int:
    cfg = carregar_config()
    con = conectar(cfg)
    tabelas = (
        "fonte",
        "coleta",
        "municipio",
        "pessoa",
        "politico",
        "mandato",
        "gasto",
        "vinculo_funcional",
        "emenda",
        "emenda_favorecido",
        "contratacao",
        "empresa",
        "estabelecimento",
        "socio",
        "sancao",
        "indicio",
        "indicio_evidencia",
    )
    for tabela in tabelas:
        print(f"{tabela:18s} {con.execute(f'SELECT count(*) FROM {tabela}').fetchone()[0]:>8}")
    print("\nmandatos por cargo e ano de eleição:")
    for linha in con.execute(
        "SELECT uf, cargo, ano_eleicao, count(*) FROM mandato GROUP BY ALL ORDER BY ALL"
    ).fetchall():
        print("  ", *linha)
    print("\núltimas coletas:")
    for linha in con.execute(
        "SELECT coleta_id, fonte_id, parametro, status, qtd_linhas, terminado_em, erro "
        "FROM coleta ORDER BY coleta_id DESC LIMIT 10"
    ).fetchall():
        print("  ", *linha)
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="wimm", description="Where is my money — coletor")
    sub = parser.add_subparsers(dest="comando", required=True)

    sub.add_parser("init", help="cria banco, sal local e catálogo de fontes").set_defaults(
        func=cmd_init
    )

    p = sub.add_parser("coletar", help="executa conectores")
    p.add_argument(
        "alvo",
        choices=[
            "tse",
            "camara",
            "senado",
            "cgu",
            "receita",
            "federal",
            "alpb",
            "pb",
            "estadual",
            "semanal",
        ],
    )
    p.add_argument("--uf", help="UF (padrão: WIMM_UF ou PB)")
    p.add_argument(
        "--anos",
        default=",".join(str(a) for a in tse_candidatos.ANOS_PADRAO),
        help="anos de eleição do TSE, separados por vírgula",
    )
    p.add_argument("--forcar", action="store_true", help="baixa de novo mesmo sem mudança remota")
    p.set_defaults(func=cmd_coletar)

    c = sub.add_parser("cruzar", help="recalcula os indícios de vínculos")
    c.add_argument("--uf", help="UF (padrão: WIMM_UF ou PB)")
    c.set_defaults(func=cmd_cruzar)

    sub.add_parser("status", help="resumo do banco").set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
