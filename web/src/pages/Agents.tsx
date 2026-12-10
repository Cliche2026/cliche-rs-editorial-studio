import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, patch, post, put } from "../api";
import { useT } from "../i18n";
import { can, useUser } from "../auth";
import { Bars, Card, Empty, ErrorBox, Loading, Modal, Page, StateBadge, Tabs, TestBadge, dt, eur, useAsync } from "../components/ui";

export default function Agents() {
  const t = useT();
  const { data, isLoading } = useQuery({ queryKey: ["agents"], queryFn: () => api("/api/agents") });
  if (isLoading) return <Loading />;
  return (
    <Page kicker="Redakcija" title={t("agents")}>
      <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-4">
        {data.map((a: any) => (
          <Link key={a.key} to={`/agents/${a.key}`} className={`card p-5 hover:border-[var(--color-ink)] ${a.status === "disabled" ? "opacity-60" : ""}`}>
            <div className="flex justify-between items-start">
              <div className="serif text-4xl text-[var(--color-champagne)]">{String(a.number).padStart(2, "0")}</div>
              <span className={`badge ${a.status === "enabled" ? "badge-ok" : a.status === "paused" ? "badge-gold" : ""}`}>{t(a.status)}</span>
            </div>
            <div className="serif text-2xl mt-2">{a.name_sr}</div>
            <div className="text-sm text-[var(--color-muted)]">{a.role_sr}</div>
            <div className="mt-4 grid grid-cols-3 gap-2 text-xs">
              <div><div className="text-[var(--color-muted)]">Model</div><div className="truncate">{a.provider === "none" ? "bez AI" : a.model}</div></div>
              <div><div className="text-[var(--color-muted)]">Pokretanja 30d</div><div>{a.runs_30d} {a.failed_30d > 0 && <span className="text-[var(--color-err)]">({a.failed_30d}✗)</span>}</div></div>
              <div><div className="text-[var(--color-muted)]">Mesec</div><div>{eur(a.month_cost_eur)} / {eur(a.monthly_budget_eur, 0)}</div></div>
            </div>
            <div className="mt-3 text-xs text-[var(--color-muted)]">v{a.version_no} · poslednje: {dt(a.last_run_at)} {a.pending_proposals > 0 && <span className="badge badge-gold ml-1">{a.pending_proposals} predlog</span>}</div>
          </Link>))}
      </div>
    </Page>
  );
}

const PRETTY = (o: any) => JSON.stringify(o, null, 2);

export function AgentDetail() {
  const { key } = useParams(); const t = useT(); const u = useUser(); const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["agent", key], queryFn: () => api(`/api/agents/${key}`) });
  const [tab, setTab] = useState("run");
  if (isLoading || !data) return <Loading />;
  const { agent: a, version: v } = data;
  const refresh = () => qc.invalidateQueries();
  const deterministic = v.provider === "none";
  return (
    <Page kicker={`Agent ${String(a.number).padStart(2, "0")} · v${v.version_no} · ${deterministic ? "bez AI modela" : `${v.provider}/${v.model}`}`} title={a.name_sr}
      actions={<><Link to="/agents" className="btn btn-ghost btn-sm">← {t("agents")}</Link><StatusButtons a={a} onDone={refresh} /></>}>
      {a.is_commercial && <div className="card p-4 mb-4 text-sm bg-[var(--color-ivory-2)]">Ovaj agent je registrovan u arhitekturi, ali ostaje isključen dok osnovni urednički sistem ne radi stabilno.</div>}
      <Tabs active={tab} onChange={setTab} tabs={[["run", "Pokretanje i test"], ["instructions", t("instructions")], ["model", "Model i poređenje"],
        ...(key === "trend_intelligence" ? [["sources", t("sources")] as [string, string]] : []), ["schedule", t("scheduleTab")], ["limits", t("limits")],
        ["history", t("history")], ["performance", t("performance")], ["feedback", `${t("feedback")}${data.proposals.filter((p: any) => p.status === "pending").length ? " •" : ""}`],
        ["versions", `${t("versions")} (${data.versions.length})`]]} />
      {tab === "run" && <RunTab k={key!} data={data} />}
      {tab === "instructions" && <InstructionsTab k={key!} v={v} onDone={refresh} canEdit={can(u, "agents")} />}
      {tab === "model" && <ModelTab k={key!} v={v} models={data.models} onDone={refresh} canEdit={can(u, "agents")} />}
      {tab === "sources" && <SourcesTab />}
      {tab === "schedule" && <ScheduleTab k={key!} v={v} schedule={data.schedule} onDone={refresh} canEdit={can(u, "agents")} />}
      {tab === "limits" && <LimitsTab k={key!} a={a} data={data} onDone={refresh} />}
      {tab === "history" && <HistoryTab k={key!} />}
      {tab === "performance" && <PerformanceTab data={data} />}
      {tab === "feedback" && <FeedbackTab k={key!} data={data} onDone={refresh} />}
      {tab === "versions" && <VersionsTab k={key!} data={data} onDone={refresh} />}
    </Page>
  );
}

