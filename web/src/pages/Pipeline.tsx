import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
import { useStateLabel, useT } from "../i18n";
import { Loading, Page, TestBadge } from "../components/ui";

const COLS = ["writing", "qc_review", "revision", "visuals", "social_prep", "awaiting_approval", "needs_human_decision", "approved", "scheduled", "published", "failed"];

export default function Pipeline() {
  const t = useT(); const label = useStateLabel();
  const { data, isLoading } = useQuery({ queryKey: ["articles", "all"], queryFn: () => api("/api/articles?limit=300"), refetchInterval: 20_000 });
  if (isLoading) return <Loading />;
  return (
    <Page kicker="14 stanja, pravila prelaza u bazi" title={t("pipeline")}>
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
