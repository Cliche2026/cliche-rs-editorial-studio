import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, patch, post, put } from "../api";
import { CHANNEL_LABELS, useT } from "../i18n";
import { can, useUser } from "../auth";
import { Card, Empty, ErrorBox, Loading, Page, StateBadge, Tabs, TestBadge, dt, useAsync } from "../components/ui";

const ROLE_LABEL: Record<string, string> = {
  owner: "Vlasnik (odobrava i objavljuje)", admin: "Tehnički administrator (ne odobrava)", editor: "Urednik", viewer: "Samo pregled",
};

export default function Settings() {
  const t = useT(); const u = useUser();
  const tabs: [string, string][] = [["general", "Rad i objavljivanje"], ["categories", "Kategorije"]];
  if (can(u, "integrations_view")) tabs.push(["integrations", "Integracije"]);
  if (can(u, "users")) tabs.push(["users", "Korisnici i uloge"]);
  tabs.push(["security", "Bezbednost"]);
  if (can(u, "settings")) tabs.push(["audit", "Dnevnik promena"]);
  const [tab, setTab] = useState(new URLSearchParams(location.search).get("canva") || new URLSearchParams(location.search).get("google") ? "integrations" : "general");
  return (
    <Page kicker="Studio" title={t("settings")}>
      <Tabs tabs={tabs} active={tab} onChange={setTab} />
      {tab === "general" && <General />}
      {tab === "categories" && <Categories />}
      {tab === "integrations" && <Integrations />}
      {tab === "users" && <Users />}
      {tab === "security" && <Security />}
      {tab === "audit" && <Audit />}
    </Page>
  );
}

function General() {
  const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const { data, isLoading } = useQuery({ queryKey: ["settings"], queryFn: () => api("/api/settings") });
  if (isLoading) return <Loading />;
  const owner = u.role === "owner";
  const save = (key: string, value: any) => x.run(async () => { await put(`/api/settings/${key}`, { value }); qc.invalidateQueries({ queryKey: ["settings"] }); });
  const paused: string[] = data.paused_channels || [];
  const slots: string[] = Array.isArray(data.publish_slots) ? data.publish_slots : [];
  return (
    <div className="grid lg:grid-cols-2 gap-5">
      <ErrorBox error={x.error} />
      <Card title="Pauza">
        <Toggle label="Pauziraj sva objavljivanja" hint="Ništa ne izlazi, ni odobreno ni zakazano, dok ne uključite ponovo."
          on={!!data.publishing_paused} disabled={!owner} onChange={v => save("publishing_paused", v)} />
        <Toggle label="Pauziraj sve agente" hint="Agenti ne pokreću nove zadatke (ručno pokretanje takođe blokirano)."
          on={!!data.agents_paused} disabled={!can(u, "settings")} onChange={v => save("agents_paused", v)} />
        <div className="label mt-3">Pauzirani kanali</div>
        <div className="flex flex-wrap gap-2">{["website", "instagram_feed", "instagram_carousel", "instagram_story", "facebook", "tiktok"].map(c =>
          <label key={c} className="flex items-center gap-1.5 text-sm"><input type="checkbox" disabled={!owner} checked={paused.includes(c)}
            onChange={e => save("paused_channels", e.target.checked ? [...paused, c] : paused.filter(p => p !== c))} />{CHANNEL_LABELS[c]}</label>)}</div>
      </Card>
      <Card title="Pravila odobravanja">
        <p className="text-sm text-[var(--color-muted)] mb-3">Teme bira i pakete odobrava samo vlasnik. Niko drugi, ni urednik ni agent.</p>
        <Toggle label="Komercijalni i affiliate agenti dozvoljeni" hint="Registrovani su, ali ostaju isključeni dok ovo ne uključite."
          on={!!data.commercial_agents_allowed} disabled={!owner} onChange={v => save("commercial_agents_allowed", v)} />
        <label className="label mt-3">Maksimalno automatskih revizija posle kontrole kvaliteta</label>
        <input className="input w-24" type="number" min={0} max={5} defaultValue={data.qc_max_revisions ?? 2} disabled={!can(u, "settings")}
          onBlur={e => save("qc_max_revisions", Number(e.target.value))} />
      </Card>
      <Card title="Domaće prodavnice za beauty linkove" className="lg:col-span-2">
        <p className="text-xs text-[var(--color-muted)] mb-2">Milica za kozmetiku, šminku, negu i parfeme prvo traži proizvod na ovim sajtovima kada zvanične
          stranice za Srbiju nema. Jedan sajt po redu: adresa, pa vrsta (drogerija, parfimerija, apoteka, beauty_prodavnica, distributer).
          Pouzdana prodavnica ne daje pravo na njene fotografije. Sajtovi za poređenje cena (lori.rs) nikad nisu link.</p>
        <textarea className="input font-mono text-xs" rows={8} disabled={!owner}
          defaultValue={shopsText(data.domestic_shops_in_use)}
          onBlur={e => { if (e.target.value !== shopsText(data.domestic_shops_in_use))   // saved only when changed
            save("domestic_shops", e.target.value.split("\n").map(l => l.trim().split(/[\s,;]+/)).filter(p => p[0])
              .map(p => ({ host: p[0], kind: p[1] || "beauty_prodavnica" }))); }} />
      </Card>
      <Card title="Termini objava (Beograd)" className="lg:col-span-2">
        <p className="text-xs text-[var(--color-muted)] mb-2">Glavni urednik raspoređuje odobrene tekstove u ove termine. Format HH:MM, razdvojeno zarezom.</p>
        <input className="input" defaultValue={slots.join(", ")} disabled={!owner}
          onBlur={e => save("publish_slots", e.target.value.split(",").map(s => s.trim()).filter(s => /^\d{2}:\d{2}$/.test(s)))} />
      </Card>
    </div>
  );
}

