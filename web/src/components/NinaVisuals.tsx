// Owner 2026-12-29: Nina's own check of the visuals (solved and unsolved places apart), a photo from a direct link,
// and a check whether the Instagram library is really connected on this server.
import { useEffect, useState } from "react";
import { api, post, put } from "../api";
import { ErrorBox, useAsync } from "./ui";

const KIND: Record<string, string> = { proizvod: "Originalni editorial", tvoja: "Tvoje fotografije", obrada: "Uspešno stilizovano",
  atmosfera: "Atmosfera (AI, ne prikazuje proizvod)", naslovna: "Naslovna" };

const UN: Record<string, string> = { ceka_obradu: "čeka obradu", neuspela_obrada: "neuspela obrada", nema_fotografije: "bez pronađene fotografije" };

export function VisualQc({ qc }: { qc: any }) {
  if (!qc) return null;
  const un: any[] = qc.unresolved || [], ok: any[] = qc.ok || [], ap: any[] = qc.approval || [];
  const groups = Object.keys(KIND).map(k => [k, ok.filter(o => (o.kind || "proizvod") === k)] as [string, any[]]).filter(([, l]) => l.length);
  return <div className={`text-sm mb-4 rounded-lg border px-3 py-2 ${un.length ? "border-[var(--color-err)] bg-[#FBEAEA]" : "border-[var(--color-line)]"}`}>
    <b>Ninina provera fotografija:</b> {un.length ? `NEREŠENO ${un.length}` : ap.length ? "rešeno, čeka tvoju potvrdu prava" : "sve rešeno"}
    {groups.map(([k, l]) => <span key={k}> · {KIND[k]} {l.length}</span>)}{ap.length ? ` · čeka tvoju potvrdu prava ${ap.length}` : ""}
    {un.length > 0 && <ul className="mt-1 list-disc pl-5">{un.map((u, i) => <li key={i}><b>{u.place}</b>{UN[u.kind] ? ` (${UN[u.kind]})` : ""}: {u.why}</li>)}</ul>}
    {groups.map(([k, l]) => <details key={k} className="mt-1"><summary className="cursor-pointer text-xs">{KIND[k]} ({l.length})</summary>
      <ul className="list-disc pl-5 text-xs">{l.map((u, i) => <li key={i}>{u.place}: {u.how}</li>)}</ul></details>)}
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
      (kataloška čeka Ninu editorial obradu, koju pokrećeš ti posle procene troška) i stavlja je u odeljak proizvoda.</span>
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
      setMsg(r.pending ? r.note : `${r.stylized ? "Obrađena i postavljena" : "Postavljena"}${r.placement ? ` posle „${r.placement}“` : ""}. ${r.qc || ""}`);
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

const MODELS = ["gpt-image-2.6-sunburst", "gpt-image-2.6-flare", "gpt-image-2.5-sunburst", "gpt-image-2.5-flare"];

// Owner 2026-12-29 (V12): Nina's editorial processing of real product photos (OpenAI Image Edits). Nothing is paid
// until she sees the estimate and starts it; one paid try per photo; the article's maximum and the model are hers.
export function PhotoEdits({ id, onDone }: { id: string; onDone: () => void }) {
  const a = useAsync();
  const [d, setD] = useState<any>(null), [sel, setSel] = useState<string[]>([]), [msg, setMsg] = useState("");
  const [cfg, setCfg] = useState<any>(null);
  const load = () => a.run(async () => { const r = await api(`/api/articles/${id}/photo-edits`); setD(r); setCfg(r.settings); });
  useEffect(() => { load(); }, [id]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!d || !d.items?.length) return null;
  const wait = d.items.filter((i: any) => i.state === "ceka");
  const total = wait.filter((i: any) => sel.includes(i.id)).reduce((n: number, i: any) => n + (i.est_eur || 0), 0);
  return <div className="rounded-lg border border-[var(--color-line)] p-3 mt-3 text-xs grid gap-2">
    <b className="text-sm">Obrada fotografija (Nina, OpenAI Image Edits)</b>
    <span className="text-[var(--color-muted)]">Proizvod ostaje original (maska i vraćeni pikseli originala), menja se samo okolina. Ništa se ne plaća
      dok ne potvrdiš procenu. Jedan plaćeni pokušaj po fotografiji i mestu (tekst i naslovna od iste fotografije su dva poziva), bez automatskog ponavljanja. Pogledaj svaku obrađenu fotografiju pre odobrenja. Potrošeno na ovaj tekst {d.spent_eur.toFixed(2)} €, ostalo {d.left_eur.toFixed(2)} € od maksimuma.</span>
    <ul className="grid gap-1.5">{d.items.map((i: any) => <li key={i.id} className="flex gap-2 items-center">
      {i.state === "ceka" && <input type="checkbox" checked={sel.includes(i.id)}
        onChange={e => setSel(e.target.checked ? [...sel, i.id] : sel.filter(x => x !== i.id))} />}
      {i.original_url && <img src={i.original_url} className="w-12 h-12 object-contain border rounded" alt="" />}
      {i.result_url && <img src={i.result_url} className="w-20 h-12 object-cover border rounded" alt="" />}
      <span><b>{i.product}</b>{i.target === "naslovna" ? " (naslovna)" : ""}: {i.state_label}
        {i.state === "ceka" ? ` · procena ${i.est_eur.toFixed(2)} €` : i.cost_eur != null ? ` · trošak ${i.cost_eur.toFixed(2)} €` : ""}
        {i.qc?.why?.length ? ` · ${i.qc.why.join("; ")}` : ""}{i.page_url ? <> · <a href={i.page_url} target="_blank" rel="noreferrer">izvor</a></> : null}
        {i.rights ? ` · prava: ${i.rights}` : ""}</span>
      {i.state === "ceka" && <button className="btn btn-ghost btn-sm" onClick={() => a.run(async () => { await post(`/api/articles/${id}/photo-edits/${i.id}/dismiss`); load(); })}>Odbaci</button>}
    </li>)}</ul>
    {wait.length > 0 && <div className="flex gap-2 items-center">
      <button className="btn btn-sm" disabled={a.busy || !sel.length || d.estimate_one_eur == null} onClick={() => {
        if (!confirm(`Pokrenuti obradu ${sel.length} fotografija? Procena troška: ${total.toFixed(2)} €.`)) return;
        a.run(async () => {
          const r: any = await post(`/api/articles/${id}/photo-edits/run`, { ids: sel, confirm_eur: total });
          setMsg(`Obrađeno ${r.done.length}, nije prošlo ${r.failed.length}${r.failed.length ? ` (${r.failed.map((f: any) => `${f.product}: ${f.why}`).join("; ")})` : ""}${(r.dropped || []).length ? `. Bez troška izostavljeno ${r.dropped.length} (${r.dropped.map((f: any) => `${f.product}: ${f.why}`).join("; ")})` : ""}${(r.skipped || []).length ? `. Preskočeno ${r.skipped.length} (maksimum ili već u obradi)` : ""}. Trošak ${r.cost_eur.toFixed(2)} €.`);
          setSel([]); load(); onDone();
        });
      }}>{a.busy ? "…" : `Obradi izabrane (procena ${total.toFixed(2)} €)`}</button>
      {d.estimate_one_eur == null && <span className="text-[var(--color-err)]">Unesi cenu modela u Budžet → Cene modela.</span>}</div>}
    {cfg && <details><summary className="cursor-pointer">Podešavanja obrade</summary><div className="flex flex-wrap gap-2 mt-1 items-center">
      <select className="input text-xs" value={cfg.model} onChange={e => setCfg({ ...cfg, model: e.target.value })}>{MODELS.map(m => <option key={m}>{m}</option>)}</select>
      <select className="input text-xs" value={cfg.quality} onChange={e => setCfg({ ...cfg, quality: e.target.value })}>{["low", "medium", "high"].map(q => <option key={q}>{q}</option>)}</select>
      <label>Maksimum po članku (€) <input className="input text-xs w-20" type="number" step="0.05" min="0" value={cfg.article_max_eur}
        onChange={e => setCfg({ ...cfg, article_max_eur: Number(e.target.value) })} /></label>
      <label className="flex gap-1 items-center"><input type="checkbox" checked={!!cfg.auto} onChange={e => setCfg({ ...cfg, auto: e.target.checked })} />
        Nina obrađuje sama (u okviru maksimuma)</label>
      <button className="btn btn-ghost btn-sm" onClick={() => a.run(async () => { await put("/api/settings/photo_edit", { value: cfg }); load(); })}>Sačuvaj</button></div></details>}
    {msg && <div className="text-[var(--color-ok)]">{msg}</div>}
    <ErrorBox error={a.error} /></div>;
}
