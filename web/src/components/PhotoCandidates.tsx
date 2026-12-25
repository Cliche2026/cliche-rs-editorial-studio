// Owner 2026-12-25: relevant photos Nina found but did not use on her own. Each one says what it shows, where it comes
// from and what is known about the permission; the owner decides. Taking one is free.
import { useState } from "react";
import { post } from "../api";
import { ErrorBox, useAsync } from "./ui";

const RIGHTS: Record<string, [string, string]> = {
  potvrdjeno: ["badge-ok", "Dozvola potvrđena licencom"], nije_utvrdjeno: ["badge-gold", "Dozvola još nije utvrđena"], zabranjeno: ["badge-err", "Ne sme da se koristi"],
};
const IDENTITY: Record<string, string> = {
  tacan: "Nina potvrđuje da je to taj proizvod", slican: "Moguće drugi model ili varijanta", nesigurno: "Nina nije sigurna šta je na fotografiji", neprovereno: "Nije posebno provereno",
};

export function PhotoCandidates({ id, list, onDone }: { id: string; list: any[]; onDone: () => void }) {
  if (!list?.length) return null;
  return <section className="mt-6 pt-4 border-t border-[var(--color-line)]">
    <h3 className="text-lg">Predlozi fotografija ({list.length})</h3>
    <p className="text-xs text-[var(--color-muted)] mb-3">Nina ih je našla, ali ih nije sama upotrebila. Tvoj izbor je urednički: stvarnu dozvolu za tuđu fotografiju i dalje potvrđuješ pri odobravanju.</p>
    <div className="grid sm:grid-cols-2 gap-3">{list.map(x => <Candidate key={x.id} id={id} x={x} onDone={onDone} />)}</div>
  </section>;
}

function Candidate({ id, x, onDone }: { id: string; x: any; onDone: () => void }) {
  const a = useAsync();
  const [ok, setOk] = useState(false);
  const [cls, label] = RIGHTS[x.rights_state] || ["", x.rights_state];
  const banned = x.rights_state === "zabranjeno";
  const mustCheck = x.identity !== "tacan" && !x.stock;
  const go = (path: string, body: any = {}) => a.run(async () => { await post(`/api/articles/${id}/photo-candidates/${x.id}/${path}`, body); onDone(); });
  const use = (place: string) => go("use", { place, identity_checked: ok });
  const blocked = a.busy || (mustCheck && !ok);
  return <div className="rounded-lg border border-[var(--color-line)] overflow-hidden text-xs">
    {x.preview_url && <img src={x.preview_url} alt={x.product} loading="lazy" className="w-full aspect-[4/3] object-cover bg-[var(--color-ivory-2)]" />}
    <div className="p-3 grid gap-1.5">
      <b className="text-sm leading-tight">{x.product || "Fotografija uz tekst"}</b>
      <div><span className={`badge ${cls}`}>{label}</span></div>
      <div>{x.stock ? "Atmosfera, ne prikazuje konkretan proizvod" : IDENTITY[x.identity]}{x.width ? ` · ${x.width}×${x.height || "?"}` : ""}</div>
      <div className="text-[var(--color-muted)]">{x.publisher}{x.page_url && <> · <a className="underline" href={x.page_url} target="_blank" rel="noreferrer noopener">otvori izvor</a></>}</div>
      <div className="text-[var(--color-muted)]">{x.rights_note}</div>
      <div className="text-[var(--color-muted)]">Predlog: {x.proposed_use === "naslovna" ? "naslovna, krop 16:9" : x.placement ? `u tekstu, uz „${x.placement.replace(/^¶\s*/, "")}“, bez obrade` : "u tekstu, bez obrade"}.</div>
      {!banned && mustCheck && <label className="flex gap-1.5 items-start"><input type="checkbox" className="mt-0.5" checked={ok} onChange={e => setOk(e.target.checked)} />
        <span>Pogledala sam izvor: to je baš taj proizvod ili mesto.</span></label>}
      <ErrorBox error={a.error} />
      <div className="flex flex-wrap gap-1.5 mt-1">
        {!banned && x.downloadable && <><button className="btn btn-primary btn-sm" disabled={blocked} onClick={() => use("u_tekstu")}>U tekst</button>
          <button className="btn btn-ghost btn-sm" disabled={blocked} onClick={() => use("naslovna")}>Naslovna</button></>}
        <button className="btn btn-ghost btn-sm" disabled={a.busy} onClick={() => go("dismiss")}>Skloni</button></div>
    </div></div>;
}
