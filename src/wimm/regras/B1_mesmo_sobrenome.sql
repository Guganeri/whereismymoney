-- B1 — Sócio de fornecedor tem sobrenome igual ao do político (nível baixo).
-- Sobrenome não pode ser comum (lista fixa + mais frequentes entre sócios do país), e a empresa
-- precisa ter estabelecimento na mesma UF. Nunca afirma parentesco: nenhuma fonte oficial informa.
WITH pagos AS (
    SELECT pessoa_id, cnpj_basico, any_value(nome_recebedor) AS nome_recebedor,
           sum(valor) AS valor, count(*) AS n, min(data) AS ini, max(data) AS fim,
           list({'tabela': tabela, 'chave': chave, 'fonte_id': fonte_id,
                 'url_origem': url_origem, 'coletado_em': coletado_em,
                 'descricao': 'Pagamento: ' || descricao || ' — R$ ' || CAST(valor AS VARCHAR)}
                ORDER BY valor DESC)[1:30] AS evid
    FROM recebimento GROUP BY pessoa_id, cnpj_basico
),
casos AS (
    SELECT p.pessoa_id, p.cnpj_basico, s.nome_socio, s.doc_socio_mascarado, s.qualificacao,
           s.snapshot, s.chave AS chave_socio, s.fonte_id AS socio_fonte, s.razao_social,
           c.url_origem AS socio_url, c.terminado_em AS socio_coletado, sa.sobrenome
    FROM pagos p
    JOIN alvo a ON a.pessoa_id = p.pessoa_id
    JOIN socio_pf s ON s.cnpj_basico = p.cnpj_basico
    JOIN sobrenome_alvo sa
      ON sa.pessoa_id = p.pessoa_id
     AND list_contains(string_split(s.nome_socio_normalizado, ' ')[2:], sa.sobrenome)
    LEFT JOIN coleta c ON c.coleta_id = s.coleta_id
    WHERE s.nome_socio_normalizado <> a.nome_normalizado
      AND EXISTS (SELECT 1 FROM estabelecimento e
                  WHERE e.cnpj_basico = p.cnpj_basico AND e.uf = $uf)
),
agrupado AS (
    SELECT pessoa_id, cnpj_basico, any_value(razao_social) AS razao_social,
           string_agg(DISTINCT nome_socio, '; ') AS socios,
           string_agg(DISTINCT sobrenome, ', ') AS sobrenomes,
           list(DISTINCT {'tabela': 'socio', 'chave': chave_socio, 'fonte_id': socio_fonte,
                 'url_origem': socio_url, 'coletado_em': socio_coletado,
                 'descricao': 'Quadro de sócios: ' || nome_socio || ' ('
                     || coalesce(doc_socio_mascarado, 'CPF mascarado') || '), '
                     || coalesce(qualificacao, 'sócio') || ', fotografia ' || snapshot}) AS evid
    FROM casos GROUP BY pessoa_id, cnpj_basico
)
SELECT 'B1' AS regra, 'baixo' AS nivel, g.pessoa_id, g.cnpj_basico,
       coalesce(g.razao_social, p.nome_recebedor) AS empresa_nome, g.socios AS pessoa_ligada_nome,
       'mesmo_sobrenome' AS tipo_ligacao,
       'Fornecedor do mandato tem sócio(s) com sobrenome igual ao do político (' || g.sobrenomes
           || '). Sobrenome igual não indica parentesco; nenhuma base oficial informa parentesco.'
           AS descricao,
       p.valor, p.ini AS periodo_inicio, p.fim AS periodo_fim,
       list_concat(g.evid, p.evid) AS evidencias
FROM agrupado g JOIN pagos p USING (pessoa_id, cnpj_basico)
