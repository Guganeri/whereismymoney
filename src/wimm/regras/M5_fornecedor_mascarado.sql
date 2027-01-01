-- M5 — Fornecedor com CNPJ mascarado casa com empresa do político ou de assessor (nível médio).
-- A ALPB publica o CNPJ do fornecedor da verba indenizatória como ****41.486/000**** (só os dígitos
-- 4–8 da raiz e os 3 primeiros da ordem). O indício dispara quando esses dígitos E o nome do
-- fornecedor casam com uma empresa ligada ao mesmo político pelas regras A1 (o político é sócio) ou
-- A2 (assessor com CPF é sócio). Médio porque o dado de origem é incompleto.
WITH ligadas AS (
    -- empresas em que o próprio político é sócio (condição A1)
    SELECT a.pessoa_id, s.cnpj_basico, s.razao_social, a.nome AS socio_nome, 'político' AS papel,
           s.chave AS chave_socio, s.fonte_id AS socio_fonte, s.nome_socio,
           s.doc_socio_mascarado, s.qualificacao, s.snapshot, s.coleta_id
    FROM alvo a
    JOIN socio_pf s ON s.nome_socio_normalizado = a.nome_normalizado AND s.cpf_meio6 = a.cpf_meio6
    WHERE a.cpf_meio6 IS NOT NULL
    UNION ALL
    -- empresas em que um assessor com CPF mascarado é sócio (condição A2)
    SELECT x.pessoa_id, s.cnpj_basico, s.razao_social, x.nome, 'assessor(a)',
           s.chave, s.fonte_id, s.nome_socio, s.doc_socio_mascarado, s.qualificacao, s.snapshot,
           s.coleta_id
    FROM assessor_alvo x
    JOIN socio_pf s ON s.nome_socio_normalizado = x.nome_normalizado AND s.cpf_meio6 = x.cpf_meio6
    WHERE x.cpf_meio6 IS NOT NULL
),
mascarados AS (
    SELECT g.*, substr(g.fornecedor_doc, 5, 2) || substr(g.fornecedor_doc, 8, 3) AS raiz5,
           substr(g.fornecedor_doc, 12, 3) AS ordem3,
           trim(regexp_replace(upper(strip_accents(coalesce(g.fornecedor_nome, ''))),
                '[^A-Z ]|\b(LTDA|ME|EPP|EIRELI|S A|SA)\b', ' ', 'g')) AS nome_forn
    FROM gasto g
    WHERE g.uf = $uf AND g.fornecedor_tipo_doc = 'cnpj_mascarado'
      AND regexp_matches(g.fornecedor_doc, '^\*{4}\d{2}\.\d{3}/\d{3}\*{4}$')
),
casos AS (
    SELECT m.politico_pessoa_id AS pessoa_id, l.cnpj_basico, l.razao_social, l.socio_nome, l.papel,
           l.chave_socio, l.socio_fonte, l.nome_socio, l.doc_socio_mascarado, l.qualificacao,
           l.snapshot, c.url_origem AS socio_url, c.terminado_em AS socio_coletado,
           m.gasto_id, m.fornecedor_doc, m.fornecedor_nome, m.valor, m.data, m.categoria,
           m.fonte_id, m.url_origem, m.coletado_em
    FROM mascarados m
    JOIN ligadas l
      ON l.pessoa_id = m.politico_pessoa_id AND substr(l.cnpj_basico, 4, 5) = m.raiz5
    LEFT JOIN coleta c ON c.coleta_id = l.coleta_id
    WHERE jaro_winkler_similarity(
              m.nome_forn,
              trim(regexp_replace(upper(strip_accents(coalesce(l.razao_social, ''))),
                   '[^A-Z ]|\b(LTDA|ME|EPP|EIRELI|S A|SA)\b', ' ', 'g'))) >= 0.88
       OR EXISTS (SELECT 1 FROM estabelecimento e
                  WHERE e.cnpj_basico = l.cnpj_basico AND substr(e.cnpj, 9, 3) = m.ordem3
                    AND e.nome_fantasia IS NOT NULL
                    AND jaro_winkler_similarity(m.nome_forn, upper(strip_accents(e.nome_fantasia)))
                        >= 0.88)
)
SELECT 'M5' AS regra, 'medio' AS nivel, pessoa_id, cnpj_basico,
       coalesce(any_value(razao_social), any_value(fornecedor_nome)) AS empresa_nome,
       any_value(socio_nome) AS pessoa_ligada_nome, 'fornecedor_mascarado' AS tipo_ligacao,
       'Fornecedor da verba indenizatória (' || any_value(fornecedor_nome) || ', CNPJ publicado '
           || 'mascarado como ' || any_value(fornecedor_doc) || ') tem os dígitos visíveis e o '
           || 'nome compatíveis com uma empresa da qual o ' || any_value(papel) || ' consta como '
           || 'sócio(a). A fonte não mostra o CNPJ completo, então a coincidência pode ser de outra '
           || 'empresa.' AS descricao,
       sum(valor) AS valor, min(data) AS periodo_inicio, max(data) AS periodo_fim,
       list_concat(
           [{'tabela': 'socio', 'chave': any_value(chave_socio), 'fonte_id': any_value(socio_fonte),
             'url_origem': any_value(socio_url), 'coletado_em': any_value(socio_coletado),
             'descricao': 'Quadro de sócios: ' || any_value(nome_socio) || ' ('
                 || coalesce(any_value(doc_socio_mascarado), 'CPF mascarado') || '), '
                 || coalesce(any_value(qualificacao), 'sócio') || ', fotografia '
                 || any_value(snapshot)}],
           list({'tabela': 'gasto', 'chave': gasto_id, 'fonte_id': fonte_id,
                 'url_origem': url_origem, 'coletado_em': coletado_em,
                 'descricao': 'Pagamento: ' || coalesce(categoria, '') || ' — ' || fornecedor_nome
                     || ' (' || fornecedor_doc || ') — '
                     || coalesce(strftime(data, '%d/%m/%Y'), '') || ' — R$ '
                     || CAST(valor AS VARCHAR)}
                ORDER BY valor DESC)[1:30]
       ) AS evidencias
FROM casos
GROUP BY pessoa_id, cnpj_basico
