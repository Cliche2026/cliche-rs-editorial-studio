// Owner 2026-12-29: Nina's own check of the visuals (solved and unsolved places apart), a photo from a direct link,
// and a check whether the Instagram library is really connected on this server.
import { useState } from "react";
import { api, post } from "../api";
import { ErrorBox, useAsync } from "./ui";

export function VisualQc({ qc }: { qc: any }) {
  if (!qc) return null;
  const un: any[] = qc.unresolved || [], ok: any[] = qc.ok || [], ap: any[] = qc.approval || [];
  return <div className={`text-sm mb-4 rounded-lg border px-3 py-2 ${un.length ? "border-[var(--color-err)] bg-[#FBEAEA]" : "border-[var(--color-line)]"}`}>
    <b>Ninina provera fotografija:</b> {un.length ? `NEREŠENO ${un.length}` : "sve rešeno"} · u redu {ok.length}{ap.length ? ` · čeka tvoju potvrdu prava ${ap.length}` : ""}
    {un.length > 0 && <ul className="mt-1 list-disc pl-5">{un.map((u, i) => <li key={i}><b>{u.place}</b>: {u.why}</li>)}</ul>}
    {ok.length > 0 && <details className="mt-1"><summary className="cursor-pointer text-xs">Rešeno ({ok.length})</summary>
      <ul className="list-disc pl-5 text-xs">{ok.map((u, i) => <li key={i}>{u.place}: {u.how}</li>)}</ul></details>}
    {ap.length > 0 && <div className="text-xs mt-1">Pri odobravanju: {ap.map(x => `${x.place} (${x.what})`).join("; ")}</div>}
  </div>;
}

export function PhotoFromLink({ id, products, heads, onDone }: { id: string; products: any[]; heads: string[]; onDone: () => void }) {
  const a = useAsync();
  const [open, setOpen] = useState(false);
  const [img, setImg] = useState(""), [page, setPage] = useState(""), [prod, setProd] = useState(""), [where, setWhere] = useState("");
  const [sure, setSure] = useState(false), [msg, setMsg] = useState("");
  if (!open) return <button className="btn btn-ghost btn-sm" onClick={() => setOpen(true)}>Dodaj fotografiju sa linka</button>;
  return <div className="rounded-lg border border-[var(--color-line)] p-2 grid gap-1.5 text-xs w-full mt-2">
    <b>Fotografija sa direktnog linka</b>
    <span className="text-[var(--color-muted)]">Nina je preuzima (bez zaobilaženja zaštite sajta), beleži izvor, proverava proizvod i izgled
      (kataloška se stilizuje kad izvor to dozvoljava) i stavlja je u odeljak proizvoda. Bez AI troška.</span>
    <input className="input text-xs" value={img} onChange={e => setImg(e.target.value)} placeholder="https://… adresa fotografije (obavezno)" />
    <input className="input text-xs" value={page} onChange={e => setPage(e.target.value)} placeholder="https://… stranica proizvoda na kojoj je fotografija (izvor)" />
    <select className="input text-xs" value={prod} onChange={e => setProd(e.target.value)}>
      <option value="">Proizvod (ako fotografija prikazuje proizvod iz teksta)</option>
      {products.map((p: any) => { const l = `${p.brand || ""} ${p.name || ""}`.trim(); return <option key={l} value={l}>{l}</option>; })}</select>
    <select className="input text-xs" value={where} onChange={e => setWhere(e.target.value)}>
      <option value="">Odeljak proizvoda (automatski)</option>{heads.map(hd => <option key={hd} value={hd}>Na kraju odeljka: {hd}</option>)}</select>
    <label className="flex gap-1.5 items-center"><input type="checkbox" checked={sure} onChange={e => setSure(e.target.checked)} /> Potvrđujem da je na fotografiji baš taj proizvod (kad link to ne kaže)</label>
    <div className="flex gap-2"><button className="btn btn-ghost btn-sm" disabled={a.busy || !img.trim()} onClick={() => a.run(async () => {
      const r: any = await post(`/api/articles/${id}/inline-photos/from-url`, { image_url: img.trim(), page_url: page.trim(), product: prod, placement: where, confirm_identity: sure });
      setMsg(`${r.stylized ? "Stilizovana i postavljena" : "Postavljena"}${r.placement ? ` posle „${r.placement}“` : ""}. ${r.qc || ""}`);
      setImg(""); setPage(""); onDone();
    })}>{a.busy ? "…" : "Dodaj u tekst"}</button>
      <button className="btn btn-ghost btn-sm" onClick={() => setOpen(false)}>Zatvori</button></div>
    {msg && <div className="text-[var(--color-ok)]">{msg}</div>}
    <ErrorBox error={a.error} /></div>;
}

export function InstagramStatus() {
  const a = useAsync();
  const [r, setR] = useState<any>(null);
  return <div className="text-xs mt-2">
    <button className="btn btn-ghost btn-sm" disabled={a.busy} onClick={() => a.run(async () => setR(await api("/api/media-library/status")))}>
      {a.busy ? "…" : "Proveri Instagram vezu"}</button>
    {r && (r.ok ? <span className="ml-2 text-[var(--color-ok)]">Radi: nalog @{r.account}; u biblioteci {r.library?.posts ?? 0} objava, pretraženo {r.library?.accounts_searched ?? 0} naloga.</span>
      : <ul className="mt-1 list-disc pl-5 text-[var(--color-err)]">{(r.steps || []).map((s: string, i: number) => <li key={i}>{s}</li>)}
        {r.detail && <li className="text-[var(--color-muted)]">Instagram: {r.detail}</li>}</ul>)}
    <ErrorBox error={a.error} /></div>;
}
