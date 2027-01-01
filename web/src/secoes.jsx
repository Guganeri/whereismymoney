// Seções "Gastos por político" e "Vínculos" (indícios para verificação).
// Regra do projeto: todo número vem com a fonte oficial e a data de coleta.
import { useMemo, useState } from "react";
import { dataBr, Estado, nomeFonte, reais, UF, useApi } from "./comum.jsx";

const NOMES_CARGO = {
  senador: "Senador(a)",
  suplente_senador: "Suplente em exercício",
  deputado_federal: "Deputado(a) federal",
  deputado_estadual: "Deputado(a) estadual",
  governador: "Governador(a)",
  vice_governador: "Vice-governador(a)",
  secretario_estadual: "Secretário(a) de Estado",
};

const ESFERAS = {
  federal: {
    nome: "Federal",
    descricao:
      "Deputados federais e senadores da Paraíba: cota parlamentar (Câmara — CEAP; Senado — " +
      "CEAPS) desde 2021 e emendas de autoria do parlamentar (CGU). Valores como publicados " +
      "pela fonte.",
  },
  estadual: {
    nome: "Estadual",
    descricao:
      "Deputados estaduais (verba indenizatória e subsídio — ALPB; emendas estaduais — Governo " +
      "da PB), governador, vice e secretários de Estado (remuneração e diárias — folha do " +
      "Estado) desde 2021. Contratos do órgão aparecem na ficha de cada secretário(a).",
  },
};

function SeletorEsfera({ base, atual }) {
  return (
    <p className="anos">
      {Object.entries(ESFERAS).map(([k, v]) => (
        <a
          key={k}
          className={`botao ${atual === k ? "ativo" : ""}`}
          href={k === "federal" ? base : `${base}?esfera=${k}`}
        >
          {v.nome}
        </a>
      ))}
    </p>
  );
}

// Lacunas conhecidas das fontes: o que a fonte oficial não publica ou publica incompleto.
function Lacunas({ itens, titulo = "Lacunas conhecidas destas fontes" }) {
  if (!itens || itens.length === 0) return null;
  return (
    <section className="lacunas">
      <h3>{titulo}</h3>
      <ul>
        {itens.map((l) => (
          <li key={l.fonte_id}>
            <a href={l.url_pagina}>{l.nome}</a>: {l.lacuna}
          </li>
        ))}
      </ul>
    </section>
  );
}

export const NIVEIS = {
  alto: { nome: "Confiança alta", classe: "nivel-alto" },
  medio: { nome: "Confiança média", classe: "nivel-medio" },
  baixo: { nome: "Confiança baixa", classe: "nivel-baixo" },
  sinal: { nome: "Sinal adicional", classe: "nivel-sinal" },
};

function Nivel({ nivel }) {
  const n = NIVEIS[nivel] ?? { nome: nivel, classe: "" };
  return <span className={`nivel ${n.classe}`}>{n.nome}</span>;
}

function nomeExibicao(p) {
  return p.nome_urna || p.nome;
}

function Origem({ fontes, coletadoEm }) {
  if (!fontes || fontes.length === 0) return <span className="discreto">sem dados</span>;
  return (
    <span className="discreto">
      {fontes.map(nomeFonte).join(", ")}
      {coletadoEm && <> · coletado em {dataBr(coletadoEm)}</>}
    </span>
  );
}

// --------------------------------------------------------------- Gastos