function StatusButtons({ a, onDone }: { a: any; onDone: () => void }) {
  const t = useT(); const u = useUser(); const x = useAsync();
  if (!can(u, "agents")) return null;
  const set = (status: string) => x.run(async () => { await patch(`/api/agents/${a.key}`, { status }); onDone(); });
  return <div className="flex gap-1">
    {a.status !== "enabled" && <button className="btn btn-primary btn-sm" disabled={x.busy || a.is_commercial} onClick={() => set("enabled")}>{t("enable")}</button>}
    {a.status === "enabled" && <button className="btn btn-ghost btn-sm" onClick={() => set("paused")}>{t("pause")}</button>}
    {a.status !== "disabled" && <button className="btn btn-danger btn-sm" onClick={() => set("disabled")}>{t("disable")}</button>}
    <ErrorBox error={x.error} /></div>;
}

function OutputView({ out }: { out: any }) {
  if (!out) return null;
  const p = out.preview || out.output || out.result || out;
  return <div className="mt-4">
    <div className="flex gap-2 mb-2">{out.simulated && <TestBadge label="TEST IZLAZ — bez AI troška" />}{out.cost_eur != null && <span className="badge">{eur(out.cost_eur, 4)}</span>}{out.run_id && <span className="badge font-mono">{String(out.run_id).slice(0, 8)}</span>}</div>
    {p?.headline && p?.body_md ? <div className="card p-5"><h2 className="text-2xl">{p.headline}</h2><p className="serif text-lg">{p.subtitle}</p><p className="mt-3 whitespace-pre-wrap text-sm">{p.body_md}</p></div>
      : <pre className="card p-4 text-xs overflow-auto max-h-[480px] whitespace-pre-wrap">{PRETTY(p)}</pre>}
  </div>;
}

function RunTab({ k, data }: { k: string; data: any }) {
  const t = useT(); const u = useUser(); const x = useAsync(); const [out, setOut] = useState<any>(null);
  const [input, setInput] = useState("");
  const qc = useQueryClient();
  return <div className="grid lg:grid-cols-2 gap-5">
    <Card title={t("runNow")}>
      <p className="text-sm text-[var(--color-muted)] mb-3">Pravo pokretanje: rezultat ulazi u urednički tok (teme, plan, nacrti…). Troši budžet kada je AI veza uključena uživo.</p>
      <div className="text-sm mb-3">Danas: {data.runs_today} / {data.agent.daily_task_limit} pokretanja · mesec: {eur(data.month_cost_eur)} / {eur(data.agent.monthly_budget_eur, 0)}</div>
      <button className="btn btn-primary" disabled={x.busy || !can(u, "agents_run") || data.agent.status !== "enabled"} onClick={() => x.run(async () => { setOut(await post(`/api/agents/${k}/run`)); qc.invalidateQueries(); })}>{x.busy ? "Radi…" : t("runNow")}</button>
    </Card>
    <Card title={t("testAgent")}>
      <p className="text-sm text-[var(--color-muted)] mb-3">Test ne menja ništa u redakciji: samo prikazuje šta bi agent vratio. Možeš da uneseš svoj ulaz (JSON) ili koristiš primer.</p>
      {k !== "web_publisher" && <textarea className="input font-mono text-xs" rows={5} placeholder='{"brief": {"brief": "…"}, "category": "Moda"}' value={input} onChange={e => setInput(e.target.value)} />}
      <button className="btn btn-ghost mt-2" disabled={x.busy || k === "web_publisher"} onClick={() => x.run(async () => {
        let body: any = {}; if (input.trim()) body.input = JSON.parse(input);
        setOut(await post(`/api/agents/${k}/test`, body)); qc.invalidateQueries({ queryKey: ["agent", k] }); })}>{t("testAgent")}</button>
    </Card>
    <div className="lg:col-span-2"><ErrorBox error={x.error} />{out && <Card title="Rezultat (pregled)"><OutputView out={out} /></Card>}</div>
  </div>;
}

