-- Tabelas temporárias usadas pelas regras. Parâmetros: $uf, $esferas (lista), $top_comuns.
-- Recriadas a cada execução do motor (wimm cruzar).

-- Políticos alvo: quem exerceu mandato na UF nas esferas pedidas.
CREATE OR REPLACE TEMP TABLE alvo AS
SELECT p.pessoa_id, p.nome, p.nome_normalizado, p.cpf_meio6,
       coalesce(pol.nome_urna, p.nome) AS nome_exibicao,
       min(m.inicio) AS inicio, max(m.fim) AS fim,
       arg_min(m.mandato_id, m.inicio) AS mandato_id,
       arg_min(m.fonte_id, m.inicio) AS mandato_fonte_id,
       arg_min(m.url_origem, m.inicio) AS mandato_url,
       arg_min(m.coletado_em, m.inicio) AS mandato_coletado_em
FROM pessoa p
JOIN politico pol USING (pessoa_id)
JOIN mandato m USING (pessoa_id)
WHERE m.uf = $uf AND list_contains($esferas, m.esfera)
GROUP BY ALL
-- suplente de senador que nunca assumiu não exerceu mandato
HAVING bool_or(m.cargo <> 'suplente_senador');

-- Partículas que não contam como sobrenome.
CREATE OR REPLACE TEMP TABLE particula AS
SELECT unnest(['DA', 'DE', 'DO', 'DAS', 'DOS', 'E', 'D', 'FILHO', 'FILHA', 'JUNIOR', 'JR',
               'NETO', 'NETA', 'SOBRINHO', 'SEGUNDO', 'TERCEIRO']) AS parte;

-- Sobrenomes comuns: os $top_comuns mais frequentes entre os sócios PF do país (Receita) mais
-- uma lista fixa, usada também quando a Receita ainda não foi carregada.
CREATE OR REPLACE TEMP TABLE sobrenome_comum AS
SELECT sobrenome FROM (
    SELECT sobrenome FROM sobrenome_frequencia ORDER BY qtd DESC LIMIT $top_comuns
)
UNION
SELECT unnest(['SILVA', 'SANTOS', 'SOUZA', 'SOUSA', 'OLIVEIRA', 'PEREIRA', 'LIMA', 'COSTA',
               'FERREIRA', 'RODRIGUES', 'ALVES', 'NASCIMENTO', 'ARAUJO', 'MELO', 'BARBOSA',
               'RIBEIRO', 'MARTINS', 'CARVALHO', 'GOMES', 'ROCHA', 'ALMEIDA', 'LOPES', 'SOARES',
               'FERNANDES', 'VIEIRA', 'MEDEIROS', 'CAVALCANTI', 'CAVALCANTE', 'DIAS', 'NUNES',
               'MOREIRA', 'CARDOSO', 'TEIXEIRA', 'CORREIA', 'MENDES', 'FREITAS', 'MONTEIRO',
               'ANDRADE', 'BATISTA', 'MARQUES', 'MOURA', 'PINTO', 'XAVIER', 'BEZERRA',
               'FARIAS', 'FARIA', 'MACEDO', 'BRITO', 'MACHADO', 'CRUZ', 'FRANCA', 'MORAIS',
               'MORAES', 'PAIVA', 'DUARTE', 'NOGUEIRA', 'QUEIROZ', 'SANTANA', 'JESUS']);

-- Sobrenomes de cada político alvo (todas as partes depois do primeiro nome, sem partículas).
CREATE OR REPLACE TEMP TABLE sobrenome_alvo AS
SELECT DISTINCT a.pessoa_id, s.parte AS sobrenome
FROM alvo a, unnest(string_split(a.nome_normalizado, ' ')[2:]) AS s(parte)
WHERE length(s.parte) >= 3
  AND s.parte NOT IN (SELECT parte FROM particula)
  AND s.parte NOT IN (SELECT sobrenome FROM sobrenome_comum);

