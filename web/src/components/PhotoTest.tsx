import { useState } from "react";
import { librarySaveText } from "../librarySave";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post } from "../api";
import { ErrorBox, Modal, dt, useAsync } from "./ui";
import { LibraryInTest } from "./Brands";
import { CompositionParts } from "./BodyWithImages";

// Owner 2026-12-17: Nina's photo search tested on one existing article. Changes nothing, no AI call, no publishing.

// PR 33: what the text around a photo says about the product (a text check only, never a visual confirmation)
const LEVEL: Record<string, [string, string]> = {
  tacno: ["badge-ok", "tekst: potpuno podudaranje"], delimicno: ["badge-gold", "tekst: delimično podudaranje"],
  nepoznato: ["", "tekst: nepoznato"], pogresno: ["badge-err", "tekst: pogrešan proizvod"],
};

function Formats({ f }: { f: any }) {
  const items = Object.values(f || {}) as any[];
  if (!items.length) return null;
  return <div className="flex flex-wrap gap-1">{items.map((x: any) => <span key={x.label} title={`potrebno ${x.need}, bez uvećavanja`}
    className={`badge ${x.ok ? "badge-ok" : ""}`}>{x.ok ? "✓" : "✗"} {x.label}</span>)}</div>;
}

function Where({ c }: { c: any }) {
  return <div className="text-[var(--color-muted)]">
    {c.page_kind && <>{c.page_kind} · </>}stranica: {c.source_host || host(c.page_url)}
    {c.image_host && c.image_host !== c.source_host && <> · fajl na serveru {c.image_host}</>}
    {c.found_via && <> · nađeno kao: {c.found_via}</>}</div>;
}

// PR 34: what this product's search used of the test's network budget, and how it ended
function Network({ n }: { n: any }) {
  const done = String(n.status_code || "").startsWith("zavrsena");
  return <div className="mt-2 text-xs rounded-lg border border-[var(--color-line)] p-2 space-y-1">
    <div><b>Mreža:</b> {n.requests} zahteva · {n.downloaded_mb} MB · iz memorije testa (bez novog zahteva): {n.cache_hits}
      {" · "}osnovna pretraga: <b className={n.basic_search ? "text-[var(--color-ok)]" : "text-[var(--color-err)]"}>{n.basic_search ? "da" : "ne"}</b>
      {" · "}<span className={done ? "text-[var(--color-ok)]" : "text-[var(--color-err)]"}>{n.status}</span></div>
    {n.rounds?.length > 0 && <div className="text-[var(--color-muted)]">{n.rounds.map((r: any, i: number) => <span key={i}>{i ? " · " : ""}
      {r.label}: {r.requests} zahteva{r.cache_hits ? `, ${r.cache_hits} iz memorije` : ""}{r.new_usable ? `, +${r.new_usable} fotografija` : ""}
      {r.stop ? ` (${r.stop})` : ""}</span>)}</div>}
  </div>;
}

function Stat({ n, label, tone = "" }: { n: number | string; label: string; tone?: string }) {
  return <div className="rounded-xl border border-[var(--color-line)] bg-white p-3">
    <div className={`serif text-3xl leading-none ${tone}`}>{n}</div><div className="text-xs text-[var(--color-muted)] mt-1">{label}</div></div>;
}

const host = (u?: string) => { try { return new URL(u || "").hostname.replace(/^www\./, ""); } catch { return u || ""; } };

// PR 33 review: the whole photo, never cropped, and a larger look on click (the test's own preview, nothing loaded)
function Thumb({ src, alt, onOpen }: { src?: string; alt: string; onOpen: (x: { src: string; alt: string }) => void }) {
  if (!src) return null;
  return <button type="button" className="block w-full bg-[var(--color-ivory-2)] cursor-zoom-in" title="Uvećaj" onClick={() => onOpen({ src, alt })}>
    <img src={src} alt={alt} className="w-full aspect-[4/3] object-contain" /></button>;
}

