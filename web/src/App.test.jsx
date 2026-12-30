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
