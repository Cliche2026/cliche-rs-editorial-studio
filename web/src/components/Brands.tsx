import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, patch, post } from "../api";
import { can, useUser } from "../auth";
import { Card, Empty, ErrorBox, Loading, Modal, dt, useAsync } from "./ui";

// review 18.12. (2nd round), point 6: a pause longer than a date can hold has no end; long pauses show the year
const until = (s?: string | null) => !s ? "—" : new Date(s).getUTCFullYear() >= 9999 ? "bez roka (dok sajt ne dozvoli)"
  : new Date(s).toLocaleString("sr-Latn-RS", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });

// PR 35 (owner 2026-12-18): Vizuali → Brendovi. The library of brands, their sources, product pages and history.
// Trust (is the source official?), availability (does it answer now?), success (did photos come from it?) and
// rights (may we use them?) are four separate things and are shown separately.

const TRUST_BADGE: Record<string, string> = { potvrdjen: "badge-ok", verovatan: "badge-gold", otkriven: "", odbijen: "badge-err" };
const KINDS: [string, string][] = [["zvanicni", "zvanični sajt brenda"], ["regionalni", "regionalni sajt brenda"], ["medjunarodni", "međunarodni sajt brenda"],
  ["press", "press centar"], ["media_biblioteka", "medijska biblioteka"], ["prodavac", "prodavac"], ["distributer", "distributer"], ["nepoznat", "nepoznato"]];
const RIGHTS: [string, string][] = [["nepoznato", "nepoznato"], ["u_proveri", "u proveri"], ["potvrdjeno", "potvrđeno"], ["odbijeno", "odbijeno"]];
const PLATFORMS: [string, string][] = [["portal", "portal"], ["instagram", "Instagram"], ["facebook", "Facebook"], ["tiktok", "TikTok"], ["video", "video"]];
const USES: [string, string][] = [["urednicka", "urednička"], ["organska", "organske objave"], ["placena", "plaćene kampanje"]];
const OUTCOME: Record<string, string> = { uspeh: "uspeh", bez_rezultata: "bez relevantne fotografije", nije_pronadjeno: "stranica ne postoji (404)",
  odbijeno: "pristup odbijen (403)", zastita: "zaštitna provera", robots: "zabranjeno pravilima sajta (robots.txt)", previse_zahteva: "previše zahteva (429)",
  greska_servera: "greška servera", mreza: "mrežna greška", ogranicenje: "ograničenje testa", rucno: "ručno: probaj ponovo" };
const LEVEL: Record<string, string> = { fotografija: "fotografija", stranica: "stranica", sekcija: "sekcija sajta", domen: "ceo domen", robots: "robots.txt", mapa: "mapa sajta" };
const RIGHTS_BADGE: Record<string, string> = { potvrdjeno: "badge-ok", uskoro_istice: "badge-gold", isteklo: "badge-err", odbijeno: "badge-err" };
const host = (u?: string) => { try { return new URL(u || "").host.replace(/^www\./, ""); } catch { return u || ""; } };

function Num({ n, label, tone = "" }: { n: any; label: string; tone?: string }) {
  return <div className="rounded-xl border border-[var(--color-line)] bg-white p-3">
    <div className={`serif text-2xl leading-none ${tone}`}>{n}</div><div className="text-xs text-[var(--color-muted)] mt-1">{label}</div></div>;
}