function Product({ p }: { p: any }) {
  const ok = p.candidates?.length > 0;
  const [big, setBig] = useState<{ src: string; alt: string } | null>(null);
  return (
    <div className="rounded-xl border border-[var(--color-line)] bg-white p-4">
      <div className="flex flex-wrap items-center gap-2 mb-2">
        <span className={`badge ${ok ? "badge-ok" : "badge-err"}`}>{ok ? `${p.candidates.length} ${p.candidates.length === 1 ? "kandidat" : "kandidata"}` : "nema fotografije"}</span>
        <b className="serif text-lg">{p.product}</b>
      </div>
      {p.heading ? <div className="text-xs text-[var(--color-muted)]">Mesto u tekstu: {p.placement_kind === "pasus"
          ? <>posle pasusa ili liste u kojoj se pominje „{p.heading}“</> : <>posle podnaslova „{p.heading}“</>}</div>
        : p.placement_note && <div className="text-xs text-[var(--color-warn)]">{p.placement_note}</div>}
      {p.link_note && <div className="text-xs text-[var(--color-muted)] mt-1">Miličin link: {p.link_note}</div>}
      {!ok && p.reason && <p className="text-sm text-[var(--color-err)] mt-2">Zašto je odustala: {p.reason}</p>}

      {p.pages?.length > 0 && <div className="mt-3 text-sm"><div className="label">Izvori koje je Nina probala, redom</div>
        <ol className="space-y-1">{p.pages.map((g: any, i: number) => <li key={i} className="flex gap-2 items-baseline">
          <span title={g.ok === true ? "otvoreno" : g.ok === false ? "nije uspelo" : "nije otvarano"}
            className={g.ok === true ? "text-[var(--color-ok)]" : g.ok === false ? "text-[var(--color-err)]" : "text-[var(--color-muted)]"}>
            {g.ok === true ? "✓" : g.ok === false ? "✗" : "–"}</span>
          <span className="min-w-0">
            <span className="text-xs text-[var(--color-muted)]">{g.role === "Miličin link za proizvod" ? "Glavni izvor: " + g.role : g.role === "stari članak" ? "Napomena (stari članak)" : "Rezervni izvor: " + g.role}</span>
            {g.kind && <span className="badge ml-1">{g.kind}</span>}{g.page_kind && <span className="badge ml-1">{g.page_kind}</span>}<br />
            {g.url && <a href={g.url} target="_blank" rel="noreferrer noopener" className="underline break-all">{host(g.url)}</a>}
            <span className="text-[var(--color-muted)]">{g.url ? " — " : ""}{g.result}</span></span></li>)}</ol></div>}

      {ok && <div className="grid sm:grid-cols-2 md:grid-cols-3 gap-3 mt-3">{p.candidates.map((c: any, i: number) => (
        <div key={i} className="rounded-lg border border-[var(--color-line)] overflow-hidden">
          <Thumb src={c.preview} alt={c.alt || p.product} onOpen={setBig} />
          <div className="p-2 text-xs space-y-1">
            <div className="flex flex-wrap gap-1"><span className="badge badge-gold">{c.label}</span>
              <span className={`badge ${LEVEL[c.match]?.[0] || ""}`}>{LEVEL[c.match]?.[1] || c.match}</span></div>
            {c.relevance_label && <div className={c.relevant ? "text-[var(--color-ok)]" : c.relevance === "pogresan" ? "text-[var(--color-err)]" : "text-[var(--color-warn)]"}>{c.relevance_label}</div>}
            <div><b>{c.width} × {c.height} px</b>{c.position ? <span className="text-[var(--color-muted)]"> · {c.position}. na stranici · ocena {c.score}</span> : null}</div>
            {c.match_reason && <div>Zašto izabrana: {c.match_reason}</div>}
            {c.variant_note && <div className="text-[var(--color-warn)]">Varijanta: {c.variant_note}</div>}
            {c.trim && <div className="text-[var(--color-warn)]">Paket opreme: {c.trim} (tekst govori o modelu uopšte; proveri vizuelno)</div>}
            {c.larger_found && <div className="text-[var(--color-ok)]">{c.larger_found}</div>}
            {c.listed_fallback && <div className="text-[var(--color-muted)]">{c.listed_fallback}</div>}
            {c.requested_url && <div className="text-[var(--color-muted)] break-all">Preusmereno sa: {host(c.requested_url)}</div>}
            {c.larger_note && <div className="text-[var(--color-muted)]">Veća verzija: {c.larger_note}</div>}
            {(c.source_kind || c.source_role) && <div className="text-[var(--color-muted)]">{[c.source_kind, c.source_role].filter(Boolean).join(" · ")}</div>}
            <Where c={c} />
            <Formats f={c.formats} />
            <div><a href={c.page_url} target="_blank" rel="noreferrer noopener" className="underline">izvorna stranica</a> · <a href={c.image_url} target="_blank" rel="noreferrer noopener" className="underline">fotografija</a></div>
          </div></div>))}</div>}

      {ok && <div className="mt-3 text-xs rounded-lg bg-[var(--color-ivory)] border border-[var(--color-line)] p-2">
        <b>Prava korišćenja:</b> {p.candidates[0]?.rights?.note || "Vlasnik autorskih prava i dozvola nisu automatski potvrđeni."}
        {p.candidates.map((c: any) => c.rights).filter((r: any, i: number, all: any[]) => r && all.findIndex((x: any) => x?.page_url === r.page_url) === i)
          .map((r: any, i: number) => <div key={i} className="mt-1">
            <span className="text-[var(--color-muted)]">{host(r.page_url)} ({r.kind}):</span>{" "}
            {r.page_says?.length > 0 ? <>stranica navodi {r.page_says.join(" · ")}</> : <>stranica ne navodi licencu</>}</div>)}</div>}

      {p.counts && <div className="mt-2 text-xs text-[var(--color-muted)]">Adresa fotografija pronađeno: <b>{p.counts.addresses}</b> ·
        preuzeto: <b>{p.counts.downloaded}</b> · tehnički upotrebljivo: <b>{p.counts.usable}</b>
        {p.counts.relevant !== undefined && <> · od toga relevantno: <b>{p.counts.relevant}</b>, potencijalno (samo stranica): <b>{p.counts.potential ?? 0}</b>, bez potvrđene relevantnosti: <b>{p.counts.technical ?? 0}</b></>}
        {p.counts.limited ? <> · ograničene rezolucije: <b>{p.counts.limited}</b></> : null}
        {p.counts.avoided ? <> · izbegnuto bez preuzimanja (ikonice, navigacija, sličice): <b>{p.counts.avoided}</b></> : null}</div>}
      {p.network && <Network n={p.network} />}
      <LibraryInTest lib={p.library} />

      {p.limited?.length > 0 && <div className="mt-3"><div className="label">Ograničena rezolucija (ispod {800} px, ne koriste se automatski)</div>
        <div className="grid sm:grid-cols-3 md:grid-cols-4 gap-2">{p.limited.map((c: any, i: number) => (
          <div key={i} className="rounded-lg border border-[var(--color-line)] overflow-hidden text-xs">
            <Thumb src={c.preview} alt={c.image_url} onOpen={setBig} />
            <div className="p-2 space-y-1"><span className={`badge ${LEVEL[c.match]?.[0] || ""}`}>{LEVEL[c.match]?.[1] || c.match}</span>
              <div><b>{c.width} × {c.height} px</b></div><div className="text-[var(--color-muted)]">{c.reason}</div><Where c={c} />
              <a href={c.image_url} target="_blank" rel="noreferrer noopener" className="underline">fotografija</a></div></div>))}</div></div>}

      {p.rejected?.length > 0 && <details className="mt-3 text-xs"><summary className="cursor-pointer text-[var(--color-muted)]">Odbačene i nepreuzete fotografije ({p.rejected.length}{p.rejected_more ? ` + još ${p.rejected_more}` : ""})</summary>
        <ul className="mt-1 space-y-1">{p.rejected.map((r: any, i: number) => <li key={i}>
          {r.stage && <span className="badge mr-1">{r.stage}</span>}
          {r.image_url ? <a href={r.image_url} target="_blank" rel="noreferrer noopener" className="underline break-all">{r.image_url.split("/").pop()?.slice(0, 60) || r.image_url}</a> : null}
          {r.image_url ? " — " : ""}{r.reason}{r.image_host && r.source_host && r.image_host !== r.source_host ? <span className="text-[var(--color-muted)]"> (fajl na {r.image_host})</span> : null}</li>)}</ul></details>}

      {big && <div role="dialog" aria-label="Uvećana fotografija" className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-4 cursor-zoom-out"
        onClick={() => setBig(null)}>
        <img src={big.src} alt={big.alt} className="max-w-full max-h-full object-contain bg-white" /></div>}
    </div>);
}

