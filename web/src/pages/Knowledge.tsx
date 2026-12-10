import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post, put } from "../api";
import { useT } from "../i18n";
import { can, useUser } from "../auth";
import { Card, Empty, ErrorBox, Loading, Modal, Page, dt, useAsync } from "../components/ui";

const KINDS: Record<string, string> = { style_guide: "Stilski vodič", brand: "Brend", category_guide: "Vodič za kategoriju", example: "Primer teksta", policy: "Pravila", guideline: "Smernica", url: "Link", other: "Ostalo" };
const AGENTS = ["editor_in_chief", "trend_intelligence", "content_writer", "horoscope", "quality_control", "designer", "social_media", "growth_analytics"];

export default function Knowledge() {
  const t = useT(); const u = useUser(); const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["kb"], queryFn: () => api("/api/kb") });
  const { data: cats } = useQuery({ queryKey: ["categories"], queryFn: () => api("/api/categories") });
  const [open, setOpen] = useState<string | "new" | null>(null);
  const [q, setQ] = useState(""); const [hits, setHits] = useState<any[] | null>(null);
  if (isLoading) return <Loading />;
  return (
    <Page kicker="Zajedničko znanje svih agenata" title={t("kb")} actions={can(u, "kb") && <>
      <label className="btn btn-ghost btn-sm cursor-pointer">Uvezi .md / .txt<input type="file" accept=".md,.txt,text/*" className="hidden" onChange={async e => {
        const f = e.target.files?.[0]; if (!f) return; const fd = new FormData(); fd.append("file", f); await api("/api/kb/upload", { method: "POST", form: fd }); qc.invalidateQueries({ queryKey: ["kb"] }); }} /></label>
      <button className="btn btn-primary btn-sm" onClick={() => setOpen("new")}>Novi dokument</button></>}>
      <Card className="mb-5"><div className="flex gap-2"><input className="input" placeholder="Probaj pretragu kao agent (npr. „ton horoskopa“)" value={q} onChange={e => setQ(e.target.value)} />
        <button className="btn btn-ghost" onClick={async () => setHits(await api(`/api/kb-search?q=${encodeURIComponent(q)}`))}>Traži</button></div>
        {hits && <div className="mt-3 space-y-2">{hits.length === 0 ? <Empty /> : hits.map(h => <div key={h.id} className="text-sm border-t border-[var(--color-line)] pt-2"><b>{h.title}</b> <span className="text-xs text-[var(--color-muted)]">({Number(h.score).toFixed(2)})</span><p className="text-[var(--color-ink-2)] line-clamp-2">{h.text}</p></div>)}</div>}</Card>
      {!data.length ? <Empty>Baza znanja je prazna. Dodaj stilski vodič, primere dobrih tekstova i pravila; agenti ih koriste pri svakom zadatku.</Empty> :
        <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-3">{data.map((d: any) => <button key={d.id} onClick={() => setOpen(d.id)} className={`card p-4 text-left hover:border-[var(--color-ink)] ${d.active ? "" : "opacity-50"}`}>
          <div className="kicker !text-[10px]">{KINDS[d.kind] || d.kind} {d.category && `· ${d.category}`}</div><div className="serif text-xl">{d.title}</div>
          <div className="text-xs text-[var(--color-muted)] mt-1">v{d.version_no} · {d.chars} znakova · {d.agent_keys.length ? d.agent_keys.join(", ") : "svi agenti"} · {dt(d.updated_at)}</div></button>)}</div>}
      {open && <DocModal id={open} cats={cats || []} onClose={() => { setOpen(null); qc.invalidateQueries({ queryKey: ["kb"] }); }} />}
    </Page>
  );
}

function DocModal({ id, cats, onClose }: { id: string; cats: any[]; onClose: () => void }) {
  const u = useUser(); const x = useAsync(); const isNew = id === "new";
  const { data } = useQuery({ queryKey: ["kbdoc", id], queryFn: () => api(`/api/kb/${id}`), enabled: !isNew });
  const [f, setF] = useState<any>(null);
  const d = f || (isNew ? { title: "", body: "", kind: "guideline", agent_keys: [], category_id: null, active: true } : data && { ...data });
  if (!d) return null;
  const save = () => x.run(async () => {
    if (isNew) await post("/api/kb", d); else await put(`/api/kb/${id}`, { body: d.body, title: d.title, kind: d.kind, agent_keys: d.agent_keys, active: d.active, category_id: d.category_id, change_note: d.change_note || "" });
    onClose(); });
  return <Modal open onClose={onClose} title={isNew ? "Novi dokument" : d.title} wide>
    <div className="grid gap-3">
      <input className="input" placeholder="Naslov" value={d.title} onChange={e => setF({ ...d, title: e.target.value })} />
      <div className="grid md:grid-cols-3 gap-2">
        <select className="input" value={d.kind} onChange={e => setF({ ...d, kind: e.target.value })}>{Object.entries(KINDS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
        <select className="input" value={d.category_id || ""} onChange={e => setF({ ...d, category_id: e.target.value || null })}><option value="">Sve kategorije</option>{cats.map(c => <option key={c.id} value={c.id}>{c.name_sr}</option>)}</select>
        {!isNew && <label className="text-sm flex items-center gap-2"><input type="checkbox" checked={d.active} onChange={e => setF({ ...d, active: e.target.checked })} /> aktivan</label>}
      </div>
      <div className="flex flex-wrap gap-1"><span className="label w-full">Koji agenti koriste dokument (prazno = svi)</span>{AGENTS.map(a => <button key={a} className={`badge ${d.agent_keys.includes(a) ? "badge-gold" : ""}`} onClick={() => setF({ ...d, agent_keys: d.agent_keys.includes(a) ? d.agent_keys.filter((y: string) => y !== a) : [...d.agent_keys, a] })}>{a}</button>)}</div>
      <textarea className="input font-mono text-sm" rows={16} value={d.body || ""} onChange={e => setF({ ...d, body: e.target.value })} />
      {!isNew && <input className="input" placeholder="Napomena o izmeni" value={d.change_note || ""} onChange={e => setF({ ...d, change_note: e.target.value })} />}
      <ErrorBox error={x.error} />
      {can(u, "kb") && <div className="flex justify-end gap-2"><button className="btn btn-ghost" onClick={onClose}>Otkaži</button><button className="btn btn-primary" disabled={x.busy || !d.title} onClick={save}>Sačuvaj</button></div>}
      {!isNew && data?.versions && <div><div className="label mt-2">Verzije</div>{data.versions.map((v: any) => <div key={v.id} className="flex justify-between text-sm py-1 border-t border-[var(--color-line)]">
        <span>v{v.version_no} · {v.change_note} · {v.author || "sistem"} · {dt(v.created_at)}</span>
        {can(u, "kb") && v.version_no !== data.versions[0].version_no && <button className="btn btn-ghost btn-sm" onClick={() => x.run(async () => { await post(`/api/kb/${id}/restore`, { version_id: v.id }); onClose(); })}>Vrati</button>}</div>)}</div>}
    </div>
  </Modal>;
}
