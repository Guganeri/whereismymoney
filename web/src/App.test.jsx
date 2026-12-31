import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App.jsx";

// Dados fictícios no formato da API.
const mandato = (extra) => ({
  mandato_id: extra.mandato_id,
  esfera: "federal",
  partido_eleicao: "PTX",
  situacao_eleicao: "ELEITO",
  observacao: null,
  nome_municipio: null,
  cod_ibge_municipio: null,
  fonte_id: "tse_candidatos",
  url_origem: "https://cdn.tse.jus.br/x.zip",
  coletado_em: "2026-12-30T16:00:00",
  pessoa_id: extra.mandato_id,
  cpf_mascarado: "***.000.000-**",
  ...extra,
});

const RESPOSTAS = {
  "/api/esferas?uf=PB": [
    { esfera: "federal", pessoas: 2, mandatos: 2, municipios: 0, cargos: [] },
    { esfera: "estadual", pessoas: 1, mandatos: 1, municipios: 0, cargos: [] },
    { esfera: "municipal", pessoas: 3, mandatos: 3, municipios: 2, cargos: [] },
  ],
  "/api/esferas/federal/mandatos?uf=PB": [
    mandato({ mandato_id: "a", cargo: "senador", nome: "Senadora Fictícia", nome_urna: "SENADORA",
      ano_eleicao: 2018, inicio: "2019-02-01", fim: "2027-01-31" }),
    mandato({ mandato_id: "b", cargo: "deputado_federal", nome: "Deputado Fictício",
      nome_urna: "DEPUTADO", ano_eleicao: 2022, inicio: "2023-02-01", fim: "2027-01-31" }),
  ],
  "/api/municipios?uf=PB": [
    { cod_ibge: "2504009", nome: "Campina Grande", pessoas: 1, mandatos: 1 },
    { cod_ibge: "2507507", nome: "João Pessoa", pessoas: 2, mandatos: 3 },
  ],
  "/api/municipios/2507507/mandatos": {
    cod_ibge: "2507507",
    nome: "João Pessoa",
    uf: "PB",
    mandatos: [
      mandato({ mandato_id: "p", cargo: "prefeito", esfera: "municipal", nome: "Prefeito Fictício",
        nome_urna: "PREFEITO", ano_eleicao: 2024, inicio: "2025-01-01", fim: "2028-12-31",
        nome_municipio: "JOÃO PESSOA", cod_ibge_municipio: "2507507" }),
      mandato({ mandato_id: "v24", cargo: "vereador", esfera: "municipal",
        nome: "Vereadora Fictícia", nome_urna: "VEREADORA", ano_eleicao: 2024,
        inicio: "2025-01-01", fim: "2028-12-31", nome_municipio: "JOÃO PESSOA" }),
      mandato({ mandato_id: "v20", cargo: "vereador", esfera: "municipal",
        nome: "Vereadora Fictícia", nome_urna: "VEREADORA", ano_eleicao: 2020,
        inicio: "2021-01-01", fim: "2024-12-31", nome_municipio: "JOÃO PESSOA" }),
    ],
  },
};

async function abrir(hash) {
  window.location.hash = hash;
  await act(async () => {
    render(<App />);
  });
}