/** Owner 2026-12-21: the trial cover — the composition itself (a clean visual, no text) and the featured card as the
 *  portal would get it, made from this test's candidates; nothing is saved to the article. */
function CoverTrial({ t }: { t: any }) {
  return <div className="rounded-lg border border-[var(--color-line)] bg-[var(--color-ivory-2)] p-3">
    <div className="kicker mb-2">Probna naslovna: kompozicija od originalnih fotografija</div>
    {!t.made ? <p className="text-sm">{t.reason}</p> : <>
      <div className="grid md:grid-cols-[2fr_3fr] gap-3 items-start">
        <figure><img src={t.composition} alt="Probni kolaž" className="w-full rounded-lg border border-[var(--color-line)]" />
          <figcaption className="text-xs text-[var(--color-muted)] mt-1">Sam kolaž, bez teksta (čist vizual)</figcaption></figure>
        <figure><img src={t.card} alt="Probna kartica naslovne" className="w-full rounded-lg border border-[var(--color-line)]" />
          <figcaption className="text-xs text-[var(--color-muted)] mt-1">Kartica naslovne za portal (postojeća šablona)</figcaption></figure>
      </div>
      <CompositionParts c={{ ...t, trial: true }} /></>}
    {t.left_out?.length > 0 && <p className="text-xs mt-2">Izostavljeno zbog prava: {t.left_out.join("; ")}</p>}
    <ul className="text-xs text-[var(--color-muted)] list-disc ml-5 mt-2">
      {[t.candidates_note, t.saved_note, t.card_note, t.clean_note].filter(Boolean).map((x: string) => <li key={x}>{x}</li>)}</ul>
  </div>;
}

