import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post } from "../api";
import { useStateLabel, useT } from "../i18n";
import { Card, Loading, Page, StateBadge, TestBadge } from "../components/ui";

const mins = (sec: number) => sec < 60 ? `${sec} s` : `${Math.floor(sec / 60)} min ${sec % 60} s`;
const hm = (d?: string) => d ? new Date(d).toLocaleTimeString("sr-Latn-RS", { hour: "2-digit", minute: "2-digit" }) : "";

function Activity() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["activity"], queryFn: () => api("/api/activity"), refetchInterval: 5_000 });
  if (!data) return null;
  return (
    <div className="grid lg:grid-cols-3 gap-4 mb-6">
      <Card title="Sada radi">
        {data.running.length === 0 ? <p className="text-sm text-[var(--color-muted)]">Trenutno nijedan agent ne radi. Agenti rade jedan za drugim.</p> :
          <div className="space-y-2">{data.running.map((r: any) => (
            <div key={r.id} className="text-sm flex gap-2 items-start">
              <span className="inline-block w-2 h-2 mt-1.5 rounded-full bg-[var(--color-ok)] animate-pulse shrink-0" />
              <div className="min-w-0"><div><b>{String(r.number).padStart(2, "0")} {r.agent}</b> · {mins(r.seconds)}</div>
                <div className="text-[var(--color-ink-2)] truncate">{r.about || "…"}</div></div>
            </div>))}</div>}
      </Card>
      <Card title={`Na redu (${data.queue.length})`}>
        {data.queue.length === 0 ? <p className="text-sm text-[var(--color-muted)]">Nema zadataka u redu.</p> :
          <div className="space-y-2 max-h-56 overflow-auto">{data.queue.map((q: any) => (
            <div key={q.id} className="text-sm flex gap-2 items-center" title={q.last_error || ""}>
              <span className="w-10 text-[var(--color-muted)] tabular-nums">{hm(q.due_at)}</span>
              <span className="flex-1 min-w-0 truncate">{q.headline}</span>
              <span className="hidden sm:inline text-xs text-[var(--color-muted)]">{q.agent}</span>
              {q.status === "failed" && <button className="btn btn-ghost btn-sm" onClick={() => post(`/api/tasks/${q.id}/retry`).then(() => qc.invalidateQueries())}>Ponovo</button>}
              <StateBadge s={q.status} /></div>))}</div>}
      </Card>
      <Card title="Upravo završeno">
        {data.recent.length === 0 ? <p className="text-sm text-[var(--color-muted)]">Još ništa.</p> :
          <div className="space-y-2 max-h-56 overflow-auto">{data.recent.map((r: any) => (
            <div key={r.id} className="text-sm" title={r.error || ""}>
              <div className="flex gap-2"><span className="w-10 text-[var(--color-muted)] tabular-nums">{hm(r.finished_at)}</span>
                <span className="flex-1 min-w-0 truncate"><b>{r.agent}</b> {r.about && `· ${r.about}`}</span>
                <span className={r.status === "failed" ? "text-[var(--color-err)]" : "text-[var(--color-muted)]"}>{r.status === "failed" ? "greška" : "✓"}</span></div>
              {r.status === "failed" && r.error && <div className="text-xs text-[var(--color-err)] ml-12 truncate">{r.error}</div>}
            </div>))}</div>}
      </Card>
    </div>);
}

const COLS = ["writing", "qc_review", "revision", "visuals", "social_prep", "awaiting_approval", "needs_human_decision", "approved", "scheduled", "published", "failed"];

export default function Pipeline() {
  const t = useT(); const label = useStateLabel();
  const { data, isLoading } = useQuery({ queryKey: ["articles", "all"], queryFn: () => api("/api/articles?limit=300"), refetchInterval: 20_000 });
  if (isLoading) return <Loading />;
  return (
    <Page kicker="Uživo · osvežava se na 5 sekundi" title={t("pipeline")}>
      <Activity />
      <div className="scroll-x pb-4"><div className="flex gap-3 min-w-max">
        {COLS.map(c => { const items = data.filter((a: any) => a.state === c); return (
          <div key={c} className="w-64 shrink-0">
            <div className="flex justify-between items-center mb-2 px-1"><span className="kicker">{label(c)}</span><span className="text-xs text-[var(--color-muted)]">{items.length}</span></div>
            <div className="space-y-2 min-h-[80px] rounded-xl bg-[var(--color-ivory-2)] p-2">
              {items.slice(0, 40).map((a: any) => <Link key={a.id} to={`/approvals/${a.id}`} className="block card p-3 hover:border-[var(--color-ink)]">
                <div className="kicker !text-[9px]">{a.category} {a.kind === "horoscope" && "· horoskop"}</div>
                <div className="text-sm leading-snug line-clamp-3">{a.title.replace("[TEST] ", "")}</div>
                <div className="mt-1 flex gap-1"><TestBadge on={a.is_test} />{a.revision_count > 0 && <span className="badge">rev {a.revision_count}</span>}</div></Link>)}
            </div>
          </div>); })}
      </div></div>
    </Page>
  );
}
