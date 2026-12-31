"""Catálogo de fontes oficiais (semente da tabela ``fonte``).

Para levar o projeto a outro estado: acrescentar aqui as fontes estaduais/municipais desse estado
(ALE, portal estadual, TCE) e escrever os conectores delas. As fontes nacionais já servem a todos.
"""

from __future__ import annotations

FONTES: list[dict[str, str]] = [
    {
        "fonte_id": "tse_candidatos",
        "nome": "TSE — Candidatos (consulta_cand)",
        "orgao_responsavel": "Tribunal Superior Eleitoral",
        "uf": "BR",
        "url_base": "https://cdn.tse.jus.br/estatistica/sead/odsele/consulta_cand/consulta_cand_{ano}.zip",
        "url_pagina": "https://dadosabertos.tse.jus.br/dataset/?q=candidatos",
        "tipo_acesso": "zip",
        "licenca": "Dados abertos (TSE)",
        "frequencia": "por eleição; arquivos republicados com correções",
        "observacoes_lacunas": (
            "Lido por leitura parcial do ZIP (só o CSV da UF). A partir de 2024 o TSE não divulga "
            "o CPF do candidato; a pessoa é ligada entre eleições pelo título de eleitor."
        ),
    },
    {
        "fonte_id": "ibge_municipios",
        "nome": "IBGE — Localidades (municípios por UF)",
        "orgao_responsavel": "Instituto Brasileiro de Geografia e Estatística",
        "uf": "BR",
        "url_base": "https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/municipios",
        "url_pagina": "https://servicodados.ibge.gov.br/api/docs/localidades",
        "tipo_acesso": "api",
        "licenca": "Dados abertos (IBGE)",
        "frequencia": "rara",
        "observacoes_lacunas": "Usado para dar código IBGE aos municípios do TSE (casamento por nome).",
    },
    {
        "fonte_id": "camara_ceap",
        "nome": "Câmara dos Deputados — Cota parlamentar (CEAP)",
        "orgao_responsavel": "Câmara dos Deputados",
        "uf": "BR",
        "url_base": "https://www.camara.leg.br/cotas/Ano-{ano}.csv.zip",
        "url_pagina": "https://dadosabertos.camara.leg.br",
        "tipo_acesso": "csv",
        "licenca": "Dados abertos",
        "frequencia": "diária",
        "observacoes_lacunas": "Bloco B.",
    },
    {
        "fonte_id": "camara_deputados",
        "nome": "Câmara dos Deputados — API de deputados",
        "orgao_responsavel": "Câmara dos Deputados",
        "uf": "BR",
        "url_base": "https://dadosabertos.camara.leg.br/api/v2",
        "url_pagina": "https://dadosabertos.camara.leg.br",
        "tipo_acesso": "api",
        "licenca": "Dados abertos",
        "frequencia": "diária",
        "observacoes_lacunas": "Bloco B.",
    },
    {
        "fonte_id": "camara_funcionarios",
        "nome": "Câmara dos Deputados — Secretários parlamentares",
        "orgao_responsavel": "Câmara dos Deputados",
        "uf": "BR",
        "url_base": "https://dadosabertos.camara.leg.br/arquivos/funcionarios/csv/funcionarios.csv",
        "url_pagina": "https://dadosabertos.camara.leg.br",
        "tipo_acesso": "csv",
        "licenca": "Dados abertos",
        "frequencia": "diária",
        "observacoes_lacunas": "Só fotografia atual e sem CPF. Bloco B.",
    },
    {
        "fonte_id": "senado_ceaps",
        "nome": "Senado Federal — CEAPS",
        "orgao_responsavel": "Senado Federal",
        "uf": "BR",
        "url_base": "https://adm.senado.gov.br/adm-dadosabertos/api/v1/senadores/despesas_ceaps/{ano}",
        "url_pagina": "https://www12.senado.leg.br/transparencia",
        "tipo_acesso": "api",
        "licenca": "Dados abertos",
        "frequencia": "mensal",
        "observacoes_lacunas": "Bloco B.",
    },
    {
        "fonte_id": "senado_servidores",
        "nome": "Senado Federal — Servidores",
        "orgao_responsavel": "Senado Federal",
        "uf": "BR",
        "url_base": "https://adm.senado.gov.br/adm-dadosabertos/api/v1/servidores/servidores",
        "url_pagina": "https://www12.senado.leg.br/transparencia",
        "tipo_acesso": "api",
        "licenca": "Dados abertos",
        "frequencia": "mensal",
        "observacoes_lacunas": "Sem CPF. Bloco B.",
    },
    {
        "fonte_id": "cgu_emendas",
        "nome": "CGU — Emendas parlamentares",
        "orgao_responsavel": "Controladoria-Geral da União",
        "uf": "BR",
        "url_base": "https://portaldatransparencia.gov.br/download-de-dados/emendas-parlamentares/UNICO",
        "url_pagina": "https://portaldatransparencia.gov.br/download-de-dados",
        "tipo_acesso": "zip",
        "licenca": "Dados abertos",
        "frequencia": "diária",
        "observacoes_lacunas": "Filtrar pelo autor, não pela UF de aplicação. Bloco B.",
    },
    {
        "fonte_id": "senado_senadores",
        "nome": "Senado Federal — Cadastro de senadores (dados abertos legislativos)",
        "orgao_responsavel": "Senado Federal",
        "uf": "BR",
        "url_base": "https://legis.senado.leg.br/dadosabertos/senador/lista/legislatura/{legislatura}",
        "url_pagina": "https://www25.senado.leg.br/web/senadores",
        "tipo_acesso": "api",
        "licenca": "Dados abertos",
        "frequencia": "diária",
        "observacoes_lacunas": "Inclui suplentes que exerceram o mandato.",
    },
    {
        "fonte_id": "cgu_ceis",
        "nome": "CGU — Cadastro de Empresas Inidôneas e Suspensas (CEIS)",
        "orgao_responsavel": "Controladoria-Geral da União",
        "uf": "BR",
        "url_base": "https://portaldatransparencia.gov.br/download-de-dados/ceis/{data}",
        "url_pagina": "https://portaldatransparencia.gov.br/sancoes/ceis",
        "tipo_acesso": "zip",
        "licenca": "Dados abertos",
        "frequencia": "diária",
        "observacoes_lacunas": "Fotografia do dia: sanções já encerradas podem sair do cadastro.",
    },
    {
        "fonte_id": "cgu_cnep",
        "nome": "CGU — Cadastro Nacional de Empresas Punidas (CNEP)",
        "orgao_responsavel": "Controladoria-Geral da União",
        "uf": "BR",
        "url_base": "https://portaldatransparencia.gov.br/download-de-dados/cnep/{data}",
        "url_pagina": "https://portaldatransparencia.gov.br/sancoes/cnep",
        "tipo_acesso": "zip",
        "licenca": "Dados abertos",
        "frequencia": "diária",
        "observacoes_lacunas": "Fotografia do dia: sanções já encerradas podem sair do cadastro.",
    },
    {
        "fonte_id": "receita_cnpj",
        "nome": "Receita Federal — CNPJ (dados abertos)",
        "orgao_responsavel": "Receita Federal do Brasil",
        "uf": "BR",
        "url_base": "https://arquivos.receitafederal.gov.br/public.php/webdav/Dados/Cadastros/CNPJ/{competencia}/",
        "url_pagina": "https://arquivos.receitafederal.gov.br/index.php/s/gn672Ad4CF8N6TK",
        "tipo_acesso": "zip",
        "licenca": "Dados abertos",
        "frequencia": "mensal",
        "observacoes_lacunas": "CPF de sócio mascarado (6 dígitos centrais). Bloco B.",
    },
    {
        "fonte_id": "pb_folha",
        "nome": "Governo da Paraíba — Remuneração de servidores (API Dados PB)",
        "orgao_responsavel": "Governo do Estado da Paraíba",
        "uf": "PB",
        "url_base": "https://api.dados.pb.gov.br/api/v1/remuneracao/servidor",
        "url_pagina": "https://transparencia.pb.gov.br",
        "tipo_acesso": "api",
        "licenca": "Dados abertos",
        "frequencia": "mensal",
        "observacoes_lacunas": (
            "Folha só do Poder Executivo; CPF mascarado (***.999.999-**). Guardados apenas "
            "governador, vice-governador, secretários de Estado e cargos de gabinete (chefe, "
            "assessor, assistente e auxiliar de gabinete), não a folha inteira (~128 mil por mês)."
        ),
    },
    {
        "fonte_id": "pb_diarias",
        "nome": "Governo da Paraíba — Diárias (API Dados PB)",
        "orgao_responsavel": "Governo do Estado da Paraíba",
        "uf": "PB",
        "url_base": "https://api.dados.pb.gov.br/api/v1/remuneracao/diarias",
        "url_pagina": "https://transparencia.pb.gov.br",
        "tipo_acesso": "api",
        "licenca": "Dados abertos",
        "frequencia": "mensal",
        "observacoes_lacunas": (
            "CPF do credor mascarado; ligadas ao político por nome completo + 6 dígitos do CPF."
        ),
    },
    {
        "fonte_id": "pb_contratos",
        "nome": "Governo da Paraíba — Contratos (API Dados PB)",
        "orgao_responsavel": "Governo do Estado da Paraíba",
        "uf": "PB",
        "url_base": "https://api.dados.pb.gov.br/api/v1/compras/contratos",
        "url_pagina": "https://transparencia.pb.gov.br",
        "tipo_acesso": "api",
        "licenca": "Dados abertos",
        "frequencia": "mensal",
        "observacoes_lacunas": (
            "Contrato ligado ao secretário que chefiava o órgão na data da assinatura, quando o "
            "nome do órgão casa com o da folha; os demais ficam só como contrato do órgão."
        ),
    },
    {
        "fonte_id": "pb_emendas",
        "nome": "Governo da Paraíba — Emendas parlamentares estaduais (API Dados PB)",
        "orgao_responsavel": "Governo do Estado da Paraíba",
        "uf": "PB",
        "url_base": "https://api.dados.pb.gov.br/api/v1/orcamento",
        "url_pagina": "https://transparencia.pb.gov.br",
        "tipo_acesso": "api",
        "licenca": "Dados abertos",
        "frequencia": "mensal",
        "observacoes_lacunas": (
            "Listagem (deputado, objeto, valor indicado) + execução (empenhado, liquidado, pago). "
            "O beneficiário só aparece no texto do objeto; o CNPJ é extraído de lá quando existe."
        ),
    },
    {
        "fonte_id": "pb_empenhos",
        "nome": "Governo da Paraíba — Notas de empenho do Poder Legislativo (API Dados PB)",
        "orgao_responsavel": "Governo do Estado da Paraíba",
        "uf": "PB",
        "url_base": "https://api.dados.pb.gov.br/api/v1/despesas/notas_empenho",
        "url_pagina": "https://transparencia.pb.gov.br",
        "tipo_acesso": "api",
        "licenca": "Dados abertos",
        "frequencia": "mensal",
        "observacoes_lacunas": (
            "Usado para o total mensal da verba indenizatória (VIAP) de 2021 por deputado: a "
            "Assembleia não publica os itens de 2021."
        ),
    },
    {
        "fonte_id": "alpb_viap",
        "nome": "Assembleia Legislativa da Paraíba — Verba indenizatória (VIAP)",
        "orgao_responsavel": "Assembleia Legislativa da Paraíba",
        "uf": "PB",
        "url_base": "https://www.al.pb.leg.br/transparencia/deputados/viap-v2",
        "url_pagina": "https://www.al.pb.leg.br/transparencia/deputados/viap-v2",
        "tipo_acesso": "ods",
        "licenca": "Transparência ativa",
        "frequencia": "mensal (com atraso)",
        "observacoes_lacunas": (
            "Planilha por deputado e mês só de 2022 em diante; 2021 aparece apenas como total "
            "mensal (empenhos do Estado). CNPJ do fornecedor mascarado (8 dígitos visíveis)."
        ),
    },
    {
        "fonte_id": "alpb_folha",
        "nome": "Assembleia Legislativa da Paraíba — Remunerações (deputados e comissionados)",
        "orgao_responsavel": "Assembleia Legislativa da Paraíba",
        "uf": "PB",
        "url_base": "https://www.al.pb.leg.br/transparencia/recursos-humanos/remuneracoes",
        "url_pagina": "https://www.al.pb.leg.br/transparencia/recursos-humanos/remuneracoes",
        "tipo_acesso": "ods",
        "licenca": "Transparência ativa",
        "frequencia": "mensal (com atraso)",
        "observacoes_lacunas": (
            "Planilhas publicadas a partir de novembro de 2021 (meses anteriores sem arquivo). "
            'Sem CPF: assessores ligados ao gabinete pela lotação "GAB DEP ...".'
        ),
    },
    {
        "fonte_id": "alpb_contratos",
        "nome": "Assembleia Legislativa da Paraíba — Relação de contratos",
        "orgao_responsavel": "Assembleia Legislativa da Paraíba",
        "uf": "PB",
        "url_base": "https://www.al.pb.leg.br/contratos",
        "url_pagina": "https://www.al.pb.leg.br/contratos",
        "tipo_acesso": "ods",
        "licenca": "Transparência ativa",
        "frequencia": "anual",
        "observacoes_lacunas": "Contratos da Casa (não de um deputado). Planilhas ODS por exercício.",
    },
    {
        "fonte_id": "tce_pb_sagres",
        "nome": "TCE-PB — SAGRES dados abertos (municípios)",
        "orgao_responsavel": "Tribunal de Contas do Estado da Paraíba",
        "uf": "PB",
        "url_base": "https://download.tce.pb.gov.br/dados-abertos/",
        "url_pagina": "https://sagres.tce.pb.gov.br",
        "tipo_acesso": "zip",
        "licenca": "Dados abertos",
        "frequencia": "contínua",
        "observacoes_lacunas": "Sem arquivo de contratos municipais. Bloco D.",
    },
    {
        "fonte_id": "pncp",
        "nome": "Portal Nacional de Contratações Públicas",
        "orgao_responsavel": "Ministério da Gestão e da Inovação",
        "uf": "BR",
        "url_base": "https://pncp.gov.br/api/consulta/v1",
        "url_pagina": "https://pncp.gov.br",
        "tipo_acesso": "api",
        "licenca": "Dados abertos",
        "frequencia": "diária",
        "observacoes_lacunas": "Quase vazio antes de 2023. Bloco D.",
    },
]


def fonte(fonte_id: str) -> dict[str, str]:
    for f in FONTES:
        if f["fonte_id"] == fonte_id:
            return f
    raise KeyError(fonte_id)
