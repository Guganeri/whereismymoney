-- Núcleo: pessoas, políticos e mandatos. Multi-estado: toda linha de mandato tem uf.
-- Nenhuma coluna guarda CPF completo.

CREATE TABLE IF NOT EXISTS municipio (
    cod_ibge        VARCHAR PRIMARY KEY,   -- 7 dígitos
    cod_tse         VARCHAR,               -- código da unidade eleitoral (SG_UE) no TSE
    nome            VARCHAR NOT NULL,
    nome_normalizado VARCHAR NOT NULL,
    uf              VARCHAR NOT NULL,
    fonte_id        VARCHAR NOT NULL,
    coleta_id       BIGINT
);

CREATE TABLE IF NOT EXISTS pessoa (
    pessoa_id        VARCHAR PRIMARY KEY,  -- interno, estável enquanto o sal local não mudar
    nome             VARCHAR NOT NULL,
    nome_normalizado VARCHAR NOT NULL,
    cpf_hash         VARCHAR,              -- SHA-256 com sal local; nulo se a fonte não traz CPF
    cpf_meio6        VARCHAR,              -- 6 dígitos centrais (casa com fontes mascaradas)
    cpf_mascarado    VARCHAR,              -- ***.999.999-** (único formato exibível)
    titulo_hash      VARCHAR,              -- título de eleitor com sal (liga candidaturas sem CPF)
    data_nascimento  DATE,
    fonte_id         VARCHAR NOT NULL,
    coleta_id        BIGINT
);

CREATE TABLE IF NOT EXISTS politico (
    pessoa_id         VARCHAR PRIMARY KEY,
    nome_urna         VARCHAR,
    partido_atual     VARCHAR,             -- partido da candidatura mais recente
    id_camara         VARCHAR,
    cod_senado        VARCHAR,
    id_alpb           VARCHAR,
    sq_candidato_tse  VARCHAR[],
    fonte_id          VARCHAR NOT NULL,
    coleta_id         BIGINT
);

CREATE TABLE IF NOT EXISTS mandato (
    mandato_id          VARCHAR PRIMARY KEY,
    pessoa_id           VARCHAR NOT NULL,
    uf                  VARCHAR NOT NULL,
    esfera              VARCHAR NOT NULL,  -- federal | estadual | municipal
    poder               VARCHAR NOT NULL,  -- legislativo | executivo
    cargo               VARCHAR NOT NULL,  -- deputado_federal, senador, suplente_senador, ...
    cod_ibge_municipio  VARCHAR,           -- só municipal
    nome_municipio      VARCHAR,
    orgao_id            VARCHAR,
    inicio              DATE,
    fim                 DATE,              -- fim previsto; cassação/renúncia vêm de outras fontes
    ano_eleicao         INTEGER NOT NULL,
    partido_eleicao     VARCHAR,
    situacao_eleicao    VARCHAR,           -- texto do TSE: ELEITO, ELEITO POR QP...
    sq_candidato_tse    VARCHAR,
    observacao          VARCHAR,
    fonte_id            VARCHAR NOT NULL,
    coleta_id           BIGINT,
    url_origem          VARCHAR,
    coletado_em         TIMESTAMP,
    hash_linha          VARCHAR
);

CREATE INDEX IF NOT EXISTS pessoa_cpf_hash ON pessoa (cpf_hash);
CREATE INDEX IF NOT EXISTS pessoa_cpf_meio6 ON pessoa (cpf_meio6);
CREATE INDEX IF NOT EXISTS pessoa_nome ON pessoa (nome_normalizado);
CREATE INDEX IF NOT EXISTS mandato_pessoa ON mandato (pessoa_id);
