-- A3 — Empresa do político recebeu do próprio mandato (nível alto, prioridade máxima na tela).
-- Condição A1 E a empresa (CNPJ básico) aparece como fornecedora da cota ou favorecida de emenda
-- do mesmo político.
WITH a1 AS (
    SELECT a.*, s.cnpj_basico, s.razao_social, s.nome_socio, s.doc_socio_mascarado,
           s.qualificacao, s.data_entrada, s.snapshot, s.chave AS chave_socio,
           s.fonte_id AS socio_fonte_id, c.url_origem AS socio_url, c.terminado_em AS socio_coletado
    FROM alvo a
    JOIN socio_pf s ON s.nome_socio_normalizado = a.nome_normalizado AND s.cpf_meio6 = a.cpf_meio6
    LEFT JOIN coleta c ON c.coleta_id = s.coleta_id
    WHERE a.cpf_meio6 IS NOT NULL
    QUALIFY row_number() OVER (PARTITION BY a.pessoa_id, s.cnpj_basico ORDER BY s.data_entrada) = 1
),
pagos AS (
    SELECT a1.pessoa_id, a1.cnpj_basico, sum(r.valor) AS valor, count(*) AS n,
           min(r.data) AS ini, max(r.data) AS fim,
           list({'tabela': r.tabela, 'chave': r.chave, 'fonte_id': r.fonte_id,
                 'url_origem': r.url_origem, 'coletado_em': r.coletado_em,
                 'descricao': 'Pagamento: ' || r.descricao || ' — R$ ' || CAST(r.valor AS VARCHAR)}
                ORDER BY r.valor DESC)[1:30] AS evid
    FROM a1 JOIN recebimento r ON r.pessoa_id = a1.pessoa_id AND r.cnpj_basico = a1.cnpj_basico
    GROUP BY ALL
)
SELECT 'A3' AS regra, 'alto' AS nivel, a1.pessoa_id, a1.cnpj_basico,
       a1.razao_social AS empresa_nome, a1.nome AS pessoa_ligada_nome,
       'empresa_do_politico_recebeu' AS tipo_ligacao,
       'Empresa da qual o político consta como sócio recebeu dinheiro do próprio mandato ('
           || p.n || ' registro(s) entre ' || strftime(p.ini, '%m/%Y') || ' e '
           || strftime(p.fim, '%m/%Y') || ')'
           || coalesce('; sócio desde ' || strftime(a1.data_entrada, '%d/%m/%Y'), '')
           || '.' AS descricao,
       p.valor, p.ini AS periodo_inicio, p.fim AS periodo_fim,
       list_concat([
           {'tabela': 'socio', 'chave': a1.chave_socio, 'fonte_id': a1.socio_fonte_id,
            'url_origem': a1.socio_url, 'coletado_em': a1.socio_coletado,
            'descricao': 'Quadro de sócios: ' || a1.nome_socio || ' ('
                || coalesce(a1.doc_socio_mascarado, 'CPF mascarado') || '), '
                || coalesce(a1.qualificacao, 'sócio') || ', fotografia ' || a1.snapshot}
       ], p.evid) AS evidencias
FROM a1 JOIN pagos p USING (pessoa_id, cnpj_basico)
