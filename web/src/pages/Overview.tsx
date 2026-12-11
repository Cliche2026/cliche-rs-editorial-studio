import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post } from "../api";
import { useT, CHANNEL_LABELS } from "../i18n";
import { can, useUser } from "../auth";
import { Card, Empty, ErrorBox, Loading, Meter, Page, Score, StateBadge, TestBadge, dt, eur, useAsync } from "../components/ui";

export default function Overview() {
  const t = useT(); const u = useUser(); const qc = useQueryClient(); const a = useAsync();
  const { data, isLoading } = useQuery({ queryKey: ["overview"], queryFn: () => api("/api/overview"), refetchInterval: 30_000 });
  if (isLoading || !data) return <Loading />;
  const act = (path: string) => a.run(async () => { await post(path); qc.invalidateQueries(); });
  const m = (src: string, metric: string) => data.analytics.find((x: any) => x.source === src && x.metric === metric);
  const b = data.budget;
  const dateLabel = new Date(data.date).toLocaleDateString("sr-Latn-RS", { weekday: "long", day: "numeric", month: "long" });
  return (
    <Page kicker={dateLabel} title={`Dobro jutro, ${u.name.split(" ")[0]}`} actions={can(u, "agents_run") && <>
      <button className="btn btn-ghost btn-sm" disabled={a.busy} onClick={() => act("/api/pipeline/trend_scan")}>{t("scan")}</button>
      <button className="btn btn-ghost btn-sm" disabled={a.busy} onClick={() => act("/api/pipeline/daily_plan")}>{t("makePlan")}</button>
      <button className="btn btn-primary btn-sm" disabled={a.busy} onClick={() => act("/api/pipeline/tick")}>{a.busy ? "…" : t("runProduction")}</button></>}>
      <ErrorBox error={a.error} />
      <div className="grid grid-cols-2 md:grid-cols-6 gap-3 mb-6">
        {[["awaiting", data.counts.awaiting, "/approvals"], ["Objave za mreže", data.counts.social_awaiting, "/social"], ["scheduled", data.counts.scheduled, "/publishing"],
          ["Objavljeno (7 dana)", data.counts.published_7d, "/publishing"], ["Revizije / odluke", data.counts.revisions, "/pipeline"],
          ["Nepoznat ishod", data.counts.unknown_jobs, "/publishing"]].map(([l, v, to]: any) => (
          <Link key={l} to={to} className="card p-4 hover:border-[var(--color-ink)]"><div className="text-3xl serif">{v}</div><div className="text-xs text-[var(--color-muted)] mt-1">{t(l)}</div></Link>))}
      </div>
      <div className="grid lg:grid-cols-3 gap-5">
        <div className="lg:col-span-2 space-y-5">
          <Card title={t("awaiting")} actions={<Link to="/approvals" className="text-sm underline">{t("all")}</Link>}>
            {data.waiting.length === 0 ? <Empty /> : <div className="grid sm:grid-cols-2 gap-3">
              {data.waiting.map((w: any) => (
                <Link key={w.id} to={`/approvals/${w.id}`} className="flex gap-3 p-2 rounded-xl hover:bg-[var(--color-ivory)] border border-transparent hover:border-[var(--color-line)]">
                  <div className="w-24 h-16 rounded-lg bg-[var(--color-ivory-2)] overflow-hidden shrink-0">{w.image_url && <img src={w.image_url} className="w-full h-full object-cover" />}</div>
                  <div className="min-w-0"><div className="kicker !text-[10px]">{w.category}</div>
                    <div className="serif text-lg leading-tight line-clamp-2">{w.title}</div>
                    <div className="mt-1 flex gap-1"><StateBadge s={w.state} /><TestBadge on={w.is_test} /></div></div>
                </Link>))}
            </div>}
          </Card>
          <Card title={t("todayPlan")}>
            {!data.plan ? <Empty>{t("noPlan")}</Empty> : <>
              <p className="text-sm text-[var(--color-ink-2)] mb-3">{data.plan.summary}</p>
            </>}
            {data.tasks.length > 0 && <div className="divide-y divide-[var(--color-line)]">
              {data.tasks.map((k: any) => (
                <div key={k.id} className="py-2 flex items-center gap-3 text-sm">
                  <span className="text-[var(--color-muted)] w-12 tabular-nums">{k.due_at ? new Date(k.due_at).toLocaleTimeString("sr-Latn-RS", { hour: "2-digit", minute: "2-digit" }) : ""}</span>
                  <span className="flex-1 min-w-0 truncate">{k.headline || (k.kind.startsWith("horoscope") ? "Horoskop" : k.kind)}</span>
                  <span className="hidden sm:inline text-xs text-[var(--color-muted)]">{k.category}</span>
                  {k.status === "failed" && can(u, "agents_run") && <button className="btn btn-ghost btn-sm" title={k.last_error || ""}
                    disabled={a.busy} onClick={() => act(`/api/tasks/${k.id}/retry`)}>Pokušaj ponovo</button>}
                  {k.article_id ? <Link to={`/approvals/${k.article_id}`}><StateBadge s={k.article_state || k.status} /></Link>
                    : <span title={k.last_error || ""}><StateBadge s={k.status} /></span>}
                </div>))}
            </div>}
          </Card>
          <Card title={t("nominated")} actions={<Link to="/topics" className="text-sm underline">{t("all")}</Link>}>
            {data.topics.length === 0 ? <Empty /> : <table className="tbl"><tbody>
              {data.topics.map((tp: any) => <tr key={tp.id}><td className="w-24 kicker !text-[10px]">{tp.category}</td><td>{tp.headline} <TestBadge on={tp.is_test} /></td>
                <td className="text-right"><Score v={tp.relevance_score} /></td></tr>)}</tbody></table>}
          </Card>
          <div className="grid sm:grid-cols-2 gap-5">
            <Card title={t("visualPreviews")} actions={<Link to="/visuals" className="text-sm underline">{t("all")}</Link>}>
              {data.visuals.length === 0 ? <Empty /> : <div className="grid grid-cols-2 gap-2">{data.visuals.slice(0, 4).map((v: any) =>
                <img key={v.id} src={v.url} className="rounded-lg border border-[var(--color-line)] w-full aspect-video object-cover" title={v.title} />)}</div>}
            </Card>
            <Card title={t("socialPreviews")} actions={<Link to="/social" className="text-sm underline">{t("all")}</Link>}>
              {data.social.length === 0 ? <Empty /> : <div className="grid grid-cols-3 gap-2">{data.social.slice(0, 6).map((s: any) =>
                <Link to="/social" key={s.id} className="block"><img src={s.image_url} className="rounded-lg border border-[var(--color-line)] w-full aspect-[4/5] object-cover" />
                  <div className="text-[10px] text-[var(--color-muted)] mt-1 truncate">{CHANNEL_LABELS[s.channel]}</div></Link>)}</div>}
            </Card>
          </div>
        </div>
        <div className="space-y-5">
          <Card title={t("costs")} actions={<Link to="/budget" className="text-sm underline">{t("all")}</Link>}>
            <div className="flex items-baseline justify-between mb-2"><span className="serif text-3xl">{eur(b.committed_eur)}</span><span className="text-sm text-[var(--color-muted)]">/ {eur(b.limit_eur, 0)}</span></div>
            <Meter value={b.committed_eur} max={b.limit_eur} marks={[b.economy_from_eur, b.critical_from_eur]} />
            <div className="text-xs text-[var(--color-muted)] mt-2">AI: {eur(b.paid_eur)} · infrastruktura: {eur(b.fixed_eur)} · rezervisano: {eur(b.held_eur)} · nivo: <b>{b.level}</b></div>
          </Card>
          <Card title={t("scheduled")} actions={<Link to="/publishing" className="text-sm underline">{t("all")}</Link>}>
            {data.scheduled.length === 0 ? <Empty /> : data.scheduled.map((j: any) => (
              <div key={j.id} className="py-2 text-sm border-b border-[var(--color-line)] last:border-0">
                <div className="flex justify-between gap-2"><span className="truncate">{(j.title || "").replace("[TEST] ", "")}</span>{j.mode === "simulated" && <TestBadge label={t("simulated")} />}</div>
                <div className="text-xs text-[var(--color-muted)]">{CHANNEL_LABELS[j.channel]} · {dt(j.scheduled_for)} · <StateBadge s={j.state} /></div></div>))}
          </Card>
          <Card title={t("websiteAnalytics")} actions={<Link to="/analytics" className="text-sm underline">{t("all")}</Link>}>
            <div className="grid grid-cols-2 gap-3 text-sm">
              {[["Sesije", m("ga4", "sessions")], ["Pregledi", m("ga4", "pageviews")], ["Klikovi (Google)", m("gsc", "clicks")], ["IG doseg", m("meta", "ig_reach")]].map(([l, v]: any) =>
                <div key={l}><div className="text-xl serif">{v ? Number(v.value).toLocaleString("sr-Latn-RS") : "n/d"}</div><div className="text-xs text-[var(--color-muted)]">{l} {v?.simulated && <TestBadge label={t("simulated")} />}</div></div>)}
            </div>
          </Card>
          <Card title={t("agentStatus")} actions={<Link to="/agents" className="text-sm underline">{t("all")}</Link>}>
            {data.agents.map((g: any) => <Link to={`/agents/${g.key}`} key={g.key} className="flex justify-between py-1.5 text-sm">
              <span><span className="text-[var(--color-muted)] tabular-nums mr-2">{String(g.number).padStart(2, "0")}</span>{g.name_sr}</span>
              <span className={`w-2 h-2 rounded-full mt-1.5 ${g.status === "enabled" ? "bg-[var(--color-ok)]" : g.status === "paused" ? "bg-[var(--color-warn)]" : "bg-[var(--color-line)]"}`} /></Link>)}
          </Card>
          {data.report && <Card title="Preporuke analitike"><p className="text-sm">{data.report.summary}</p>
            <ul className="text-sm mt-2 space-y-1">{(data.report.recommendations || []).slice(0, 4).map((r: any, i: number) => <li key={i}>• {r.action}</li>)}</ul></Card>}
        </div>
      </div>
    </Page>
  );
}
