// Owner 2026-12-25: „Osveži društvene mreže“ makes new posts for a text that is already on the site. The text, its address
// and date never change; the new posts wait for her approval.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post } from "../api";
import { Card, ErrorBox, Modal, dt, eur, useAsync } from "./ui";
import { SocialPhotos } from "./SocialPhotos";

type Text = { article_id?: string; wp_post_id?: number };
const STATUS: Record<string, [string, string]> = {
  na_cekanju: ["badge-gold", "Čeka na red"], u_toku: ["badge-gold", "U izradi"], gotovo: ["badge-ok", "Spremno"], neuspelo: ["badge-err", "Nije uspelo"],
};
const query = (t: Text) => t.article_id ? `article_id=${t.article_id}` : `wp_post_id=${t.wp_post_id}`;

export function RefreshButton({ text, className = "" }: { text: Text; className?: string }) {
  const [open, setOpen] = useState(false);
  return <><button className={`btn btn-primary btn-sm justify-center ${className}`} onClick={() => setOpen(true)}>Osveži društvene mreže</button>
    {open && <RefreshModal text={text} onClose={() => setOpen(false)} />}</>;
}

function RefreshModal({ text, onClose }: { text: Text; onClose: () => void }) {
  const a = useAsync(); const qc = useQueryClient();
  const [comment, setComment] = useState("");
  const { data, error } = useQuery({ queryKey: ["refresh-estimate", query(text)], queryFn: () => api(`/api/social-refresh/estimate?${query(text)}`), retry: false });
  const busy = ["na_cekanju", "u_toku"].includes(data?.last?.status);
  return <Modal open onClose={onClose} title="Osveži društvene mreže">
    <div className="grid gap-3 text-sm">
      {data && <p><b>{data.title}</b><span className="block text-xs text-[var(--color-muted)]">{data.url}{data.published_at && ` · objavljeno ${dt(data.published_at)}`}</span></p>}
      <p>Teodora piše nove objave, a Nina pravi vizuale od dozvoljenih fotografija iz članka. Članak, adresa i datum na sajtu ostaju isti. Ranije objavljene objave se ne diraju.</p>
      <textarea className="input" rows={2} value={comment} onChange={e => setComment(e.target.value)} placeholder="Želja za nove objave (nije obavezna)" />
      {data && <p className="text-xs text-[var(--color-muted)]">{data.parts.map((p: any) => `${p.label} oko ${eur(p.usual_eur, 2)}`).join(" · ")}. Do kraja meseca preostalo: {eur(data.remaining_eur, 2)}.
        {!data.price_known && " Cena jednog modela nije uneta u Budžet, pa je procena nepotpuna."} Ništa se ne objavljuje bez tvog odobrenja.</p>}
      {busy && <p className="text-[var(--color-warn)]">Osvežavanje za ovaj tekst je već u toku.</p>}
      <ErrorBox error={a.error || (error ? String((error as any).message || error) : null)} />
      <div className="flex gap-2 justify-end"><button className="btn btn-ghost" onClick={onClose}>Odustani</button>
        <button className="btn btn-primary" disabled={a.busy || !data || busy} onClick={() => a.run(async () => {
          await post("/api/social-refresh", { ...text, comment }); qc.invalidateQueries(); onClose(); })}>
          {a.busy ? "…" : `Pokreni${data ? ` (najviše oko ${eur(data.max_eur, 2)})` : ""}`}</button></div>
    </div>
  </Modal>;
}

/** On the Social page: older texts from the site and what was refreshed lately. */
export function RefreshPanel({ canStart }: { canStart: boolean }) {
  const [q, setQ] = useState(""); const [asked, setAsked] = useState<string | null>(null);
  const { data: list } = useQuery({ queryKey: ["social-refresh"], queryFn: () => api("/api/social-refresh"), refetchInterval: 30000 });
  const { data: found, isFetching } = useQuery({ queryKey: ["refresh-archive", asked], enabled: asked !== null,
    queryFn: () => api(`/api/social-refresh/archive?q=${encodeURIComponent(asked || "")}`) });
  return <div className="grid lg:grid-cols-2 gap-4 mb-6">
    {canStart && <Card title="Stariji tekstovi sa sajta">
      <p className="text-xs text-[var(--color-muted)] mb-2">Nove objave za tekst koji je već na cliche.rs, bez ponovnog objavljivanja.</p>
      <form className="flex gap-2" onSubmit={e => { e.preventDefault(); setAsked(q); }}>
        <input className="input" value={q} onChange={e => setQ(e.target.value)} placeholder="Reč iz naslova" /><button className="btn btn-ghost btn-sm">Traži</button></form>
      {isFetching && <p className="text-xs mt-2">Tražim…</p>}
      {found && !isFetching && !found.length && <p className="text-xs mt-2">Nema takvog teksta u arhivi.</p>}
      <ul className="mt-2 max-h-80 overflow-y-auto">{(found || []).map((x: any) => <li key={x.wp_post_id} className="flex gap-3 items-center py-2 border-t border-[var(--color-line)] text-sm">
        <span className="flex-1 min-w-0"><a href={x.url} target="_blank" rel="noreferrer" className="underline">{x.title}</a>
          <span className="block text-xs text-[var(--color-muted)]">{x.published_at && dt(x.published_at)}{x.status && ` · ${STATUS[x.status]?.[1]}`}</span></span>
        <RefreshButton text={{ wp_post_id: x.wp_post_id }} /></li>)}</ul>
    </Card>}
    {!!list?.length && <Card title="Osvežavanja">
      <ul className="max-h-[26rem] overflow-y-auto">{list.map((r: any) => <RefreshRow key={r.id} r={r} />)}</ul></Card>}
  </div>;
}

export function RefreshRow({ r }: { r: any }) {
  const [open, setOpen] = useState(false);
  return <li className="py-2 border-t border-[var(--color-line)] first:border-0 text-sm">
    <div className="flex flex-wrap gap-2 items-center"><span className={`badge ${STATUS[r.status]?.[0] || ""}`}>{STATUS[r.status]?.[1] || r.status}</span>
      <a href={r.url} target="_blank" rel="noreferrer" className="underline flex-1 min-w-0">{r.title}</a></div>
    {r.topicality && <p className={`text-xs mt-1 ${r.topicality.startsWith("Tema je i dalje") ? "text-[var(--color-muted)]" : "text-[var(--color-warn)]"}`}>{r.topicality}</p>}
    {r.error && r.status !== "gotovo" && <p className="text-xs mt-1 text-[var(--color-err)]">{r.error}</p>}
    {r.note && <p className="text-xs mt-1 text-[var(--color-warn)]">{r.note}</p>}
    {r.extras?.reel_concept && <p className="text-xs mt-1"><b>Ideja za Reel:</b> {r.extras.reel_concept}</p>}
    {r.status === "gotovo" && <div className="flex gap-2 mt-2"><button className="btn btn-ghost btn-sm" onClick={() => setOpen(true)}>Fotografije za mreže</button>
      {r.reel_cover_url && <a href={r.reel_cover_url} download className="btn btn-ghost btn-sm">Naslovna za Reel</a>}</div>}
    {open && <Modal open onClose={() => setOpen(false)} title="Fotografije za mreže" wide><SocialPhotos text={{ refresh_id: r.id }} canRebuild={r.waiting > 0 || !!r.note} /></Modal>}
  </li>;
}
