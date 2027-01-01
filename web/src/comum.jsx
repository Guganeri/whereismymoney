import { useEffect, useState } from "react";

export const UF = "PB";

export function useApi(caminho) {
  const [estado, setEstado] = useState({ dados: null, erro: null, carregando: true });
  useEffect(() => {
    if (!caminho) return;
    let ativo = true;
    setEstado({ dados: null, erro: null, carregando: true });
    fetch(`/api${caminho}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`a API respondeu ${r.status}`))))
      .then((dados) => ativo && setEstado({ dados, erro: null, carregando: false }))
      .catch((e) => ativo && setEstado({ dados: null, erro: e.message, carregando: false }));
    return () => {
      ativo = false;
    };
  }, [caminho]);
  return estado;
}

export function Estado({ carregando, erro }) {
  if (carregando) return <p className="discreto">Carregando…</p>;
  if (erro) return <p className="aviso">Dados ainda não disponíveis ({erro}).</p>;
  return null;
}

const REAIS = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });

export function reais(valor) {
  return valor == null ? "—" : REAIS.format(Number(valor));
}

export function dataBr(valor) {
  if (!valor) return "—";
  const [a, m, d] = String(valor).slice(0, 10).split("-");
  return d ? `${d}/${m}/${a}` : valor;
}

export const NOMES_FONTE = {
  camara_ceap: "Câmara — cota parlamentar",
  camara_deputados: "Câmara — deputados",
  camara_funcionarios: "Câmara — secretários parlamentares",
  senado_ceaps: "Senado — CEAPS",
  senado_senadores: "Senado — senadores",
  senado_servidores: "Senado — servidores",
  cgu_emendas: "CGU — emendas",
  cgu_ceis: "CGU — CEIS",
  cgu_cnep: "CGU — CNEP",
  receita_cnpj: "Receita — CNPJ",
  tse_candidatos: "TSE — candidatos",
  pb_folha: "Governo PB — folha",
  pb_diarias: "Governo PB — diárias",
  pb_contratos: "Governo PB — contratos",
  pb_emendas: "Governo PB — emendas estaduais",
  pb_empenhos: "Governo PB — empenhos (VIAP 2021)",
  alpb_viap: "ALPB — verba indenizatória",
  alpb_folha: "ALPB — folha",
  alpb_contratos: "ALPB — contratos",
};

export function nomeFonte(id) {
  return NOMES_FONTE[id] ?? id;
}
