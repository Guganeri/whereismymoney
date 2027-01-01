-- M1 — Assessor é sócio, casado só pelo nome (nível médio).
-- Câmara, Senado e ALPB não publicam o CPF dos assessores. Assessor com CPF mascarado (folha do
-- Estado) fica com a regra A2, que exige também os 6 dígitos centrais. Dispara apenas quando: nome
-- com 3 partes ou mais, nome idêntico ao do sócio PF, e esse nome corresponde a UMA única pessoa
-- no quadro de sócios do país (um só conjunto de 6 dígitos centrais de CPF) — senão é homônimo
-- provável.
WITH unicos AS (
    SELECT nome_socio_normalizado
    FROM socio_pf
    GROUP BY nome_socio_normalizado
    HAVING count(DISTINCT coalesce(cpf_meio6, '?')) = 1
),
casos AS (
    SELECT x.pessoa_id, x.nome AS assessor_nome, x.cargo, x.orgao, x.vinculo_id,
           x.fonte_id AS vinc_fonte, x.url_origem AS vinc_url, x.coletado_em AS vinc_coletado,
           x.primeira_fotografia, x.ultima_fotografia,
           s.cnpj_basico, s.razao_social, s.nome_socio, s.doc_socio_mascarado, s.qualificacao,
           s.data_entrada, s.snapshot, s.chave AS chave_socio, s.fonte_id AS socio_fonte,
           c.url_origem AS socio_url, c.terminado_em AS socio_coletado
    FROM assessor_alvo x
    JOIN alvo a ON a.pessoa_id = x.pessoa_id
    JOIN socio_pf s ON s.nome_socio_normalizado = x.nome_normalizado
    JOIN unicos u ON u.nome_socio_normalizado = s.nome_socio_normalizado
    LEFT JOIN coleta c ON c.coleta_id = s.coleta_id
    WHERE len(string_split(x.nome_normalizado, ' ')) >= 3
      AND x.cpf_meio6 IS NULL
      AND x.nome_normalizado <> a.nome_normalizado
    QUALIFY row_number() OVER (PARTITION BY x.pessoa_id, x.nome_normalizado, s.cnpj_basico
                               ORDER BY s.data_entrada) = 1
),
pagos AS (
    SELECT c.pessoa_id, c.cnpj_basico, sum(r.valor) AS valor, count(*) AS n,
           min(r.data) AS ini, max(r.data) AS fim,
           list({'tabela': r.tabela, 'chave': r.chave, 'fonte_id': r.fonte_id,
                 'url_origem': r.url_origem, 'coletado_em': r.coletado_em,
                 'descricao': 'Pagamento: ' || r.descricao || ' — R$ ' || CAST(r.valor AS VARCHAR)}
                ORDER BY r.valor DESC)[1:30] AS evid
    FROM (SELECT DISTINCT pessoa_id, cnpj_basico FROM casos) c
    JOIN recebimento r ON r.pessoa_id = c.pessoa_id AND r.cnpj_basico = c.cnpj_basico
    GROUP BY ALL
)
SELECT 'M1' AS regra, 'medio' AS nivel, c.pessoa_id, c.cnpj_basico,
       c.razao_social AS empresa_nome, c.assessor_nome AS pessoa_ligada_nome,
       'socio_assessor' AS tipo_ligacao,
       'Pessoa com o mesmo nome completo de um(a) assessor(a) do gabinete ('
           || coalesce(c.cargo, 'servidor') || ') consta como sócia de '
           || coalesce(c.razao_social, 'empresa de CNPJ básico ' || c.cnpj_basico)
           || '. A fonte do gabinete não publica CPF, então pode ser homônimo.'
           || CASE WHEN p.n IS NOT NULL
                   THEN ' A empresa recebeu dinheiro do mandato deste político (' || p.n || ' registro(s)).'
                   ELSE '' END AS descricao,
       p.valor, coalesce(p.ini, c.data_entrada) AS periodo_inicio, p.fim AS periodo_fim,
       list_concat([
           {'tabela': 'vinculo_funcional', 'chave': c.vinculo_id, 'fonte_id': c.vinc_fonte,
            'url_origem': c.vinc_url, 'coletado_em': c.vinc_coletado,
            'descricao': 'Lotação no gabinete: ' || c.assessor_nome || ' — ' || coalesce(c.cargo, '')
                || ' (visto entre ' || strftime(c.primeira_fotografia, '%d/%m/%Y') || ' e '
                || strftime(c.ultima_fotografia, '%d/%m/%Y') || ')'},
           {'tabela': 'socio', 'chave': c.chave_socio, 'fonte_id': c.socio_fonte,
            'url_origem': c.socio_url, 'coletado_em': c.socio_coletado,
            'descricao': 'Quadro de sócios: ' || c.nome_socio || ' ('
                || coalesce(c.doc_socio_mascarado, 'CPF mascarado') || '), '
                || coalesce(c.qualificacao, 'sócio') || ', fotografia ' || c.snapshot}
       ], coalesce(p.evid, [])) AS evidencias
FROM casos c LEFT JOIN pagos p USING (pessoa_id, cnpj_basico)
