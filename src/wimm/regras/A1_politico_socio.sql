-- A1 — Político é sócio (nível alto).
-- Nome completo normalizado igual ao do sócio PF na Receita E os 6 dígitos centrais do CPF iguais
-- (a Receita publica o CPF do sócio como ***999999**).
SELECT 'A1' AS regra, 'alto' AS nivel, a.pessoa_id, s.cnpj_basico,
       s.razao_social AS empresa_nome, a.nome AS pessoa_ligada_nome,
       'socio_politico' AS tipo_ligacao,
       'O político consta como sócio (' || coalesce(s.qualificacao, 'sócio') || ') de '
           || coalesce(s.razao_social, 'empresa de CNPJ básico ' || s.cnpj_basico)
           || ' no cadastro de CNPJ da Receita Federal'
           || coalesce(', desde ' || strftime(s.data_entrada, '%d/%m/%Y'), '')
           || '. Coincidem o nome completo e os 6 dígitos centrais do CPF.' AS descricao,
       CAST(NULL AS DECIMAL(16, 2)) AS valor,
       s.data_entrada AS periodo_inicio, CAST(NULL AS DATE) AS periodo_fim,
       [
           {'tabela': 'mandato', 'chave': a.mandato_id, 'fonte_id': a.mandato_fonte_id,
            'url_origem': a.mandato_url, 'coletado_em': a.mandato_coletado_em,
            'descricao': 'Cadastro do político (nome completo e CPF mascarado)'},
           {'tabela': 'socio', 'chave': s.chave, 'fonte_id': s.fonte_id,
            'url_origem': c.url_origem, 'coletado_em': c.terminado_em,
            'descricao': 'Quadro de sócios: ' || s.nome_socio || ' (' || coalesce(s.doc_socio_mascarado, 'CPF mascarado')
                || '), ' || coalesce(s.qualificacao, 'sócio') || ', fotografia ' || s.snapshot}
       ] AS evidencias
FROM alvo a
JOIN socio_pf s ON s.nome_socio_normalizado = a.nome_normalizado AND s.cpf_meio6 = a.cpf_meio6
LEFT JOIN coleta c ON c.coleta_id = s.coleta_id
WHERE a.cpf_meio6 IS NOT NULL
QUALIFY row_number() OVER (PARTITION BY a.pessoa_id, s.cnpj_basico ORDER BY s.data_entrada) = 1