function InstructionsTab({ k, v, onDone, canEdit }: { k: string; v: any; onDone: () => void; canEdit: boolean }) {
  const [text, setText] = useState(v.instructions); const [note, setNote] = useState(""); const x = useAsync();
  const [schema, setSchema] = useState(PRETTY(v.output_schema)); const [showSchema, setShowSchema] = useState(false);
  useEffect(() => { setText(v.instructions); setSchema(PRETTY(v.output_schema)); }, [v.id]);
  const changed = text !== v.instructions || schema !== PRETTY(v.output_schema);
  return <Card title={`Instrukcije (aktivna verzija v${v.version_no})`}>
    <p className="text-sm text-[var(--color-muted)] mb-3">Instrukcije su u bazi, ne u kodu. Svako čuvanje pravi novu verziju; staru uvek možeš da vratiš.</p>
    <textarea className="input font-mono text-[13px] leading-relaxed" rows={22} value={text} onChange={e => setText(e.target.value)} disabled={!canEdit} />
    <button className="text-sm underline mt-2" onClick={() => setShowSchema(!showSchema)}>{showSchema ? "Sakrij" : "Prikaži"} izlaznu šemu (JSON)</button>
    {showSchema && <textarea className="input font-mono text-xs mt-2" rows={14} value={schema} onChange={e => setSchema(e.target.value)} disabled={!canEdit} />}
    {canEdit && <div className="flex flex-wrap gap-2 mt-3 items-center">
      <input className="input flex-1 min-w-[200px]" placeholder="Šta je promenjeno i zašto" value={note} onChange={e => setNote(e.target.value)} />
      <button className="btn btn-primary" disabled={!changed || x.busy} onClick={() => x.run(async () => { await post(`/api/agents/${k}/versions`, { instructions: text, output_schema: JSON.parse(schema), change_note: note || "Izmena instrukcija" }); setNote(""); onDone(); })}>Sačuvaj kao novu verziju</button>
    </div>}
    <ErrorBox error={x.error} />
  </Card>;
}

function ModelTab({ k, v, models, onDone, canEdit }: { k: string; v: any; models: any[]; onDone: () => void; canEdit: boolean }) {
  const [sel, setSel] = useState(`${v.provider}/${v.model}`); const [temp, setTemp] = useState(v.temperature); const [maxTok, setMaxTok] = useState(v.max_output_tokens);
  const x = useAsync(); const [cmp, setCmp] = useState<string[]>([]); const [res, setRes] = useState<any>(null);
  if (v.provider === "none") return <Card><p className="text-sm">Ovaj agent ne koristi AI model; radi po fiksnim pravilima (provera odobrenja i objava).</p></Card>;
  const opts = models.map(m => `${m.provider}/${m.model}`);
  return <div className="grid lg:grid-cols-2 gap-5">
    <Card title="AI provajder i model">
      <label className="label">Model</label>
      <select className="input" value={sel} onChange={e => setSel(e.target.value)} disabled={!canEdit}>{models.map(m =>
        <option key={`${m.provider}/${m.model}`} value={`${m.provider}/${m.model}`}>{m.provider}/{m.model} {m.tier ? `· ${m.tier}` : ""} — ${m.input_per_m_usd}/${m.output_per_m_usd} za 1M</option>)}</select>
      <div className="grid grid-cols-2 gap-3 mt-3">
        <div><label className="label">Temperatura</label><input className="input" type="number" step="0.1" min="0" max="2" value={temp} onChange={e => setTemp(Number(e.target.value))} disabled={!canEdit} /></div>
        <div><label className="label">Maks. izlaznih tokena</label><input className="input" type="number" value={maxTok} onChange={e => setMaxTok(Number(e.target.value))} disabled={!canEdit} /></div>
      </div>
      <p className="text-xs text-[var(--color-muted)] mt-3">Cene su proverene na zvaničnoj stranici provajdera; menjaju se u Budžet → Cene modela. Model bez unete cene ne može da se koristi uživo.</p>
      {canEdit && <button className="btn btn-primary mt-3" disabled={x.busy} onClick={() => x.run(async () => {
        const [provider, ...rest] = sel.split("/"); await post(`/api/agents/${k}/versions`, { provider, model: rest.join("/"), temperature: temp, max_output_tokens: maxTok, change_note: `Model: ${sel}` }); onDone(); })}>Sačuvaj (nova verzija)</button>}
    </Card>
    <Card title="Uporedi modele">
      <p className="text-sm text-[var(--color-muted)] mb-2">Isti ulaz, do 4 modela. Rezultati se ne upisuju u redakciju.</p>
      <div className="grid gap-1 max-h-56 overflow-auto">{opts.map(o => <label key={o} className="text-sm flex gap-2"><input type="checkbox" checked={cmp.includes(o)} onChange={e => setCmp(e.target.checked ? [...cmp, o].slice(0, 4) : cmp.filter(c => c !== o))} />{o}</label>)}</div>
      <button className="btn btn-ghost mt-3" disabled={cmp.length < 2 || x.busy} onClick={() => x.run(async () => setRes(await post(`/api/agents/${k}/compare`, { candidates: cmp.map(c => { const [p, ...m] = c.split("/"); return { provider: p, model: m.join("/") }; }) })))}>{x.busy ? "…" : "Uporedi"}</button>
    </Card>
    <ErrorBox error={x.error} />
    {res && <div className="lg:col-span-2 grid md:grid-cols-2 gap-4">{res.results.map((r: any, i: number) => <Card key={i} title={`${r.candidate.provider}/${r.candidate.model}`}>
      {r.error ? <ErrorBox error={r.error} /> : <><div className="flex gap-2 text-xs mb-2"><span className="badge">{eur(r.cost_eur, 4)}</span><span className="badge">{r.duration_ms} ms</span><span className="badge">{r.input_tokens}/{r.output_tokens} tok</span>{r.simulated && <TestBadge />}</div>
        <pre className="text-xs whitespace-pre-wrap max-h-80 overflow-auto">{PRETTY(r.output)}</pre></>}</Card>)}</div>}
  </div>;
}