export function ListaGastos({ esfera: esferaRota }) {
  const esfera = ESFERAS[esferaRota] ? esferaRota : "federal";
  const politicos = useApi(`/gastos/politicos?uf=${UF}&esfera=${esfera}`);
  const lacunas = useApi(esfera === "estadual" ? `/gastos/lacunas?esfera=${esfera}` : null);
  const anos = useMemo(() => {
    const todos = new Set();
    for (const p of politicos.dados ?? []) for (const a of p.por_ano) todos.add(a.ano);
    return [...todos].sort();
  }, [politicos.dados]);

  return (
    <section>
      <a href="#/">← Início</a>
      <h2>Gastos por político</h2>
      <SeletorEsfera base="#/gastos" atual={esfera} />
      <p className="discreto">{ESFERAS[esfera].descricao}</p>
      <Estado {...politicos} />
      {politicos.dados && (
        <div className="rolagem">
          <table>
            <thead>
              <tr>
                <th>Político</th>
                {anos.map((a) => (
                  <th key={a} className="numero-col">
                    {a}
                  </th>
                ))}
                <th className="numero-col">
                  {esfera === "federal" ? "Total cota" : "Total de gastos"}
                </th>
                <th className="numero-col">Emendas pagas</th>
                {esfera === "estadual" && <th className="numero-col">Contratos do órgão</th>}
                <th>Indícios</th>
                <th>Origem</th>
              </tr>
            </thead>
            <tbody>
              {politicos.dados.map((p) => {
                const porAno = Object.fromEntries(p.por_ano.map((a) => [a.ano, a.valor]));
                const indicios = p.indicios.alto + p.indicios.medio + p.indicios.baixo;
                return (
                  <tr key={p.pessoa_id}>
                    <td>
                      <a href={`#/gastos/${p.pessoa_id}`}>
                        <strong>{nomeExibicao(p)}</strong>
                      </a>
                      <div className="discreto">
                        {p.cargos.map((c) => NOMES_CARGO[c] ?? c).join(", ")}
                        {p.partido_atual && ` · ${p.partido_atual}`}
                      </div>
                    </td>
                    {anos.map((a) => (
                      <td key={a} className="numero-col">
                        {porAno[a] != null ? reais(porAno[a]) : "—"}
                      </td>
                    ))}
                    <td className="numero-col">
                      <strong>{reais(p.total_gastos)}</strong>
                    </td>
                    <td className="numero-col">{p.emendas ? reais(p.emendas_pago) : "—"}</td>
                    {esfera === "estadual" && (
                      <td className="numero-col">
                        {p.contratos ? `${reais(p.contratos_valor)} (${p.contratos})` : "—"}
                      </td>
                    )}
                    <td>
                      {indicios > 0 ? (
                        <a href={`#/vinculos?politico=${p.pessoa_id}`}>{indicios}</a>
                      ) : (
                        <span className="discreto">0</span>
                      )}
                    </td>
                    <td>
                      <Origem fontes={p.fontes} coletadoEm={p.coletado_em} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {politicos.dados && politicos.dados.length === 0 && (
        <p className="aviso">
          Nenhum político desta esfera carregado ainda. Rode a coleta (veja o README).
        </p>
      )}
      <Lacunas itens={lacunas.dados} />
    </section>
  );
}

function ContratosDoOrgao({ pessoaId }) {
  const lista = useApi(`/gastos/politicos/${pessoaId}/contratos?limite=20`);
  if (!lista.dados) return <Estado {...lista} />;
  return (
    <table>
      <thead>
        <tr>
          <th>Assinatura</th>
          <th>Contratado</th>
          <th>Objeto</th>
          <th className="numero-col">Valor</th>
          <th>Fonte</th>
        </tr>
      </thead>
      <tbody>
        {lista.dados.itens.map((c) => (
          <tr key={c.contratacao_id}>
            <td className="nowrap">{dataBr(c.data)}</td>
            <td>
              {c.fornecedor_nome}
              <div className="discreto nowrap">{c.fornecedor_doc}</div>
            </td>
            <td>
              {c.objeto}
              <div className="discreto">
                {c.orgao_nome} · contrato {c.numero}
                {c.url_documento && (
                  <>
                    {" "}
                    · <a href={c.url_documento}>PDF do contrato</a>
                  </>
                )}
              </div>
            </td>
            <td className="numero-col">{reais(c.valor)}</td>
            <td className="discreto">
              <a href={c.url_origem}>{nomeFonte(c.fonte_id)}</a> · coletado em{" "}
              {dataBr(c.coletado_em)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function DetalheGastos({ pessoaId }) {
  const ficha = useApi(`/gastos/politicos/${pessoaId}`);
  const [ano, setAno] = useState(null);
  const d = ficha.dados;
  const categorias = useMemo(
    () => (d ? d.por_ano_categoria.filter((c) => ano == null || c.ano === ano) : []),
    [d, ano],
  );

  return (
    <section>
      <a href="#/gastos">← Gastos por político</a>
      <Estado {...ficha} />
      {d && (
        <>
          <h2>{nomeExibicao(d)}</h2>
          <p className="discreto">
            {d.nome}
            {d.partido_atual && ` · ${d.partido_atual}`}
            {d.cpf_mascarado && ` · CPF ${d.cpf_mascarado}`}
          </p>
          <p className="discreto">
            Mandatos:{" "}
            {d.mandatos
              .map((m) => `${NOMES_CARGO[m.cargo] ?? m.cargo} ${dataBr(m.inicio)}–${dataBr(m.fim)}`)
              .join("; ")}
          </p>

          <section>
            <h3>Total por ano</h3>
            <div className="anos">
              <button className={ano == null ? "ativo" : ""} onClick={() => setAno(null)}>
                Todos
              </button>
              {d.por_ano.map((a) => (
                <button
                  key={a.ano}
                  className={ano === a.ano ? "ativo" : ""}
                  onClick={() => setAno(a.ano)}
                >
                  {a.ano}: {reais(a.valor)}
                  <span className="discreto"> ({a.documentos} doc.)</span>
                </button>
              ))}
            </div>
            {d.por_ano.length === 0 && <p className="discreto">Nenhum gasto carregado.</p>}
          </section>

          <section>
            <h3>Por categoria{ano != null && ` em ${ano}`}</h3>
            <table>
              <thead>
                <tr>
                  <th>Ano</th>
                  <th>Categoria</th>
                  <th className="numero-col">Valor</th>
                  <th className="numero-col">Documentos</th>
                  <th>Fonte</th>
                </tr>
              </thead>
              <tbody>
                {categorias.map((c) => (
                  <tr key={`${c.ano}-${c.tipo_gasto}-${c.categoria}`}>
                    <td>{c.ano}</td>
                    <td>{c.categoria ?? c.tipo_gasto}</td>
                    <td className="numero-col">{reais(c.valor)}</td>
                    <td className="numero-col">{c.documentos}</td>
                    <td className="discreto">{c.fontes.map(nomeFonte).join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          <section>
            <h3>Maiores fornecedores</h3>
            <table>
              <thead>
                <tr>
                  <th>Fornecedor</th>
                  <th>Documento</th>
                  <th className="numero-col">Valor</th>
                  <th className="numero-col">Documentos</th>
                  <th>Período</th>
                </tr>
              </thead>
              <tbody>
                {d.maiores_fornecedores.map((f) => (
                  <tr key={f.fornecedor_doc}>
                    <td>{f.fornecedor_nome}</td>
                    <td className="nowrap">{f.fornecedor_doc}</td>
                    <td className="numero-col">{reais(f.valor)}</td>
                    <td className="numero-col">{f.documentos}</td>
                    <td className="nowrap">
                      {dataBr(f.primeira)} a {dataBr(f.ultima)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          {d.emendas_por_ano.length > 0 && (
            <section>
              <h3>Emendas de autoria</h3>
              <table>
                <thead>
                  <tr>
                    <th>Ano</th>
                    <th className="numero-col">Emendas</th>
                    <th className="numero-col">Empenhado</th>
                    <th className="numero-col">Pago</th>
                    <th>Fonte</th>
                  </tr>
                </thead>
                <tbody>
                  {d.emendas_por_ano.map((e) => (
                    <tr key={e.ano}>
                      <td>{e.ano}</td>
                      <td className="numero-col">{e.emendas}</td>
                      <td className="numero-col">{reais(e.empenhado)}</td>
                      <td className="numero-col">{reais(e.pago)}</td>
                      <td>
                        <a href={e.url_origem}>{nomeFonte(e.fonte_id ?? "cgu_emendas")}</a>
                        <span className="discreto"> · coletado em {dataBr(e.coletado_em)}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}

          {(d.contratos_por_ano ?? []).length > 0 && (
            <section>
              <h3>Contratos do órgão enquanto chefiava</h3>
              <p className="discreto">
                Contratos assinados pelo órgão no período em que o(a) político(a) aparece na folha
                como titular. Não são gastos pessoais: mostram o que o órgão contratou sob sua
                gestão.
              </p>
              <table>
                <thead>
                  <tr>
                    <th>Ano</th>
                    <th>Órgão</th>
                    <th className="numero-col">Contratos</th>
                    <th className="numero-col">Valor</th>
                  </tr>
                </thead>
                <tbody>
                  {d.contratos_por_ano.map((c) => (
                    <tr key={`${c.ano}-${c.orgao_nome}`}>
                      <td>{c.ano}</td>
                      <td>{c.orgao_nome}</td>
                      <td className="numero-col">{c.contratos}</td>
                      <td className="numero-col">{reais(c.valor)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <h4>Maiores contratos</h4>
              <ContratosDoOrgao pessoaId={d.pessoa_id} />
            </section>
          )}

          <section>
            <h3>Fontes destes números</h3>
            <ul>
              {d.fontes.map((f) => (
                <li key={f.fonte_id}>
                  <a href={f.url_pagina}>{f.nome}</a> ({f.orgao_responsavel}) — {reais(f.valor)} em{" "}
                  {f.documentos} documentos · coletado em {dataBr(f.coletado_em)}
                  <div className="discreto">
                    Arquivos de origem:{" "}
                    {f.urls_origem.slice(0, 6).map((u, i) => (
                      <span key={u}>
                        {i > 0 && ", "}
                        <a href={u}>{u.split("/").pop() || u}</a>
                      </span>
                    ))}
                    {f.urls_origem.length > 6 && ` e mais ${f.urls_origem.length - 6}`}
                  </div>
                </li>
              ))}
            </ul>
          </section>

          <Lacunas itens={d.lacunas} />

          {d.indicios.length > 0 && (
            <p>
              <a href={`#/vinculos?politico=${d.pessoa_id}`}>
                Ver indícios para verificação deste político na seção Vínculos →
              </a>
            </p>
          )}
        </>
      )}
    </section>
  );
}

// --------------------------------------------------------------- Vínculos

export function ListaVinculos({ politico, esfera: esferaRota }) {
  const [nivel, setNivel] = useState("");
  const esfera = ESFERAS[esferaRota] ? esferaRota : null;
  const regras = useApi("/vinculos/regras");
  const filtro =
    `${nivel ? `&nivel=${nivel}` : ""}${politico ? `&pessoa_id=${politico}` : ""}` +
    `${esfera ? `&esfera=${esfera}` : ""}`;
  const lista = useApi(`/vinculos?uf=${UF}${filtro}`);

  return (
    <section>
      <a href="#/">← Início</a>
      <h2>Vínculos — indícios para verificação</h2>
      <p className="aviso">{regras.dados?.aviso_legal}</p>
      {politico && (
        <p>
          Mostrando só um político. <a href="#/vinculos">Ver todos</a>
        </p>
      )}
      {!politico && (
        <p className="anos">
          <a className={`botao ${esfera == null ? "ativo" : ""}`} href="#/vinculos">
            Todas as esferas
          </a>
          {Object.entries(ESFERAS).map(([k, v]) => (
            <a
              key={k}
              className={`botao ${esfera === k ? "ativo" : ""}`}
              href={`#/vinculos?esfera=${k}`}
            >
              {v.nome}
            </a>
          ))}
        </p>
      )}
      <label className="filtro">
        Nível de confiança:{" "}
        <select value={nivel} onChange={(e) => setNivel(e.target.value)}>
          <option value="">todos</option>
          {Object.entries(NIVEIS).map(([k, v]) => (
            <option key={k} value={k}>
              {v.nome}
            </option>
          ))}
        </select>
      </label>
      <Estado {...lista} />
      {lista.dados && (
        <>
          <p className="discreto">{lista.dados.total} indícios</p>
          <ul className="indicios">
            {lista.dados.itens.map((i) => (
              <li key={i.indicio_id}>
                <Nivel nivel={i.nivel} /> <span className="regra">{i.regra}</span>{" "}
                <strong>{i.nome_urna || i.politico_nome}</strong>
                {i.empresa_nome && <> — {i.empresa_nome}</>}
                <p>{i.descricao}</p>
                <p className="discreto">
                  {i.valor_recebido_total != null && `${reais(i.valor_recebido_total)} · `}
                  {i.evidencias} evidência(s) de {(i.fontes ?? []).map(nomeFonte).join(", ")} ·{" "}
                  <a href={`#/vinculo/${i.indicio_id}`}>ver evidências</a>
                </p>
              </li>
            ))}
          </ul>
        </>
      )}
      {regras.dados && (
        <section>
          <h3>Como cada regra funciona</h3>
          <dl className="regras">
            {regras.dados.regras.map((r) => (
              <div key={r.regra}>
                <dt>
                  {r.regra} — {r.nome} <Nivel nivel={r.nivel} />
                </dt>
                <dd>{r.como}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </section>
  );
}

export function DetalheVinculo({ indicioId }) {
  const achado = useApi(`/vinculos/${indicioId}`);
  const i = achado.dados;
  return (
    <section>
      <a href="#/vinculos">← Vínculos</a>
      <Estado {...achado} />
      {i && (
        <>
          <h2>
            {i.regra} — {i.regra_info?.nome}
          </h2>
          <p>
            <Nivel nivel={i.nivel} /> <strong>{i.nome_urna || i.politico_nome}</strong>
            {i.empresa_nome && <> — {i.empresa_nome}</>}
          </p>
          <p>{i.descricao}</p>
          {i.valor_recebido_total != null && (
            <p>
              Valor recebido do mandato: <strong>{reais(i.valor_recebido_total)}</strong>
              {i.periodo_inicio && ` (${dataBr(i.periodo_inicio)} a ${dataBr(i.periodo_fim)})`}
            </p>
          )}
          <p className="discreto">Como a regra funciona: {i.regra_info?.como}</p>
          <h3>Evidências</h3>
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>Registro</th>
                <th>Fonte</th>
                <th>Coletado em</th>
              </tr>
            </thead>
            <tbody>
              {i.evidencias.map((e) => (
                <tr key={e.ordem}>
                  <td>{e.ordem}</td>
                  <td>{e.descricao}</td>
                  <td>
                    <a href={e.url_origem}>{e.fonte_nome ?? nomeFonte(e.fonte_id)}</a>
                  </td>
                  <td className="nowrap">{dataBr(e.coletado_em)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="aviso">{i.aviso_legal}</p>
        </>
      )}
    </section>
  );
}
