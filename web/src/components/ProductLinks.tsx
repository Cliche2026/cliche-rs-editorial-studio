// Owner 2026-12-18: every product links to its own page, and Studio says whether it really is. Statuses are warnings
// for the owner only: they never start a paid revision. Citations stay in the text; here they are listed with their
// sentence, and a possibly redundant one is only a suggestion (the owner removes it in "Izmeni tekst" if she wants).
import { useState } from "react";
import { post } from "../api";

export const LINK_LABEL: Record<string, string> = {
  potvrdjen: "Potvrđen", nepotvrdjena_varijanta: "Nepotvrđena varijanta", nije_provereno: "Nije provereno",
  bez_linka: "Bez linka", nedostupan_link: "Nedostupan link", pogresan_proizvod: "Pogrešan proizvod",
};
const CLS: Record<string, string> = {
  potvrdjen: "badge-ok", nepotvrdjena_varijanta: "badge-gold", nedostupan_link: "badge-err", pogresan_proizvod: "badge-err",
};
const ROLE: Record<string, string> = { glavni: "link u nazivu", drugi: "drugi link (prodavnica)" };

export function LinkBadge({ s }: { s?: string }) {
  if (!s) return null;
  return <span className={`badge ${CLS[s] || ""}`}>{LINK_LABEL[s] || s}</span>;
}

/** The products as checked last: the free re-check of THIS version if there is one, else the check at writing. */
export function linkData(art: any, v: any) {
  const rc = art.meta?.link_recheck;
  const fresh = rc && rc.version_id === v?.id ? rc : null;
  const pr = art.meta?.product_review;
  const dusan = pr && pr.version_id === v?.id ? pr.items || [] : [];
  return { products: fresh?.products || v?.extra?.products || [], citations: fresh?.citations || v?.extra?.citations || [],
           checkedAt: fresh?.checked_at, notes: fresh ? fresh.notes || [] : v?.extra?.link_check || [], dusan };
}

const RANK = ["potvrdjen", "nepotvrdjena_varijanta", "nije_provereno", "bez_linka", "nedostupan_link", "pogresan_proizvod"];
const lower = (a?: string, b?: string) => (!b ? a : !a ? b : RANK[Math.max(RANK.indexOf(a), RANK.indexOf(b))]);

export function ProductLinks({ art, v, canCheck, onDone }: { art: any; v: any; canCheck: boolean; onDone: () => void }) {
  const [busy, setBusy] = useState(false); const [err, setErr] = useState("");
  const d = linkData(art, v);
  if (!d.products.length && !d.notes.length) return null;
  const check = async () => {
    setBusy(true); setErr("");
    try { await post(`/api/articles/${art.id}/link-check`, {}); onDone(); } catch (e: any) { setErr(String(e?.message || e)); }
    setBusy(false);
  };
  return <div className="mt-6 rounded-xl border border-[var(--color-line)] p-4 text-sm">
    <div className="flex flex-wrap items-center gap-2 mb-2">
      <div className="kicker flex-1">Brendovi i proizvodi u tekstu</div>
      {canCheck && <button className="btn btn-ghost btn-sm" disabled={busy} onClick={check}
        title="Besplatno: ponovo otvara linkove proizvoda, bez AI-ja; tekst se ne menja.">{busy ? "Proveravam…" : "Proveri linkove ponovo"}</button>}
    </div>
    {err && <div className="text-xs text-[var(--color-err)] mb-2">{err}</div>}
    <ul className="space-y-2">{d.products.map((p: any, i: number) => {
      const dz = d.dusan.find((x: any) => x.product === `${p.brand || ""} ${p.name || ""}`.trim());
      const shown = lower(p.status, dz?.dusan);
      return <li key={i} className="border-t border-[var(--color-line)] pt-2 first:border-0 first:pt-0">
        <div className="flex flex-wrap items-center gap-2"><LinkBadge s={shown} />
          <span><b>{p.brand}</b> {p.name}{p.variant ? ` · ${p.variant}` : ""}{p.price ? ` · ${p.price}` : ""}{p.shop ? ` · ${p.shop}` : ""}</span>
          {p.url && <a href={p.url} target="_blank" rel="noreferrer noopener" className="underline">link</a>}
          {p.shop_url && <a href={p.shop_url} target="_blank" rel="noreferrer noopener" className="underline">prodavnica</a>}</div>
        {(p.links || []).map((l: any, n: number) => <div key={n} className="text-xs text-[var(--color-muted)] ml-1 mt-0.5">
          Studio, {ROLE[l.role] || l.role}: <LinkBadge s={l.status} /> {l.note}{l.removed ? " · link je uklonjen iz teksta" : ""}{l.retry ? " · pokušaj ponovo kasnije" : ""}
          {l.title ? <> · naslov stranice: „{l.title}“</> : null}</div>)}
        {!p.links?.length && <div className="text-xs text-[var(--color-muted)] ml-1 mt-0.5">
          {p.no_link_reason ? `Milica: ${p.no_link_reason}` : p.unreported ? "Milica nije prijavila zašto nema linka." : p.url_removed ? "Studio je uklonio link." : ""}</div>}
        {dz?.dusan && <div className="text-xs text-[var(--color-muted)] ml-1 mt-0.5">Dušan: <LinkBadge s={dz.dusan} /> {dz.dusan_note}</div>}
      </li>;
    })}</ul>
    {d.checkedAt && <div className="mt-2 text-xs text-[var(--color-muted)]">Ponovo provereno: {new Date(d.checkedAt).toLocaleString("sr-Latn")}</div>}
    {d.notes.length > 0 && <div className="mt-3 text-xs text-[var(--color-muted)]">{d.checkedAt ? "Napomene ponovne provere:" : "Studio je otvorio svaki link i uklonio one koji ne rade:"}
      <ul className="list-disc ml-5 mt-1">{d.notes.map((n: string, i: number) => <li key={i}>{n}</li>)}</ul></div>}
    <div className="mt-2 text-xs text-[var(--color-muted)]">Statusi su samo upozorenje za tvoj pregled; nikad ne pokreću plaćenu doradu. Prikazuje se niži od Studijevog i Dušanovog statusa.</div>
  </div>;
}

export function Citations({ art, v }: { art: any; v: any }) {
  const { citations } = linkData(art, v);
  if (!citations.length) return <>—</>;
  return <ul className="space-y-2">{citations.map((c: any, i: number) => <li key={i}>
    <span className="badge mr-1">pasus {c.paragraph}</span><a href={c.url} target="_blank" rel="noreferrer noopener" className="underline">{c.domain}</a>
    {c.maybe_redundant && <span className="badge badge-gold ml-1" title="Ista stranica je već linkovana u ovom pasusu. Samo predlog: tekst se ne menja sam.">moguće suvišan</span>}
    <div className="text-xs text-[var(--color-muted)]">„{c.sentence}“</div></li>)}
    <li className="text-xs text-[var(--color-muted)]">Citate je ubacila pretraga interneta. Ostaju u tekstu dok ih ne ukloniš kroz „Izmeni tekst“; na portal ova lista ne ide.</li></ul>;
}