export default function Brands() {
  const u = useUser(); const owner = u.role === "owner";
  const [q, setQ] = useState(""); const [cat, setCat] = useState(""); const [status, setStatus] = useState("");
  const [open, setOpen] = useState<string | null>(null); const [adding, setAdding] = useState(false); const [fill, setFill] = useState(false);
  const { data: cats } = useQuery({ queryKey: ["categories"], queryFn: () => api("/api/categories") });
  const { data, isLoading, error } = useQuery({ queryKey: ["brands", q, cat, status], retry: 1,
    queryFn: () => api(`/api/brands?q=${encodeURIComponent(q)}&category=${encodeURIComponent(cat)}&status=${status}`) });
  const { data: pend, error: pendError } = useQuery({ queryKey: ["brands-pending"], queryFn: () => api("/api/brands/pending"), retry: 1 });
  return <div className="space-y-4">
    <div className="text-xs rounded-lg border border-[var(--color-line)] bg-white px-3 py-2">
      Biblioteka pamti brendove, njihove zvanične sajtove i press centre, stranice proizvoda koje su ranije dale dobre fotografije i kada je koji izvor
      privremeno nedostupan. Nina je koristi da prvo proba ono što je ranije uspelo. <b>Potvrđen izvor nije isto što i potvrđena prava korišćenja</b>:
      prava upisuješ posebno, za svaki izvor. Fotografije se ovde ne čuvaju.</div>
    <div className="flex flex-wrap gap-2 items-center">
      <input className="input max-w-xs" placeholder="Traži brend (npr. Lancome, Estee Lauder)" value={q} onChange={e => setQ(e.target.value)} />
      <select className="input max-w-[200px]" value={cat} onChange={e => setCat(e.target.value)}>
        <option value="">Sve kategorije</option>{(cats || []).filter((c: any) => c.kind === "category").map((c: any) => <option key={c.id} value={c.id}>{c.name_sr}</option>)}</select>
      <div className="flex gap-1">{[["", "Svi"], ["ceka_potvrdu", "Čeka potvrdu"], ["potvrdjen", "Potvrđeni izvori"], ["pauza", "Privremeno nedostupni"]].map(([k, l]) =>
        <button key={k} className={`badge ${status === k ? "badge-gold" : ""}`} onClick={() => setStatus(k)}>{l}</button>)}</div>
      <div className="flex-1" />
      {can(u, "sources") && <button className="btn btn-ghost btn-sm" onClick={() => setAdding(true)}>Dodaj brend</button>}
      {can(u, "sources") && <button className="btn btn-ghost btn-sm" onClick={() => setFill(true)}>Početno punjenje</button>}
    </div>
    {pend?.length > 0 && <Card title={<span className="text-lg">Novi izvori čekaju tvoju potvrdu ({pend.length})</span>}>
      <p className="text-xs text-[var(--color-muted)] mb-2">Nina ih već koristi u istraživanju, ali kao nepotvrđene. Potvrda ili odbijanje su tvoji.</p>
      <div className="divide-y divide-[var(--color-line)]">{pend.slice(0, 8).map((s: any) => <PendingRow key={s.id} s={s} owner={owner} onOpen={() => setOpen(s.brand_id)} />)}</div>
      {pend.length > 8 && <p className="text-xs text-[var(--color-muted)] mt-2">… i još {pend.length - 8}; otvori brend za sve izvore.</p>}
    </Card>}
    {pendError && <ErrorBox error={`Izvori koji čekaju potvrdu nisu učitani: ${(pendError as any).message}`} />}
    {error ? <ErrorBox error={`Biblioteka nije učitana: ${(error as any).message}`} /> : isLoading ? <Loading /> : !data?.length ? <Empty>Biblioteka je prazna. Pokreni „Početno punjenje“ (prvo pregled) ili dodaj brend.</Empty> :
      <div className="card overflow-x-auto"><table className="w-full text-sm">
        <thead><tr className="text-left text-xs text-[var(--color-muted)] border-b border-[var(--color-line)]">
          <th className="p-2">Brend</th><th className="p-2">Kategorije</th><th className="p-2">Izvori</th><th className="p-2">Potvrđeni</th>
          <th className="p-2">Čekaju</th><th className="p-2">Aktivni / nedostupni</th><th className="p-2">Poslednji uspeh</th><th className="p-2">Prava</th></tr></thead>
        <tbody>{data.map((b: any) => <tr key={b.id} className="border-b border-[var(--color-line)] hover:bg-[var(--color-ivory)] cursor-pointer" onClick={() => setOpen(b.id)}>
          <td className="p-2"><b>{b.name}</b>{b.aliases?.length > 0 && <div className="text-xs text-[var(--color-muted)]">i: {b.aliases.slice(0, 3).join(", ")}</div>}</td>
          <td className="p-2 text-xs">{b.categories.filter(Boolean).join(", ") || "—"}</td>
          <td className="p-2">{b.sources}</td>
          <td className="p-2">{b.confirmed ? <span className="badge badge-ok">{b.confirmed}</span> : "0"}</td>
          <td className="p-2">{b.pending ? <span className="badge badge-gold">{b.pending}</span> : "0"}</td>
          <td className="p-2">{b.active}{b.paused ? <span className="text-[var(--color-warn)]"> / {b.paused} privremeno</span> : ""}</td>
          <td className="p-2 text-xs">{dt(b.last_success_at)}</td>
          <td className="p-2 text-xs">{b.rights}</td></tr>)}</tbody></table></div>}
    {open && <Profile id={open} onClose={() => setOpen(null)} />}
    <AddBrand open={adding} onClose={() => setAdding(false)} cats={cats || []} />
    <Backfill open={fill} onClose={() => setFill(false)} owner={owner} />
  </div>;
}

function useRefresh() {
  const qc = useQueryClient();
  return () => { for (const k of ["brands", "brands-pending", "brand"]) qc.invalidateQueries({ queryKey: [k] }); };
}

