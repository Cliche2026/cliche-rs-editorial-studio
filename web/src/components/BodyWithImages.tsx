import type { ReactNode } from "react";

/** The article body as it will appear on the site: text with the photos placed between sections
 *  (placement is computed on the server, the same rule WordPress publishing uses). Third-party photos are
 *  clearly marked with their source so the owner sees them before approving. */
export type Part = { md?: string; asset?: any };

function host(u?: string) { try { return u ? new URL(u).hostname.replace(/^www\./, "") : ""; } catch { return ""; } }

export function ThirdPartyNote({ a }: { a: any }) {
  if (!a?.third_party) return null;
  return <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs">
    <span className="badge badge-gold">{(a.source_page_url || "").includes("pixabay.com") ? "Pixabay (besplatna licenca)"
      : (a.source_page_url || "").includes("pexels.com") ? "Pexels (besplatna licenca)"
      : a.format === "web_embed" ? "Instagram objava brenda" : "Tuđa fotografija · prava nisu potvrđena"}</span>
    <span className="text-[var(--color-ink-2)]">{a.credit}</span>
    {a.source_page_url && <a className="underline text-[var(--color-muted)]" href={a.source_page_url} target="_blank" rel="noreferrer noopener">izvor: {host(a.source_page_url)}</a>}
  </div>;
}

export function BodyWithImages({ parts, body, md, onRemove }: { parts?: Part[]; body: string; md: (text: string, key: number) => ReactNode;
  onRemove?: (assetId: string) => void }) {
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
      {onRemove && <button className="btn btn-ghost btn-sm !py-0.5 mt-1.5" onClick={() => onRemove(p.asset.id)}>Ukloni sliku</button>}</div>
  </figure>)}</>;
}
