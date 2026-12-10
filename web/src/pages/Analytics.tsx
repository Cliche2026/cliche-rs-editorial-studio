import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
import { useT } from "../i18n";
import { Bars, Card, Empty, Loading, Page, TestBadge, dt, eur } from "../components/ui";

const LABEL: Record<string, string> = { "ga4.sessions": "Sesije", "ga4.users": "Korisnici", "ga4.pageviews": "Pregledi stranica", "ga4.avg_engagement_sec": "Prosečno angažovanje (s)",
  "gsc.clicks": "Klikovi iz Google pretrage", "gsc.impressions": "Prikazi u pretrazi", "gsc.avg_position": "Prosečna pozicija",
  "meta.ig_reach": "Instagram doseg", "meta.ig_views": "Instagram pregledi", "meta.ig_engaged": "Instagram angažovani", "meta.fb_reach": "Facebook doseg",
  "internal.web": "Objave na sajtu", "internal.social": "Objave na mrežama", "internal.versions": "Verzije tekstova", "internal.topics": "Nominovane teme", "internal.cost": "AI trošak (€)" };

export default function Analytics() {
  const t = useT(); const [days, setDays] = useState(30);
  const { data: agents } = useQuery({ queryKey: ["agents"], queryFn: () => api("/api/agents") });
  const who = (k: string) => k === "owner" ? "Vlasnik" : (agents || []).find((a: any) => a.key === k)?.name_sr || k;
  const { data, isLoading } = useQuery({ queryKey: ["analytics", days], queryFn: () => api(`/api/analytics?days=${days}`) });
  if (isLoading) return <Loading />;
  const keys = Array.from(new Set(data.series.map((s: any) => `${s.source}.${s.metric}`))) as string[];
  const group = (src: string) => keys.filter(k => k.startsWith(src + "."));
  const chart = (k: string) => { const rows = data.series.filter((s: any) => `${s.source}.${s.metric}` === k);
    const total = rows.reduce((a: number, r: any) => a + Number(r.value || 0), 0); const sim = rows.some((r: any) => r.simulated);
    return <Card key={k} title={<span className="text-lg">{LABEL[k] || k}</span>} actions={sim && <TestBadge label={t("simulated")} />}>
      <div className="serif text-3xl mb-2">{k.includes("avg") ? (total / Math.max(1, rows.length)).toFixed(1) : total.toLocaleString("sr-Latn-RS")}</div>
      <Bars data={rows.map((r: any) => ({ label: r.date, value: r.value == null ? null : Number(r.value), sim: r.simulated }))} height={80} /></Card>; };
  return (
    <Page kicker="Agent 09 · Rast i analitika" title={t("analytics")} actions={<select className="input !w-auto" value={days} onChange={e => setDays(Number(e.target.value))}>{[7, 30, 90].map(d => <option key={d} value={d}>{d} dana</option>)}</select>}>
      <p className="text-sm text-[var(--color-muted)] mb-5">Izvori: GA4 ({data.modes.ga4}), Search Console ({data.modes.gsc}), Meta ({data.modes.meta}). Podatak koji nedostaje prikazuje se kao „n/d“, nikad kao nula. Šrafirani stubići su simulirani podaci.</p>
      <h2 className="text-2xl mb-3">Sajt i pretraga</h2>
      <div className="grid sm:grid-cols-2 xl:grid-cols-4 gap-4 mb-8">{[...group("ga4"), ...group("gsc")].map(chart)}</div>
      <h2 className="text-2xl mb-3">Društvene mreže</h2>
      <div className="grid sm:grid-cols-2 xl:grid-cols-4 gap-4 mb-8">{group("meta").length ? group("meta").map(chart) : <Empty />}</div>
      <div className="grid lg:grid-cols-3 gap-5 mb-8">
        <Card title="Kategorije (pregledi)">{data.by_category.length === 0 ? <Empty /> : data.by_category.map((c: any) => <div key={c.category} className="flex justify-between text-sm py-1"><span>{c.category}</span><span>{Number(c.value).toLocaleString("sr-Latn-RS")} {c.simulated && "*"}</span></div>)}</Card>
        <Card title="Najčitanije stranice">{data.top_pages.length === 0 ? <Empty>Dostupno kada se poveže GA4.</Empty> : data.top_pages.map((p: any) => <div key={p.page} className="flex justify-between text-sm py-1 gap-2"><span className="truncate">{p.page}</span><span>{Number(p.value)}</span></div>)}</Card>
        <Card title="Upiti u pretrazi">{data.queries.length === 0 ? <Empty>Dostupno kada se poveže Search Console.</Empty> : data.queries.map((q: any) => <div key={q.query} className="flex justify-between text-sm py-1 gap-2"><span className="truncate">{q.query}</span><span>{Number(q.clicks)}</span></div>)}</Card>
      </div>
      <h2 className="text-2xl mb-3">Rad redakcije</h2>
      <div className="grid lg:grid-cols-3 gap-5 mb-8">
        <Card title="Agenti">{data.agents.map((a: any) => <div key={a.key} className="flex justify-between text-sm py-1"><span>{a.name_sr}</span><span>{a.ok}/{a.runs} · {eur(a.cost)}</span></div>)}</Card>
        <Card title="Kontrola kvaliteta"><div className="text-sm space-y-1"><div>Pregleda: {data.qc.total}</div><div>Prošlo iz prve: {data.qc.pass}</div><div>Vraćeno na reviziju: {data.qc.revise}</div></div></Card>
        <Card title="Tvoje odluke"><div className="text-sm space-y-1"><div>Odobreno: {data.approvals.approved}</div><div>Traženo izmena: {data.approvals.revisions}</div><div>Odbijeno: {data.approvals.rejected}</div>
          <div className="mt-2">Objavljeno: {data.published.map((p: any) => `${p.channel} ${p.n}${p.mode === "simulated" ? " (sim.)" : ""}`).join(", ") || "—"}</div></div></Card>
      </div>
      <h2 className="text-2xl mb-3">Izveštaji</h2>
      <div className="grid md:grid-cols-2 gap-4">{data.reports.length === 0 ? <Empty /> : data.reports.map((r: any) => <Card key={r.id} title={<span className="text-lg">{r.kind === "daily" ? "Dnevni" : r.kind === "weekly" ? "Nedeljni" : "Mesečni"} · {r.period_start} – {r.period_end}</span>} actions={r.is_test && <TestBadge />}>
        <p className="text-sm">{r.summary}</p><ul className="text-sm mt-2 space-y-1">{(r.recommendations || []).map((x: any, i: number) => <li key={i}>• <b>{who(x.for_agent)}</b>: {x.action} <span className="text-[var(--color-muted)]">— {x.reason}</span></li>)}</ul>
        <div className="text-xs text-[var(--color-muted)] mt-2">{dt(r.created_at)}</div></Card>)}</div>
    </Page>
  );
}
