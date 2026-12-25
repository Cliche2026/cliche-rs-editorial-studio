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

/** The products as checked last: the free re-check of THIS version if there is one, else the check at writing.
 * Dušan's ratings come from the quality control of this version; after a re-check they stay his EARLIER ratings. */
export function linkData(art: any, v: any) {
  const rc = art.meta?.link_recheck;
  const fresh = rc && rc.version_id === v?.id ? rc : null;
  const pr = art.meta?.product_review;
  const review = pr && pr.version_id === v?.id ? pr : null;
  const reviewedAt = review?.reviewed_at || null;
  const dusanOlder = !!(fresh && (!reviewedAt || reviewedAt < fresh.checked_at));
  return { products: fresh?.products || v?.extra?.products || [], citations: fresh?.citations || v?.extra?.citations || [],
           checkedAt: fresh?.checked_at, notes: fresh ? fresh.notes || [] : v?.extra?.link_check || [],
           dusan: review?.items || [], reviewedAt, dusanOlder };
}

const RANK = ["potvrdjen", "nepotvrdjena_varijanta", "nije_provereno", "bez_linka", "nedostupan_link", "pogresan_proizvod"];
const lower = (a?: string, b?: string) => (!b ? a : !a ? b : RANK[Math.max(RANK.indexOf(a), RANK.indexOf(b))]);
const worst = (xs: (string | undefined)[]) => xs.filter(Boolean).reduce((a, b) => lower(a, b), undefined as string | undefined);
const when = (x?: string | null) => (x ? new Date(x).toLocaleString("sr-Latn", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" }) : "");

export function ProductLinks({ art, v, canCheck, onDone }: { art: any; v: any; canCheck: boolean; onDone: () => void }) {
  const [busy, setBusy] = useState(false); const [err, setErr] = useState("");
  const d = linkData(art, v);
  if (!d.products.length && !d.notes.length) return null;
  const check = async () => {
    setBusy(true); setErr("");
    try { await post(`/api/articles/${art.id}/link-check`, {}); onDone(); } catch (e: any) { setErr(String(e?.message || e)); }
    setBusy(false);
  };
  const dusanWho = d.dusanOlder ? `Dušan (ocena sa kontrole ${when(d.reviewedAt)}, pre ponovne provere)` : "Dušan";
  // Dušan's rating of ONE link: matched by product and address; a product without links by product only
  const rating = (p: any, l?: any) => d.dusan.find((x: any) => !x.unmatched && x.product === `${p.brand || ""} ${p.name || ""}`.trim()
    && (l ? x.url === l.url && x.role === l.role : !x.role));
  const unmatched = d.dusan.filter((x: any) => x.unmatched);
  return <div className="mt-6 rounded-xl border border-[var(--color-line)] p-4 text-sm">
    <div className="flex flex-wrap items-center gap-2 mb-2">
      <div className="kicker flex-1">Brendovi i proizvodi u tekstu</div>
      {canCheck && <button className="btn btn-ghost btn-sm" disabled={busy} onClick={check}
        title="Besplatno: ponovo otvara linkove proizvoda, bez AI-ja; tekst i verzija se ne menjaju.">{busy ? "Proveravam…" : "Proveri linkove ponovo"}</button>}
    </div>
    {err && <div className="text-xs text-[var(--color-err)] mb-2">{err}</div>}
    <ul className="space-y-2">{d.products.map((p: any, i: number) => {
      const links = p.links || [];
      const shown = links.length ? worst(links.filter((l: any) => l.role === "glavni" || l.in_text)
        .map((l: any) => lower(l.status, rating(p, l)?.dusan))) || p.status : lower(p.status, rating(p)?.dusan);
      const noLink = rating(p);
      return <li key={i} className="border-t border-[var(--color-line)] pt-2 first:border-0 first:pt-0">
        <div className="flex flex-wrap items-center gap-2"><LinkBadge s={shown} />
          <span><b>{p.brand}</b> {p.name}{p.variant ? ` · ${p.variant}` : ""}{p.price ? ` · ${p.price}` : ""}{p.shop ? ` · ${p.shop}` : ""}</span>
          {p.url && <a href={p.url} target="_blank" rel="noreferrer noopener" className="underline">link</a>}
          {p.shop_url && <a href={p.shop_url} target="_blank" rel="noreferrer noopener" className="underline">prodavnica</a>}</div>
        {links.map((l: any, n: number) => { const r = rating(p, l); return <div key={n} className="text-xs text-[var(--color-muted)] ml-1 mt-0.5">
          <b>{ROLE[l.role] || l.role}</b>: <LinkBadge s={lower(l.status, r?.dusan)} />
          {" "}Studio{d.checkedAt ? ` (ponovna provera ${when(d.checkedAt)})` : ""}: <LinkBadge s={l.status} /> {l.note}
          {l.removed ? " · link je uklonjen iz teksta" : ""}{l.source ? " · stranica je i izvor teksta" : ""}{l.retry ? " · pokušaj ponovo kasnije" : ""}
          {l.title ? <> · naslov stranice: „{l.title}“</> : null}
          <div>{r?.dusan ? <>{dusanWho}: <LinkBadge s={r.dusan} /> {r.dusan_note}</> : d.dusan.length ? `${dusanWho}: nije ocenio ovaj link.` : ""}</div>
        </div>; })}
        {!links.length && <div className="text-xs text-[var(--color-muted)] ml-1 mt-0.5">
          {p.no_link_reason ? `Milica: ${p.no_link_reason}` : p.unreported ? "Milica nije prijavila zašto nema linka." : p.url_removed ? "Studio je uklonio link." : ""}
          {noLink?.dusan && <div>{dusanWho}: <LinkBadge s={noLink.dusan} /> {noLink.dusan_note}</div>}</div>}
      </li>;
    })}</ul>
    {unmatched.length > 0 && <div className="mt-3 text-xs text-[var(--color-muted)]">{dusanWho}, ocene koje se ne mogu povezati ni sa jednim proverenim linkom (prikazane najviše kao „Nije provereno“):
      <ul className="list-disc ml-5 mt-1">{unmatched.map((x: any, i: number) => <li key={i}>{x.product}{x.url ? ` (${x.url})` : ""}: <LinkBadge s={x.dusan} /> {x.dusan_note}</li>)}</ul></div>}
    {d.checkedAt && <div className="mt-2 text-xs text-[var(--color-muted)]">Ponovo provereno: {when(d.checkedAt)}. Tekst i verzija članka nisu menjani; osveženi su samo rezultati provere.{d.dusanOlder ? " Dušanove ocene su sa ranije kontrole i ne odnose se na nove rezultate." : ""}</div>}
    {d.notes.length > 0 && <div className="mt-3 text-xs text-[var(--color-muted)]">{d.checkedAt ? "Napomene ponovne provere:" : "Napomene provere linkova:"}
      <ul className="list-disc ml-5 mt-1">{d.notes.map((n: string, i: number) => <li key={i}>{n}</li>)}</ul></div>}
    <div className="mt-2 text-xs text-[var(--color-muted)]">Statusi su samo upozorenje za tvoj pregled; nikad ne pokreću plaćenu doradu. Uz svaki link prikazuje se niži od Studijevog i Dušanovog statusa.</div>
  </div>;
}

export function Citations({ art, v }: { art: any; v: any }) {
  const { citations } = linkData(art, v);
  if (!citations.length) return <>—</>;
  return <ul className="space-y-2">{citations.map((c: any, i: number) => <li key={i}>
    <span className="badge mr-1">pasus {c.paragraph}</span><a href={c.url} target="_blank" rel="noreferrer noopener" className="underline">{c.domain}</a>
    {c.check && !c.check.warning && !["ok", "too_large"].includes(c.check.kind) && <span className="badge ml-1">{c.check.note}</span>}
    {c.check?.warning && <span className="badge badge-err ml-1" title="Citat ostaje u tekstu; odluka je tvoja.">{c.check.note}{c.check.code ? ` (${c.check.code})` : ""}</span>}
    {c.removed_repeat ? <span className="badge ml-1" title="Ponavljao je link koji već postoji u ovom pasusu, pa je uklonjen iz teksta. Zapis izvora ostaje ovde.">uklonjen iz teksta (ponavljao link)</span>
      : c.removed_display ? <span className="badge ml-1" title="Domen u zagradi ne ide pred čitaoce. Zapis izvora ostaje ovde, za Dušana i Ninu.">samo u evidenciji</span>
      : c.maybe_redundant && <span className="badge badge-gold ml-1" title="Ista stranica je već linkovana u ovom pasusu. Samo predlog: tekst se ne menja sam.">moguće suvišan</span>}
    <div className="text-xs text-[var(--color-muted)]">„{c.sentence}“</div></li>)}
    <li className="text-xs text-[var(--color-muted)]">Citate je ubacila pretraga interneta. Domene u zagradama Studio uklanja iz vidljivog teksta, a izvor, rečenica i provera ostaju ovde; na portal ova lista ne ide.</li></ul>;
}