function SourcesTab() {
  const qc = useQueryClient(); const x = useAsync(); const u = useUser();
  const { data } = useQuery({ queryKey: ["sources"], queryFn: () => api("/api/sources") });
  const [n, setN] = useState({ name: "", url: "", language: "en", region: "international", trust: 3 });
  const [testRes, setTestRes] = useState<any>(null);
  if (!data) return <Loading />;
  return <Card title="Izvori koje agent prati">
    <div className="scroll-x"><table className="tbl"><thead><tr><th>Izvor</th><th>Jezik</th><th>Poverenje</th><th>Stavki 7d</th><th>Poslednje</th><th></th></tr></thead><tbody>
      {data.map((s: any) => <tr key={s.id}><td><div className="font-medium">{s.name}</div><div className="text-xs text-[var(--color-muted)] truncate max-w-[260px]">{s.url}</div></td>
        <td>{s.language}</td><td>{s.trust}</td><td>{s.items_7d}</td><td className="text-xs">{dt(s.last_fetched_at)}<div className="text-[var(--color-muted)] truncate max-w-[180px]">{s.last_status}</div></td>
        <td className="whitespace-nowrap"><label className="text-xs mr-2"><input type="checkbox" checked={s.enabled} disabled={!can(u, "sources")} onChange={e => x.run(async () => { await patch(`/api/sources/${s.id}`, { enabled: e.target.checked }); qc.invalidateQueries({ queryKey: ["sources"] }); })} /> aktivan</label>
          <button className="btn btn-ghost btn-sm" onClick={() => x.run(async () => { setTestRes(await post(`/api/sources/${s.id}/test`)); qc.invalidateQueries({ queryKey: ["sources"] }); })}>Test</button></td></tr>)}
    </tbody></table></div>
    {testRes && <pre className="text-xs mt-2 card p-2">{PRETTY(testRes)}</pre>}
    {can(u, "sources") && <div className="grid md:grid-cols-[1fr_2fr_80px_80px_auto] gap-2 mt-4">
      <input className="input" placeholder="Naziv" value={n.name} onChange={e => setN({ ...n, name: e.target.value })} />
      <input className="input" placeholder="https://…/feed" value={n.url} onChange={e => setN({ ...n, url: e.target.value })} />
      <input className="input" placeholder="jezik" value={n.language} onChange={e => setN({ ...n, language: e.target.value })} />
      <input className="input" type="number" min={1} max={5} value={n.trust} onChange={e => setN({ ...n, trust: Number(e.target.value) })} />
      <button className="btn btn-primary" onClick={() => x.run(async () => { await post("/api/sources", n); setN({ ...n, name: "", url: "" }); qc.invalidateQueries({ queryKey: ["sources"] }); })}>Dodaj</button></div>}
    <ErrorBox error={x.error} />
    <p className="text-xs text-[var(--color-muted)] mt-3">Čuvaju se samo naslov, kratak opis i link, nikad ceo tekst. Sadržaj izvora se tretira kao podatak, ne kao uputstvo.</p>
  </Card>;
}