const shopsText = (rows: any[] | undefined) => (rows || []).map((r: any) => `${r.host} ${r.kind}`).join("\n");

function Toggle({ label, hint, on, disabled, onChange }: { label: string; hint?: string; on: boolean; disabled?: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className={`flex items-start gap-3 py-2 ${disabled ? "opacity-60" : "cursor-pointer"}`}>
      <input type="checkbox" className="mt-1" checked={on} disabled={disabled} onChange={e => onChange(e.target.checked)} />
      <span><span className="text-sm font-medium">{label}</span>{hint && <span className="block text-xs text-[var(--color-muted)]">{hint}</span>}</span>
    </label>
  );
}

function Categories() {
  const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const { data, isLoading } = useQuery({ queryKey: ["categories"], queryFn: () => api("/api/categories") });
  const [edit, setEdit] = useState<any>(null);
  if (isLoading) return <Loading />;
  const editable = can(u, "settings");
  const blank = { kind: "category", slug: "", name_sr: "", name_en: "", wp_category_id: null, description: "", target_share: 0, active: true, sort: 50 };
  const saveCat = () => x.run(async () => {
    const { id, created_at, ...body } = edit;
    if (id) await put(`/api/categories/${id}`, body); else await post("/api/categories", body);
    setEdit(null); qc.invalidateQueries({ queryKey: ["categories"] });
  });
  return (
    <Card title="Kategorije i rubrike" actions={editable && <button className="btn btn-ghost btn-sm" onClick={() => setEdit(blank)}>+ kategorija</button>}>
      <ErrorBox error={x.error} />
      <p className="text-xs text-[var(--color-muted)] mb-2">WP ID povezuje kategoriju sa kategorijom na sajtu. Bez njega se tekst šalje bez kategorije (u test režimu nije bitno).</p>
      <div className="scroll-x"><table className="tbl"><thead><tr><th>Vrsta</th><th>Naziv</th><th>Slug</th><th>WP ID</th><th>Udeo</th><th>Aktivna</th><th></th></tr></thead><tbody>
        {data.map((c: any) => <tr key={c.id}><td>{c.parent_id ? "podkategorija" : c.kind}</td><td>{[data.find((p: any) => p.id === c.parent_id)?.name_sr, c.name_sr].filter(Boolean).join(" › ")}</td><td className="text-xs">{c.slug}</td><td>{c.wp_category_id ?? "—"}</td>
          <td>{Math.round(Number(c.target_share) * 100)}%</td><td>{c.active ? "da" : "ne"}</td>
          <td>{editable && <button className="btn btn-ghost btn-sm" onClick={() => setEdit(c)}>Izmeni</button>}</td></tr>)}</tbody></table></div>
      {edit && <div className="mt-4 border-t border-[var(--color-line)] pt-4 grid md:grid-cols-4 gap-3">
        {[["name_sr", "Naziv (sr)"], ["name_en", "Naziv (en)"], ["slug", "Slug"], ["kind", "Vrsta (category/section)"]].map(([k, l]) =>
          <div key={k}><label className="label">{l}</label><input className="input" value={edit[k] ?? ""} onChange={e => setEdit({ ...edit, [k]: e.target.value })} /></div>)}
        <div><label className="label">WP ID</label><input className="input" type="number" value={edit.wp_category_id ?? ""}
          onChange={e => setEdit({ ...edit, wp_category_id: e.target.value ? Number(e.target.value) : null })} /></div>
        <div><label className="label">Ciljni udeo (0–1)</label><input className="input" type="number" step="0.01" value={edit.target_share}
          onChange={e => setEdit({ ...edit, target_share: Number(e.target.value) })} /></div>
        <div><label className="label">Redosled</label><input className="input" type="number" value={edit.sort} onChange={e => setEdit({ ...edit, sort: Number(e.target.value) })} /></div>
        <label className="flex items-center gap-2 text-sm mt-6"><input type="checkbox" checked={edit.active} onChange={e => setEdit({ ...edit, active: e.target.checked })} />Aktivna</label>
        <div className="md:col-span-4"><label className="label">Opis (za agente)</label><textarea className="input" rows={2} value={edit.description}
          onChange={e => setEdit({ ...edit, description: e.target.value })} /></div>
        <div className="md:col-span-4 flex gap-2"><button className="btn btn-primary btn-sm" disabled={x.busy} onClick={saveCat}>Sačuvaj</button>
          <button className="btn btn-ghost btn-sm" onClick={() => setEdit(null)}>Otkaži</button></div>
      </div>}
    </Card>
  );
}

