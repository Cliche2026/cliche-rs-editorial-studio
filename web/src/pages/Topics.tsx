import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post } from "../api";
import { useT } from "../i18n";
import { can, useUser } from "../auth";
import { Empty, ErrorBox, Loading, Page, Score, StateBadge, Tabs, TestBadge, dt, useAsync } from "../components/ui";

export default function Topics() {
  const t = useT(); const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const [status, setStatus] = useState("nominated"); const [open, setOpen] = useState<string | null>(null);
  const { data, isLoading } = useQuery({ queryKey: ["topics", status], queryFn: () => api(`/api/topics?days=14${status ? `&status=${status}` : ""}`) });
  const decide = (id: string, s: string) => x.run(async () => { await post(`/api/topics/${id}/decision`, { status: s }); qc.invalidateQueries(); });
  return (
    <Page kicker="Agent 02 · Trendovi" title={t("topics")} actions={can(u, "agents_run") && <button className="btn btn-primary btn-sm" disabled={x.busy} onClick={() => x.run(async () => { await post("/api/pipeline/trend_scan"); qc.invalidateQueries(); })}>{x.busy ? "…" : t("scan")}</button>}>
      <Tabs active={status} onChange={setStatus} tabs={[["nominated", "Nominovane"], ["selected", "Izabrane"], ["used", "U izradi"], ["deferred", "Odložene"], ["rejected", "Odbijene"], ["", t("all")]]} />
      <ErrorBox error={x.error} />
      {isLoading ? <Loading /> : !data.length ? <Empty /> : <div className="space-y-2">{data.map((tp: any) => (
        <div key={tp.id} className="card p-4">
          <div className="flex flex-wrap gap-3 items-start">
            <div className="flex-1 min-w-[240px] cursor-pointer" onClick={() => setOpen(open === tp.id ? null : tp.id)}>
              <div className="kicker !text-[10px]">{[tp.category_parent, tp.category].filter(Boolean).join(" › ") || "—"}{tp.section && ` · ${tp.section}`} · {dt(tp.created_at)}</div>
              <div className="serif text-xl leading-tight">{tp.headline}</div>
              <div className="text-sm text-[var(--color-ink-2)] mt-1">{tp.angle}</div>
            </div>
            <div className="grid grid-cols-5 gap-3 text-center text-xs">
              {[["Relev.", tp.relevance_score], ["Trend", tp.trend_score], ["SEO", tp.seo_score], ["Mreže", tp.social_score], ["Lokal", tp.local_score]].map(([l, v]: any) =>
                <div key={l}><div className="text-[var(--color-muted)]">{l}</div><Score v={v} /></div>)}
            </div>
            <div className="flex flex-col gap-1 items-end">
              <div className="flex gap-1"><TestBadge on={tp.is_test} /><StateBadge s={tp.status} /></div>
              {tp.status !== "nominated" && tp.decided_by_kind && <span className={`badge ${tp.decided_by_kind === "user" ? "badge-ok" : "badge-gold"}`}>
                {tp.decided_by_kind === "user" ? "odlučio vlasnik" : "odlučio agent"}</span>}
              {tp.status === "nominated" && (tp.decision_note || "").startsWith("Preporuka urednice") &&
                <span className="badge badge-ok" title={tp.decision_note}>Vesna preporučuje</span>}
              {tp.duplicate_score >= 0.45 && <span className="badge badge-err" title={tp.duplicate_of}>moguć duplikat {Math.round(tp.duplicate_score * 100)}%</span>}
              {can(u, "pick_topics") && tp.status === "nominated" && <div className="flex gap-1 mt-1">
                <button className="btn btn-primary btn-sm" onClick={() => decide(tp.id, "selected")}>Izaberi</button>
                <button className="btn btn-ghost btn-sm" onClick={() => decide(tp.id, "deferred")}>Kasnije</button>
                <button className="btn btn-danger btn-sm" onClick={() => decide(tp.id, "rejected")}>Odbij</button></div>}
            </div>
          </div>
          {open === tp.id && <div className="mt-3 pt-3 border-t border-[var(--color-line)] text-sm grid md:grid-cols-2 gap-3">
            <div><div className="label">Opis</div>{tp.description}<div className="label mt-2">Originalnost</div>{tp.originality} ({tp.originality_score ?? "—"})
              <div className="label mt-2">Preporučeni datum · procena troška</div>{tp.recommended_date || "—"} · €{tp.est_cost_eur ?? "—"}
              {tp.decision_note && <><div className="label mt-2">Odluka</div>{tp.decision_note}</>}</div>
            <div><div className="label">Izvori</div>{(tp.sources || []).length === 0 ? "—" : tp.sources.map((s: any, i: number) =>
              <div key={i}><a className="underline" href={s.url} target="_blank" rel="noreferrer noopener">{s.title || s.url}</a> <span className="text-xs text-[var(--color-muted)]">{s.publication} {String(s.published_at || "").slice(0, 10)}</span></div>)}
              {tp.duplicate_of && <><div className="label mt-2">Slično postojećem</div>{tp.duplicate_of}</>}</div>
          </div>}
        </div>))}</div>}
    </Page>
  );
}