function ScheduleTab({ k, v, schedule, onDone, canEdit }: { k: string; v: any; schedule: any[]; onDone: () => void; canEdit: boolean }) {
  const [rows, setRows] = useState<any[]>(v.schedule || []); const x = useAsync();
  return <Card title="Raspored izvršavanja (vreme Beograd)">
    <p className="text-sm text-[var(--color-muted)] mb-3">Format: minut sat dan mesec dan-u-nedelji (cron). Primer „15 7 * * *“ = svaki dan u 07:15. n8n proverava raspored svakih 5 minuta.</p>
    {rows.length === 0 && <Empty>Ovaj agent radi na događaj (kada mu stigne zadatak), bez fiksnog rasporeda.</Empty>}
    {rows.map((r, i) => <div key={i} className="grid grid-cols-[1fr_120px_1fr_auto] gap-2 mb-2 items-center">
      <input className="input" value={r.label} onChange={e => setRows(rows.map((x, j) => j === i ? { ...x, label: e.target.value } : x))} disabled={!canEdit} />
      <input className="input font-mono" value={r.cron} onChange={e => setRows(rows.map((x, j) => j === i ? { ...x, cron: e.target.value } : x))} disabled={!canEdit} />
      <div className="text-xs text-[var(--color-muted)]">{(schedule[i]?.next || []).slice(0, 2).map((n: string) => dt(n)).join(", ")}</div>
      <label className="text-xs"><input type="checkbox" checked={r.enabled !== false} onChange={e => setRows(rows.map((x, j) => j === i ? { ...x, enabled: e.target.checked } : x))} disabled={!canEdit} /> aktivno</label>
    </div>)}
    {canEdit && rows.length > 0 && <button className="btn btn-primary mt-2" disabled={x.busy} onClick={() => x.run(async () => { await post(`/api/agents/${k}/versions`, { schedule: rows, change_note: "Izmena rasporeda" }); onDone(); })}>Sačuvaj raspored</button>}
    <ErrorBox error={x.error} />
  </Card>;
}

function LimitsTab({ k, a, data, onDone }: { k: string; a: any; data: any; onDone: () => void }) {
  const u = useUser(); const x = useAsync();
  const [budget, setBudget] = useState(a.monthly_budget_eur); const [limit, setLimit] = useState(a.daily_task_limit);
  return <Card title="Limiti i budžet agenta">
    <div className="grid sm:grid-cols-2 gap-4 max-w-xl">
      <div><label className="label">Mesečni budžet (EUR)</label><input className="input" type="number" step="0.5" value={budget} onChange={e => setBudget(Number(e.target.value))} disabled={u.role !== "owner"} />
        <div className="text-xs text-[var(--color-muted)] mt-1">Potrošeno ovog meseca: {eur(data.month_cost_eur)}. Budžet menja samo vlasnik.</div></div>
      <div><label className="label">Dnevni limit pokretanja</label><input className="input" type="number" value={limit} onChange={e => setLimit(Number(e.target.value))} disabled={!can(u, "agents")} />
        <div className="text-xs text-[var(--color-muted)] mt-1">Danas: {data.runs_today}</div></div>
    </div>
    <button className="btn btn-primary mt-4" disabled={x.busy} onClick={() => x.run(async () => { await patch(`/api/agents/${k}`, { daily_task_limit: limit, ...(u.role === "owner" ? { monthly_budget_eur: budget } : {}) }); onDone(); })}>Sačuvaj</button>
    <ErrorBox error={x.error} />
  </Card>;
}

