// Owner 2026-12-25: „Traži izmene“ is one click for a complete editorial revision. The comment is optional, the price is
// shown before anything is started, and one confirmation covers the whole package.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, post } from "../api";
import { ErrorBox, Modal, eur, useAsync } from "./ui";

const WHAT: Record<string, string> = {
  full: "Milica popravlja tekst, Dušan ga proverava, Nina pregleda fotografije, Teodora pravi nove objave. Dobre fotografije ostaju.",
  text: "Milica popravlja tekst i linkove, Dušan ga proverava. Fotografije i objave za mreže ostaju iste.",
  photos: "Nina ponovo traži i bira fotografije u članku. Tekst i objave za mreže ostaju isti.",
  inline: "Nina menja samo neodgovarajuće fotografije u tekstu (kataloške ili one sa proizvodom koji više nije u tekstu). Naslovna, tekst, proizvodi, linkovi i objave za mreže ostaju isti.",
  social: "Teodora i Nina prave nove objave za mreže. Tekst i fotografije u članku ostaju isti.",
};

export function RevisionButton({ id, initialComment = "", className = "", onDone }:
  { id: string; initialComment?: string; className?: string; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  return <>
    <button className={`btn btn-ghost btn-sm justify-center ${className}`} onClick={() => setOpen(true)}>Traži izmene</button>
    {open && <RevisionModal id={id} initialComment={initialComment} onClose={() => setOpen(false)} onDone={onDone} />}
  </>;
}

function RevisionModal({ id, initialComment, onClose, onDone }:
  { id: string; initialComment: string; onClose: () => void; onDone: () => void }) {
  const a = useAsync();
  const [scope, setScope] = useState("full");
  const [comment, setComment] = useState(initialComment);
  const { data, error } = useQuery({ queryKey: ["revision-estimate", id], queryFn: () => api(`/api/articles/${id}/revision-estimate`) });
  const row = data?.scopes?.find((x: any) => x.scope === scope);
  return <Modal open onClose={onClose} title="Traži izmene">
    <div className="grid gap-3 text-sm">
      {(data?.scopes || []).map((s: any) => <label key={s.scope}
        className={`flex gap-2 items-start rounded-lg border p-3 cursor-pointer ${scope === s.scope ? "border-[var(--color-ink)]" : "border-[var(--color-line)]"}`}>
        <input type="radio" name="scope" className="mt-1" checked={scope === s.scope} onChange={() => setScope(s.scope)} />
        <span className="flex-1"><b>{s.label}</b><span className="block text-xs text-[var(--color-muted)] mt-0.5">{WHAT[s.scope]}</span></span>
        <span className="text-xs text-right whitespace-nowrap">oko {eur(s.usual_eur, 2)}<span className="block text-[var(--color-muted)]">najviše oko {eur(s.max_eur, 2)}</span></span>
      </label>)}
      <textarea className="input" rows={3} value={comment} onChange={e => setComment(e.target.value)}
        placeholder="Primedba (nije obavezna). Ako je napišeš, ima prednost; bez nje važe sva stalna pravila." />
      {row && <p className="text-xs text-[var(--color-muted)]">
        {row.parts.map((p: any) => `${p.label} oko ${eur(p.usual_eur, 2)}`).join(" · ")}. Do kraja meseca preostalo: {eur(data.remaining_eur, 2)}.
        {!row.price_known && " Cena jednog modela nije uneta u Budžet, pa je procena nepotpuna."}
        {" "}Dušan može tekst da vrati Milici najviše {data.auto_rounds === 1 ? "jednom" : `${data.auto_rounds} puta`}. Ništa se ne objavljuje.</p>}
      <ErrorBox error={a.error || (error ? String((error as any).message || error) : null)} />
      <div className="flex gap-2 justify-end"><button className="btn btn-ghost" onClick={onClose}>Odustani</button>
        <button className="btn btn-primary" disabled={a.busy || !row} onClick={() => a.run(async () => {
          await post(`/api/articles/${id}/revision`, { scope, comment }); onClose(); onDone(); })}>
          {a.busy ? "…" : `Pokreni${row ? ` (najviše oko ${eur(row.max_eur, 2)})` : ""}`}</button></div>
    </div>
  </Modal>;
}

const VERDICT: Record<string, [string, string]> = {
  bolje: ["badge-ok", "Dušan: nova verzija je bolja"], isto: ["badge-gold", "Dušan: nema prave razlike"], losije: ["badge-err", "Dušan: prethodna verzija je bila bolja"],
};

/** What she must see beside the decision: whether the revision helped, and every remark that waits for her. */
export function RevisionNotes({ art, v }: { art: any; v: any }) {
  const m = art.meta || {};
  const rr = m.revision_review?.version_id === v?.id ? m.revision_review : null;
  const few = v?.extra?.recommendations_note;
  if (!rr && !m.qc_warning && !m.qc_note && !m.stuck_reason && !few) return null;
  return <div className="text-xs mb-3 grid gap-2">
    {m.qc_warning && <div className="rounded-lg border border-[#E8C5BF] bg-[#F8E9E6] text-[#8A3328] px-3 py-2">{m.qc_warning}</div>}
    {m.stuck_reason && <div className="rounded-lg border border-[#E8C5BF] bg-[#F8E9E6] text-[#8A3328] px-3 py-2">{m.stuck_reason}</div>}
    {rr && <div><span className={`badge ${VERDICT[rr.verdict]?.[0] || ""}`}>{VERDICT[rr.verdict]?.[1] || rr.verdict}</span> {rr.note}</div>}
    {m.qc_note && <div className="text-[var(--color-warn)]">{m.qc_note}</div>}
    {few && <div className="text-[var(--color-muted)]">Manje od tri preporuke: {few}</div>}
  </div>;
}
