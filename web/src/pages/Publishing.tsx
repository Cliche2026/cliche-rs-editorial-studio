import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post, put } from "../api";
import { CHANNEL_LABELS, useT } from "../i18n";
import { can, useUser } from "../auth";
import { Card, Empty, ErrorBox, Loading, Page, StateBadge, TestBadge, dt, useAsync } from "../components/ui";

export default function Publishing() {
  const t = useT(); const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const { data, isLoading } = useQuery({ queryKey: ["jobs"], queryFn: () => api("/api/publishing/jobs"), refetchInterval: 20_000 });
  const { data: settings } = useQuery({ queryKey: ["settings"], queryFn: () => api("/api/settings") });
  const { data: stories } = useQuery({ queryKey: ["stories"], queryFn: () => api("/api/publishing/stories"), refetchInterval: 30_000 });
  if (isLoading || !settings) return <Loading />;
  const act = (p: string) => x.run(async () => { await post(p); qc.invalidateQueries(); });
  const paused = settings.publishing_paused;
  return (
    <Page kicker="Agent 07 · provera pre svake objave" title={t("publishing")} actions={can(u, "publish_control") && <>
      <button className={`btn btn-sm ${paused ? "btn-gold" : "btn-danger"}`} onClick={() => x.run(async () => { await put("/api/settings/publishing_paused", { value: !paused }); qc.invalidateQueries(); })}>{paused ? "Nastavi objavljivanje" : "Pauziraj sve objave"}</button>
      <button className="btn btn-ghost btn-sm" onClick={() => act("/api/publishing/run")}>Obradi dospele objave</button></>}>
      <ErrorBox error={x.error} />
      {!!stories?.length && <Card>
        <h3 className="font-semibold mb-1">Story čeka tebe</h3>
        <p className="text-sm text-[var(--color-muted)] mb-3">Instagram ne dozvoljava da Studio doda Link nalepnicu, pa Story objavljuješ ti: preuzmi kadrove, objavi ih iz Instagram aplikacije i dodaj Link nalepnicu sa tekstom „cliche.rs“ i adresom teksta. Mesto za nalepnicu je ostavljeno ispod naslova.</p>
        <div className="space-y-4">{stories.map((h: any) => <div key={h.id} className="border border-[var(--color-line)] rounded p-3">
          <div className="flex flex-wrap items-center gap-2 mb-2"><span className="font-medium">{(h.article_title || "").replace("[TEST] ", "")}</span>
            {h.mode === "simulated" && <TestBadge label={t("simulated")} />}<span className="text-xs text-[var(--color-muted)]">{dt(h.created_at)}</span></div>
          <div className="flex gap-2 overflow-x-auto mb-2">{h.frames.map((f: any, i: number) => <a key={f.asset_id} href={f.url} download={`story-${i + 1}.png`} title="Preuzmi kadar">
            <img src={f.url} alt={`Kadar ${i + 1}`} className="h-40 rounded" /></a>)}</div>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span>Link nalepnica: <b>{h.sticker_text}</b> →</span><a className="underline break-all" href={h.article_url} target="_blank" rel="noreferrer">{h.article_url}</a>
            <button className="btn btn-ghost btn-sm" onClick={() => navigator.clipboard?.writeText(h.article_url)}>Kopiraj link</button>
            {can(u, "publish_control") && <button className="btn btn-gold btn-sm" onClick={() => act(`/api/publishing/stories/${h.id}/posted`)}>Objavio sam</button>}
          </div></div>)}</div>
      </Card>}
      <Card>
        <p className="text-sm text-[var(--color-muted)] mb-3">Svaka objava prolazi proveru u bazi: važeće odobrenje za tačnu verziju (hash), termin, pauze, ovlašćenje za rad uživo i da isti sadržaj već nije objavljen. Ako kanal ne potvrdi objavu, ona dobija status „Nepoznat ishod“ i ne ponavlja se dok se ne proveri.</p>
        {!data.length ? <Empty /> : <div className="scroll-x"><table className="tbl"><thead><tr><th>Sadržaj</th><th>Kanal</th><th>Režim</th><th>Termin</th><th>Status</th><th>Pokušaji</th><th></th></tr></thead><tbody>
          {data.map((j: any) => <tr key={j.id}><td className="max-w-[280px]"><div className="truncate">{(j.title || "").replace("[TEST] ", "")}</div>{j.last_error && <div className="text-xs text-[var(--color-err)]">{j.last_error}</div>}
            {j.external_url && <a className="text-xs underline" href={j.external_url} target="_blank" rel="noreferrer">{j.external_url}</a>}</td>
            <td>{CHANNEL_LABELS[j.channel]}</td><td>{j.mode === "simulated" ? <TestBadge label={t("simulated")} /> : <span className="badge badge-ok">{t("live")}</span>}</td>
            <td className="whitespace-nowrap">{dt(j.scheduled_for)}</td><td><StateBadge s={j.state} /></td><td>{j.attempts}/{j.max_attempts}</td>
            <td className="whitespace-nowrap">{can(u, "publish_control") && j.state === "unknown" && <button className="btn btn-gold btn-sm" onClick={() => act(`/api/publishing/jobs/${j.id}/reconcile`)}>Proveri na kanalu</button>}
              {can(u, "publish_control") && j.state === "failed" && !String(j.last_error || "").startsWith("gate:") && j.attempts < j.max_attempts && <button className="btn btn-ghost btn-sm" onClick={() => act(`/api/publishing/jobs/${j.id}/retry`)}>Ponovi</button>}</td></tr>)}
        </tbody></table></div>}
      </Card>
    </Page>
  );
}