function Integrations() {
  const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const { data, isLoading } = useQuery({ queryKey: ["integrations"], queryFn: () => api("/api/integrations") });
  const [result, setResult] = useState<Record<string, any>>({});
  const [cfg, setCfg] = useState<Record<string, string>>({});
  if (isLoading) return <Loading />;
  const tech = u.role === "owner" || u.role === "admin";
  const refresh = () => qc.invalidateQueries({ queryKey: ["integrations"] });
  return (
    <div className="grid gap-4">
      <ErrorBox error={x.error} />
      <div className="rounded-lg border border-[var(--color-line)] bg-[var(--color-ivory-2)] text-sm px-3 py-2">
        <b>Test režim</b> znači simulaciju: ništa se ne šalje na sajt ni na mreže i nema plaćenih poziva. <b>Uživo</b> može da uključi samo vlasnik sa
        uključenom dvofaktorskom zaštitom, i samo kada su svi ključevi postavljeni na serveru. Ključevi se nikad ne unose ovde, već u serversku .env datoteku.
      </div>
      {data.map((i: any) => {
        const missing: string[] = i.missing_secrets || [];
        const r = result[i.key];
        return (
          <Card key={i.key} title={<span className="flex items-center gap-2 flex-wrap">{i.name}
            {i.mode === "test" && <TestBadge />}{i.mode === "live" && <span className="badge badge-err">UŽIVO</span>}
            {i.mode === "disabled" && <span className="badge">isključeno</span>}{i.is_publishing && <span className="badge badge-gold">objavljuje</span>}</span>}
            actions={<StateBadge s={i.status || "unknown"} />}>
            <div className="grid md:grid-cols-[1fr_auto] gap-4">
              <div className="text-sm space-y-1">
                <div>Potrebni ključevi: {(i.secret_names || []).length ? (i.secret_names as string[]).map(s =>
                  <code key={s} className={`mr-1 text-xs px-1 rounded ${missing.includes(s) ? "bg-[#F8E9E6] text-[#8A3328]" : "bg-[#E6F0E6]"}`}>{s}</code>) : "nema"}</div>
                {missing.length > 0 && <div className="text-xs text-[#8A3328]">Nedostaje: {missing.join(", ")}</div>}
                {i.last_check_at && <div className="text-xs text-[var(--color-muted)]">Poslednja provera: {dt(i.last_check_at)} {i.last_error && `· ${i.last_error}`}</div>}
                {i.live_authorized_at && <div className="text-xs">Uživo odobreno: {dt(i.live_authorized_at)}</div>}
                <details className="mt-2"><summary className="text-xs cursor-pointer text-[var(--color-muted)]">Podešavanja (bez tajnih ključeva)</summary>
                  <textarea className="input font-mono text-xs mt-2" rows={5} disabled={!tech}
                    value={cfg[i.key] ?? JSON.stringify(i.config || {}, null, 2)} onChange={e => setCfg({ ...cfg, [i.key]: e.target.value })} />
                  {tech && cfg[i.key] != null && <button className="btn btn-primary btn-sm mt-1" onClick={() => x.run(async () => {
                    await put(`/api/integrations/${i.key}`, { config: JSON.parse(cfg[i.key]) }); setCfg({ ...cfg, [i.key]: undefined as any }); refresh();
                  })}>Sačuvaj podešavanja</button>}
                </details>
                {r && <pre className="text-xs bg-[var(--color-ivory-2)] rounded p-2 mt-2 max-h-48 overflow-auto whitespace-pre-wrap">{JSON.stringify(r, null, 2)}</pre>}
              </div>
              <div className="flex md:flex-col gap-2 flex-wrap">
                {tech && <select className="input" value={i.mode} onChange={e => {
                  const mode = e.target.value;
                  if (mode === "live" && !confirm(`Uključiti UŽIVO režim za ${i.name}? ${i.is_publishing ? "Odobreni sadržaj će se stvarno objavljivati." : "Pozivi će se stvarno naplaćivati."}`)) return;
                  x.run(async () => { await put(`/api/integrations/${i.key}`, { mode }); refresh(); });
                }}>
                  <option value="disabled">Isključeno</option><option value="test">Test (simulacija)</option>
                  <option value="live" disabled={u.role !== "owner" || missing.length > 0}>Uživo</option></select>}
                <button className="btn btn-ghost btn-sm" disabled={x.busy} onClick={() => x.run(async () => {
                  const res = await post(`/api/integrations/${i.key}/check`); setResult({ ...result, [i.key]: res }); refresh();
                })}>Proveri vezu</button>
                {i.key === "canva" && tech && <button className="btn btn-ghost btn-sm" onClick={() => x.run(async () => {
                  const res: any = await api("/api/integrations/canva/connect"); location.href = res.url;
                })}>Poveži Canva nalog</button>}
                {i.key === "linkbio" && <button className="btn btn-ghost btn-sm" disabled={x.busy} onClick={() => x.run(async () => {
                  const res = await api("/api/integrations/linkbio/links"); setResult({ ...result, [i.key]: res });
                })}>Poslednji linkovi</button>}
                {i.key === "linkbio" && tech && <button className="btn btn-ghost btn-sm" disabled={x.busy} onClick={() => x.run(async () => {
                  const res = await post("/api/integrations/linkbio/retry"); setResult({ ...result, [i.key]: res }); refresh();
                })}>Ponovo pošalji neuspele</button>}
                {i.key === "tiktok" && tech && <button className="btn btn-ghost btn-sm" onClick={() => x.run(async () => {
                  const res: any = await api("/api/integrations/tiktok/connect"); location.href = res.url;
                })}>Poveži TikTok nalog</button>}
                {(i.key === "ga4" || i.key === "gsc") && tech && <button className="btn btn-ghost btn-sm" onClick={() => x.run(async () => {
                  const res: any = await api("/api/integrations/google/connect"); location.href = res.url;
                })}>Poveži Google nalog</button>}
              </div>
            </div>
          </Card>
        );
      })}
    </div>
  );
}

