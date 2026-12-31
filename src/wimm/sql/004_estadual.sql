-- Bloco C: contratos de órgãos (Governo do Estado, Assembleia) e campos extras para emendas
-- estaduais. Multi-estado: toda linha tem uf. Nenhuma coluna guarda CPF completo.

-- Contratos/licitações de um órgão. ``politico_pessoa_id`` é o titular do órgão na data da
-- assinatura (secretário de Estado), quando foi possível ligar; senão fica nulo e o contrato só
-- aparece como contrato do órgão.
CREATE TABLE IF NOT EXISTS contratacao (
    contratacao_id           VARCHAR PRIMARY KEY,  -- <fonte>_<id na fonte>
    uf                       VARCHAR NOT NULL,
    orgao_codigo             VARCHAR,
    orgao_nome               VARCHAR NOT NULL,
    politico_pessoa_id       VARCHAR,
    numero                   VARCHAR,
    modalidade               VARCHAR,
    objeto                   VARCHAR,
    fornecedor_doc           VARCHAR,              -- CNPJ (14) ou CPF mascarado
    fornecedor_tipo_doc      VARCHAR,
    fornecedor_doc_mascarado BOOLEAN NOT NULL DEFAULT false,
    fornecedor_nome          VARCHAR,
    valor                    DECIMAL(16, 2),
    data                     DATE,                 -- assinatura
    inicio_vigencia          DATE,
    fim_vigencia             DATE,
    ano                      INTEGER NOT NULL,
    situacao                 VARCHAR,
    url_documento            VARCHAR,
    fonte_id                 VARCHAR NOT NULL,
    coleta_id                BIGINT,
    url_origem               VARCHAR NOT NULL,
    coletado_em              TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS contratacao_politico ON contratacao (politico_pessoa_id);
CREATE INDEX IF NOT EXISTS contratacao_fornecedor ON contratacao (fornecedor_doc);

-- Emendas estaduais trazem o objeto (texto livre com o beneficiário) e o valor indicado.
ALTER TABLE emenda ADD COLUMN IF NOT EXISTS objeto VARCHAR;
ALTER TABLE emenda ADD COLUMN IF NOT EXISTS valor_indicado DECIMAL(16, 2);

-- CNPJ mascarado na fonte (ALPB: ``****41.486/000****``) fica em gasto.fornecedor_doc como a fonte
-- publica, com fornecedor_tipo_doc = 'cnpj_mascarado' e fornecedor_doc_mascarado = true. Ele não
-- entra nas regras que exigem CNPJ completo; só na M5.
