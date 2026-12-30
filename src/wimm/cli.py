"""Linha de comando do coletor.

wimm init                         cria o banco, o sal local e o catálogo de fontes
wimm coletar tse [--anos ...]     municípios (IBGE) + candidatos eleitos (TSE) → núcleo
wimm coletar semanal              tudo o que já tem conector (usado pelo cron)
wimm status                       resumo das tabelas e das últimas coletas
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from wimm.conectores import ibge_municipios, tse_candidatos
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


def cmd_coletar(args) -> int:
    cfg = carregar_config()
    uf = (args.uf or cfg.uf).upper()
    con = conectar(cfg)
    with cliente() as http:
        if args.alvo == "tse":
            resumo = _coletar_tse(cfg, con, http, uf, _anos(args.anos), args.forcar)
        elif args.alvo == "semanal":
            # Novos conectores (Câmara, Senado, CGU, Receita...) entram aqui nos próximos blocos.
            resumo = {"tse": _coletar_tse(cfg, con, http, uf, tse_candidatos.ANOS_PADRAO, False)}
        else:  # pragma: no cover - argparse já restringe
            raise SystemExit(f"alvo desconhecido: {args.alvo}")
    publicar(cfg, con)
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0


def cmd_status(args) -> int:
    cfg = carregar_config()
    con = conectar(cfg)
    for tabela in ("fonte", "coleta", "municipio", "pessoa", "politico", "mandato"):
        print(f"{tabela:10s} {con.execute(f'SELECT count(*) FROM {tabela}').fetchone()[0]:>8}")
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
    p.add_argument("alvo", choices=["tse", "semanal"])
    p.add_argument("--uf", help="UF (padrão: WIMM_UF ou PB)")
    p.add_argument(
        "--anos",
        default=",".join(str(a) for a in tse_candidatos.ANOS_PADRAO),
        help="anos de eleição do TSE, separados por vírgula",
    )
    p.add_argument("--forcar", action="store_true", help="baixa de novo mesmo sem mudança remota")
    p.set_defaults(func=cmd_coletar)

    sub.add_parser("status", help="resumo do banco").set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