export function PhotoTestReport({ r }: { r: any }) {
  const s = r.summary, pk = r.package;
  return (
    <div className="space-y-4">
      <p className="text-xs text-[var(--color-muted)]">Test od {dt(r.ran_at)}{r.by ? ` · ${r.by}` : ""} · verzija teksta v{r.version_no}</p>
      {r.limits && <div className="text-xs rounded-lg border border-[var(--color-line)] bg-white px-3 py-2">
        <b>Mrežni budžet testa:</b> {r.requests} od {r.limits.requests} zahteva · {r.downloaded_mb} od {r.limits.mb} MB
        {" · "}iz memorije testa: {r.cache_hits ?? 0} ({r.cache_mb_saved ?? 0} MB nije ponovo preuzeto)
        {" · "}osnovnu pretragu dobili su {s.basic_search_all ? <b className="text-[var(--color-ok)]">svi proizvodi</b> : <b className="text-[var(--color-err)]">ne svi proizvodi</b>}
        {s.interrupted ? <> · prekinuto ograničenjem: <b className="text-[var(--color-err)]">{s.interrupted}</b></> : null}
        {r.stopped_by_limit ? <div className="text-[var(--color-err)]">{r.stopped_by_limit}</div> : null}</div>}
      {r.library?.used && <p className="text-xs text-[var(--color-muted)]">{r.library.note} Probnih zapisa: {r.library.test_rows ?? "nepoznato"}.</p>}
      {r.library?.used && <LibrarySave lib={r.library} />}
      <div>
        <div className="kicker mb-2">Probni nalaz</div>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
          <Stat n={s.products} label="proizvoda u tekstu" />
          <Stat n={s.with_relevant ?? s.with_candidates} label={s.with_relevant !== undefined ? `sa relevantnim kandidatom (tehnički upotrebljivih: ${s.with_candidates})` : "sa pronađenim kandidatima"} tone="text-[var(--color-ok)]" />
          <Stat n={s.without} label="bez fotografije" tone={s.without ? "text-[var(--color-err)]" : ""} />
          <Stat n={s.confirmed_in_test} label="potvrđeno u testu (test ne radi vizuelnu proveru)" />
        </div>
      </div>
      <div>
        <div className="kicker mb-2">Postojeći paket (slike koje su sada u tekstu)</div>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
          <Stat n={pk.originals} label="originalne fotografije brenda" tone="text-[var(--color-ok)]" />
          <Stat n={pk.empty_product_slots} label={`prazna mesta za proizvode (od ${pk.product_slots})`} tone={pk.empty_product_slots ? "text-[var(--color-err)]" : ""} />
          <Stat n={pk.ai} label="AI fotografije" tone={pk.ai ? "text-[var(--color-warn)]" : ""} />
          <Stat n={pk.stock + pk.owner_uploads} label="Pixabay i tvoje fotografije" />
        </div>
        {pk.featured === "ai" && <p className="text-xs text-[var(--color-warn)] mt-2">Naslovna fotografija ovog paketa je AI.</p>}
      </div>
      <div className="text-xs rounded-lg border border-[#EBD3A0] bg-[#FFF4DC] text-[#7A5A1E] px-3 py-2">
        Svi pronađeni kandidati su <b>nepotvrđeni</b>: test ne plaća AI pregled slika, pa ne može da potvrdi da je na slici baš taj model ili varijanta.
        Oznake „tekst: potpuno / delimično / nepoznato“ su programska provera teksta oko slike (opis, naziv fajla, kartica proizvoda, strukturisani podaci):
        to nije vizuelna potvrda proizvoda ni potvrda prava korišćenja. „Nepoznato“ ne znači pogrešno, ali se nikad ne prikazuje kao potvrđeno.
        Pogodnost za formate računa se samo isecanjem, bez uvećavanja fotografije.
        Vrsta sajta pokazuje gde je fotografija nađena, a ne ko je njen vlasnik. U produkciji Nina uzima samo fotografiju za koju je sigurna da je baš taj model,
        a za tekstove o proizvodima nikad ne stavlja AI ni Pixabay zamenu.</div>
      {r.cover_trial && <CoverTrial t={r.cover_trial} />}
      <div className="space-y-3">{r.products.map((p: any, i: number) => <Product key={i} p={p} />)}</div>
      <ul className="text-xs text-[var(--color-muted)] list-disc ml-5">{r.rules.map((x: string) => <li key={x}>{x}</li>)}</ul>
    </div>);
}

