import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, patch, post } from "../api";
import { useT } from "../i18n";
import { can, useUser } from "../auth";
import Brands from "../components/Brands";
import { Card, Empty, ErrorBox, Loading, Page, Tabs, useAsync } from "../components/ui";

const FORMAT: Record<string, string> = { web_featured: "Sajt", ig_post: "IG objava", ig_carousel: "IG karusel", ig_story: "IG Story", fb_post: "Facebook", horoscope_ig: "Horoskop", horoscope_meme: "Horoskop (šala)", sponsored_ig: "Sponzorisano", tiktok_photo: "TikTok" };
const ORIGIN: Record<string, string> = { template_render: "Cliché šablon", ai_generated: "AI slika", canva: "Canva", owner_upload: "Tvoja fotografija", licensed: "Licencirano", placeholder: "Test" };

export default function Visuals() {
  const t = useT(); const [tab, setTab] = useState("library");
  return <Page kicker="Agent 06 · Art direktor" title={t("visuals")}>
    <Tabs active={tab} onChange={setTab} tabs={[["library", "Biblioteka"], ["templates", "Šabloni"], ["brands", "Brendovi"], ["canva", "Canva"]]} />
    {tab === "library" && <Library />}{tab === "templates" && <Templates />}{tab === "brands" && <Brands />}{tab === "canva" && <CanvaInfo />}
  </Page>;
}

function Library() {
  const { data, isLoading } = useQuery({ queryKey: ["visuals"], queryFn: () => api("/api/visuals?limit=120") });
  const [f, setF] = useState("");
  if (isLoading) return <Loading />;
  const list = data.filter((v: any) => !f || v.format === f);
  return <>
    <div className="flex flex-wrap gap-1 mb-4">{["", ...Object.keys(FORMAT)].map(k => <button key={k} className={`badge ${f === k ? "badge-gold" : ""}`} onClick={() => setF(k)}>{k ? FORMAT[k] : "Sve"}</button>)}</div>
    {!list.length ? <Empty /> : <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-5 gap-3">{list.map((v: any) =>
      <Link key={v.id} to={v.article_id ? `/approvals/${v.article_id}` : "#"} className="card overflow-hidden hover:border-[var(--color-ink)]">
        <img src={v.url} className="w-full aspect-square object-contain bg-[var(--color-ivory-2)]" loading="lazy" alt={v.alt_text} />
        <div className="p-2 text-xs"><div className="truncate">{(v.article_title || "").replace("[TEST] ", "")}</div>
          <div className="text-[var(--color-muted)]">{FORMAT[v.format] || v.format} · {ORIGIN[v.origin]} · {v.width}×{v.height}</div></div></Link>)}</div>}
  </>;
}

function Templates() {
  const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const { data } = useQuery({ queryKey: ["templates"], queryFn: () => api("/api/templates") });
  const [prev, setPrev] = useState<Record<string, string>>({});
  const [form, setForm] = useState({ kicker: "MODA", title: "Tihi luksuz ustupa mesto ekspresivnom minimalizmu", body: "Kratak tekst za slajd ili horoskop karticu.", palette: "ivory", sign: "strelac" });
  if (!data) return <Loading />;
  return <div className="grid lg:grid-cols-[300px_1fr] gap-5">
    <Card title="Probni sadržaj">
      {(["kicker", "title", "body"] as const).map(k => <div key={k} className="mb-2"><label className="label">{k}</label><input className="input" value={form[k]} onChange={e => setForm({ ...form, [k]: e.target.value })} /></div>)}
      <label className="label">Paleta</label><select className="input" value={form.palette} onChange={e => setForm({ ...form, palette: e.target.value })}>{["ivory", "noir", "champagne", "blush", "sage"].map(p => <option key={p}>{p}</option>)}</select>
      <button className="btn btn-primary mt-3 w-full justify-center" disabled={x.busy} onClick={() => x.run(async () => {
        const out: Record<string, string> = {}; for (const tpl of data) out[tpl.key] = (await post(`/api/templates/${tpl.key}/preview`, form)).url + `&t=${Date.now()}`; setPrev(out); })}>Prikaži sve formate</button>
      <ErrorBox error={x.error} />
      <p className="text-xs text-[var(--color-muted)] mt-3">Fontovi i logo: postavi Cliché fontove u folder brand/fonts na serveru i šabloni ih koriste automatski.</p>
    </Card>
    <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-4">{data.map((tpl: any) => <Card key={tpl.key} title={<span className="text-lg">{tpl.name}</span>}>
      <div className="bg-[var(--color-ivory-2)] rounded-lg flex items-center justify-center" style={{ aspectRatio: `${tpl.width}/${tpl.height}`, maxHeight: 360 }}>
        {prev[tpl.key] ? <img src={prev[tpl.key]} className="max-h-full max-w-full" /> : <span className="text-xs text-[var(--color-muted)]">{tpl.width}×{tpl.height}</span>}</div>
      <div className="text-xs text-[var(--color-muted)] mt-2">Motor: {tpl.engine === "canva" ? `Canva (${tpl.canva_brand_template_id || "bez ID šablona"})` : "Cliché šablon"} · v{tpl.version}</div>
      {can(u, "agents") && <div className="flex gap-2 mt-2">
        <input className="input text-xs" placeholder="Canva brand template ID" defaultValue={tpl.canva_brand_template_id || ""} onBlur={e => e.target.value !== (tpl.canva_brand_template_id || "") && x.run(async () => { await patch(`/api/templates/${tpl.key}`, { canva_brand_template_id: e.target.value, engine: e.target.value ? "canva" : "internal" }); qc.invalidateQueries({ queryKey: ["templates"] }); })} />
      </div>}
    </Card>)}</div>
  </div>;
}

