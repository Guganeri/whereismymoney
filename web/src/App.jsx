import { useEffect, useState } from "react";

const NOMES_CARGO = {
  senador: "Senador(a)",
  suplente_senador: "Suplente de senador(a)",
  deputado_federal: "Deputado(a) federal",
  governador: "Governador(a)",
  vice_governador: "Vice-governador(a)",
  deputado_estadual: "Deputado(a) estadual",
  prefeito: "Prefeito(a)",
  vice_prefeito: "Vice-prefeito(a)",
  vereador: "Vereador(a)",
};

export default function App() {
  const [resumo, setResumo] = useState(null);
  const [erro, setErro] = useState(null);

  useEffect(() => {
    fetch("/api/resumo?uf=PB")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`API respondeu ${r.status}`))))
      .then(setResumo)
      .catch((e) => setErro(e.message));
  }, []);

  return (
    <main>
      <header>
        <h1>Where is my money</h1>
        <p>Gastos de políticos da Paraíba desde 2021, só com fontes oficiais.</p>
        <p className="aviso">Versão provisória: os dados de gastos e vínculos ainda não foram carregados.</p>
      </header>

      <section>
        <h2>Gastos por político</h2>
        <p>Em construção (próxima etapa: cota parlamentar da Câmara e do Senado).</p>
      </section>

      <section>
        <h2>Vínculos e indícios</h2>
        <p>
          Em construção. Indício não é prova: cada ligação mostrará o nível de confiança e o link
          da fonte oficial.
        </p>
      </section>

      <section>
        <h2>Políticos cadastrados (TSE)</h2>
        {erro && <p className="aviso">Dados ainda não disponíveis ({erro}).</p>}
        {resumo && (
          <table>
            <thead>
              <tr><th>Cargo</th><th>Pessoas</th><th>Mandatos</th></tr>
            </thead>
            <tbody>
              {resumo.por_cargo.map((l) => (
                <tr key={l.cargo}>
                  <td>{NOMES_CARGO[l.cargo] ?? l.cargo}</td>
                  <td>{l.pessoas}</td>
                  <td>{l.mandatos}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="fonte">
          Fonte: <a href="https://dadosabertos.tse.jus.br">TSE — Dados Abertos</a> (candidatos
          eleitos) e <a href="https://servicodados.ibge.gov.br/api/docs/localidades">IBGE</a>.
        </p>
      </section>
    </main>
  );
}
