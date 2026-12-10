import { ReactNode, useState } from "react";
import { useStateLabel, useT } from "../i18n";

export function Page({ title, kicker, actions, children }: { title: string; kicker?: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="max-w-7xl mx-auto px-4 md:px-8 py-6 md:py-10">
      <div className="flex flex-wrap items-end justify-between gap-3 mb-6">
        <div>{kicker && <div className="kicker mb-1">{kicker}</div>}<h1 className="text-3xl md:text-4xl">{title}</h1></div>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
      {children}
    </div>
  );
}

export function Card({ title, actions, children, className = "" }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`card p-4 md:p-5 ${className}`}>
      {(title || actions) && <div className="flex items-center justify-between gap-2 mb-3">
        {title && <h2 className="text-xl">{title}</h2>}{actions}</div>}
      {children}
    </section>
  );
}

export function StateBadge({ s }: { s: string }) {
  const label = useStateLabel();
  const cls = ["published", "succeeded", "approved", "done", "selected"].includes(s) ? "badge-ok"
    : ["failed", "rejected", "unknown", "blocked"].includes(s) ? "badge-err"
    : ["awaiting_approval", "needs_human_decision", "scheduled"].includes(s) ? "badge-gold" : "";
  return <span className={`badge ${cls}`}>{label(s)}</span>;
}

export function TestBadge({ on = true, label }: { on?: boolean; label?: string }) {
  const t = useT();
  if (!on) return null;
  return <span className="badge badge-test">{label || t("testMode")}</span>;
}

export function Loading() { const t = useT(); return <div className="py-16 text-center text-[var(--color-muted)]">{t("loading")}</div>; }
export function Empty({ children }: { children?: ReactNode }) { const t = useT(); return <div className="py-8 text-center text-sm text-[var(--color-muted)]">{children || t("empty")}</div>; }

export function ErrorBox({ error }: { error: any }) {
  if (!error) return null;
  return <div className="rounded-lg border border-[#E8C5BF] bg-[#F8E9E6] text-[#8A3328] text-sm px-3 py-2 my-2">{String(error.message || error)}</div>;
}

export function Score({ v }: { v?: number | null }) {
  if (v == null) return <span className="text-[var(--color-muted)]">—</span>;
  const c = v >= 75 ? "var(--color-ok)" : v >= 55 ? "var(--color-champagne-2)" : "var(--color-muted)";
  return <span style={{ color: c }} className="font-semibold tabular-nums">{v}</span>;
}

export function Tabs({ tabs, active, onChange }: { tabs: [string, string][]; active: string; onChange: (k: string) => void }) {
  return (
    <div className="scroll-x -mx-1 mb-5"><div className="flex gap-1 px-1 border-b border-[var(--color-line)] min-w-max">
      {tabs.map(([k, l]) => (
        <button key={k} onClick={() => onChange(k)}
          className={`px-3 py-2 text-sm border-b-2 -mb-px ${active === k ? "border-[var(--color-ink)] font-semibold" : "border-transparent text-[var(--color-muted)]"}`}>{l}</button>
      ))}
    </div></div>
  );
}

export function Modal({ open, onClose, title, children, wide }: { open: boolean; onClose: () => void; title: string; children: ReactNode; wide?: boolean }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-end md:items-center justify-center p-0 md:p-6" onClick={onClose}>
      <div className={`bg-[var(--color-ivory)] w-full ${wide ? "md:max-w-4xl" : "md:max-w-lg"} max-h-[92vh] overflow-auto rounded-t-2xl md:rounded-2xl p-5`} onClick={e => e.stopPropagation()}>
        <div className="flex justify-between items-center mb-4"><h2 className="text-2xl">{title}</h2>
          <button className="text-2xl leading-none px-2" onClick={onClose} aria-label="close">×</button></div>
        {children}
      </div>
    </div>
  );
}

export function useAsync() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<any>(null);
  const run = async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true); setError(null);
    try { return await fn(); } catch (e) { setError(e); return undefined; } finally { setBusy(false); }
  };
  return { busy, error, run, setError };
}

export const eur = (v: any, d = 2) => `€${Number(v || 0).toFixed(d)}`;
export const dt = (s?: string | null) => s ? new Date(s).toLocaleString("sr-Latn-RS", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";
export const dday = (s?: string | null) => s ? new Date(s).toLocaleDateString("sr-Latn-RS", { weekday: "short", day: "2-digit", month: "2-digit" }) : "—";

export function Bars({ data, height = 120 }: { data: { label: string; value: number | null; sim?: boolean }[]; height?: number }) {
  const max = Math.max(1, ...data.map(d => d.value || 0));
  return (
    <div className="flex items-end gap-1 w-full" style={{ height }}>
      {data.map((d, i) => (
        <div key={i} className="flex-1 flex flex-col items-center justify-end h-full group relative" title={`${d.label}: ${d.value ?? "n/d"}`}>
          <div className="w-full rounded-t" style={{ height: d.value == null ? 2 : `${(d.value / max) * 100}%`,
            background: d.value == null ? "var(--color-line)" : d.sim ? "repeating-linear-gradient(45deg,#D9CBB4,#D9CBB4 3px,#E9DFCF 3px,#E9DFCF 6px)" : "var(--color-champagne)" }} />
        </div>
      ))}
    </div>
  );
}

export function Meter({ value, max, marks = [] }: { value: number; max: number; marks?: number[] }) {
  const pct = Math.min(100, (value / max) * 100);
  const color = pct < 70 ? "var(--color-ok)" : pct < 90 ? "var(--color-warn)" : "var(--color-err)";
  return (
    <div className="relative h-2.5 rounded-full bg-[var(--color-ivory-2)] overflow-hidden">
      <div className="h-full rounded-full" style={{ width: `${pct}%`, background: color }} />
      {marks.map(m => <div key={m} className="absolute top-0 h-full w-px bg-[var(--color-muted)]/50" style={{ left: `${(m / max) * 100}%` }} />)}
    </div>
  );
}
