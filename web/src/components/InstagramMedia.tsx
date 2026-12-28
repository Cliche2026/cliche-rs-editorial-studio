// Owner 2026-12-28 (Nina V10): Instagram posts and Reels of the text's products, found on the brands' OFFICIAL
// accounts through the official Instagram API. Nothing is used on the networks or saved as a file until the owner
// records the permission for that one post; an allowed video is then kept in the Studio for Reels and TikTok.
import { useState } from "react";
import { post } from "../api";
import { ErrorBox, useAsync } from "./ui";

const KIND: Record<string, string> = { objava: "Objava", reel: "Reel", video: "Video", karusel: "Karusel" };
const RIGHTS: Record<string, [string, string]> = {
  nepoznato: ["badge-gold", "Prava nisu utvrđena"], u_proveri: ["badge-gold", "U proveri"],
  dozvoljeno: ["badge-ok", "Dozvoljeno"], odbijeno: ["badge-err", "Ne koristi se"],
};

export function InstagramMedia({ list, canDecide, onDone }: { list: any[]; canDecide: boolean; onDone: () => void }) {
  if (!list?.length) return null;
  return <section className="mt-6 pt-4 border-t border-[var(--color-line)]">
    <h3 className="text-lg">Instagram i video sa zvaničnih naloga ({list.length})</h3>
    <p className="text-xs text-[var(--color-muted)] mb-3">Nina ih je našla na zvaničnim nalozima brendova i proverila po opisu da prikazuju baš taj proizvod.
      Ništa se ne koristi na mrežama dok ne upišeš dozvolu; dozvoljen video se čuva u Studiju za buduće Reels i TikTok objave.</p>
    <div className="grid sm:grid-cols-2 gap-3">{list.map(x => <Item key={x.id} x={x} canDecide={canDecide} onDone={onDone} />)}</div>
  </section>;
}

function Item({ x, canDecide, onDone }: { x: any; canDecide: boolean; onDone: () => void }) {
  const a = useAsync();
  const [note, setNote] = useState("");
  const [cls, label] = RIGHTS[x.rights_status] || ["", x.rights_status];
  const set = (status: string) => a.run(async () => { await post(`/api/media-library/${x.id}/rights`, { status, note }); onDone(); });
  return <div className="rounded-lg border border-[var(--color-line)] p-3 text-xs grid gap-1.5">
    <b className="text-sm leading-tight">{KIND[x.media_kind] || x.media_kind} · {x.product}</b>
    <div><span className={`badge ${cls}`}>{label}</span> {x.match_level === "tacan" ? "Tačan proizvod (po opisu)" : "Model potvrđen, varijanta ne"}</div>
    <div className="text-[var(--color-muted)]">@{x.account}{x.posted_at ? ` · ${String(x.posted_at).slice(0, 10)}` : ""} · <a className="underline" href={x.permalink} target="_blank" rel="noreferrer noopener">otvori na Instagramu</a></div>
    {x.caption && <div className="text-[var(--color-muted)] line-clamp-3">{x.caption}</div>}
    {["reel", "video"].includes(x.media_kind) && <div className="text-[var(--color-muted)]">
      {x.video_url ? <a className="underline" href={x.video_url} target="_blank" rel="noreferrer noopener">Sačuvan video</a>
        : x.file_available ? "Video može da se sačuva kad upišeš dozvolu." : "Instagram ne daje datoteku ovog videa: ostaje link."}
      {x.save_error && <div>{x.save_error}</div>}</div>}
    {canDecide && <div className="grid gap-1.5 mt-1">
      <input className="input !text-xs" placeholder="Odakle je dozvola (ugovor, mejl brenda…)" value={note} onChange={e => setNote(e.target.value)} />
      <div className="flex gap-2 flex-wrap">
        <button className="btn btn-sm" disabled={a.busy} onClick={() => set("dozvoljeno")}>Dozvoljeno</button>
        <button className="btn btn-ghost btn-sm" disabled={a.busy} onClick={() => set("u_proveri")}>U proveri</button>
        <button className="btn btn-ghost btn-sm" disabled={a.busy} onClick={() => set("odbijeno")}>Ne koristi</button>
      </div></div>}
    <ErrorBox error={a.error} />
  </div>;
}