function PendingRow({ s, owner, onOpen }: { s: any; owner: boolean; onOpen: () => void }) {
  const x = useAsync(); const refresh = useRefresh();
  const set = (t: string) => x.run(async () => { await patch(`/api/brand-sources/${s.id}`, { trust_status: t }); refresh(); });
  return <div className="py-2 flex flex-wrap items-center gap-2 text-sm">
    <button className="underline font-semibold" onClick={onOpen}>{s.brand}</button>
    <a href={s.url} target="_blank" rel="noreferrer noopener" className="underline break-all">{host(s.url)}{s.path_prefix}</a>
    <span className="badge">{s.kind_label}</span><span className={`badge ${TRUST_BADGE[s.trust_status]}`}>{s.trust_label}</span>
    {s.country && <span className="badge">{s.country.toUpperCase()}</span>}
    <span className="text-xs text-[var(--color-muted)]">izvor: {s.from_labels.join(", ")} · u {s.seen_count} {s.seen_count === 1 ? "tekstu" : "tekstova"}</span>
    <div className="flex-1" />
    {owner && <><button className="btn btn-primary btn-sm" disabled={x.busy} onClick={() => set("potvrdjen")}>Potvrdi</button>
      <button className="btn btn-ghost btn-sm" disabled={x.busy} onClick={() => set("odbijen")}>Odbij</button></>}
    <ErrorBox error={x.error} />
  </div>;
}

