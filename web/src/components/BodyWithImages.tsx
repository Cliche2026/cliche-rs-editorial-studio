import type { ReactNode } from "react";

/** The article body as it will appear on the site: text with the photos placed between sections
 *  (placement is computed on the server, the same rule WordPress publishing uses). Third-party photos are
 *  clearly marked with their source so the owner sees them before approving. */
export type Part = { md?: string; asset?: any };

function host(u?: string) { try { return u ? new URL(u).hostname.replace(/^www\./, "") : ""; } catch { return ""; } }

/** Owner 2026-12-21 / 2026-12-22: the portal cover made from original photos (an editorial photo, or a P1/P2/P3
 *  composition of the products) — every part with its source, rights and exactly what was done to it. Unconfirmed
 *  rights are never shown as cleared. */
function done(pr: any): string {
  if (!pr || pr.manual) return "";   // a finished cover she set: her own note on the processing is shown above
  const x = [`${pr.original_size?.join("×")} → ${pr.placed_size?.join("×")} px`];
  if (pr.background_removed) x.push("izdvojen iz pozadine");
  if (pr.shadow) x.push(pr.reflection ? "senka i odraz" : "senka");
  if (pr.margin_trimmed) x.push("skraćen prazan rub");
  if (pr.cropped) x.push("ambijent skraćen");
  return x.join(", ");
}

export function CompositionParts({ c }: { c: any }) {
  if (!c?.parts?.length) return null;
  return <div className="mt-2 text-xs rounded-lg border border-[var(--color-line)] bg-white px-3 py-2">
    <div className="flex flex-wrap items-center gap-1.5 mb-1">
      <b>{c.style_label ? `Naslovna: ${c.style_label}` : `Kompozicija od ${c.parts.length} originalnih fotografija (${c.layout})`}</b>
      {c.trial && <span className="badge">probna</span>}
      {/* owner's review of PR 37: never green from the library — a source's record is not a permission for this photo */}
      <span className="badge badge-gold">dozvole nisu potvrđene · nije odobreno za objavu</span></div>
    {c.style_why && <p className="text-[var(--color-muted)] mb-1">Zašto ovaj stil: {c.style_why}.</p>}
    <p className="text-[var(--color-muted)] mb-1">{c.processing_note || "Svaka fotografija je samo smanjena i postavljena na pozadinu palete: bez isecanja, uvećanja, retuša, AI-ja i uklanjanja pozadine."}</p>
    <ol className="list-decimal ml-4 space-y-0.5">{c.parts.map((p: any, i: number) => <li key={i}>
      <b>{p.product}</b> · {p.publisher || p.host}
      {p.page_url && <> · <a className="underline" href={p.page_url} target="_blank" rel="noreferrer noopener">izvor: {host(p.page_url)}</a></>}
      {" · "}<span className="text-[#8A6516]">dozvola: {p.rights?.label || "nije potvrđena"}</span>
      {p.rights?.source_label && <span className="text-[var(--color-muted)]"> · biblioteka (samo podatak o izvoru): {p.rights.source_label}</span>}
      {p.processing && <span className="text-[var(--color-muted)]"> · {done(p.processing)}</span>}
      {p.relevance_label && <span className="text-[var(--color-muted)]"> · {p.relevance === "relevantan" ? "relevantan kandidat" : "potencijalni kandidat"}</span>}
    </li>)}</ol>
    {c.rights_note && <p className="mt-1">{c.rights_note}</p>}
  </div>;
}

export function ThirdPartyNote({ a }: { a: any }) {
  if (a?.composition) return <CompositionParts c={a.composition} />;
  if (!a?.third_party) return null;
  return <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs">
    <span className="badge badge-gold">{(a.source_page_url || "").includes("pixabay.com") ? "Pixabay (besplatna licenca)"
      : (a.source_page_url || "").includes("pexels.com") ? "Pexels (besplatna licenca)"
      : a.format === "web_embed" ? "Instagram objava brenda" : "Tuđa fotografija · prava nisu potvrđena"}</span>
    <span className="text-[var(--color-ink-2)]">{a.credit}</span>
    {a.source_page_url && <a className="underline text-[var(--color-muted)]" href={a.source_page_url} target="_blank" rel="noreferrer noopener">izvor: {host(a.source_page_url)}</a>}
  </div>;
}

export function BodyWithImages({ parts, body, md, onRemove, replace }: { parts?: Part[]; body: string; md: (text: string, key: number) => ReactNode;
  onRemove?: (assetId: string) => void; replace?: (assetId: string) => ReactNode }) {
  const list: Part[] = parts?.length ? parts : [{ md: body }];
  return <>{list.map((p, i) => p.md !== undefined ? md(p.md, i) : <figure key={i} className="my-6">
    {p.asset.format === "web_embed"
      ? <a href={p.asset.source_url} target="_blank" rel="noreferrer noopener"
          className="block rounded-lg border border-[var(--color-line)] bg-[var(--color-ivory-2)] p-4 text-sm">
          <b>Instagram objava</b> — ugrađuje se sa Instagrama na sajtu (ostaje na nalogu autora).<br />
          <span className="text-[var(--color-muted)] break-all">{p.asset.source_url}</span></a>
      : <img src={p.asset.url} alt={p.asset.alt_text} className="w-full rounded-lg border border-[var(--color-line)]" loading="lazy" />}
    {(p.asset.caption || (p.asset.third_party && p.asset.credit)) &&
      <figcaption className="text-xs text-[var(--color-muted)] mt-1.5">{[p.asset.caption, p.asset.third_party ? p.asset.credit : ""].filter(Boolean).join(" · ")}</figcaption>}
    <div className="flex flex-wrap items-center gap-2"><ThirdPartyNote a={p.asset} />
      {onRemove && <button className="btn btn-ghost btn-sm !py-0.5 mt-1.5" onClick={() => onRemove(p.asset.id)}>Ukloni sliku</button>}
      {replace && replace(p.asset.id)}</div>
  </figure>)}</>;
}