-- Todo dinheiro que saiu do mandato para uma empresa (CNPJ completo): cota/verba, emendas e
-- contratos do órgão chefiado pelo político. CNPJ mascarado (ALPB) fica de fora: só a M5 usa.
CREATE OR REPLACE TEMP TABLE recebimento AS
SELECT g.politico_pessoa_id AS pessoa_id, g.fornecedor_doc AS cnpj,
       left(g.fornecedor_doc, 8) AS cnpj_basico, g.fornecedor_nome AS nome_recebedor,
       g.valor, g.data, 'gasto' AS tabela, g.gasto_id AS chave, g.fonte_id, g.url_origem,
       g.coletado_em,
       coalesce(g.categoria, g.tipo_gasto) || ' — ' || coalesce(g.fornecedor_nome, '')
           || ' — ' || coalesce(strftime(g.data, '%d/%m/%Y'), g.competencia, '') AS descricao
FROM gasto g
WHERE g.uf = $uf AND g.fornecedor_tipo_doc = 'cnpj' AND g.fornecedor_doc IS NOT NULL
UNION ALL
SELECT e.autor_pessoa_id, f.favorecido_doc, left(f.favorecido_doc, 8), f.favorecido_nome,
       f.valor,
       CASE WHEN length(f.competencia) = 6
            THEN make_date(CAST(left(f.competencia, 4) AS INT), CAST(right(f.competencia, 2) AS INT), 1)
            ELSE make_date(e.ano, 1, 1) END,
       'emenda_favorecido', e.emenda_id || ':' || f.favorecido_doc || ':' || coalesce(f.competencia, ''),
       f.fonte_id, f.url_origem, f.coletado_em,
       'Emenda ' || coalesce(e.numero, e.emenda_id) || ' (' || e.ano || ') — favorecido '
           || coalesce(f.favorecido_nome, '')
FROM emenda_favorecido f
JOIN emenda e USING (emenda_id)
WHERE e.uf = $uf AND e.autor_pessoa_id IS NOT NULL
  AND f.favorecido_tipo_doc = 'cnpj' AND f.favorecido_doc IS NOT NULL
UNION ALL
-- contratos de órgão ligados ao titular (secretário de Estado) na data da assinatura
SELECT c.politico_pessoa_id, c.fornecedor_doc, left(c.fornecedor_doc, 8), c.fornecedor_nome,
       c.valor, c.data, 'contratacao', c.contratacao_id, c.fonte_id, c.url_origem, c.coletado_em,
       'Contrato ' || coalesce(c.numero, '') || ' — ' || c.orgao_nome || ' — '
           || coalesce(c.fornecedor_nome, '') || ' — ' || coalesce(strftime(c.data, '%d/%m/%Y'), '')
FROM contratacao c
WHERE c.uf = $uf AND c.politico_pessoa_id IS NOT NULL AND c.valor IS NOT NULL
  AND c.fornecedor_tipo_doc = 'cnpj' AND c.fornecedor_doc IS NOT NULL;

-- Assessores ligados a cada político alvo (qualquer fotografia: guarda histórico).
CREATE OR REPLACE TEMP TABLE assessor_alvo AS
SELECT v.politico_pessoa_id AS pessoa_id, v.nome, v.nome_normalizado, v.cpf_meio6, v.cargo,
       v.orgao,
       min(v.fotografia) AS primeira_fotografia, max(v.fotografia) AS ultima_fotografia,
       arg_max(v.vinculo_id, v.fotografia) AS vinculo_id,
       arg_max(v.fonte_id, v.fotografia) AS fonte_id,
       arg_max(v.url_origem, v.fotografia) AS url_origem,
       arg_max(v.coletado_em, v.fotografia) AS coletado_em
FROM vinculo_funcional v
JOIN alvo a ON a.pessoa_id = v.politico_pessoa_id
GROUP BY ALL;

-- Sócios pessoa física, com o nome da empresa quando conhecido.
CREATE OR REPLACE TEMP TABLE socio_pf AS
SELECT s.*, e.razao_social,
       s.cnpj_basico || ':' || s.nome_socio_normalizado || ':' || coalesce(s.cpf_meio6, '') AS chave
FROM socio s LEFT JOIN empresa e USING (cnpj_basico)
WHERE s.tipo_socio = 'PF' AND s.nome_socio_normalizado IS NOT NULL;