function HistoryTab({ k }: { k: string }) {
  const { data } = useQuery({ queryKey: ["runs", k], queryFn: () => api(`/api/agents/${k}/runs?limit=100`) });
  const [run, setRun] = useState<any>(null);
  if (!data) return <Loading />;
  return <Card title="Istorija izvršavanja">{data.length === 0 ? <Empty /> : <div className="scroll-x"><table className="tbl"><thead><tr><th>Vreme</th><th>Vrsta</th><th>Status</th><th>Model</th><th>v</th><th>Tokeni</th><th>Trošak</th><th>ms</th><th></th></tr></thead><tbody>
    {data.map((r: any) => <tr key={r.id}><td className="whitespace-nowrap">{dt(r.created_at)}</td><td>{r.trigger} {r.is_test && <TestBadge />}</td><td><StateBadge s={r.status} /></td>
      <td className="text-xs">{r.provider}/{r.model}</td><td>{r.version_no}</td><td className="text-xs">{r.input_tokens ?? "—"}/{r.output_tokens ?? "—"}</td><td>{eur(r.actual_cost_eur, 4)}</td><td>{r.duration_ms}</td>
      <td><button className="btn btn-ghost btn-sm" onClick={async () => setRun(await api(`/api/runs/${r.id}`))}>Detalji</button></td></tr>)}</tbody></table></div>}
    <Modal open={!!run} onClose={() => setRun(null)} title="Izvršavanje" wide>{run && <div className="text-sm">
      {run.error && <ErrorBox error={run.error} />}
      <h3 className="text-lg">Ulaz</h3><pre className="text-xs whitespace-pre-wrap card p-2 max-h-64 overflow-auto">{PRETTY(run.input)}</pre>
      <h3 className="text-lg mt-3">Izlaz</h3><pre className="text-xs whitespace-pre-wrap card p-2 max-h-96 overflow-auto">{PRETTY(run.output)}</pre></div>}</Modal>
  </Card>;
}

function PerformanceTab({ data }: { data: any }) {
  const p = data.performance;
  const total = p.reduce((s: number, r: any) => s + r.runs, 0); const ok = p.reduce((s: number, r: any) => s + r.ok, 0);
  const cost = p.reduce((s: number, r: any) => s + Number(r.cost), 0);
  return <div className="grid lg:grid-cols-2 gap-5">
    <Card title="Poslednjih 30 dana">
      <div className="grid grid-cols-3 gap-3 mb-4"><div><div className="serif text-3xl">{total}</div><div className="text-xs text-[var(--color-muted)]">pokretanja</div></div>
        <div><div className="serif text-3xl">{total ? Math.round(ok / total * 100) : 0}%</div><div className="text-xs text-[var(--color-muted)]">uspešnih</div></div>
        <div><div className="serif text-3xl">{eur(cost)}</div><div className="text-xs text-[var(--color-muted)]">trošak</div></div></div>
      <Bars data={p.map((r: any) => ({ label: r.day, value: r.runs }))} />
    </Card>
    <Card title="Po verziji instrukcija"><table className="tbl"><thead><tr><th>Verzija</th><th>Pokretanja</th><th>Uspešno</th><th>Ocena vlasnika</th></tr></thead><tbody>
      {data.by_version.map((r: any) => <tr key={r.version_no}><td>v{r.version_no}</td><td>{r.runs}</td><td>{r.ok}</td><td>{r.avg_rating ? Number(r.avg_rating).toFixed(1) + " ★" : "—"} <span className="text-xs text-[var(--color-muted)]">({r.feedback})</span></td></tr>)}</tbody></table></Card>
  </div>;
}