beforeEach(() => {
  window.scrollTo = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url) => {
      const corpo = RESPOSTAS[url];
      return corpo
        ? { ok: true, json: async () => corpo }
        : { ok: false, status: 404, json: async () => ({}) };
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("navegação por esfera e município", () => {
  it("início mostra os três agrupamentos com links", async () => {
    await abrir("#/");
    const federal = await screen.findByRole("link", { name: /Federal/ });
    expect(federal.getAttribute("href")).toBe("#/esfera/federal");
    expect(screen.getByRole("link", { name: /Estadual/ }).getAttribute("href")).toBe(
      "#/esfera/estadual",
    );
    const municipal = screen.getByRole("link", { name: /Municipal/ });
    expect(municipal.getAttribute("href")).toBe("#/municipios");
    expect(municipal.textContent).toContain("pessoas em 2 municípios");
  });

  it("agrupamento federal lista os nomes por cargo", async () => {
    await abrir("#/esfera/federal");
    expect(await screen.findByRole("heading", { name: /Senadores/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Deputados federais/ })).toBeTruthy();
    expect(screen.getByText("SENADORA")).toBeTruthy();
    expect(screen.getByText("DEPUTADO")).toBeTruthy();
    expect(screen.getByText("2019–2027")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "TSE" })[0].getAttribute("href")).toBe(
      "https://cdn.tse.jus.br/x.zip",
    );
  });

  it("lista de municípios filtra pela busca, sem acento", async () => {
    await abrir("#/municipios");
    await screen.findByText("João Pessoa");
    fireEvent.change(screen.getByLabelText("Buscar município"), { target: { value: "joao" } });
    const itens = screen.getAllByRole("listitem");
    expect(itens).toHaveLength(1);
    expect(within(itens[0]).getByRole("link").getAttribute("href")).toBe("#/municipio/2507507");
  });

  it("página do município separa por eleição e cargo", async () => {
    await abrir("#/municipio/2507507");
    expect(await screen.findByRole("heading", { name: "João Pessoa (PB)" })).toBeTruthy();
    const periodos = screen.getAllByRole("heading", { name: /Eleição de/ });
    expect(periodos.map((h) => h.textContent)).toEqual([
      "Eleição de 2024 · mandato 2025–2028",
      "Eleição de 2020 · mandato 2021–2024",
    ]);
    expect(screen.getByRole("heading", { name: /Prefeito/ })).toBeTruthy();
    expect(screen.getAllByText("VEREADORA")).toHaveLength(2);
  });
});

// ------------------------------------------------------------- Gastos e Vínculos

const COLETA = "2026-12-30T16:00:00";

Object.assign(RESPOSTAS, {
  "/api/gastos/politicos?uf=PB&esfera=federal": [
    {
      pessoa_id: "pes_1", nome: "Senadora Fictícia", nome_urna: "SENADORA", partido_atual: "PTX",
      cargos: ["senador"], total_gastos: 3000, documentos: 2,
      por_ano: [{ ano: 2021, valor: 1000, documentos: 1 }, { ano: 2022, valor: 2000, documentos: 1 }],
      fontes: ["senado_ceaps"], coletado_em: COLETA, emendas: 1, emendas_pago: 500000,
      indicios: { alto: 1, medio: 0, baixo: 0, sinal: 1 },
    },
  ],
  "/api/gastos/politicos/pes_1": {
    pessoa_id: "pes_1", nome: "Senadora Fictícia", nome_urna: "SENADORA", partido_atual: "PTX",
    cpf_mascarado: "***.456.789-**",
    mandatos: [{ cargo: "senador", inicio: "2019-02-01", fim: "2027-01-31" }],
    por_ano: [{ ano: 2021, valor: 1000, documentos: 1 }, { ano: 2022, valor: 2000, documentos: 1 }],
    por_ano_categoria: [
      { ano: 2021, tipo_gasto: "cota_parlamentar", categoria: "Aluguel de imóveis", valor: 1000,
        documentos: 1, fontes: ["senado_ceaps"] },
      { ano: 2022, tipo_gasto: "cota_parlamentar", categoria: "Passagens aéreas", valor: 2000,
        documentos: 1, fontes: ["senado_ceaps"] },
    ],
    maiores_fornecedores: [
      { fornecedor_doc: "11.111.111/0001-91", fornecedor_nome: "EMPRESA UM", valor: 2000,
        documentos: 1, primeira: "2022-05-01", ultima: "2022-05-01" },
    ],
    fontes: [
      { fonte_id: "senado_ceaps", nome: "Senado — CEAPS", orgao_responsavel: "Senado Federal",
        url_pagina: "https://www12.senado.leg.br/transparencia",
        urls_origem: ["https://www.senado.gov.br/transparencia/LAI/verba/despesa_ceaps_2022.csv"],
        coletado_em: COLETA, valor: 3000, documentos: 2 },
    ],
    emendas_por_ano: [],
    indicios: [{ nivel: "alto", quantidade: 1 }],
  },
  "/api/vinculos/regras": {
    aviso_legal: "Indícios não são acusações.",
    regras: [{ regra: "A1", versao: 1, nome: "Político é sócio de empresa", nivel: "alto",
      como: "Nome e CPF parcial iguais." }],
  },
  "/api/vinculos?uf=PB": {
    total: 1, pagina: 1, aviso_legal: "Indícios não são acusações.",
    itens: [
      { indicio_id: "ind_1", regra: "A1", nivel: "alto", politico_nome: "Senadora Fictícia",
        nome_urna: "SENADORA", empresa_nome: "EMPRESA UM", descricao: "A política consta como sócia.",
        valor_recebido_total: null, evidencias: 2, fontes: ["receita_cnpj", "tse_candidatos"] },
    ],
  },
  "/api/vinculos?uf=PB&nivel=medio": { total: 0, pagina: 1, itens: [] },
  "/api/vinculos/ind_1": {
    indicio_id: "ind_1", regra: "A1", nivel: "alto", politico_nome: "Senadora Fictícia",
    nome_urna: "SENADORA", empresa_nome: "EMPRESA UM", descricao: "A política consta como sócia.",
    regra_info: { nome: "Político é sócio de empresa", como: "Nome e CPF parcial iguais." },
    aviso_legal: "Indícios não são acusações.",
    evidencias: [
      { ordem: 1, descricao: "Quadro de sócios", fonte_id: "receita_cnpj",
        fonte_nome: "Receita Federal — CNPJ", url_origem: "https://arquivos.receitafederal.gov.br/x",
        coletado_em: COLETA },
    ],
  },
});