function Profile({ id, onClose }: { id: string; onClose: () => void }) {
  const u = useUser(); const owner = u.role === "owner"; const edit = can(u, "sources");
  const { data, error } = useQuery({ queryKey: ["brand", id], queryFn: () => api(`/api/brands/${id}`), retry: 1 });
  const { data: all } = useQuery({ queryKey: ["brands", "", "", ""], queryFn: () => api("/api/brands?q=&category=&status=") });
  const x = useAsync(); const refresh = useRefresh();
  const [form, setForm] = useState<any>(null); const [into, setInto] = useState(""); const [src, setSrc] = useState({ url: "", kind: "zvanicni", country: "", confirm: false });
  const [rights, setRights] = useState<any>(null); const [plan, setPlan] = useState<any>(null);
  if (error) return <Modal open onClose={onClose} title="Brend" wide><ErrorBox error={`Profil brenda nije učitan: ${(error as any).message}`} /></Modal>;
  if (!data) return <Modal open onClose={onClose} title="Brend" wide><Loading /></Modal>;
  const f = form || { name: data.name, aliases: data.aliases.join(", "), parent_company: data.parent_company || "", parent_company_note: data.parent_company_note || "", owner_notes: data.owner_notes || "" };
  return <Modal open onClose={onClose} title={data.name} wide>
    <div className="space-y-4 text-sm">
      <div className="flex flex-wrap gap-2 text-xs">
        {data.status === "spojen" && <span className="badge badge-err">spojen u drugi brend</span>}
        {data.owner_edited && <span className="badge badge-gold">ručno ispravljeno{data.edited_label ? ` (${data.edited_label})` : ""}: početno punjenje ga ne menja</span>}
        <span className="badge">nastao: {data.created_from === "pocetno_punjenje" ? "početno punjenje" : data.created_from === "vlasnica" ? "dodala vlasnica" : data.created_from === "urednistvo" ? "dodalo uredništvo" : "Nina"}</span>
        {data.categories.map((c: any) => <span key={c.id} className="badge">{c.name}</span>)}
        {data.merged_from?.length > 0 && <span className="badge">spojeni: {data.merged_from.map((m: any) => m.name).join(", ")}</span>}
      </div>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
        <Num n={data.sources.length} label="izvora" />
        <Num n={data.sources.filter((s: any) => s.trust_status === "potvrdjen").length} label="potvrđenih izvora" tone="text-[var(--color-ok)]" />
        <Num n={data.pages.filter((p: any) => p.status === "uspesna").length} label="stranica proizvoda sa uspehom" />
        <Num n={data.sources.filter((s: any) => s.pause).length} label="privremeno nedostupnih" tone={data.sources.some((s: any) => s.pause) ? "text-[var(--color-warn)]" : ""} />
      </div>

      {edit && <details className="rounded-lg border border-[var(--color-line)] p-3"><summary className="cursor-pointer font-medium">Ispravi podatke o brendu</summary>
        <div className="grid md:grid-cols-2 gap-2 mt-2">
          {([["name", "Naziv"], ["aliases", "Drugi zapisi (zarezom)"], ["parent_company", "Matična kompanija"], ["parent_company_note", "Odakle je podatak o matičnoj kompaniji"]] as const).map(([k, l]) =>
            <div key={k}><label className="label">{l}</label><input className="input" value={f[k]} onChange={e => setForm({ ...f, [k]: e.target.value })} /></div>)}
          <div className="md:col-span-2"><label className="label">Napomena</label><textarea className="input" rows={2} value={f.owner_notes} onChange={e => setForm({ ...f, owner_notes: e.target.value })} /></div>
        </div>
        <p className="text-xs text-[var(--color-muted)] mt-1">Ista matična kompanija ne spaja brendove: Lancôme i Kiehl's ostaju zasebni.</p>
        <button className="btn btn-primary btn-sm mt-2" disabled={x.busy} onClick={() => x.run(async () => {
          await patch(`/api/brands/${id}`, { ...f, aliases: f.aliases.split(",").map((a: string) => a.trim()).filter(Boolean) }); setForm(null); refresh(); })}>Sačuvaj</button>
        {owner && <div className="mt-3 flex flex-wrap gap-2 items-center"><span className="text-xs">Ovo je duplikat brenda:</span>
          <select className="input max-w-[220px]" value={into} onChange={e => { setInto(e.target.value); setPlan(null); }}><option value="">izaberi pravi brend</option>
            {(all || []).filter((b: any) => b.id !== id).map((b: any) => <option key={b.id} value={b.id}>{b.name}</option>)}</select>
          <button className="btn btn-ghost btn-sm" disabled={!into || x.busy} onClick={() => x.run(async () => setPlan(await api(`/api/brands/${id}/merge-preview?into_id=${into}`)))}>Pregledaj spajanje</button></div>}
        {owner && plan && <div className="mt-2 rounded-lg border border-[var(--color-line)] bg-white p-2 text-xs space-y-1">
          <div><b>„{plan.from}“ → „{plan.into}“:</b> izvora prelazi {plan.sources_moved}, zajedničkih {plan.sources_shared}, stranica proizvoda prelazi {plan.pages_moved}, zajedničkih {plan.pages_shared}, provera u istoriji {plan.checks}.</div>
          <div className="text-[var(--color-muted)]">{plan.note}</div>
          {plan.conflicts.length > 0 ? <div className="text-[var(--color-err)]"><b>Spajanje nije moguće dok ne odlučiš:</b><ul className="list-disc ml-4">{plan.conflicts.map((c: string) => <li key={c}>{c}</li>)}</ul></div>
            : <div className="flex gap-2 items-center"><span>Da li sigurno spajaš ova dva profila?</span>
              <button className="btn btn-primary btn-sm" disabled={x.busy} onClick={() => x.run(async () => { await post(`/api/brands/${id}/merge`, { into_id: into }); refresh(); onClose(); })}>Da, spoji</button>
              <button className="btn btn-ghost btn-sm" onClick={() => setPlan(null)}>Odustani</button></div>}
        </div>}
      </details>}

      <div><div className="kicker mb-2">Izvori</div>
        {!data.sources.length ? <Empty>Nema izvora.</Empty> : <div className="space-y-2">{data.sources.map((s: any) =>
          <SourceRow key={s.id} s={s} owner={owner} edit={edit} onRights={() => setRights(s)} />)}</div>}
        {edit && <div className="flex flex-wrap gap-2 items-end mt-3 rounded-lg border border-dashed border-[var(--color-line)] p-2">
          <div className="flex-1 min-w-[220px]"><label className="label">Dodaj izvor (adresa koju znaš)</label><input className="input" placeholder="https://www.lancome.rs" value={src.url} onChange={e => setSrc({ ...src, url: e.target.value })} /></div>
          <div><label className="label">Vrsta</label><select className="input" value={src.kind} onChange={e => setSrc({ ...src, kind: e.target.value })}>{KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></div>
          <div className="w-20"><label className="label">Zemlja</label><input className="input" placeholder="rs" value={src.country} onChange={e => setSrc({ ...src, country: e.target.value })} /></div>
          {owner && <label className="text-xs flex items-center gap-1"><input type="checkbox" checked={src.confirm} onChange={e => setSrc({ ...src, confirm: e.target.checked })} /> odmah potvrdi</label>}
          <button className="btn btn-ghost btn-sm" disabled={!src.url || x.busy} onClick={() => x.run(async () => { await post(`/api/brands/${id}/sources`, src); setSrc({ url: "", kind: "zvanicni", country: "", confirm: false }); refresh(); })}>Dodaj</button>
        </div>}
      </div>

      <div><div className="kicker mb-2">Stranice proizvoda</div>
        {!data.pages.length ? <Empty>Još nema zapamćenih stranica proizvoda.</Empty> : <div className="card overflow-x-auto"><table className="w-full text-xs">
          <thead><tr className="text-left text-[var(--color-muted)] border-b border-[var(--color-line)]"><th className="p-2">Proizvod</th><th className="p-2">Stranica</th><th className="p-2">Status</th>
            <th className="p-2">Uspeha / neuspeha · poslednji put relevantnih</th><th className="p-2">Najveća</th><th className="p-2">Korišćeno / odobreno</th><th className="p-2">Poslednji uspeh</th></tr></thead>
          <tbody>{data.pages.map((p: any) => <tr key={p.id} className="border-b border-[var(--color-line)]">
            <td className="p-2">{p.product_name}{p.variant && <span className="text-[var(--color-muted)]"> · {p.variant}</span>}{p.volume && !String(p.variant).includes(p.volume) && <span className="text-[var(--color-muted)]"> · {p.volume}</span>}
              {Object.keys(p.identifiers || {}).length > 0 && <div className="text-[var(--color-muted)]">{Object.entries(p.identifiers).map(([k, v]) => `${k}: ${v}`).join(" · ")}</div>}</td>
            <td className="p-2"><a className="underline break-all" href={p.url} target="_blank" rel="noreferrer noopener">{host(p.url)}{new URL(p.url).pathname.slice(0, 50)}</a>
              {p.pause && <div className="text-[var(--color-warn)]">pauza do {until(p.pause.until)}: {OUTCOME[p.pause.reason] || p.pause.reason}</div>}</td>
            <td className="p-2"><span className={`badge ${p.status === "uspesna" ? "badge-ok" : ""}`}>{p.status === "uspesna" ? "uspešna" : p.status === "bez_rezultata" ? "bez rezultata" : "kandidat"}</span></td>
            <td className="p-2">{p.success_count} / {p.fail_count} · {p.relevant_last}</td><td className="p-2">{p.max_width ? `${p.max_width}×${p.max_height}` : "—"}</td>
            <td className="p-2">{p.used_photos} / {p.approved_photos}</td><td className="p-2">{dt(p.last_success_at)}</td></tr>)}</tbody></table></div>}
      </div>

      <details><summary className="cursor-pointer kicker">Istorija provera ({data.history.length})</summary>
        <ul className="mt-2 space-y-1 text-xs">{data.history.map((h: any, i: number) => <li key={i} className="flex flex-wrap gap-1 items-baseline">
          <span className="text-[var(--color-muted)]">{dt(h.created_at)}</span>
          <span className={`badge ${h.mode === "test" ? "badge-test" : ""}`}>{h.mode === "test" ? "test" : "produkcija"}</span>
          <span className={`badge ${h.outcome === "uspeh" ? "badge-ok" : ["odbijeno", "zastita", "robots"].includes(h.outcome) ? "badge-err" : ""}`}>{OUTCOME[h.outcome] || h.outcome}</span>
          <span>{LEVEL[h.level] || h.level}</span>
          <span className="break-all">{host(h.url)}{(() => { try { return new URL(h.url).pathname.slice(0, 60); } catch { return ""; } })()}</span>
          {h.pause_until && <span className="text-[var(--color-warn)]">pauza ({LEVEL[h.pause_level]}) do {until(h.pause_until)}</span>}
          {h.by_name && <span className="text-[var(--color-muted)]">· {h.by_name}</span>}{h.note && <span className="text-[var(--color-muted)]">· {h.note}</span>}</li>)}</ul></details>
      <p className="text-xs text-[var(--color-muted)]">{data.rights_note}</p>
      <ErrorBox error={x.error} />
    </div>
    {rights && <RightsForm s={rights} onClose={() => setRights(null)} />}
  </Modal>;
}

function SourceRow({ s, owner, edit, onRights }: { s: any; owner: boolean; edit: boolean; onRights: () => void }) {
  const x = useAsync(); const refresh = useRefresh(); const [res, setRes] = useState("");
  const set = (body: any) => x.run(async () => { await patch(`/api/brand-sources/${s.id}`, body); refresh(); });
  return <div className="rounded-lg border border-[var(--color-line)] bg-white p-2 text-xs">
    <div className="flex flex-wrap items-center gap-1">
      <a href={s.url} target="_blank" rel="noreferrer noopener" className="underline font-semibold text-sm break-all">{host(s.url)}{s.path_prefix}</a>
      <span className="badge">{s.kind_label}</span>{s.country && <span className="badge">{s.country.toUpperCase()}</span>}
      <span className={`badge ${TRUST_BADGE[s.trust_status]}`} title="zvaničnost izvora">izvor: {s.trust_label}</span>
      <span className={`badge ${s.pause ? "badge-err" : "badge-ok"}`} title="dostupnost">{s.availability}</span>
      <span className={`badge ${RIGHTS_BADGE[s.rights_state] || ""}`} title="prava korišćenja (za ovaj izvor, ne za sve fotografije brenda)">prava: {s.rights_label}</span>
      {s.approved_seller && <span className="badge badge-gold">odobren prodavac</span>}
    </div>
    <div className="text-[var(--color-muted)] mt-1">
      uspeha {s.success_count} · neuspeha {s.fail_count} · relevantnih fotografija {s.relevant_total}{s.max_width ? ` · najveća ${s.max_width}×${s.max_height}` : ""}
      {" · "}poslednji uspeh {dt(s.last_success_at)} · poslednja provera {dt(s.last_checked_at)} · pronađen preko: {s.from_labels.join(", ")}
      {s.trust_method && <> · potvrda: {s.trust_method === "vlasnica" ? "vlasnica" : s.trust_method}</>}
      {s.trust_evidence?.pravilo && <> ({s.trust_evidence.pravilo})</>}</div>
    {s.pause && <div className="text-[var(--color-warn)] mt-1">Privremeno nedostupan ({LEVEL[s.pause.level]}) do {until(s.pause.until)}: {OUTCOME[s.pause.outcome] || s.pause.reason}</div>}
    {s.paused_pages > 0 && <div className="text-[var(--color-muted)]">Pauzirane pojedinačne stranice: {s.paused_pages} (ostatak sajta se i dalje koristi)</div>}
    {s.paused_sections?.length > 0 && <div className="text-[var(--color-muted)]">Pauzirane sekcije: {s.paused_sections.map((k: string) => k.slice(k.indexOf("/"))).join(", ")} (ostale sekcije se koriste)</div>}
    {s.rights_limits?.length > 0 && <div className={`mt-1 ${s.rights_state === "isteklo" ? "text-[var(--color-err)]" : ""}`}>
      <b>Ograničenja prava:</b> {s.rights_limits.join(" · ")}{s.rights_state === "isteklo" ? " — dozvola je istekla" : s.rights_state === "uskoro_istice" ? " — ističe u narednih 30 dana" : ""}</div>}
    {s.owner_edited && s.edited_label && <div className="text-[var(--color-muted)]">Poslednja ručna izmena: {s.edited_label}</div>}
    {s.owner_notes && <div className="mt-1">Napomena: {s.owner_notes}</div>}
    <div className="flex flex-wrap gap-1 mt-2">
      {owner && s.trust_status !== "potvrdjen" && <button className="btn btn-primary btn-sm" disabled={x.busy} onClick={() => set({ trust_status: "potvrdjen" })}>Potvrdi kao zvaničan</button>}
      {owner && s.trust_status !== "odbijen" && <button className="btn btn-ghost btn-sm" disabled={x.busy} onClick={() => set({ trust_status: "odbijen" })}>Odbij</button>}
      {owner && s.trust_status === "odbijen" && <button className="btn btn-ghost btn-sm" disabled={x.busy} onClick={() => set({ trust_status: "otkriven" })}>Vrati na proveru</button>}
      {owner && ["prodavac", "distributer"].includes(s.kind) && <button className="btn btn-ghost btn-sm" disabled={x.busy} onClick={() => set({ approved_seller: !s.approved_seller })}>{s.approved_seller ? "Ukloni odobrenje prodavca" : "Odobri prodavca"}</button>}
      {edit && <select className="input text-xs max-w-[190px]" value={s.kind} onChange={e => set({ kind: e.target.value })}>{KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>}
      {owner && <button className="btn btn-ghost btn-sm" onClick={onRights}>Prava korišćenja</button>}
      {edit && (s.pause || s.paused_pages > 0 || s.paused_sections?.length > 0) && s.pause?.outcome !== "robots" && s.pause?.outcome !== "previse_zahteva" && s.trust_status !== "odbijen" && <button className="btn btn-ghost btn-sm" disabled={x.busy}
        onClick={() => x.run(async () => { const r: any = await post(`/api/brand-sources/${s.id}/retry`);
          setRes(`Uklonjeno pauza ovog izvora: ${r.cleared}. Nina ga proba u sledećoj pretrazi.${r.kept?.length ? ` Ostaju (ne mogu ručno): ${r.kept.join("; ")}` : ""}`); refresh(); })}>Probaj ponovo</button>}
    </div>
    {res && <div className="text-[var(--color-ok)] mt-1">{res}</div>}<ErrorBox error={x.error} />
  </div>;
}

function RightsForm({ s, onClose }: { s: any; onClose: () => void }) {
  const r = s.rights || {}; const x = useAsync(); const refresh = useRefresh();
  const [f, setF] = useState<any>({ rights_status: s.rights_status, license_type: r.license_type || "", evidence_url: r.evidence_url || "", evidence_note: r.evidence_note || "",
    credit_required: r.credit_required || "", valid_until: r.valid_until || "", scope: r.scope || "", edit_restrictions: r.edit_restrictions || "",
    platforms: r.platforms || [], uses: r.uses || [] });
  const tog = (k: string, v: string) => setF({ ...f, [k]: f[k].includes(v) ? f[k].filter((y: string) => y !== v) : [...f[k], v] });
  return <Modal open onClose={onClose} title={`Prava: ${host(s.url)}${s.path_prefix}`}>
    <div className="space-y-2 text-sm">
      <p className="text-xs text-[var(--color-muted)]">Ovo važi samo za uslove ovog izvora. Ne prenosi se na druge izvore ni na sve fotografije brenda, i u ovoj fazi ne menja objavljivanje.</p>
      <label className="label">Status prava</label><select className="input" value={f.rights_status} onChange={e => setF({ ...f, rights_status: e.target.value })}>{RIGHTS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      {([["license_type", "Vrsta dozvole (npr. press materijal za urednički sadržaj)"], ["evidence_url", "Dokaz: adresa uslova"], ["evidence_note", "Dokaz: napomena (npr. mejl PR službe od …)"],
        ["credit_required", "Obavezan potpis (npr. Foto: Lancôme)"], ["scope", "Za koje materijale važi (obim)"], ["edit_restrictions", "Ograničenja izmene (isecanje, tekst preko slike…)"]] as const).map(([k, l]) =>
        <div key={k}><label className="label">{l}</label><input className="input" value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })} /></div>)}
      <div><label className="label">Važi do (prazno = bez roka)</label><input type="date" className="input" value={f.valid_until} onChange={e => setF({ ...f, valid_until: e.target.value })} /></div>
      {f.rights_status === "potvrdjeno" && <p className="text-xs text-[var(--color-warn)]">Za potvrđena prava obavezni su: vrsta dozvole, dokaz (adresa ili napomena), obim, bar jedna platforma i bar jedna vrsta upotrebe.
        Posle datuma važenja status postaje „isteklo“ (crveno) i izvor gubi prednost u rangiranju.</p>}
      <div className="label">Platforme</div><div className="flex flex-wrap gap-2">{PLATFORMS.map(([k, l]) => <label key={k} className="text-xs flex gap-1 items-center"><input type="checkbox" checked={f.platforms.includes(k)} onChange={() => tog("platforms", k)} />{l}</label>)}</div>
      <div className="label">Upotreba</div><div className="flex flex-wrap gap-2">{USES.map(([k, l]) => <label key={k} className="text-xs flex gap-1 items-center"><input type="checkbox" checked={f.uses.includes(k)} onChange={() => tog("uses", k)} />{l}</label>)}</div>
      <button className="btn btn-primary btn-sm" disabled={x.busy} onClick={() => x.run(async () => { await patch(`/api/brand-sources/${s.id}/rights`, f); refresh(); onClose(); })}>Sačuvaj prava</button>
      <ErrorBox error={x.error} />
    </div></Modal>;
}