export function PhotoTestButton({ id }: { id: string }) {
  const [open, setOpen] = useState(false); const a = useAsync(); const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["photo-test", id], queryFn: () => api(`/api/articles/${id}/photo-test`) });
  const has = data && data.summary;
  const run = () => a.run(async () => { const r = await post(`/api/articles/${id}/photo-test`); qc.setQueryData(["photo-test", id], r); setOpen(true); });
  return (<>
    <button className="btn btn-ghost justify-center" disabled={a.busy} onClick={run}>{a.busy ? "Nina testira… (do 2 min)" : "Testiraj pronalaženje fotografija"}</button>
    {has && !a.busy && <button className="text-xs underline text-[var(--color-muted)]" onClick={() => setOpen(true)}>
      Poslednji test: {data.summary.with_candidates}/{data.summary.products} proizvoda sa kandidatima ({dt(data.ran_at)})</button>}
    <ErrorBox error={a.error} />
    <p className="text-xs text-[var(--color-muted)]">Besplatno. Ne menja tekst ni slike, ne pokreće druge agente i ništa ne objavljuje.</p>
    <Modal open={open && !!has} onClose={() => setOpen(false)} title="Test pronalaženja fotografija" wide>
      {has && <PhotoTestReport r={data} />}
    </Modal>
  </>);
}


function LibrarySave({ lib }: { lib: { save_state?: string; saved?: boolean | null; error?: string } }) {
  const m = librarySaveText(lib);
  const tone: Record<string, string> = { ok: "text-[var(--color-ok)]", err: "text-[var(--color-err)]", warn: "text-[var(--color-warn)]" };
  return <p className={`text-xs ${tone[m.tone]}`}>{m.text}</p>;
}