function CanvaInfo() {
  const u = useUser(); const x = useAsync(); const [res, setRes] = useState<any>(null);
  const { data } = useQuery({ queryKey: ["integrations"], queryFn: () => api("/api/integrations") });
  const c = data?.find((i: any) => i.key === "canva");
  return <Card title="Canva Pro">
    <div className="text-sm space-y-2 max-w-3xl">
      <p>Prema Canva dokumentaciji (provereno 10. 12. 2026), <b>Autofill i brend šabloni su dostupni na Canva Pro</b> nalogu (uz uključenu dvostepenu potvrdu). Tok: napraviš šablon u Canvi sa poljima <code>TITLE</code>, <code>KICKER</code>, <code>BODY</code> i slikom <code>IMAGE</code>, Studio popuni polja, izveze PNG i sačuva ga kao vizual.</p>
      <p className="rounded-lg bg-[var(--color-ivory-2)] px-3 py-2"><b>Canvu koristi samo agent „Art direktor i dizajner“.</b> Ostali agenti nemaju pristup; to je zaključano u kodu i pokriveno testom.</p>
      <p>Gde Canva nije povezana ili ne uspe, Studio automatski koristi sopstvene Cliché šablone (bez dodatnog troška). Ništa se ne kupuje bez tvog odobrenja.</p>
      <details className="mt-2"><summary className="cursor-pointer font-medium">Kako povezati (jednom, oko 10 minuta)</summary>
        <ol className="list-decimal pl-5 mt-2 space-y-1">
          <li>Na Canva nalogu uključi dvostepenu potvrdu (MFA); Autofill je bez nje nedostupan.</li>
          <li>Otvori canva.com/developers/apps → Create an app. Kod „Who can use your app?“ izaberi „Anyone on Canva“ (opcija samo za tim traži Enterprise plan). Ne šalji aplikaciju na Canva pregled.</li>
          <li>Outside Canva → Start integrating → uključi „Canva REST APIs“.</li>
          <li>Scopes: design:content (read, write), design:meta (read), asset (read, write), brandtemplate:meta (read), brandtemplate:content (read), profile (read).</li>
          <li>Redirect URLs → URL 1: <code>{location.origin}/api/integrations/canva/callback</code></li>
          <li>Credentials: Client ID i Generate secret. Oba upiši u serversku .env datoteku (CANVA_CLIENT_ID, CANVA_CLIENT_SECRET), nikad ovde.</li>
          <li>Klikni „Poveži Canva nalog“ ispod i odobri pristup, pa u kartici Šabloni upiši ID brend šablona za svaki format.</li>
        </ol></details>
      <p>Status: <b>{c?.mode}</b> · {c?.status} {c?.missing_secrets?.length > 0 && <span className="text-[var(--color-muted)]">(nedostaje: {c.missing_secrets.join(", ")})</span>}</p>
    </div>
    <div className="flex flex-wrap gap-2 mt-4">
      {(u.role === "owner" || u.role === "admin") && <button className="btn btn-primary btn-sm" disabled={x.busy} onClick={() => x.run(async () => { const r: any = await api("/api/integrations/canva/connect"); location.href = r.url; })}>Poveži Canva nalog</button>}
      <button className="btn btn-ghost btn-sm" disabled={x.busy} onClick={() => x.run(async () => setRes(await post("/api/integrations/canva/check")))}>Proveri mogućnosti naloga</button>
    </div>
    <ErrorBox error={x.error} />{res && <pre className="card p-3 text-xs mt-3 whitespace-pre-wrap">{JSON.stringify(res, null, 2)}</pre>}
  </Card>;
}