function AddBrand({ open, onClose, cats }: { open: boolean; onClose: () => void; cats: any[] }) {
  const x = useAsync(); const refresh = useRefresh();
  const [f, setF] = useState({ name: "", aliases: "", category: "", parent_company: "" });
  return <Modal open={open} onClose={onClose} title="Dodaj brend">
    <div className="space-y-2 text-sm">
      <div><label className="label">Naziv</label><input className="input" value={f.name} onChange={e => setF({ ...f, name: e.target.value })} placeholder="Lancôme" /></div>
      <div><label className="label">Drugi zapisi (zarezom)</label><input className="input" value={f.aliases} onChange={e => setF({ ...f, aliases: e.target.value })} placeholder="Lancome" /></div>
      <div><label className="label">Kategorija</label><select className="input" value={f.category} onChange={e => setF({ ...f, category: e.target.value })}><option value="">—</option>
        {cats.filter((c: any) => c.kind === "category").map((c: any) => <option key={c.id} value={c.id}>{c.name_sr}</option>)}</select></div>
      <div><label className="label">Matična kompanija (neobavezno)</label><input className="input" value={f.parent_company} onChange={e => setF({ ...f, parent_company: e.target.value })} placeholder="L'Oréal" /></div>
      <p className="text-xs text-[var(--color-muted)]">Isti brend upisan drugačije (Estée Lauder / Estee Lauder) se prepoznaje i ne dodaje dvaput.</p>
      <button className="btn btn-primary btn-sm" disabled={!f.name || x.busy} onClick={() => x.run(async () => {
        await post("/api/brands", { name: f.name, aliases: f.aliases.split(",").map(a => a.trim()).filter(Boolean), category_ids: f.category ? [f.category] : [], parent_company: f.parent_company });
        setF({ name: "", aliases: "", category: "", parent_company: "" }); refresh(); onClose(); })}>Dodaj</button>
      <ErrorBox error={x.error} />
    </div></Modal>;
}

