-- B2 — Fornecedor sancionado (sinal adicional, não é vínculo).
-- O fornecedor/favorecido estava no CEIS ou CNEP na data do pagamento (mesmo CNPJ ou mesma raiz).
WITH casos AS (
    SELECT r.*, s.sancao_id, s.cadastro, s.tipo_sancao, s.orgao_sancionador, s.inicio AS s_ini,
           s.fim AS s_fim, s.nome AS s_nome, s.fonte_id AS s_fonte, s.url_origem AS s_url,
           s.coletado_em AS s_coletado
    FROM recebimento r
    JOIN alvo a ON a.pessoa_id = r.pessoa_id
    JOIN sancao s
      ON s.tipo_doc = 'cnpj' AND (s.doc = r.cnpj OR left(s.doc, 8) = r.cnpj_basico)
    WHERE r.data >= s.inicio AND (s.fim IS NULL OR r.data <= s.fim)
)
SELECT 'B2' AS regra, 'sinal' AS nivel, pessoa_id, cnpj_basico,
       coalesce(any_value(s_nome), any_value(nome_recebedor)) AS empresa_nome,
       CAST(NULL AS VARCHAR) AS pessoa_ligada_nome, 'fornecedor_sancionado' AS tipo_ligacao,
       'Fornecedor estava no cadastro de sanções da CGU (' || any_value(cadastro) || ': '
           || coalesce(any_value(tipo_sancao), 'sanção') || ', órgão '
           || coalesce(any_value(orgao_sancionador), 'não informado')
           || ') na data de ' || count(*) || ' pagamento(s). Sanção não é vínculo com o político.'
           AS descricao,
       sum(valor) AS valor, min(data) AS periodo_inicio, max(data) AS periodo_fim,
       list_concat(
           [{'tabela': 'sancao', 'chave': any_value(sancao_id), 'fonte_id': any_value(s_fonte),
             'url_origem': any_value(s_url), 'coletado_em': any_value(s_coletado),
             'descricao': any_value(cadastro) || ': ' || coalesce(any_value(tipo_sancao), '') || ' — '
                 || coalesce(strftime(any_value(s_ini), '%d/%m/%Y'), '?') || ' a '
                 || coalesce(strftime(any_value(s_fim), '%d/%m/%Y'), 'sem fim')}],
           list({'tabela': tabela, 'chave': chave, 'fonte_id': fonte_id, 'url_origem': url_origem,
                 'coletado_em': coletado_em,
                 'descricao': 'Pagamento: ' || descricao || ' — R$ ' || CAST(valor AS VARCHAR)}
                ORDER BY valor DESC)[1:30]) AS evidencias
FROM casos
GROUP BY pessoa_id, cnpj_basico, sancao_id