function Users() {
  const me = useUser(); const qc = useQueryClient(); const x = useAsync();
  const { data, isLoading } = useQuery({ queryKey: ["users"], queryFn: () => api("/api/users") });
  const [nu, setNu] = useState({ email: "", name: "", role: "editor", password: "" });
  if (isLoading) return <Loading />;
  const refresh = () => qc.invalidateQueries({ queryKey: ["users"] });
  return (
    <div className="grid lg:grid-cols-3 gap-5">
      <Card title="Korisnici" className="lg:col-span-2">
        <ErrorBox error={x.error} />
        <div className="scroll-x"><table className="tbl"><thead><tr><th>Ime</th><th>E-pošta</th><th>Uloga</th><th>2FA</th><th>Poslednja prijava</th><th>Aktivan</th></tr></thead><tbody>
          {data.map((r: any) => <tr key={r.id}><td>{r.name}</td><td className="text-xs">{r.email}</td>
            <td><select className="input py-1" value={r.role} disabled={r.id === me.id || (r.role === "owner" && me.role !== "owner")}
              onChange={e => x.run(async () => { await patch(`/api/users/${r.id}`, { role: e.target.value }); refresh(); })}>
              {Object.keys(ROLE_LABEL).map(k => <option key={k} value={k} disabled={k === "owner" && me.role !== "owner"}>{ROLE_LABEL[k]}</option>)}</select></td>
            <td>{r.totp_enabled ? "da" : "ne"}</td><td className="text-xs">{dt(r.last_login_at)}</td>
            <td><input type="checkbox" checked={r.active} disabled={r.id === me.id}
              onChange={e => x.run(async () => { await patch(`/api/users/${r.id}`, { active: e.target.checked }); refresh(); })} /></td></tr>)}</tbody></table></div>
        <p className="text-xs text-[var(--color-muted)] mt-3">Vlasnik jedini odobrava objave, uključuje uživo režim i menja budžet. Tehnički administrator održava sistem, agente i integracije, ali ne može da odobri ni objavi sadržaj.</p>
      </Card>
      <Card title="Novi korisnik">
        {(["name", "email", "password"] as const).map(k => <div key={k} className="mb-2"><label className="label">{{ name: "Ime", email: "E-pošta", password: "Početna lozinka (min. 10)" }[k]}</label>
          <input className="input" type={k === "password" ? "password" : "text"} value={nu[k]} onChange={e => setNu({ ...nu, [k]: e.target.value })} /></div>)}
        <label className="label">Uloga</label>
        <select className="input mb-3" value={nu.role} onChange={e => setNu({ ...nu, role: e.target.value })}>
          {Object.keys(ROLE_LABEL).filter(k => k !== "owner" || me.role === "owner").map(k => <option key={k} value={k}>{ROLE_LABEL[k]}</option>)}</select>
        <button className="btn btn-primary btn-sm" disabled={x.busy || !nu.email || nu.password.length < 10}
          onClick={() => x.run(async () => { await post("/api/users", nu); setNu({ email: "", name: "", role: "editor", password: "" }); refresh(); })}>Dodaj</button>
      </Card>
    </div>
  );
}