function Backfill({ open, onClose, owner }: { open: boolean; onClose: () => void; owner: boolean }) {
  const x = useAsync(); const refresh = useRefresh(); const [all, setAll] = useState(false); const [done, setDone] = useState<any>(null);
  const { data, isFetching, error } = useQuery({ queryKey: ["brands-backfill", all], queryFn: () => api(`/api/brands-backfill/preview?all_brands=${all}`), enabled: open, retry: 1 });
  return <Modal open={open} onClose={onClose} title="Početno punjenje biblioteke" wide>
    <div className="space-y-3 text-sm">
      <p className="text-xs text-[var(--color-muted)]">Čita samo podatke koje Studio već ima (tekstove, Miličine izvore, Ninine pokušaje, odobrene fotografije).
        Ne otvara nijednu adresu, ne pravi AI poziv. Prvo je pregled: ništa se ne upisuje dok ne klikneš „Upiši“. Ponovno pokretanje ništa ne duplira i ne menja tvoje ispravke.</p>
      <div className="flex gap-1"><button className={`badge ${!all ? "badge-gold" : ""}`} onClick={() => setAll(false)}>Pilot: 10 brendova</button>
        <button className={`badge ${all ? "badge-gold" : ""}`} onClick={() => setAll(true)}>Svi brendovi</button></div>
      {error ? <ErrorBox error={`Pregled nije napravljen: ${(error as any).message}`} /> : isFetching || !data ? <Loading /> : <>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
          <Num n={`${data.articles_with_brands}/${data.articles}`} label={all ? "tekstova sa brendovima / pregledano" : "tekstova o pilot brendovima / pregledano"} /><Num n={data.brands} label="brendova" /><Num n={data.domains} label="domena" /><Num n={data.sources} label="izvora" />
          <Num n={data.regional} label="regionalnih" /><Num n={data.press} label="press centara" /><Num n={data.product_pages} label={`stranica proizvoda (uspešnih ${data.successful_pages})`} />
          <Num n={`${data.milica_kept}/${data.milica_unique}`} label={`Miličinih adresa zadržano (${data.milica_media} medija odbačeno)`} />
        </div>
        <div className="card overflow-x-auto"><table className="w-full text-xs"><thead><tr className="text-left text-[var(--color-muted)] border-b border-[var(--color-line)]">
          <th className="p-2">Brend</th><th className="p-2">Novo</th><th className="p-2">Tekstova</th><th className="p-2">Domena</th><th className="p-2">Regionalnih</th><th className="p-2">Press</th><th className="p-2">Stranica proizvoda</th><th className="p-2">Izvori</th></tr></thead>
          <tbody>{data.per_brand.map((b: any) => <tr key={b.brand} className="border-b border-[var(--color-line)] align-top">
            <td className="p-2"><b>{b.brand}</b>{b.spellings.length > 1 && <div className="text-[var(--color-muted)]">zapisi: {b.spellings.join(", ")}</div>}</td>
            <td className="p-2">{b.new ? "da" : "već postoji"}</td><td className="p-2">{b.articles}</td><td className="p-2">{b.domains}</td><td className="p-2">{b.regional}</td><td className="p-2">{b.press}</td>
            <td className="p-2">{b.product_pages} ({b.successful_pages} uspešnih)</td>
            <td className="p-2">{b.sources.slice(0, 4).map((s: any) => <div key={s.url}>{host(s.url)} · {s.kind} · <i>{s.trust}</i></div>)}
              {b.sources.length > 4 && <details><summary className="cursor-pointer underline">svih {b.sources.length} izvora</summary>
                <ul className="mt-1 space-y-0.5">{b.sources.map((s: any) => <li key={s.url}><span className="break-all">{s.url}</span> · {s.kind} · <i>{s.trust}</i>{s.country ? ` · ${s.country.toUpperCase()}` : ""} · {s.from.join(", ")}</li>)}</ul></details>}</td></tr>)}</tbody></table></div>
        <p className="text-xs text-[var(--color-muted)]">{data.note}</p>
        {owner ? <button className="btn btn-primary btn-sm" disabled={x.busy || !data.brands} onClick={() => x.run(async () => { setDone(await post("/api/brands-backfill/apply", { all_brands: all })); refresh(); })}>Upiši u biblioteku</button>
          : <p className="text-xs">Upis pokreće samo vlasnica.</p>}
        {done && <p className="text-[var(--color-ok)]">Upisano: {done.brands} brendova, {done.sources} izvora, {done.pages} stranica proizvoda.</p>}
      </>}
      <ErrorBox error={x.error} />
    </div></Modal>;
}

