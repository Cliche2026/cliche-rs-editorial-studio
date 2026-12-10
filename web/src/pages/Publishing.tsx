import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post, put } from "../api";
import { CHANNEL_LABELS, useT } from "../i18n";
import { can, useUser } from "../auth";
import { Card, Empty, ErrorBox, Loading, Page, StateBadge, TestBadge, dt, useAsync } from "../components/ui";

export default function Publishing() {
  const t = useT(); const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const { data, isLoading } = useQuery({ queryKey: ["jobs"], queryFn: () => api("/api/publishing/jobs"), refetchInterval: 20_000 });
  const { data: settings } = useQuery({ queryKey: ["settings"], queryFn: () => api("/api/settings") });
  if (isLoading || !settings) return <Loading />;
  const act = (p: string) => x.run(async () => { await post(p); qc.invalidateQueries(); });
  const paused = settings.publishing_paused;
  return (
    <Page kicker="Agent 07 · provera pre svake objave" title={t("publishing")} actions={can(u, "publish_control") && <>
      <button className={`btn btn-sm ${paused ? "btn-gold" : "btn-danger"}`} onClick={() => x.run(async () => { await put("/api/settings/publishing_paused", { value: !paused }); qc.invalidateQueries(); })}>{paused ? "Nastavi objavljivanje" : "Pauziraj sve objave"}</button>
      <button className="btn btn-ghost btn-sm" onClick={() => act("/api/publishing/run")}>Obradi dospele objave</button></>}>
      <ErrorBox error={x.error} />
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