function FeedbackTab({ k, data, onDone }: { k: string; data: any; onDone: () => void }) {
  const u = useUser(); const x = useAsync(); const [c, setC] = useState(""); const [rating, setRating] = useState(0);
  const [edit, setEdit] = useState<Record<string, string>>({});
  return <div className="grid lg:grid-cols-2 gap-5">
    <Card title="Tvoje povratne informacije">
      <div className="flex gap-1 mb-2">{[1, 2, 3, 4, 5].map(n => <button key={n} onClick={() => setRating(n)} className={`text-2xl ${n <= rating ? "text-[var(--color-champagne)]" : "text-[var(--color-line)]"}`}>★</button>)}</div>
      <textarea className="input" rows={3} placeholder="Šta agent treba da radi drugačije?" value={c} onChange={e => setC(e.target.value)} />
      <button className="btn btn-primary mt-2" disabled={(!c && !rating) || x.busy} onClick={() => x.run(async () => { await post(`/api/agents/${k}/feedback`, { rating: rating || null, comment: c }); setC(""); setRating(0); onDone(); })}>Sačuvaj</button>
      <div className="mt-4 space-y-2">{data.feedback.map((f: any) => <div key={f.id} className="text-sm border-t border-[var(--color-line)] pt-2">
        {f.rating && <span className="text-[var(--color-champagne)]">{"★".repeat(f.rating)}</span>} {f.comment} <div className="text-xs text-[var(--color-muted)]">{f.author} · {dt(f.created_at)} · {f.status === "used" ? "uključeno u predlog" : "otvoreno"}</div></div>)}</div>
      <p className="text-xs text-[var(--color-muted)] mt-3">Nedeljno (nedeljom) tvoji komentari postaju predlog izmene instrukcija koji ti odobravaš.</p>
    </Card>
    <Card title="Predlozi poboljšanja instrukcija">{data.proposals.length === 0 ? <Empty /> : data.proposals.map((p: any) => <div key={p.id} className="border-b border-[var(--color-line)] pb-3 mb-3">
      <div className="flex justify-between text-sm"><b>{p.rationale}</b><StateBadge s={p.status === "pending" ? "awaiting_approval" : p.status === "accepted" ? "approved" : "rejected"} /></div>
      {p.status === "pending" && can(u, "agents") ? <>
        <textarea className="input font-mono text-xs mt-2" rows={8} value={edit[p.id] ?? p.proposed_instructions} onChange={e => setEdit({ ...edit, [p.id]: e.target.value })} />
        <div className="flex gap-2 mt-2"><button className="btn btn-primary btn-sm" onClick={() => x.run(async () => { await post(`/api/agents/${k}/proposals/${p.id}`, { accept: true, instructions: edit[p.id] }); onDone(); })}>Prihvati (nova verzija)</button>
          <button className="btn btn-ghost btn-sm" onClick={() => x.run(async () => { await post(`/api/agents/${k}/proposals/${p.id}`, { accept: false }); onDone(); })}>Odbaci</button></div></>
        : <div className="text-xs text-[var(--color-muted)]">{dt(p.created_at)}</div>}
    </div>)}<ErrorBox error={x.error} /></Card>
  </div>;
}

function VersionsTab({ k, data, onDone }: { k: string; data: any; onDone: () => void }) {
  const u = useUser(); const x = useAsync(); const [view, setView] = useState<any>(null); const [base, setBase] = useState<any>(null);
  return <Card title="Istorija verzija">
    {data.versions.map((v: any) => <div key={v.id} className="flex flex-wrap items-center gap-3 py-2 border-b border-[var(--color-line)] text-sm">
      <b className="w-10">v{v.version_no}</b>{data.version.id === v.id && <span className="badge badge-ok">aktivna</span>}
      <span className="flex-1 min-w-[160px]">{v.change_note} <span className="text-[var(--color-muted)]">· {v.provider}/{v.model}</span></span>
      <span className="text-xs text-[var(--color-muted)]">{v.created_by || "sistem"} · {dt(v.created_at)}</span>
      <button className="btn btn-ghost btn-sm" onClick={async () => { setView(await api(`/api/agents/${k}/versions/${v.id}`)); setBase(data.version); }}>Uporedi sa aktivnom</button>
      {can(u, "agents") && data.version.id !== v.id && <button className="btn btn-ghost btn-sm" onClick={() => confirm(`Vratiti verziju ${v.version_no}?`) && x.run(async () => { await post(`/api/agents/${k}/rollback`, { version_id: v.id }); onDone(); })}>Vrati ovu verziju</button>}
    </div>)}
    <ErrorBox error={x.error} />
    <Modal open={!!view} onClose={() => setView(null)} title={`v${view?.version_no} ↔ aktivna v${base?.version_no}`} wide>{view && <Diff a={view.instructions} b={base.instructions} />}</Modal>
  </Card>;
}

function Diff({ a, b }: { a: string; b: string }) {
  const al = a.split("\n"), bl = b.split("\n"); const bs = new Set(bl), as = new Set(al);
  return <div className="grid md:grid-cols-2 gap-3 text-xs font-mono">
    <div className="card p-2 overflow-auto max-h-[60vh]">{al.map((l, i) => <div key={i} className={bs.has(l) ? "" : "bg-[#F8E9E6]"}>{l || " "}</div>)}</div>
    <div className="card p-2 overflow-auto max-h-[60vh]">{bl.map((l, i) => <div key={i} className={as.has(l) ? "" : "bg-[#EAF2EA]"}>{l || " "}</div>)}</div>
  </div>;
}

export { put };