function Security() {
  const u = useUser(); const x = useAsync();
  const [setup, setSetup] = useState<any>(null); const [code, setCode] = useState(""); const [done, setDone] = useState(false);
  const [pw, setPw] = useState({ current: "", new: "" }); const [pwOk, setPwOk] = useState(false);
  return (
    <div className="grid lg:grid-cols-2 gap-5">
      <Card title="Dvofaktorska zaštita (2FA)">
        <ErrorBox error={x.error} />
        {u.totp_enabled || done ? <p className="text-sm">Uključena. Prilikom prijave tražiće se kod iz aplikacije za autentifikaciju.</p> : <>
          <p className="text-sm mb-3">{u.role === "owner" ? "Obavezna za odobravanje, uživo režim i budžet." : "Preporučena."} Koristite Google Authenticator, 1Password ili sličnu aplikaciju.</p>
          {!setup ? <button className="btn btn-primary btn-sm" onClick={() => x.run(async () => setSetup(await post("/api/auth/totp/setup")))}>Započni podešavanje</button> : <>
            <div className="label">Tajni ključ (unesite ručno u aplikaciju)</div>
            <code className="block text-sm break-all bg-[var(--color-ivory-2)] p-2 rounded mb-1">{setup.secret}</code>
            <a className="text-xs underline break-all" href={setup.uri}>{setup.uri}</a>
            <label className="label mt-3">Kod iz aplikacije</label>
            <div className="flex gap-2"><input className="input w-32" inputMode="numeric" value={code} onChange={e => setCode(e.target.value)} />
              <button className="btn btn-primary btn-sm" onClick={() => x.run(async () => { await post("/api/auth/totp/enable", { code }); setDone(true); })}>Potvrdi</button></div>
          </>}
        </>}
      </Card>
      <Card title="Promena lozinke">
        <label className="label">Trenutna lozinka</label><input className="input mb-2" type="password" value={pw.current} onChange={e => setPw({ ...pw, current: e.target.value })} />
        <label className="label">Nova lozinka (min. 10 znakova)</label><input className="input mb-3" type="password" value={pw.new} onChange={e => setPw({ ...pw, new: e.target.value })} />
        <button className="btn btn-primary btn-sm" disabled={pw.new.length < 10} onClick={() => x.run(async () => { await post("/api/auth/password", pw); setPwOk(true); setPw({ current: "", new: "" }); })}>Promeni</button>
        {pwOk && <p className="text-sm mt-2">Lozinka promenjena. Ostale sesije su odjavljene.</p>}
      </Card>
    </div>
  );
}

function Audit() {
  const { data, isLoading } = useQuery({ queryKey: ["audit"], queryFn: () => api("/api/audit?limit=300") });
  if (isLoading) return <Loading />;
  if (!data.length) return <Empty />;
  return (
    <Card title="Dnevnik promena (nepromenljiv)">
      <div className="scroll-x"><table className="tbl"><thead><tr><th>Vreme</th><th>Ko</th><th>Radnja</th><th>Objekat</th><th>Detalji</th></tr></thead><tbody>
        {data.map((a: any) => <tr key={a.id}><td className="text-xs whitespace-nowrap">{dt(a.created_at)}</td><td className="text-xs">{a.actor_type}{a.actor_id ? ` ${String(a.actor_id).slice(0, 8)}` : ""}</td>
          <td>{a.action}</td><td className="text-xs">{a.entity_type} {a.entity_id ? String(a.entity_id).slice(0, 8) : ""}</td>
          <td className="text-xs max-w-md truncate" title={JSON.stringify(a.details)}>{a.details ? JSON.stringify(a.details) : ""}</td></tr>)}</tbody></table></div>
    </Card>
  );
}
