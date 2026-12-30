-- Controle de coleta: catálogo de fontes e registro de cada execução.
-- URLs das fontes ficam aqui (e em wimm/fontes.py), nunca espalhadas no código dos conectores.

CREATE TABLE IF NOT EXISTS fonte (
    fonte_id            VARCHAR PRIMARY KEY,   -- ex.: tse_candidatos, camara_ceap
    nome                VARCHAR NOT NULL,
    orgao_responsavel   VARCHAR NOT NULL,
    uf                  VARCHAR NOT NULL,      -- 'BR' para fontes nacionais
    url_base            VARCHAR NOT NULL,      -- pode ter {ano}/{uf} como modelo
    url_pagina          VARCHAR,               -- página oficial para o cidadão conferir
    tipo_acesso         VARCHAR NOT NULL,      -- api | csv | ods | zip
    licenca             VARCHAR,
    frequencia          VARCHAR,
    observacoes_lacunas VARCHAR,
    atualizado_em       TIMESTAMP NOT NULL DEFAULT current_timestamp
);

CREATE SEQUENCE IF NOT EXISTS coleta_seq START 1;

CREATE TABLE IF NOT EXISTS coleta (
    coleta_id       BIGINT PRIMARY KEY DEFAULT nextval('coleta_seq'),
    fonte_id        VARCHAR NOT NULL,
    parametro       VARCHAR,               -- ex.: 'ano=2022 uf=PB'
    iniciado_em     TIMESTAMP NOT NULL DEFAULT current_timestamp,
    terminado_em    TIMESTAMP,
    status          VARCHAR NOT NULL,      -- em_andamento | ok | sem_mudanca | erro
    qtd_linhas      BIGINT,
    url_origem      VARCHAR,
    versao_remota   VARCHAR,               -- ETag / Last-Modified / tamanho do arquivo remoto
    arquivo_bruto   VARCHAR,               -- caminho relativo a WIMM_DATA_DIR
    sha256_arquivo  VARCHAR,
    erro            VARCHAR
);
