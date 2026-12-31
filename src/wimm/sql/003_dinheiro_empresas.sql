-- Bloco B: dinheiro (gasto, emenda), assessores (vinculo_funcional), empresas (Receita),
-- sanções (CGU) e cruzamentos (indicio). Multi-estado: toda linha tem uf ou se liga a uma pessoa
-- com mandato numa uf. Nenhuma coluna guarda CPF completo.

-- Gasto atribuído a um político (seção "Gastos por político"). Uma linha por documento da fonte.
CREATE TABLE IF NOT EXISTS gasto (
    gasto_id                 VARCHAR PRIMARY KEY,  -- <fonte>_<id do documento na fonte>
    uf                       VARCHAR NOT NULL,
    politico_pessoa_id       VARCHAR NOT NULL,
    mandato_id               VARCHAR,
    tipo_gasto               VARCHAR NOT NULL,     -- cota_parlamentar | verba_indenizatoria | ...
    categoria                VARCHAR,              -- texto da fonte (ex.: "COMBUSTÍVEIS E LUBRIFICANTES.")
    data                     DATE,
    competencia              VARCHAR,              -- AAAAMM
    ano                      INTEGER NOT NULL,
    valor                    DECIMAL(14, 2) NOT NULL,
    valor_tipo               VARCHAR NOT NULL,     -- reembolsado | pago | empenhado | liquidado
    fornecedor_doc           VARCHAR,              -- CNPJ (14) ou CPF mascarado; nulo se a fonte não traz
    fornecedor_tipo_doc      VARCHAR,              -- cnpj | cpf | outro
    fornecedor_doc_mascarado BOOLEAN NOT NULL DEFAULT false,
    fornecedor_nome          VARCHAR,
    documento                VARCHAR,              -- nº da nota / recibo
    url_documento            VARCHAR,              -- link do comprovante na fonte, quando existe
    fonte_id                 VARCHAR NOT NULL,
    coleta_id                BIGINT,
    url_origem               VARCHAR NOT NULL,
    coletado_em              TIMESTAMP NOT NULL,
    hash_linha               VARCHAR
);
CREATE INDEX IF NOT EXISTS gasto_politico ON gasto (politico_pessoa_id);
CREATE INDEX IF NOT EXISTS gasto_fornecedor ON gasto (fornecedor_doc);

