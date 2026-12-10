import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, put } from "../api";
import { useT } from "../i18n";
import { can, useUser } from "../auth";
import { Bars, Card, ErrorBox, Loading, Meter, Page, TestBadge, eur, useAsync } from "../components/ui";

export default function Budget() {
  const t = useT(); const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const { data, isLoading } = useQuery({ queryKey: ["budget"], queryFn: () => api("/api/budget") });
  const [form, setForm] = useState<any>(null);
  const [prod, setProd] = useState<any>(null);
  if (isLoading) return <Loading />;
  const s = data.status; const f = form || data.settings; const p = prod || data.production;
  return (
    <Page kicker="Operativni budžet (bez razvoja)" title={t("budget")}>
      <ErrorBox error={x.error} />
      <div className="grid lg:grid-cols-3 gap-5 mb-5">
        <Card title="Ovaj mesec" className="lg:col-span-2">
          <div className="flex items-baseline gap-3 mb-3"><span className="serif text-5xl">{eur(s.committed_eur)}</span><span className="text-[var(--color-muted)]">od {eur(s.limit_eur, 0)} · nivo <b>{s.level}</b></span></div>
          <Meter value={s.committed_eur} max={s.limit_eur} marks={[s.economy_from_eur, s.critical_from_eur]} />
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mt-4 text-sm">
            {[["AI i alati", s.paid_eur], ["Infrastruktura", s.fixed_eur], ["Rezervisano", s.held_eur], [t("remaining"), s.remaining_eur], ["Projekcija meseca", s.projection_eur]].map(([l, v]: any) =>
              <div key={l}><div className="serif text-2xl">{eur(v)}</div><div className="text-xs text-[var(--color-muted)]">{l}</div></div>)}
          </div>
          <p className="text-xs text-[var(--color-muted)] mt-3">Do {eur(s.economy_from_eur, 0)} normalno · do {eur(s.critical_from_eur, 0)} štedljivo (jeftiniji modeli, manje AI slika) · do {eur(s.limit_eur, 0)} samo horoskop, prioritetni plan i objave · iznad limita nema plaćenih poziva. Svaki poziv unapred rezerviše procenjeni trošak.</p>
        </Card>
        <Card title="Dnevna potrošnja (30 dana)"><Bars data={data.daily.map((d: any) => ({ label: d.day, value: Number(d.eur) }))} /><div className="text-xs text-[var(--color-muted)] mt-2">Test pozivi se beleže, ali ne troše budžet.</div></Card>
      </div>
      <div className="grid lg:grid-cols-2 gap-5 mb-5">
        <Card title="Po agentu"><table className="tbl"><thead><tr><th>Agent</th><th>Potrošeno</th><th>Budžet</th><th>Test pozivi</th></tr></thead><tbody>
          {data.by_agent.map((a: any) => <tr key={a.key}><td>{a.name_sr}</td><td>{eur(a.spent)}</td><td>{eur(a.monthly_budget_eur, 0)}</td><td>{a.test_calls}</td></tr>)}</tbody></table></Card>
        <Card title="Po provajderu i modelu"><table className="tbl"><thead><tr><th>Provajder</th><th>Model</th><th>Vrsta</th><th>Poziva</th><th>€</th></tr></thead><tbody>
          {data.by_provider.map((r: any, i: number) => <tr key={i}><td>{r.provider} {r.test && <TestBadge />}</td><td>{r.model}</td><td>{r.kind}</td><td>{r.calls}</td><td>{eur(r.eur, 4)}</td></tr>)}</tbody></table>
          <h3 className="text-lg mt-4">Najskuplji tekstovi</h3>{data.articles.map((a: any) => <div key={a.id} className="flex justify-between text-sm py-0.5"><span className="truncate">{a.title}</span><span>{eur(a.eur, 4)}</span></div>)}</Card>
      </div>
      <div className="grid lg:grid-cols-2 gap-5 mb-5">
        <Card title="Limiti i fiksni troškovi">
          <div className="grid grid-cols-3 gap-3">{[["monthly_limit_eur", "Mesečni limit"], ["economy_from_eur", "Štedljivo od"], ["critical_from_eur", "Kritično od"]].map(([k, l]) =>
            <div key={k}><label className="label">{l} (€)</label><input className="input" type="number" value={f[k]} disabled={u.role !== "owner"} onChange={e => setForm({ ...f, [k]: Number(e.target.value) })} /></div>)}</div>
          <label className="label mt-3">Kurs USD → EUR</label><input className="input" type="number" step="0.01" value={f.usd_eur} disabled={u.role !== "owner"} onChange={e => setForm({ ...f, usd_eur: Number(e.target.value) })} />
          <div className="label mt-3">Mesečni fiksni troškovi (infrastruktura, rezervne kopije, alati)</div>
          {f.fixed_monthly.map((x: any, i: number) => <div key={i} className="grid grid-cols-[1fr_100px] gap-2 mb-1">
            <input className="input" value={x.name} disabled={u.role !== "owner"} onChange={e => setForm({ ...f, fixed_monthly: f.fixed_monthly.map((y: any, j: number) => j === i ? { ...y, name: e.target.value } : y) })} />
            <input className="input" type="number" step="0.5" value={x.eur} disabled={u.role !== "owner"} onChange={e => setForm({ ...f, fixed_monthly: f.fixed_monthly.map((y: any, j: number) => j === i ? { ...y, eur: Number(e.target.value) } : y) })} /></div>)}
          {u.role === "owner" && <div className="flex gap-2 mt-2"><button className="btn btn-ghost btn-sm" onClick={() => setForm({ ...f, fixed_monthly: [...f.fixed_monthly, { name: "Novi trošak", eur: 0 }] })}>+ stavka</button>
            <button className="btn btn-primary btn-sm" disabled={!form} onClick={() => x.run(async () => { await put("/api/budget/settings", f); setForm(null); qc.invalidateQueries(); })}>Sačuvaj</button></div>}
        </Card>
        <Card title="Obim proizvodnje">
          <div className="grid grid-cols-2 gap-3">{[["articles_per_day", "Tekstova dnevno"], ["topics_per_scan", "Tema po skeniranju"], ["ig_posts_per_day", "IG objava dnevno"], ["stories_per_day", "Stories dnevno"], ["fb_posts_per_day", "FB objava dnevno"], ["ai_images_per_day", "AI slika dnevno"]].map(([k, l]) =>
            <div key={k}><label className="label">{l}</label><input className="input" type="number" min={0} value={p[k]} disabled={u.role !== "owner"} onChange={e => setProd({ ...p, [k]: Number(e.target.value) })} /></div>)}</div>
          {u.role === "owner" && <button className="btn btn-primary btn-sm mt-3" disabled={!prod} onClick={() => x.run(async () => { await put("/api/settings/production", { value: p }); setProd(null); qc.invalidateQueries(); })}>Sačuvaj</button>}
        </Card>
      </div>
      <Card title="Cene modela (USD za 1M tokena)">
        <div className="scroll-x"><table className="tbl"><thead><tr><th>Provajder</th><th>Model</th><th>Vrsta</th><th>Ulaz</th><th>Keš</th><th>Izlaz</th><th>Po slici</th><th>Provereno</th></tr></thead><tbody>
          {data.prices.map((r: any) => <tr key={r.id}><td>{r.provider}</td><td>{r.model}</td><td>{r.kind}</td><td>{r.input_per_m_usd}</td><td>{r.cached_input_per_m_usd}</td><td>{r.output_per_m_usd}</td><td>{r.per_image_usd ?? "—"}</td>
            <td className="text-xs">{r.verified_at} {r.source_url && <a className="underline" href={r.source_url} target="_blank" rel="noreferrer">izvor</a>}</td></tr>)}</tbody></table></div>
        {can(u, "agents") && <PriceForm onDone={() => qc.invalidateQueries({ queryKey: ["budget"] })} />}
      </Card>
    </Page>
  );
}

function PriceForm({ onDone }: { onDone: () => void }) {
  const [p, setP] = useState({ provider: "openai", model: "", kind: "text", input_per_m_usd: 0, output_per_m_usd: 0, cached_input_per_m_usd: 0, source_url: "" }); const x = useAsync();
  return <div className="grid grid-cols-2 md:grid-cols-7 gap-2 mt-4">
    {(["provider", "model", "kind"] as const).map(k => <input key={k} className="input" placeholder={k} value={(p as any)[k]} onChange={e => setP({ ...p, [k]: e.target.value })} />)}
    {(["input_per_m_usd", "output_per_m_usd"] as const).map(k => <input key={k} className="input" type="number" step="0.01" placeholder={k} value={(p as any)[k]} onChange={e => setP({ ...p, [k]: Number(e.target.value) })} />)}
    <input className="input" placeholder="URL izvora cene" value={p.source_url} onChange={e => setP({ ...p, source_url: e.target.value })} />
    <button className="btn btn-primary" disabled={!p.model} onClick={() => x.run(async () => { await put("/api/budget/prices", p); onDone(); })}>Sačuvaj cenu</button>
    <ErrorBox error={x.error} /></div>;
}