export function LibraryInTest({ lib }: { lib: any }) {
  if (!lib) return null;
  return <div className="mt-2 text-xs rounded-lg border border-[var(--color-line)] p-2 space-y-1">
    <div><b>Biblioteka brendova:</b> iz biblioteke {lib.from_library} · iz Miličine pretrage {lib.from_milica} · ranije uspešnih stranica {lib.previously_successful}
      {lib.paused?.length ? <> · preskočeno (pauza/odbijen izvor) {lib.paused.length}</> : null}</div>
    {lib.order?.length > 0 && <details><summary className="cursor-pointer text-[var(--color-muted)]">Redosled stranica i zašto</summary>
      <ol className="list-decimal ml-5 mt-1 space-y-0.5">{lib.order.map((o: any, i: number) => <li key={i} className={o.skipped ? "text-[var(--color-muted)] line-through" : ""}>
        <span className="break-all">{host(o.url)}</span> · {o.origin || "tekst"} · ocena {o.score}{o.trust ? ` · izvor ${o.trust}` : ""}
        {o.why?.length ? <span className="text-[var(--color-muted)]"> ({(Array.isArray(o.why) ? o.why : [o.why]).join(", ")})</span> : null}
        {o.skipped && <span className="no-underline"> — {o.skipped}</span>}</li>)}</ol></details>}
    {lib.deferred?.map((d: string) => <div key={d} className="text-[var(--color-muted)]">{d}</div>)}
    {lib.alternates?.map((a: string) => <div key={a} className="text-[var(--color-muted)]">Zamenski potvrđeni domen brenda: {host(a)}</div>)}
  </div>;
}