describe("seção Gastos por político", () => {
  it("lista com total por ano, fonte e data de coleta", async () => {
    await abrir("#/gastos");
    const link = await screen.findByRole("link", { name: "SENADORA" });
    expect(link.getAttribute("href")).toBe("#/gastos/pes_1");
    expect(screen.getByRole("columnheader", { name: "2021" })).toBeTruthy();
    expect(screen.getByText(/R\$\s*3\.000,00/)).toBeTruthy();
    expect(screen.getByText(/Senado — CEAPS · coletado em 30\/12\/2026/)).toBeTruthy();
  });

  it("detalhe filtra categorias por ano e mostra fornecedores e fontes", async () => {
    await abrir("#/gastos/pes_1");
    expect(await screen.findByRole("heading", { name: "SENADORA" })).toBeTruthy();
    expect(screen.getByText(/CPF \*\*\*\.456\.789-\*\*/)).toBeTruthy();
    expect(screen.getByText("Aluguel de imóveis")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^2022/ }));
    expect(screen.queryByText("Aluguel de imóveis")).toBeNull();
    expect(screen.getByText("Passagens aéreas")).toBeTruthy();
    expect(screen.getByText("EMPRESA UM")).toBeTruthy();
    expect(screen.getByRole("link", { name: "despesa_ceaps_2022.csv" })).toBeTruthy();
  });
});

describe("seção Vínculos", () => {
  it("lista indícios com nível, aviso legal e link das evidências", async () => {
    await abrir("#/vinculos");
    expect(await screen.findByText("A política consta como sócia.")).toBeTruthy();
    expect(screen.getAllByText("Confiança alta").length).toBeGreaterThan(0);
    expect(screen.getByText("Indícios não são acusações.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "ver evidências" }).getAttribute("href")).toBe(
      "#/vinculo/ind_1",
    );
    await act(async () => {
      fireEvent.change(screen.getByRole("combobox"), { target: { value: "medio" } });
    });
    expect(await screen.findByText("0 indícios")).toBeTruthy();
  });

  it("detalhe mostra evidências com fonte e data de coleta", async () => {
    await abrir("#/vinculo/ind_1");
    const fonte = await screen.findByRole("link", { name: "Receita Federal — CNPJ" });
    expect(fonte.getAttribute("href")).toBe("https://arquivos.receitafederal.gov.br/x");
    expect(screen.getByText("30/12/2026")).toBeTruthy();
  });

  it("aviso legal fixo em todas as páginas", async () => {
    await abrir("#/");
    expect(screen.getByText(/Aviso legal\./)).toBeTruthy();
  });
});
