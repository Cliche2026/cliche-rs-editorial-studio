// Owner 2026-12-25: whether a photo may go on a network is decided per photo, network and processing. Here she sees every
// photo of the text, records a permission she really has, and makes the pictures of the waiting posts again for free.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post } from "../api";
import { can, useUser } from "../auth";
import { ErrorBox, Loading, useAsync } from "./ui";

type Text = { article_id?: string; refresh_id?: string };
const NETS: [string, string][] = [["instagram", "Instagram"], ["facebook", "Facebook"], ["tiktok", "TikTok"]];

export function SocialPhotos({ text, canRebuild }: { text: Text; canRebuild: boolean }) {
  const a = useAsync(); const qc = useQueryClient(); const u = useUser();
  const [done, setDone] = useState(false);
  const q = text.article_id ? `article_id=${text.article_id}` : `refresh_id=${text.refresh_id}`;
  const { data, isLoading } = useQuery({ queryKey: ["social-photos", q], queryFn: () => api(`/api/social-photos?${q}`) });
  if (isLoading) return <Loading />;
  return <div className="text-sm">
    <p className="text-xs text-[var(--color-muted)] mb-3">Dozvola za sajt nije dozvola za mreže. Upiši je samo ako je stvarno imaš.</p>
    {!data?.length && <p>Tekst nema sačuvanih fotografija.</p>}
    <div className="grid sm:grid-cols-2 gap-3">{(data || []).map((x: any) => <Photo key={x.hash} x={x} text={text} onDone={() => { setDone(false); qc.invalidateQueries(); }} />)}</div>
    <ErrorBox error={a.error} />
    {canRebuild && can(u, "edit_content") && <div className="mt-3 flex flex-wrap gap-2 items-center">
      <button className="btn btn-primary btn-sm" disabled={a.busy} onClick={() => a.run(async () => { await post("/api/social-photos/rebuild", text); setDone(true); qc.invalidateQueries(); })}>
        {a.busy ? "Pravim slike…" : "Napravi slike objava ponovo"}</button>
      <span className="text-xs text-[var(--color-muted)]">{done ? "Gotovo. Nove slike su na objavama koje čekaju odobrenje." : "Besplatno. Tekstovi objava ostaju isti."}</span></div>}
  </div>;
}

function Photo({ x, text, onDone }: { x: any; text: Text; onDone: () => void }) {
  const a = useAsync(); const u = useUser();
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ platforms: ["instagram", "facebook", "tiktok"], evidence: "", edit_allowed: false, canva_allowed: false, valid_until: "" });
  const free = x.kind === "own" || x.kind === "stock";
  const flip = (p: string) => setF({ ...f, platforms: f.platforms.includes(p) ? f.platforms.filter(y => y !== p) : [...f.platforms, p] });
  return <div className="rounded-lg border border-[var(--color-line)] overflow-hidden">
    <img src={x.url} alt={x.label} className="w-full aspect-[16/9] object-cover" />
    <div className="p-3">
      <b>{x.label || x.where}</b><span className="block text-xs text-[var(--color-muted)]">{x.where}{x.credit && ` · ${x.credit}`}
        {x.page_url && <> · <a className="underline" href={x.page_url} target="_blank" rel="noreferrer noopener">izvor</a></>}</span>
      {free ? <span className="badge badge-ok mt-2">Sme na sve mreže</span> : <div className="mt-2 grid gap-1">{NETS.map(([k, name]) => {
        const n = x.networks[k];
        return <div key={k} className="flex flex-wrap gap-2 items-center text-xs"><span className={`badge ${n.allowed ? "badge-ok" : "badge-gold"}`}>{name}: {n.allowed ? "sme"
          : n.expired ? "dozvola je istekla" : n.permission ? "nema dozvole za obradu" : "nema dozvole"}</span>
          {n.permission && <><span className="text-[var(--color-muted)]">{n.permission.evidence}{n.permission.valid_until && `, do ${n.permission.valid_until}`}{!n.permission.canva_allowed && ", bez Canve"}</span>
            {can(u, "approve") && <button className="underline" disabled={a.busy} onClick={() => confirm("Povući dozvolu? Neobjavljene objave sa ovom fotografijom na toj mreži se povlače.")
              && a.run(async () => { await post(`/api/social-photos/permission/${n.permission.id}/revoke`, {}); onDone(); })}>povuci</button>}</>}</div>; })}
        {can(u, "approve") && !open && <button className="btn btn-ghost btn-sm mt-1 justify-self-start" onClick={() => setOpen(true)}>Upiši dozvolu</button>}</div>}
      {open && <div className="mt-3 grid gap-2 text-xs">
        <div className="flex gap-3">{NETS.map(([k, name]) => <label key={k} className="flex gap-1 items-center"><input type="checkbox" checked={f.platforms.includes(k)} onChange={() => flip(k)} />{name}</label>)}</div>
        <input className="input" value={f.evidence} onChange={e => setF({ ...f, evidence: e.target.value })} placeholder="Ko je i kako dao dozvolu (mejl PR-a, ugovor, moja fotografija)" />
        <label className="flex gap-2 items-start"><input type="checkbox" checked={f.edit_allowed} onChange={e => setF({ ...f, edit_allowed: e.target.checked, canva_allowed: e.target.checked && f.canva_allowed })} />
          <span>Dozvola pokriva i obradu: kadriranje, naslov i logo preko fotografije. Bez toga ne može u šablon.</span></label>
        <label className="flex gap-2 items-start"><input type="checkbox" disabled={!f.edit_allowed} checked={f.canva_allowed} onChange={e => setF({ ...f, canva_allowed: e.target.checked })} />
          <span>Sme da se pošalje Canvi. Bez toga sliku pravi Studio sam.</span></label>
        <label>Važi do (prazno: bez roka)<input type="date" className="input" value={f.valid_until} onChange={e => setF({ ...f, valid_until: e.target.value })} /></label>
        <div className="flex gap-2"><button className="btn btn-primary btn-sm" disabled={a.busy || f.evidence.trim().length < 5 || !f.platforms.length} onClick={() => a.run(async () => {
          await post("/api/social-photos/permission", { ...text, ...f, photo: x.hash, valid_until: f.valid_until || null }); setOpen(false); onDone(); })}>Potvrđujem dozvolu</button>
          <button className="btn btn-ghost btn-sm" onClick={() => setOpen(false)}>Odustani</button></div></div>}
      <ErrorBox error={a.error} />
    </div>
  </div>;
}
