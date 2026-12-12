import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
import { CHANNEL_LABELS, useT } from "../i18n";
import { Loading, Page, StateBadge, Tabs } from "../components/ui";

const iso = (d: Date) => d.toISOString().slice(0, 10);
function startOfWeek(d: Date) { const x = new Date(d); const day = (x.getDay() + 6) % 7; x.setDate(x.getDate() - day); x.setHours(0, 0, 0, 0); return x; }

export default function CalendarPage() {
  const t = useT();
  const [view, setView] = useState("week"); const [anchor, setAnchor] = useState(new Date()); const [filter, setFilter] = useState("");
  const start = view === "day" ? new Date(new Date(anchor).setHours(0, 0, 0, 0)) : view === "week" ? startOfWeek(anchor) : new Date(anchor.getFullYear(), anchor.getMonth(), 1);
  const days = view === "day" ? 1 : view === "week" ? 7 : new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0).getDate();
  const end = new Date(start); end.setDate(end.getDate() + days - 1);
  const { data, isLoading } = useQuery({ queryKey: ["calendar", iso(start), iso(end)], queryFn: () => api(`/api/calendar?start=${iso(start)}&end=${iso(end)}`) });
  const shift = (n: number) => { const d = new Date(anchor); if (view === "month") d.setMonth(d.getMonth() + n); else d.setDate(d.getDate() + n * days); setAnchor(d); };
  const list = (data || []).filter((i: any) => !filter || i.category === filter || i.channel === filter || i.status === filter);
  const cats = Array.from(new Set((data || []).map((i: any) => i.category).filter(Boolean))) as string[];
  return (
    <Page kicker={`${start.toLocaleDateString("sr-Latn-RS")} – ${end.toLocaleDateString("sr-Latn-RS")}`} title={t("calendar")}
      actions={<><button className="btn btn-ghost btn-sm" onClick={() => shift(-1)}>←</button><button className="btn btn-ghost btn-sm" onClick={() => setAnchor(new Date())}>Danas</button><button className="btn btn-ghost btn-sm" onClick={() => shift(1)}>→</button></>}>
      <div className="flex flex-wrap gap-3 items-center mb-2">
        <Tabs active={view} onChange={setView} tabs={[["day", "Dan"], ["week", "Nedelja"], ["month", "Mesec"]]} />
        <select className="input !w-auto" value={filter} onChange={e => setFilter(e.target.value)}><option value="">Svi filteri</option>
          <optgroup label="Kategorija">{cats.map(c => <option key={c}>{c}</option>)}</optgroup>
          <optgroup label="Kanal">{Object.entries(CHANNEL_LABELS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</optgroup>
          <optgroup label="Status">{[["scheduled", "Zakazano"], ["published", "Objavljeno"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</optgroup></select>
      </div>
      <p className="text-xs text-[var(--color-muted)] mb-3">Prikazani su samo odobreni tekstovi i objave (zakazano i objavljeno). Teme su u Temama, a paketi koji čekaju tvoju odluku u Odobravanju.</p>
      {isLoading ? <Loading /> : <div className={`grid gap-2 ${view === "month" ? "grid-cols-2 md:grid-cols-7" : view === "week" ? "md:grid-cols-7" : ""}`}>
        {Array.from({ length: days }).map((_, i) => { const d = new Date(start); d.setDate(d.getDate() + i); const key = iso(d);
          const items = list.filter((x: any) => x.at && iso(new Date(x.at)) === key); const today = key === iso(new Date());
          return <div key={key} className={`card p-2 min-h-[120px] ${today ? "!border-[var(--color-champagne)]" : ""}`}>
            <div className="text-xs font-semibold mb-1">{d.toLocaleDateString("sr-Latn-RS", { weekday: "short", day: "numeric", month: "numeric" })}</div>
            {items.map((x: any) => <Link key={x.type + x.id} to={x.type === "social" ? "/social" : `/approvals/${x.id}`} className="block text-xs py-1 border-t border-[var(--color-line)]">
              <div className="flex justify-between gap-1"><span className="text-[var(--color-muted)]">{new Date(x.at).toLocaleTimeString("sr-Latn-RS", { hour: "2-digit", minute: "2-digit" })}</span><span className="text-[10px] text-[var(--color-champagne-2)]">{CHANNEL_LABELS[x.channel] || x.channel}</span></div>
              <div className="line-clamp-2">{(x.title || "").replace("[TEST] ", "")}</div><StateBadge s={x.status} /></Link>)}
          </div>; })}
      </div>}
    </Page>
  );
}
