import { useEffect, useMemo, useState } from "react";

const UF = "PB";

const NOMES_CARGO = {
  senador: "Senadores",
  suplente_senador: "Suplentes de senador",
  deputado_federal: "Deputados federais",
  governador: "Governador",
  vice_governador: "Vice-governador",
  deputado_estadual: "Deputados estaduais",
  prefeito: "Prefeito",
  vice_prefeito: "Vice-prefeito",
  vereador: "Vereadores",
};

const NOMES_ESFERA = {
  federal: "Federal",
  estadual: "Estadual",
  municipal: "Municipal",
};

const DESCRICAO_ESFERA = {
  federal: "Senadores, suplentes e deputados federais eleitos pela Paraíba.",
  estadual: "Governador, vice-governador e deputados estaduais.",
  municipal: "Prefeitos, vices e vereadores dos 223 municípios.",
};

// --------------------------------------------------------------- utilidades

function useApi(caminho) {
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

function useRota() {
  const ler = () => window.location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  const [rota, setRota] = useState(ler);
  useEffect(() => {
    const aoMudar = () => {
      setRota(ler());
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", aoMudar);
    return () => window.removeEventListener("hashchange", aoMudar);
  }, []);
  return rota;
}

function normalizar(texto) {
  return texto.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

function ano(data) {
  return data ? data.slice(0, 4) : "?";
}

function agruparPorCargo(mandatos) {
  const grupos = [];
  for (const m of mandatos) {
    let grupo = grupos.find((g) => g.cargo === m.cargo);
    if (!grupo) {
      grupo = { cargo: m.cargo, mandatos: [] };
      grupos.push(grupo);
    }
    grupo.mandatos.push(m);
  }
  return grupos;
}

function Estado({ carregando, erro }) {
  if (carregando) return <p className="discreto">Carregando…</p>;
  if (erro) return <p className="aviso">Dados ainda não disponíveis ({erro}).</p>;
  return null;
}

function Fonte() {
  return (
    <p className="fonte">
      Fonte: <a href="https://dadosabertos.tse.jus.br">TSE — Dados Abertos</a> (candidatos
      eleitos) e <a href="https://servicodados.ibge.gov.br/api/docs/localidades">IBGE</a>. O
      período é o previsto pela lei; cassações, renúncias e posses de suplentes ainda não foram
      incorporadas.
    </p>
  );
}

// --------------------------------------------------------------- tabelas

function TabelaMandatos({ mandatos, mostrarMunicipio = false }) {
  return (
    <table>
      <thead>
        <tr>
          <th>Nome</th>
          <th>Partido</th>
          <th>Mandato</th>
          {mostrarMunicipio && <th>Município</th>}
          <th>Origem</th>
        </tr>
      </thead>
      <tbody>
        {mandatos.map((m) => (
          <tr key={m.mandato_id}>
            <td>
              <strong>{m.nome_urna || m.nome}</strong>
              {m.nome_urna && m.nome_urna !== m.nome && (
                <span className="discreto"> · {m.nome}</span>
              )}
              {m.observacao && <div className="nota">{m.observacao}</div>}
            </td>
            <td>{m.partido_eleicao}</td>
            <td className="nowrap">
              {ano(m.inicio)}–{ano(m.fim)}
              <div className="discreto">eleição {m.ano_eleicao}</div>
            </td>
            {mostrarMunicipio && <td>{m.nome_municipio}</td>}
            <td>
              <a href={m.url_origem} title={`coletado em ${m.coletado_em}`}>
                TSE
              </a>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function GruposPorCargo({ mandatos, mostrarMunicipio }) {
  const grupos = agruparPorCargo(mandatos);
  if (grupos.length === 0) return <p className="discreto">Nenhum mandato no período.</p>;
  return grupos.map((g) => (
    <section key={g.cargo}>
      <h3>
        {NOMES_CARGO[g.cargo] ?? g.cargo} <span className="contagem">{g.mandatos.length}</span>
      </h3>
      <TabelaMandatos mandatos={g.mandatos} mostrarMunicipio={mostrarMunicipio} />
    </section>
  ));
}

// --------------------------------------------------------------- páginas

function Inicio() {
  const esferas = useApi(`/esferas?uf=${UF}`);
  return (
    <>
      <section>
        <h2>Políticos por esfera</h2>
        <Estado {...esferas} />
        {esferas.dados && (
          <div className="cartoes">
            {esferas.dados.map((e) => (
              <a
                key={e.esfera}
                className="cartao"
                href={e.esfera === "municipal" ? "#/municipios" : `#/esfera/${e.esfera}`}
              >
                <h3>{NOMES_ESFERA[e.esfera]}</h3>
                <p className="numero">{e.pessoas.toLocaleString("pt-BR")}</p>
                <p className="discreto">
                  {e.esfera === "municipal"
                    ? `pessoas em ${e.municipios} municípios`
                    : "pessoas"}
                </p>
                <p>{DESCRICAO_ESFERA[e.esfera]}</p>
              </a>
            ))}
          </div>
        )}
        <Fonte />
      </section>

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
    </>
  );
}

function PaginaEsfera({ esfera }) {
  const mandatos = useApi(`/esferas/${esfera}/mandatos?uf=${UF}`);
  return (
    <section>
      <a href="#/">← Início</a>
      <h2>{NOMES_ESFERA[esfera] ?? esfera}</h2>
      <p className="discreto">{DESCRICAO_ESFERA[esfera]}</p>
      <Estado {...mandatos} />
      {mandatos.dados && <GruposPorCargo mandatos={mandatos.dados} />}
      <Fonte />
    </section>
  );
}

function PaginaMunicipios() {
  const municipios = useApi(`/municipios?uf=${UF}`);
  const [busca, setBusca] = useState("");
  const filtrados = useMemo(() => {
    if (!municipios.dados) return [];
    const termo = normalizar(busca.trim());
    return municipios.dados.filter((m) => normalizar(m.nome).includes(termo));
  }, [municipios.dados, busca]);

  return (
    <section>
      <a href="#/">← Início</a>
      <h2>Municipal</h2>
      <p className="discreto">Escolha o município para ver prefeito, vice e vereadores.</p>
      <input
        className="busca"
        type="search"
        placeholder="Buscar município…"
        value={busca}
        onChange={(e) => setBusca(e.target.value)}
        aria-label="Buscar município"
      />
      <Estado {...municipios} />
      {municipios.dados && (
        <>
          <p className="discreto">{filtrados.length} municípios</p>
          <ul className="municipios">
            {filtrados.map((m) => (
              <li key={m.cod_ibge}>
                <a href={`#/municipio/${m.cod_ibge}`}>
                  {m.nome}
                  <span className="contagem">{m.pessoas}</span>
                </a>
              </li>
            ))}
          </ul>
        </>
      )}
      <Fonte />
    </section>
  );
}

function PaginaMunicipio({ codIbge }) {
  const municipio = useApi(`/municipios/${codIbge}/mandatos`);
  const porMandato = useMemo(() => {
    if (!municipio.dados) return [];
    const periodos = new Map();
    for (const m of municipio.dados.mandatos) {
      const chave = m.ano_eleicao;
      if (!periodos.has(chave)) periodos.set(chave, []);
      periodos.get(chave).push(m);
    }
    return [...periodos.entries()].sort((a, b) => b[0] - a[0]);
  }, [municipio.dados]);

  return (
    <section>
      <a href="#/municipios">← Municípios</a>
      <h2>{municipio.dados ? `${municipio.dados.nome} (${municipio.dados.uf})` : "Município"}</h2>
      {municipio.dados && (
        <p className="discreto">Código IBGE {municipio.dados.cod_ibge}</p>
      )}
      <Estado {...municipio} />
      {porMandato.map(([anoEleicao, mandatos]) => (
        <div key={anoEleicao} className="periodo">
          <h2 className="subtitulo">
            Eleição de {anoEleicao} · mandato {anoEleicao + 1}–{anoEleicao + 4}
          </h2>
          <GruposPorCargo mandatos={mandatos} />
        </div>
      ))}
      <Fonte />
    </section>
  );
}

// --------------------------------------------------------------- app

export default function App() {
  const rota = useRota();
  let pagina;
  if (rota[0] === "esfera" && rota[1]) pagina = <PaginaEsfera esfera={rota[1]} />;
  else if (rota[0] === "municipios") pagina = <PaginaMunicipios />;
  else if (rota[0] === "municipio" && rota[1]) pagina = <PaginaMunicipio codIbge={rota[1]} />;
  else pagina = <Inicio />;

  return (
    <main>
      <header>
        <h1>
          <a href="#/">Where is my money</a>
        </h1>
        <p>Gastos de políticos da Paraíba desde 2021, só com fontes oficiais.</p>
        <p className="aviso">
          Versão provisória: por enquanto só o cadastro de políticos (TSE). Gastos e vínculos
          entram nas próximas etapas.
        </p>
      </header>
      {pagina}
    </main>
  );
}