-- Assessores e servidores ligados a um político. Fotografia semanal: cada coleta acrescenta as
-- linhas da data (competencia = AAAA-MM-DD da fotografia), criando histórico daqui para frente.
CREATE TABLE IF NOT EXISTS vinculo_funcional (
    vinculo_id          VARCHAR PRIMARY KEY,       -- <fonte>_<id na fonte>_<fotografia>
    uf                  VARCHAR NOT NULL,
    nome                VARCHAR NOT NULL,
    nome_normalizado    VARCHAR NOT NULL,
    cpf_meio6           VARCHAR,                   -- só quando a fonte mostra CPF mascarado
    orgao               VARCHAR NOT NULL,          -- camara_deputados | senado_federal | ...
    politico_pessoa_id  VARCHAR,                   -- gabinete; nulo se não foi possível ligar
    cargo               VARCHAR,
    lotacao_texto       VARCHAR,
    inicio              DATE,
    fim                 DATE,
    situacao            VARCHAR,
    fotografia          DATE NOT NULL,
    fonte_id            VARCHAR NOT NULL,
    coleta_id           BIGINT,
    url_origem          VARCHAR NOT NULL,
    coletado_em         TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS vinculo_nome ON vinculo_funcional (nome_normalizado);
CREATE INDEX IF NOT EXISTS vinculo_politico ON vinculo_funcional (politico_pessoa_id);

-- Emendas parlamentares (CGU). Filtradas pelo AUTOR (não pela UF de aplicação).
CREATE TABLE IF NOT EXISTS emenda (
    emenda_id           VARCHAR PRIMARY KEY,       -- código da emenda na CGU
    uf                  VARCHAR NOT NULL,          -- uf do autor
    autor_pessoa_id     VARCHAR,                   -- nulo para bancada/comissão
    autor_nome          VARCHAR NOT NULL,          -- texto da fonte
    ano                 INTEGER NOT NULL,
    numero              VARCHAR,
    tipo                VARCHAR,
    funcao              VARCHAR,
    subfuncao           VARCHAR,
    localidade          VARCHAR,                   -- local de aplicação informado
    uf_aplicacao        VARCHAR,
    valor_empenhado     DECIMAL(16, 2),
    valor_liquidado     DECIMAL(16, 2),
    valor_pago          DECIMAL(16, 2),
    fonte_id            VARCHAR NOT NULL,
    coleta_id           BIGINT,
    url_origem          VARCHAR NOT NULL,
    coletado_em         TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS emenda_autor ON emenda (autor_pessoa_id);

CREATE TABLE IF NOT EXISTS emenda_favorecido (
    emenda_id           VARCHAR NOT NULL,
    favorecido_doc      VARCHAR,                   -- CNPJ (14) ou CPF mascarado
    favorecido_tipo_doc VARCHAR,
    favorecido_nome     VARCHAR,
    municipio           VARCHAR,
    uf_favorecido       VARCHAR,
    valor               DECIMAL(16, 2),
    competencia         VARCHAR,                   -- AAAAMM
    fonte_id            VARCHAR NOT NULL,
    coleta_id           BIGINT,
    url_origem          VARCHAR NOT NULL,
    coletado_em         TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS emenda_fav_doc ON emenda_favorecido (favorecido_doc);

-- Receita Federal (fotografia mensal). Só as empresas de interesse: fornecedores e favorecidos dos
-- políticos e empresas em que algum político/assessor pode ser sócio.
CREATE TABLE IF NOT EXISTS empresa (
    cnpj_basico         VARCHAR PRIMARY KEY,
    razao_social        VARCHAR,
    razao_normalizada   VARCHAR,
    natureza_juridica   VARCHAR,
    capital_social      DECIMAL(18, 2),
    porte               VARCHAR,
    snapshot            VARCHAR NOT NULL,          -- AAAA-MM
    fonte_id            VARCHAR NOT NULL,
    coleta_id           BIGINT
);

CREATE TABLE IF NOT EXISTS estabelecimento (
    cnpj                VARCHAR PRIMARY KEY,
    cnpj_basico         VARCHAR NOT NULL,
    matriz              BOOLEAN,
    nome_fantasia       VARCHAR,
    situacao            VARCHAR,
    data_situacao       DATE,
    data_abertura       DATE,
    cnae_principal      VARCHAR,
    logradouro          VARCHAR,
    numero              VARCHAR,
    complemento         VARCHAR,
    bairro              VARCHAR,
    cep                 VARCHAR,
    cod_municipio_rf    VARCHAR,
    municipio           VARCHAR,
    uf                  VARCHAR,
    endereco_normalizado VARCHAR,
    snapshot            VARCHAR NOT NULL,
    fonte_id            VARCHAR NOT NULL,
    coleta_id           BIGINT
);
CREATE INDEX IF NOT EXISTS estab_basico ON estabelecimento (cnpj_basico);

CREATE TABLE IF NOT EXISTS socio (
    cnpj_basico             VARCHAR NOT NULL,
    tipo_socio              VARCHAR NOT NULL,      -- PJ | PF | estrangeiro
    nome_socio              VARCHAR,
    nome_socio_normalizado  VARCHAR,
    doc_socio_mascarado     VARCHAR,               -- PF: ***999999** (como a Receita publica)
    cpf_meio6               VARCHAR,
    qualificacao            VARCHAR,
    data_entrada            DATE,
    snapshot                VARCHAR NOT NULL,
    fonte_id                VARCHAR NOT NULL,
    coleta_id               BIGINT
);
CREATE INDEX IF NOT EXISTS socio_basico ON socio (cnpj_basico);
CREATE INDEX IF NOT EXISTS socio_nome ON socio (nome_socio_normalizado);
CREATE INDEX IF NOT EXISTS socio_meio6 ON socio (cpf_meio6);

-- Frequência de sobrenomes entre todos os sócios PF do país (base para "sobrenome comum").
CREATE TABLE IF NOT EXISTS sobrenome_frequencia (
    sobrenome   VARCHAR PRIMARY KEY,
    qtd         BIGINT NOT NULL,
    snapshot    VARCHAR NOT NULL
);

-- Quantos sócios PF existem com cada nome completo no país (detecta homônimos).
CREATE TABLE IF NOT EXISTS nome_socio_frequencia (
    nome_normalizado VARCHAR PRIMARY KEY,
    qtd              BIGINT NOT NULL,
    snapshot         VARCHAR NOT NULL
);

-- CEIS / CNEP (CGU)
CREATE TABLE IF NOT EXISTS sancao (
    sancao_id           VARCHAR PRIMARY KEY,
    cadastro            VARCHAR NOT NULL,          -- CEIS | CNEP
    doc                 VARCHAR,                   -- CNPJ (14) ou CPF mascarado
    tipo_doc            VARCHAR,
    nome                VARCHAR,
    tipo_sancao         VARCHAR,
    orgao_sancionador   VARCHAR,
    uf_orgao            VARCHAR,
    inicio              DATE,
    fim                 DATE,
    fundamentacao       VARCHAR,
    processo            VARCHAR,
    fonte_id            VARCHAR NOT NULL,
    coleta_id           BIGINT,
    url_origem          VARCHAR NOT NULL,
    coletado_em         TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS sancao_doc ON sancao (doc);

-- Cruzamentos (seção "Vínculos"). Recalculados por completo a cada execução do motor.
CREATE TABLE IF NOT EXISTS indicio (
    indicio_id              VARCHAR PRIMARY KEY,
    uf                      VARCHAR NOT NULL,
    regra                   VARCHAR NOT NULL,      -- A1 | A3 | M1 | B1 | B2
    nivel                   VARCHAR NOT NULL,      -- alto | medio | baixo | sinal
    politico_pessoa_id      VARCHAR NOT NULL,
    empresa_cnpj_basico     VARCHAR,
    empresa_nome            VARCHAR,
    pessoa_ligada_nome      VARCHAR,               -- sócio/assessor envolvido (nunca CPF)
    tipo_ligacao            VARCHAR NOT NULL,      -- socio_politico | socio_assessor | mesmo_sobrenome | fornecedor_sancionado | ...
    descricao               VARCHAR NOT NULL,
    valor_recebido_total    DECIMAL(16, 2),
    periodo_inicio          DATE,
    periodo_fim             DATE,
    versao_regra            VARCHAR NOT NULL,
    gerado_em               TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS indicio_politico ON indicio (politico_pessoa_id);

CREATE TABLE IF NOT EXISTS indicio_evidencia (
    indicio_id      VARCHAR NOT NULL,
    ordem           INTEGER NOT NULL,
    tabela          VARCHAR NOT NULL,
    chave_registro  VARCHAR NOT NULL,
    fonte_id        VARCHAR NOT NULL,
    url_origem      VARCHAR,
    coletado_em     TIMESTAMP,
    descricao       VARCHAR NOT NULL
);
CREATE INDEX IF NOT EXISTS evidencia_indicio ON indicio_evidencia (indicio_id);
