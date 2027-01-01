import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { renderMarkdown } from "../markdown";
import { api, patch, post } from "../api";
import { CHANNEL_LABELS, useT } from "../i18n";
import { can, useUser } from "../auth";
import { BodyWithImages, ThirdPartyNote } from "../components/BodyWithImages";
import { PhotoCandidates } from "../components/PhotoCandidates";
import { InstagramMedia } from "../components/InstagramMedia";
import { InstagramStatus, PhotoEdits, PhotoFromLink, VisualQc } from "../components/NinaVisuals";
import { PhotoTestButton } from "../components/PhotoTest";
import { Citations, ProductLinks } from "../components/ProductLinks";
import { RevisionButton, RevisionNotes } from "../components/Revision";
import { SocialPhotos } from "../components/SocialPhotos";
import { RefreshButton } from "../components/SocialRefresh";
import { Card, Empty, ErrorBox, Loading, Modal, Page, StateBadge, Tabs, TestBadge, dt, eur, useAsync } from "../components/ui";

export default function Approvals() {
  const t = useT();
  const [filter, setFilter] = useState("awaiting_approval,needs_human_decision");
  const { data, isLoading } = useQuery({ queryKey: ["articles", filter], queryFn: () => api(`/api/articles?state=${filter}`) });
  return (
    <Page kicker="Urednička odluka" title={t("approvals")}>
      <Tabs active={filter} onChange={setFilter} tabs={[["awaiting_approval,needs_human_decision", "Čeka odluku"], ["approved,scheduled", "Odobreno i zakazano"],
        ["published", "Objavljeno"], ["rejected", "Odbijeno"], ["qc_review,revision,writing,visuals,social_prep", "U izradi"]]} />
      {isLoading ? <Loading /> : !data?.length ? <Empty /> :
        <div className="grid gap-3">{data.map((a: any) => (
          <Link key={a.id} to={`/approvals/${a.id}`} className="card p-4 flex flex-wrap items-center gap-3 hover:border-[var(--color-ink)]">
            <div className="flex-1 min-w-[220px]"><div className="kicker !text-[10px]">{[a.category_parent, a.category || "Cliché"].filter(Boolean).join(" › ")} · {a.kind === "horoscope" ? "Horoskop" : "Članak"} · v{a.version_no}</div>
              <div className="serif text-xl leading-tight">{a.title}</div></div>
            <div className="flex gap-2 items-center"><TestBadge on={a.is_test} />{a.qc && <span className="badge">QC: {a.qc}</span>}<StateBadge s={a.state} /></div>
            <div className="text-xs text-[var(--color-muted)] w-28 text-right">{dt(a.updated_at)}</div>
          </Link>))}</div>}
    </Page>
  );
}

function toLocalInput(d: Date) { const p = (n: number) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; }
function nextSlot() { const d = new Date(); d.setMinutes(0, 0, 0); d.setHours(d.getHours() + 2); return toLocalInput(d); }

export function ApprovalDetail() {
  const { id } = useParams(); const t = useT(); const u = useUser(); const qc = useQueryClient(); const a = useAsync();
  const { data, isLoading } = useQuery({ queryKey: ["article", id], queryFn: () => api(`/api/articles/${id}`) });
  const [tab, setTab] = useState("preview");
  const [when, setWhen] = useState(nextSlot());
  const [comment, setComment] = useState("");
  const [editing, setEditing] = useState(false);
  const [viewVersion, setViewVersion] = useState<any>(null);
  // owner 2026-12-21: a tick counts only for what she looked at — the links of THIS version, the photos with THESE ids;
  // a new version or a changed photo shows an unticked box again
  const [okUnsafeFor, setOkUnsafeFor] = useState("");
  const [okPhotosFor, setOkPhotosFor] = useState("");
  const [okVideosFor, setOkVideosFor] = useState("");
  if (isLoading || !data) return <Loading />;
  const { article: art, version: v } = data;
  const refresh = () => { qc.invalidateQueries(); };
  const act = (path: string, body: any = {}) => a.run(async () => { await post(path, body); refresh(); });
  const canApprove = can(u, "approve");
  const inReview = ["awaiting_approval", "needs_human_decision"].includes(art.state);
  const danger = (data.unsafe_links || []).filter((x: any) => x.level === "opasno");
  const toReview = (data.unsafe_links || []).filter((x: any) => x.level !== "opasno");
  const working = ["writing", "qc_review", "revision", "visuals", "social_prep"].includes(art.state);
  const primary = data.assets.find((x: any) => x.active && x.is_primary) || data.assets.find((x: any) => x.active && x.mime?.startsWith("image/"));
  const review = data.reviews[0];
  const photoRights: any[] = data.photo_rights || [];
  const photosKey = photoRights.map((x: any) => x.id).join(",");
  const okUnsafe = !!v?.id && okUnsafeFor === v.id;
  const okPhotos = photosKey !== "" && okPhotosFor === photosKey;
  const videoReview: any[] = data.video_review || [];
  const videosKey = videoReview.map((x: any) => x.id).join(",");
  const okVideos = videosKey !== "" && okVideosFor === videosKey;
  const confirmBody = { confirm_link_review: okUnsafe, confirm_photo_ids: okPhotos ? photoRights.map((x: any) => x.id) : [],
                        confirm_video_ids: okVideos ? videoReview.map((x: any) => x.id) : [] };
  const extra = v?.extra || {};
  return (
    <Page kicker={`${[art.category_parent, art.category || "Cliché"].filter(Boolean).join(" › ")} · v${v?.version_no}`} title={(v?.headline || art.title)}
      actions={<><Link to="/approvals" className="btn btn-ghost btn-sm">← {t("approvals")}</Link><StateBadge s={art.state} /><TestBadge on={art.is_test} /></>}>
      <ErrorBox error={a.error} />
      {working && <div className="card p-3 mb-4 text-sm border-[var(--color-warn)]">
        <b>Paket je još u izradi</b> (trenutno: <StateBadge s={art.state} />). Tekst, vizuali i objave za mreže stižu zajedno na pregled
        kad sve bude gotovo; tada dobijaš obaveštenje „Sve je spremno za pregled“.</div>}
      <div className="grid lg:grid-cols-[1fr_340px] gap-6">
        <div className="min-w-0">
          <Tabs active={tab} onChange={setTab} tabs={[["preview", t("preview")], ["social", `${t("social")} (${data.social.length})`], ["seo", "SEO i izvori"],
            ["qc", t("qc")], ["versions", `${t("versions")} (${data.versions.length})`], ["log", "Istorija"]]} />
          {tab === "preview" && <article className="card p-5 md:p-8">
            {art.meta?.visual_note && <div className="text-sm mb-4 rounded-lg border border-[#EBD3A0] bg-[#FFF4DC] text-[#7A5A1E] px-3 py-2"><b>Slike:</b> {art.meta.visual_note}</div>}
            {art.kind === "article" && <VisualQc qc={art.meta?.visual_qc} />}
            {primary && <div className="mb-6"><img src={primary.url} className="w-full rounded-xl border border-[var(--color-line)]" alt={primary.alt_text} /><ThirdPartyNote a={primary} /></div>}
            <div className="kicker mb-2">{[art.category_parent, art.category || "Cliché"].filter(Boolean).join(" › ")}</div>
            <h1 className="text-3xl md:text-5xl leading-tight">{v.headline}</h1>
            {v.subtitle && <div className="serif text-xl md:text-2xl text-[var(--color-ink-2)] mt-3" dangerouslySetInnerHTML={{ __html: renderMarkdown(v.subtitle) }} />}
            {v.intro && <div className="mt-5 text-lg font-medium leading-relaxed prose-cliche" dangerouslySetInnerHTML={{ __html: renderMarkdown(v.intro) }} />}
            <div className="mt-4"><BodyWithImages parts={data.body_parts} body={v.body_md}
              md={(text, k) => <div key={k} className="prose-cliche" dangerouslySetInnerHTML={{ __html: renderMarkdown(text) }} />}
              onRemove={can(u, "edit_content") && !["published", "publishing"].includes(art.state)
                ? (assetId) => confirm("Ukloniti ovu sliku iz teksta?") && act(`/api/articles/${id}/assets/${assetId}/remove`) : undefined}
              replace={can(u, "edit_content") && !["published", "publishing"].includes(art.state)
                ? (assetId) => <InlinePhoto id={id!} body={v.body_md} replaceId={assetId} onDone={refresh} /> : undefined} /></div>
            {can(u, "edit_content") && !["published", "publishing"].includes(art.state) &&
              <div className="mt-3 flex flex-wrap gap-2 items-start"><InlinePhoto id={id!} body={v.body_md} onDone={refresh} />
                {art.kind === "article" && <PhotoFromLink id={id!} products={extra.products || []}
                  heads={(v.body_md || "").split("\n").filter((l: string) => /^#{2,4}\s/.test(l)).map((l: string) => l.replace(/^#{2,4}\s+/, "").trim())} onDone={refresh} />}</div>}
            {can(u, "edit_content") && !["published", "publishing"].includes(art.state) &&
              <PhotoCandidates id={id!} list={data.photo_candidates} onDone={refresh} />}
            {art.kind === "article" && <InstagramMedia list={data.instagram_media} canDecide={canApprove} onDone={refresh} />}
            {art.kind === "article" && canApprove && !["published", "publishing"].includes(art.state) && <PhotoEdits id={id!} onDone={refresh} />}
            {art.kind === "article" && canApprove && <InstagramStatus />}
            {art.kind === "article" && <ProductLinks art={art} v={v} canCheck={can(u, "edit_content")} onDone={refresh} />}
            {art.kind === "horoscope" && extra.ephemeris && <div className="mt-6 text-xs text-[var(--color-muted)]">Astro podaci (astronomy-engine): Mesec u znaku {extra.ephemeris.moon?.sign_sr}; retrogradno: {(extra.ephemeris.retrograde || []).join(", ") || "—"}</div>}
          </article>}
          {tab === "social" && art.meta?.social_note && <div className="text-sm mb-4 rounded-lg border border-[#EBD3A0] bg-[#FFF4DC] text-[#7A5A1E] px-3 py-2"><b>Mreže:</b> {art.meta.social_note}</div>}
          {tab === "social" && !working && <details className="card p-4 mb-4"><summary className="cursor-pointer font-semibold text-sm">Fotografije za mreže</summary>
            <div className="mt-3"><SocialPhotos text={{ article_id: id! }} canRebuild={!["publishing", "rejected"].includes(art.state)} /></div></details>}
          {tab === "social" && <div className="grid md:grid-cols-2 gap-4">{data.social.length === 0 ? <Empty /> : data.social.map((s: any) => <SocialCard key={s.id} s={s} onChange={refresh} />)}
            {(data.reel_cover_url || can(u, "edit_content")) && <Card title="Reel / kratki video — naslovna">
              {data.reel_cover_url && <img src={data.reel_cover_url} alt="Naslovna za Reel" className="w-48 rounded-lg border border-[var(--color-line)]" />}
              {art.meta?.reel_concept && <p className="text-sm mt-3">{art.meta.reel_concept}</p>}
              <p className="text-xs text-[var(--color-muted)] mt-2">Reel se ne objavljuje automatski (nema videa). Ovu naslovnu, sa naslovom teksta na dnu, koristiš kad ga postavljaš.</p>
              {data.reel_cover_url && <a href={data.reel_cover_url} download className="btn btn-ghost btn-sm mt-3">Preuzmi naslovnu</a>}
              {can(u, "edit_content") && !["publishing", "rejected"].includes(art.state) && <ReelPhotoPicker id={id!} onDone={refresh} />}
              {Object.entries(data.videos || {}).map(([k, url]: any) => <div key={k} className="mt-3"><div className="label">{k === "reels_video" ? "Reels video" : "TikTok video"}</div>
                <video src={url} controls className="w-48 rounded-lg border border-[var(--color-line)]" />
                {art.meta?.[k]?.readability_note && <p className="text-xs text-[var(--color-warn)] mt-1">{art.meta[k].readability_note}</p>}</div>)}
              {can(u, "edit_content") && !["published", "publishing"].includes(art.state) && <CleanVideo id={id!} onDone={refresh} />}</Card>}</div>}
          {tab === "seo" && <Card>
            <dl className="grid sm:grid-cols-[160px_1fr] gap-x-4 gap-y-3 text-sm">
              <dt className="text-[var(--color-muted)]">SEO naslov</dt><dd>{v.seo_title} <span className="text-xs text-[var(--color-muted)]">({v.seo_title?.length})</span></dd>
              <dt className="text-[var(--color-muted)]">Meta opis</dt><dd>{v.meta_description} <span className="text-xs text-[var(--color-muted)]">({v.meta_description?.length})</span></dd>
              <dt className="text-[var(--color-muted)]">Slug</dt><dd className="font-mono text-xs">cliche.rs/{v.slug}/</dd>
              <dt className="text-[var(--color-muted)]">Tagovi</dt><dd>{(v.tags || []).map((x: string) => <span key={x} className="badge mr-1">{x}</span>)}</dd>
              <dt className="text-[var(--color-muted)]">Izvori</dt><dd>{(v.sources || []).length === 0 ? "—" : <ul className="space-y-1">{v.sources.map((s: any, i: number) =>
                <li key={i}><a href={s.url} target="_blank" rel="noreferrer noopener" className="underline">{s.title || s.url}</a> <span className="text-xs text-[var(--color-muted)]">{s.publication} {s.published_at?.slice(0, 10)}</span></li>)}</ul>}</dd>
              {art.kind === "article" && <><dt className="text-[var(--color-muted)]">Citati iz pretrage</dt><dd><Citations art={art} v={v} /></dd></>}
              <dt className="text-[var(--color-muted)]">Interni linkovi</dt><dd>{(v.internal_links || []).map((l: any, i: number) => <div key={i}>{l.title}</div>)}{!v.internal_links?.length && "—"}</dd>
              <dt className="text-[var(--color-muted)]">Vizuelni brif</dt><dd>{v.visual_brief}</dd>
              <dt className="text-[var(--color-muted)]">Ugao za mreže</dt><dd>{v.social_angle}</dd>
              {data.topic && <><dt className="text-[var(--color-muted)]">Tema</dt><dd>{data.topic.headline} — {data.topic.angle}</dd></>}
              {art.meta?.reel_concept && <><dt className="text-[var(--color-muted)]">Ideja za Reel</dt><dd>{art.meta.reel_concept}</dd></>}
              {art.meta?.tiktok_video_concept && <><dt className="text-[var(--color-muted)]">Ideja za TikTok video</dt><dd>{art.meta.tiktok_video_concept}</dd></>}
              {art.meta?.stuck_reason && <><dt className="text-[var(--color-err)]">Nije urađeno</dt><dd className="text-[var(--color-err)]">{art.meta.stuck_reason}</dd></>}
              {art.meta?.qc_warning && <><dt className="text-[var(--color-err)]">Upozorenje kontrole</dt><dd className="text-[var(--color-err)]">{art.meta.qc_warning}</dd></>}
              {art.meta?.visual_note && <><dt className="text-[var(--color-warn)]">Slike</dt><dd className="text-[var(--color-warn)]">{art.meta.visual_note}</dd></>}
              {art.meta?.cover_note && <><dt className="text-[var(--color-warn)]">Nova naslovna</dt><dd className="text-[var(--color-warn)]">{art.meta.cover_note}</dd></>}
              {art.meta?.qc_note && <><dt className="text-[var(--color-warn)]">Napomena kontrole</dt><dd className="text-[var(--color-warn)]">{art.meta.qc_note}</dd></>}
              {art.meta?.qc_link_note && <><dt className="text-[var(--color-warn)]">Linkovi proizvoda</dt><dd className="text-[var(--color-warn)]">{art.meta.qc_link_note}</dd></>}
            </dl>
          </Card>}
          {tab === "qc" && <div className="space-y-4">{data.reviews.length === 0 ? <Empty /> : data.reviews.map((r: any) => (
            <Card key={r.id} title={<span>v{r.version_no} · {r.recommendation === "pass" ? "Prošlo" : r.recommendation === "revise" ? "Potrebne izmene" : "Odbijeno"} <span className="badge ml-2">rizik: {r.risk_level}</span></span>}>
              <p className="text-sm mb-3">{r.summary}</p>
              {Object.keys(r.scores || {}).length > 0 && <div className="flex flex-wrap gap-2 mb-3">{Object.entries(r.scores).map(([k, s]: any) => <span key={k} className="badge">{k}: {s}</span>)}</div>}
              {(r.issues || []).map((i: any, n: number) => <div key={n} className="text-sm py-1.5 border-t border-[var(--color-line)]"><span className={`badge mr-2 ${i.severity === "high" ? "badge-err" : i.severity === "medium" ? "badge-gold" : ""}`}>{i.severity}</span>{i.problem} {i.suggestion && <span className="text-[var(--color-muted)]">→ {i.suggestion}</span>}</div>)}
              <details className="mt-3 text-sm"><summary className="cursor-pointer text-[var(--color-muted)]">Automatske provere ({(r.deterministic_checks || []).filter((c: any) => !c.ok).length} upozorenja)</summary>
                {(r.deterministic_checks || []).map((c: any) => <div key={c.check} className="py-1">{c.ok ? "✓" : "✗"} {c.check} {!c.ok && <span className="text-[var(--color-muted)]">— {c.message}</span>}</div>)}</details>
            </Card>))}</div>}
          {tab === "versions" && <Card>{data.versions.map((x: any) => (
            <div key={x.id} className="flex flex-wrap items-center gap-3 py-2 border-b border-[var(--color-line)] last:border-0 text-sm">
              <b className="w-10">v{x.version_no}</b><span className="flex-1">{x.author_kind === "human" ? `👤 ${x.author_name}` : `AI · ${x.author_agent_key}`} — {x.change_note}</span>
              <span className="text-xs font-mono text-[var(--color-muted)]">{x.content_hash.slice(0, 10)}</span><span className="text-xs text-[var(--color-muted)]">{dt(x.created_at)}</span>
              <button className="btn btn-ghost btn-sm" onClick={async () => setViewVersion(await api(`/api/articles/${id}/versions/${x.id}`))}>{t("preview")}</button>
              {can(u, "edit_content") && x.id !== v?.id && !["published", "publishing", "writing"].includes(art.state) && <button className="btn btn-ghost btn-sm" disabled={a.busy}
                title="Besplatno: pravi novu verziju sa ovim tekstom. Istorija ostaje cela."
                onClick={() => confirm(`Vratiti verziju ${x.version_no}? Sadašnji tekst ostaje u istoriji.`) && act(`/api/articles/${id}/versions/${x.id}/restore`)}>Vrati ovu verziju</button>}</div>))}</Card>}
          {tab === "log" && <Card>
            <h3 className="text-lg mb-2">Odluke</h3>{data.approvals.length === 0 ? <Empty /> : data.approvals.map((p: any) => <div key={p.id} className="text-sm py-1">{dt(p.created_at)} · <b>{p.decision}</b> · {p.approver} · {CHANNEL_LABELS[p.channel]} {p.valid ? <span className="badge badge-ok">važeće</span> : p.invalidated_reason && <span className="badge">poništeno: {p.invalidated_reason}</span>} {p.comment && `— ${p.comment}`}</div>)}
            <h3 className="text-lg mt-4 mb-2">Objave</h3>{data.jobs.length === 0 ? <Empty /> : data.jobs.map((j: any) => <div key={j.id} className="text-sm py-1">{CHANNEL_LABELS[j.channel]} · <StateBadge s={j.state} /> · {j.mode === "simulated" ? t("simulated") : t("live")} · {dt(j.scheduled_for)} {j.last_error && <span className="text-[var(--color-err)]">{j.last_error}</span>}</div>)}
            <h3 className="text-lg mt-4 mb-2">AI pozivi ({eur(data.cost_eur, 4)})</h3>{data.runs.map((r: any) => <div key={r.id} className="text-sm py-0.5">{dt(r.created_at)} · {r.name_sr} · {r.provider}/{r.model} · {eur(r.actual_cost_eur, 4)} · <StateBadge s={r.status} /></div>)}
          </Card>}
        </div>
        <aside className="space-y-4 lg:sticky lg:top-4 self-start">
          {canApprove && art.state === "published" && <Card title="Društvene mreže">
            <p className="text-xs text-[var(--color-muted)] mb-3">Nove objave za ovaj tekst. Članak na sajtu se ne menja, a stare objave ostaju u istoriji.</p>
            <RefreshButton text={{ article_id: id! }} className="w-full" /></Card>}
          {canApprove && art.state === "revision" && <Card title="Revizija čeka početak">
            <p className="text-xs text-[var(--color-muted)] mb-3">Dok Milica ili horoskop agent ne počne da piše, reviziju možeš da zaustaviš. Tekst ostaje kakav jeste i ništa se ne plaća.</p>
            <button className="btn btn-ghost btn-sm w-full justify-center" disabled={a.busy} onClick={() => act(`/api/articles/${id}/revision/cancel`)}>Zaustavi reviziju</button></Card>}
          {canApprove && inReview && <Card title="Odluka">
            <RevisionNotes art={art} v={v} />
            {data.origin && <p className={`text-xs mb-3 ${data.origin.by === "user" || data.origin.by === "schedule" ? "text-[var(--color-muted)]" : "text-[var(--color-err)]"}`}>{data.origin.label}</p>}
            {danger.length > 0 && <div className="text-xs mb-3 rounded-lg border border-[#E8C5BF] bg-[#F8E9E6] text-[#8A3328] px-3 py-2">
              <b>Link sa tajnim podatkom ili privatnom adresom ne sme na portal.</b> Ukloni tajni deo ili zameni link kroz „Izmeni tekst“; original ostaje u zaštićenoj istoriji verzija. Do tada odobrenje nije moguće.
              <ul className="list-disc ml-4 mt-1">{danger.map((x: any, i: number) => <li key={i}>„{x.text}“ · {x.url} · {x.reasons.join(", ")}</li>)}</ul></div>}
            {toReview.length > 0 && <div className="text-xs mb-3 rounded-lg border border-[#E9D9B5] bg-[#FBF4E4] text-[#7A5A16] px-3 py-2">
              <b>Linkovi koje treba pogledati pre objave.</b> Mogu sadržati tajni podatak; Studio ih nije menjao.
              <ul className="list-disc ml-4 mt-1">{toReview.map((x: any, i: number) => <li key={i}>„{x.text}“ · {x.url} · {x.reasons.join(", ")}</li>)}</ul>
              <label className="flex gap-2 items-start mt-2"><input type="checkbox" checked={okUnsafe} onChange={e => setOkUnsafeFor(e.target.checked ? v.id : "")} />
                <span>Pogledala sam ove linkove: nema tajnih podataka.</span></label></div>}
            {videoReview.length > 0 && <div className="text-xs mb-3 rounded-lg border border-[#E9D9B5] bg-[#FBF4E4] text-[#7A5A16] px-3 py-2">
              <b>Video traži obaveznu ručnu kontrolu</b>
              <ul className="list-disc ml-4 mt-1">{videoReview.map((x: any) => <li key={x.id}>{x.label}</li>)}</ul>
              <label className="flex gap-2 items-start mt-2"><input type="checkbox" checked={okVideos} onChange={e => setOkVideosFor(e.target.checked ? videosKey : "")} />
                <span>Pogledala sam ceo video: naslov, kategorija i logo se vide od početka do kraja.</span></label></div>}
            {photoRights.length > 0 && <div className="text-xs mb-3 rounded-lg border border-[#E9D9B5] bg-[#FBF4E4] text-[#7A5A16] px-3 py-2">
              <b>Tuđe fotografije: dozvola nije potvrđena.</b> Biblioteka brendova beleži izvore, a ne dozvolu za konkretnu fotografiju. Izvori su uz svaku fotografiju u pregledu.
              <ul className="list-disc ml-4 mt-1">{photoRights.map((x: any) => <li key={x.id}>{x.label}</li>)}</ul>
              <label className="flex gap-2 items-start mt-2"><input type="checkbox" checked={okPhotos} onChange={e => setOkPhotosFor(e.target.checked ? photosKey : "")} />
                <span>Proverila sam stvarnu dozvolu za baš ove fotografije: za objavu na portalu{photoRights.some((x: any) => x.composition) ? " i za obradu u naslovnoj (kompozicija, izdvajanje iz pozadine, senke)" : ""}.</span></label></div>}
            <label className="label">Termin objave na sajtu</label>
            <input type="datetime-local" className="input mb-3" value={when} onChange={e => setWhen(e.target.value)} />
            <div className="grid gap-2">
              <button className="btn btn-primary justify-center" disabled={a.busy || danger.length > 0} onClick={() => act(`/api/articles/${id}/approve`, { scheduled_for: new Date(when).toISOString(), comment, ...confirmBody })}>{t("approve")} i {t("schedule").toLowerCase()}</button>
              <button className="btn btn-gold justify-center" disabled={a.busy || danger.length > 0} onClick={() => act(`/api/articles/${id}/approve`, { publish_now: true, comment, ...confirmBody })}>{t("publishNow")}</button>
              <button className="btn btn-ghost justify-center" disabled={a.busy || danger.length > 0} onClick={() => act(`/api/articles/${id}/approve`, { comment, ...confirmBody })}>Samo odobri (zakaži kasnije)</button>
            </div>
            <textarea className="input mt-4" rows={3} placeholder="Komentar (za izmene nije obavezan)…" value={comment} onChange={e => setComment(e.target.value)} />
            <div className="grid grid-cols-2 gap-2 mt-2">
              <RevisionButton id={id!} initialComment={comment} onDone={() => { setComment(""); refresh(); }} />
              <button className="btn btn-danger btn-sm justify-center" disabled={a.busy} onClick={() => confirm("Odbiti tekst?") && act(`/api/articles/${id}/reject`, { comment })}>{t("reject")}</button>
            </div>
            <p className="text-xs text-[var(--color-muted)] mt-3">Odobrenje važi samo za ovu tačnu verziju (hash {data.current_hash?.slice(0, 10)}). Svaka izmena teksta ili slike traži novo odobrenje. Objave za mreže odobravaš posebno.</p>
          </Card>}
          {canApprove && art.state === "approved" && <Card title="Zakazivanje">
            <input type="datetime-local" className="input mb-2" value={when} onChange={e => setWhen(e.target.value)} />
            <button className="btn btn-primary w-full justify-center" onClick={() => act(`/api/articles/${id}/schedule`, { when: new Date(when).toISOString() })}>{t("schedule")}</button></Card>}
          {canApprove && art.state === "scheduled" && <Card title="Zakazano"><p className="text-sm mb-3">{dt(art.scheduled_for)}</p>
            <button className="btn btn-ghost w-full justify-center" onClick={() => act(`/api/articles/${id}/unschedule`)}>Otkaži termin</button></Card>}
          {can(u, "edit_content") && !working && !["published", "publishing"].includes(art.state) && <Card title="Uređivanje">
            <div className="grid gap-2">
              <button className="btn btn-ghost justify-center" onClick={() => setEditing(true)}>{t("edit")} tekst</button>
              {art.kind === "article" && (inReview || ["approved", "scheduled"].includes(art.state)) && <CategoryPicker key={art.category_id || "none"} id={id!} current={art.category_id} onDone={refresh} />}
              {inReview && <button className="btn btn-ghost justify-center" disabled={a.busy} onClick={() => act(`/api/articles/${id}/regenerate-visuals`)}>Nove vizuale</button>}
              {art.kind === "article" && <NewCover id={id!} onDone={refresh} />}
              {art.kind === "article" && <ReadyCover id={id!} onDone={refresh} />}
              <UploadImage id={id!} onDone={refresh} />
            </div></Card>}
          {can(u, "edit_content") && art.kind === "article" && <Card title="Nina · test fotografija">
            <div className="grid gap-2"><PhotoTestButton id={id!} /></div></Card>}
          <Card title="Podaci">
            <div className="text-sm space-y-1">
              <div>AI trošak: <b>{eur(data.cost_eur, 4)}</b></div>
              <div>Revizija: {art.revision_count}</div>
              <div>Napravljeno: {dt(art.created_at)}</div>
              {data.publications.map((p: any) => <div key={p.id}>{CHANNEL_LABELS[p.channel]}: {p.mode === "simulated" ? <TestBadge label={t("simulated")} /> : <a className="underline" href={p.external_url} target="_blank" rel="noreferrer">{p.external_url}</a>}</div>)}
            </div>
            <FeedbackBox articleId={id!} />
          </Card>
        </aside>
      </div>
      {editing && <EditModal v={v} id={id!} onClose={() => { setEditing(false); refresh(); }} />}
      <Modal open={!!viewVersion} onClose={() => setViewVersion(null)} title={`Verzija ${viewVersion?.version_no}`} wide>
        {viewVersion && <div><h2 className="text-2xl">{viewVersion.headline}</h2><p className="serif text-lg">{viewVersion.subtitle}</p>
          <div className="prose-cliche" dangerouslySetInnerHTML={{ __html: renderMarkdown(viewVersion.body_md) }} /></div>}
      </Modal>
    </Page>
  );
}

/** Owner 2026-12-24: the photo becomes the portal cover as it is (clean 1600×900, no text). „Moja“ may also go on the
 *  social cards; „tuđa“ needs its source page, its permission is confirmed at approval and it never goes on social. */
function UploadImage({ id, onDone }: { id: string; onDone: () => void }) {
  const a = useAsync();
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [from, setFrom] = useState<"file" | "canva" | "pexels">("file");
  const [remote, setRemote] = useState("");
  const [own, setOwn] = useState<"own" | "third_party">("own");
  const [page, setPage] = useState("");
  const [credit, setCredit] = useState("");
  if (!open) return <button className="btn btn-ghost justify-center" onClick={() => setOpen(true)}>Postavi svoju fotografiju</button>;
  return <div className="rounded-lg border border-[var(--color-line)] p-2 grid gap-1.5 text-xs">
    <b>Naslovna fotografija (preko celog formata, bez teksta; najmanje 1600 × 900 posle kropa 16:9)</b>
    <select className="input" value={from} onChange={e => { const f = e.target.value as "file" | "canva" | "pexels"; setFrom(f); setRemote(""); if (f === "pexels") setOwn("third_party"); }}>
      <option value="file">Sa računara</option><option value="canva">Iz Canve</option><option value="pexels">Pexels (besplatno)</option>
    </select>
    {from === "file" ? <input type="file" accept="image/jpeg,image/png,image/webp" onChange={e => setFile(e.target.files?.[0] || null)} />
      : <input className="input text-xs" value={remote} onChange={e => setRemote(e.target.value)} placeholder={from === "pexels" ? "Pexels link fotografije" : "Canva link ili ID slike (M…)"} />}
    <label className="flex gap-1.5 items-center"><input type="radio" disabled={from === "pexels"} checked={own === "own"} onChange={() => setOwn("own")} /> Moja (Cliché) fotografija — koristi se i na mrežama</label>
    <label className="flex gap-1.5 items-center"><input type="radio" checked={own === "third_party"} onChange={() => setOwn("third_party")} /> Tuđa fotografija — dozvolu za sajt potvrđujem pri odobravanju, a za mreže posebno</label>
    {own === "third_party" && <>{from !== "pexels" && <input className="input text-xs" value={page} onChange={e => setPage(e.target.value)} placeholder="https://stranica-sa-koje-je-fotografija (obavezno)" />}
      <input className="input text-xs" value={credit} onChange={e => setCredit(e.target.value)} placeholder="Autor / vlasnik (npr. Foto: Brend)" /></>}
    <button className="btn btn-ghost btn-sm" disabled={a.busy || (from === "file" ? !file : !remote.trim()) || (own === "third_party" && (from === "pexels" ? !credit.trim() : !page.trim()))} onClick={() => a.run(async () => {
      const fd = new FormData(); if (from === "file") fd.append("file", file!); else fd.append(from, remote.trim());
      const q = new URLSearchParams({ alt: file?.name || "Naslovna fotografija", ownership: own, source_page: page.trim(), credit: credit.trim() });
      await api(`/api/articles/${id}/assets?${q}`, { method: "POST", form: fd }); setOpen(false); setFile(null); onDone();
    })}>{a.busy ? "…" : "Postavi kao naslovnu"}</button>
    <ErrorBox error={a.error} /></div>;
}

/** Owner 2026-12-25: one photo in the text — added or replaced, from the computer or straight from Canva (design link
 *  or image ID), for every article. Without a section it is spread evenly between the sections. */
function InlinePhoto({ id, body, replaceId, onDone }: { id: string; body: string; replaceId?: string; onDone: () => void }) {
  const a = useAsync();
  const [open, setOpen] = useState(false);
  const [from, setFrom] = useState<"file" | "canva" | "pexels">("file");
  const [file, setFile] = useState<File | null>(null);
  const [canva, setCanva] = useState("");
  const [own, setOwn] = useState<"own" | "third_party">("own");
  const [page, setPage] = useState("");
  const [credit, setCredit] = useState("");
  const [alt, setAlt] = useState("");
  const [where, setWhere] = useState("");
  const [cpage, setCpage] = useState(1);
  const heads = (body || "").split("\n").map(l => l.trim().match(/^#{2,4}\s+(.*)$/)?.[1]).filter(Boolean) as string[];
  if (!open) return <button className={`btn btn-ghost btn-sm ${replaceId ? "!py-0.5 mt-1.5" : ""}`} onClick={() => setOpen(true)}>
    {replaceId ? "Zameni sliku" : "Dodaj fotografiju u tekst"}</button>;
  const ready = (from === "file" ? !!file : !!canva.trim()) && (own === "own" || (from === "pexels" ? !!credit.trim() : !!page.trim()));
  return <div className="rounded-lg border border-[var(--color-line)] p-2 grid gap-1.5 text-xs w-full">
    <b>{replaceId ? "Nova fotografija na mestu ove" : "Fotografija u tekstu"} (bez teksta, logotipa i grafike; najmanje 800 px širine, ne uvećava se)</b>
    <div className="flex gap-3">
      <label className="flex gap-1.5 items-center"><input type="radio" checked={from === "file"} onChange={() => setFrom("file")} /> Sa računara</label>
      <label className="flex gap-1.5 items-center"><input type="radio" checked={from === "canva"} onChange={() => { setFrom("canva"); setCanva(""); }} /> Iz Canve</label>
      <label className="flex gap-1.5 items-center"><input type="radio" checked={from === "pexels"} onChange={() => { setFrom("pexels"); setOwn("third_party"); setCanva(""); }} /> Pexels (besplatno)</label></div>
    {from === "file" ? <input type="file" accept="image/jpeg,image/png,image/webp" onChange={e => setFile(e.target.files?.[0] || null)} />
      : <div className="flex gap-1.5"><input className="input text-xs flex-1" value={canva} onChange={e => setCanva(e.target.value)} placeholder={from === "pexels" ? "Pexels link fotografije" : "Link Canva dizajna (canva.com/design/D…) ili ID slike (M…)"} />
        {from === "canva" && <input className="input text-xs w-20" type="number" min={1} value={cpage} onChange={e => setCpage(Number(e.target.value) || 1)} title="Strana dizajna" />}</div>}
    <label className="flex gap-1.5 items-center"><input type="radio" disabled={from === "pexels"} checked={own === "own"} onChange={() => setOwn("own")} /> Moja (Cliché) fotografija</label>
    <label className="flex gap-1.5 items-center"><input type="radio" checked={own === "third_party"} onChange={() => setOwn("third_party")} /> Tuđa fotografija — dozvolu potvrđujem pri odobravanju</label>
    {own === "third_party" && <>{from !== "pexels" && <input className="input text-xs" value={page} onChange={e => setPage(e.target.value)} placeholder="https://stranica-sa-koje-je-fotografija (obavezno)" />}
      <input className="input text-xs" value={credit} onChange={e => setCredit(e.target.value)} placeholder="Autor / vlasnik (npr. Foto: Brend)" /></>}
    <input className="input text-xs" value={alt} onChange={e => setAlt(e.target.value)} placeholder="Opis fotografije (alt tekst)" />
    {!replaceId && <select className="input text-xs" value={where} onChange={e => setWhere(e.target.value)}>
      <option value="">Ravnomerno između odeljaka (automatski)</option>
      {heads.map(hd => <option key={hd} value={hd}>Na kraju odeljka: {hd}</option>)}</select>}
    <div className="flex gap-2"><button className="btn btn-ghost btn-sm" disabled={a.busy || !ready} onClick={() => a.run(async () => {
      const fd = new FormData();
      if (from === "file") fd.append("file", file!); else fd.append(from, canva.trim());
      fd.append("ownership", own); fd.append("source_page", page.trim()); fd.append("credit", credit.trim());
      fd.append("alt", alt.trim()); fd.append("placement", where);
      if (from === "canva") fd.append("canva_page", String(cpage || 1));
      if (replaceId) fd.append("replace_id", replaceId);
      await api(`/api/articles/${id}/inline-photos`, { method: "POST", form: fd }); setOpen(false); setFile(null); setCanva(""); onDone();
    })}>{a.busy ? "…" : replaceId ? "Zameni" : "Dodaj u tekst"}</button>
      <button className="btn btn-ghost btn-sm" onClick={() => setOpen(false)}>Odustani</button></div>
    <ErrorBox error={a.error} /></div>;
}

function ReelPhotoPicker({ id, onDone }: { id: string; onDone: () => void }) {
  const a = useAsync(); const [choice, setChoice] = useState("");
  const { data } = useQuery<any[]>({ queryKey: ["social-photos", `article_id=${id}`], queryFn: () => api(`/api/social-photos?article_id=${id}`) });
  const photos = (data || []).filter(x => x.kind === "own" || x.kind === "stock" || (x.networks?.instagram?.allowed && x.networks?.tiktok?.allowed));
  return <div className="grid gap-2 mt-3">
    <select className="input text-xs" aria-label="Izaberi fotografiju za Reel" value={choice} onChange={e => setChoice(e.target.value)}>
      <option value="">Izaberi fotografiju za Reel</option>
      {photos.map(x => <option key={x.hash} value={x.hash}>{x.label || x.where}</option>)}
    </select>
    <button className="btn btn-ghost btn-sm" disabled={a.busy || !choice} onClick={() => a.run(async () => {
      await post(`/api/articles/${id}/reel-cover`, { photo_hash: choice }); onDone();
    })}>Napravi samo Reels naslovnu</button>
    <p className="text-xs text-[var(--color-muted)]">Lokalno, bez AI troška. Ne menja tekst, ostale vizuale niti objavljuje.</p>
    <ErrorBox error={a.error} />
  </div>;
}

/** Owner 2026-12-24: Reels/TikTok video from the CLICHÉ master — upload a clean clip (no text in the picture). */
function CleanVideo({ id, onDone }: { id: string; onDone: () => void }) {
  const a = useAsync();
  const [target, setTarget] = useState("reels_video");
  const [rights, setRights] = useState(false);
  return <div className="mt-3 grid gap-1.5 text-xs">
    <b>Video iz CLICHÉ mastera</b>
    <select className="input text-xs" value={target} onChange={e => setTarget(e.target.value)}><option value="reels_video">Reels</option><option value="tiktok_video">TikTok</option></select>
    <label className="flex gap-1.5 items-center"><input type="checkbox" checked={rights} onChange={e => setRights(e.target.checked)} /> Potvrđujem da Cliché ima pravo da koristi ovaj snimak</label>
    <label className={`btn btn-ghost btn-sm justify-center ${rights ? "cursor-pointer" : "opacity-50 pointer-events-none"}`}>{a.busy ? "Canva pravi video…" : "Pošalji čist snimak (MP4, bez teksta)"}
      <input type="file" accept="video/mp4,video/quicktime" className="hidden" disabled={!rights} onChange={e => {
        const f = e.target.files?.[0]; if (!f) return;
        const fd = new FormData(); fd.append("file", f); fd.append("target", target); fd.append("rights_confirmed", "true");
        a.run(async () => { await api(`/api/articles/${id}/clean-video`, { method: "POST", form: fd }); onDone(); });
      }} /></label>
    <ErrorBox error={a.error} /></div>;
}

function FeedbackBox({ articleId }: { articleId: string }) {
  const [rating, setRating] = useState(0); const [c, setC] = useState(""); const [sent, setSent] = useState(false); const a = useAsync();
  if (sent) return <p className="text-xs text-[var(--color-ok)] mt-3">Hvala, ocena je sačuvana za pisca.</p>;
  return <div className="mt-4 pt-3 border-t border-[var(--color-line)]"><div className="label">Oceni rad pisca</div>
    <div className="flex gap-1 mb-2">{[1, 2, 3, 4, 5].map(n => <button key={n} onClick={() => setRating(n)} className={`text-xl ${n <= rating ? "text-[var(--color-champagne)]" : "text-[var(--color-line)]"}`}>★</button>)}</div>
    <input className="input text-sm" placeholder="Šta da pisac radi drugačije?" value={c} onChange={e => setC(e.target.value)} />
    <button className="btn btn-ghost btn-sm mt-2" disabled={!rating && !c} onClick={() => a.run(async () => { await post("/api/agents/content_writer/feedback", { article_id: articleId, rating: rating || null, comment: c }); setSent(true); })}>Pošalji</button></div>;
}

function CategoryPicker({ id, current, onDone }: { id: string; current: string | null; onDone: () => void }) {
  const { data: all } = useQuery<any[]>({ queryKey: ["categories"], queryFn: () => api("/api/categories") });
  const [choice, setChoice] = useState(current || "");
  const a = useAsync();
  const categories = (all || []).filter(c => c.kind === "category" && c.active && c.wp_category_id);
  const label = (c: any) => [categories.find(p => p.id === c.parent_id)?.name_sr, c.name_sr].filter(Boolean).join(" › ");
  return <div className="border rounded-lg p-2 grid gap-2">
    <label className="label" htmlFor="article-category">Kategorija / podkategorija</label>
    <select id="article-category" className="input" value={choice} onChange={e => setChoice(e.target.value)}>
      <option value="">Izaberi kategoriju</option>
      {categories.sort((a, b) => label(a).localeCompare(label(b), "sr")).map(c => <option key={c.id} value={c.id}>{label(c)}</option>)}
    </select>
    <button className="btn btn-ghost btn-sm justify-center" disabled={a.busy || !choice || choice === current}
      onClick={() => a.run(async () => { await patch(`/api/articles/${id}`, { category_id: choice, note: "Promena kategorije" }); onDone(); })}>Sačuvaj kategoriju</button>
    <p className="text-xs text-[var(--color-muted)]">Bez AI troška; tekst i fotografije ostaju. Promena traži novo odobrenje.</p>
    <ErrorBox error={a.error} />
  </div>;
}

function EditModal({ v, id, onClose }: { v: any; id: string; onClose: () => void }) {
  const [f, setF] = useState({ headline: v.headline, subtitle: v.subtitle, intro: v.intro, body_md: v.body_md, seo_title: v.seo_title, meta_description: v.meta_description, slug: v.slug, tags: (v.tags || []).join(", "), note: "" });
  const a = useAsync();
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  return <Modal open onClose={onClose} title="Izmena teksta" wide>
    <div className="grid gap-3">
      {[["headline", "Naslov"], ["subtitle", "Podnaslov"]].map(([k, l]) => <div key={k}><label className="label">{l}</label><input className="input" value={(f as any)[k]} onChange={set(k)} /></div>)}
      <div><label className="label">Uvod</label><textarea className="input" rows={3} value={f.intro} onChange={set("intro")} /></div>
      <div><label className="label">Tekst (Markdown: ## podnaslov, **bold**)</label><textarea className="input font-mono text-sm" rows={16} value={f.body_md} onChange={set("body_md")} /></div>
      <div className="grid md:grid-cols-2 gap-3">
        <div><label className="label">SEO naslov ({f.seo_title.length}/60)</label><input className="input" value={f.seo_title} onChange={set("seo_title")} /></div>
        <div><label className="label">Slug</label><input className="input font-mono text-sm" value={f.slug} onChange={set("slug")} /></div>
      </div>
      <div><label className="label">Meta opis ({f.meta_description.length}/155)</label><textarea className="input" rows={2} value={f.meta_description} onChange={set("meta_description")} /></div>
      <div><label className="label">Tagovi (zarez)</label><input className="input" value={f.tags} onChange={set("tags")} /></div>
      <div><label className="label">Napomena o izmeni</label><input className="input" value={f.note} onChange={set("note")} /></div>
      <ErrorBox error={a.error} />
      <p className="text-xs text-[var(--color-muted)]">Čuvanje pravi novu verziju (autor: ti). Automatske provere se ponovo pokreću, a prethodno odobrenje prestaje da važi.</p>
      <div className="flex gap-2 justify-end"><button className="btn btn-ghost" onClick={onClose}>Otkaži</button>
        <button className="btn btn-primary" disabled={a.busy} onClick={() => a.run(async () => { await patch(`/api/articles/${id}`, { ...f, tags: f.tags.split(",").map((x: string) => x.trim()).filter(Boolean) }); onClose(); })}>Sačuvaj novu verziju</button></div>
    </div>
  </Modal>;
}

export function SocialCard({ s, onChange }: { s: any; onChange: () => void }) {
  const t = useT(); const u = useUser(); const a = useAsync();
  const [i, setI] = useState(0); const [edit, setEdit] = useState(false); const [cap, setCap] = useState(s.caption); const [tags, setTags] = useState((s.hashtags || []).join(" "));
  const [when, setWhen] = useState(nextSlot());
  const assets = s.assets || [];
  // owner 2026-12-25: a post that stayed without a photo is approved only when she says so for exactly these pictures
  const noPhoto = assets.some((x: any) => x.render_report?.photo_missing); const photoNote = assets.find((x: any) => x.render_report?.photo_note)?.render_report?.photo_note;
  const key = assets.map((x: any) => x.id).join(","); const [okFor, setOkFor] = useState("");
  const story = s.channel === "instagram_story" || s.channel === "tiktok";
  const [selectedPhoto, setSelectedPhoto] = useState("");
  const pending = ["draft", "awaiting_approval"].includes(s.state);
  const singlePhoto = ["instagram_feed", "instagram_story", "facebook"].includes(s.channel);
  const photoChoice = singlePhoto || ["instagram_carousel", "tiktok"].includes(s.channel);
  const network = s.channel?.startsWith("instagram") ? "instagram" : s.channel;
  const { data: availablePhotos } = useQuery({ queryKey: ["social-photos", `article_id=${s.article_id}`],
    queryFn: () => api(`/api/social-photos?article_id=${s.article_id}`),
    enabled: !!s.article_id && pending && photoChoice && can(u, "edit_content") });
  const choices = (availablePhotos || []).filter((x: any) => x.kind === "own" || x.kind === "stock" || x.networks?.[network]?.allowed);
  const refreshVisual = (body: any = {}) => a.run(async () => { await post(`/api/social/${s.id}/refresh-visuals`, { local_only: true, ...body }); setI(0); onChange(); });
  const act = (p: string, b: any = {}) => a.run(async () => { await post(p, b); onChange(); });
  return (
    <div className="card overflow-hidden">
      <div className="px-4 py-2 flex justify-between items-center border-b border-[var(--color-line)]"><span className="text-sm font-semibold">{CHANNEL_LABELS[s.channel]}</span><span className="flex gap-1"><TestBadge on={s.is_test} /><StateBadge s={s.state} /></span></div>
      {assets.length > 0 && <div className="relative bg-[var(--color-ivory-2)]">
        <img src={assets[i]?.url} className={`w-full ${story ? "aspect-[9/16] max-h-[520px] object-contain" : "object-contain"}`} />
        {assets.length > 1 && <div className="absolute bottom-2 inset-x-0 flex justify-center gap-1">{assets.map((_: any, n: number) =>
          <button key={n} onClick={() => setI(n)} className={`w-2 h-2 rounded-full ${n === i ? "bg-[var(--color-ink)]" : "bg-white/80"}`} />)}</div>}
      </div>}
      <div className="p-4 text-sm">
        {edit ? <><textarea className="input" rows={6} value={cap} onChange={e => setCap(e.target.value)} />
          <input className="input mt-2" value={tags} onChange={e => setTags(e.target.value)} placeholder="#hashtag #drugi" />
          <div className="flex gap-2 mt-2"><button className="btn btn-primary btn-sm" onClick={() => a.run(async () => { await patch(`/api/social/${s.id}`, { caption: cap, hashtags: tags.split(/\s+/).map((x: string) => x.replace(/^#/, "")).filter(Boolean) }); setEdit(false); onChange(); })}>{t("save")}</button>
            <button className="btn btn-ghost btn-sm" onClick={() => setEdit(false)}>{t("cancel")}</button></div></>
          : <><p className="whitespace-pre-wrap">{s.caption || (s.slides || []).map((x: any) => x.title).join(" · ")}</p>
            <p className="text-[var(--color-champagne-2)] mt-2">{(s.hashtags || []).map((h: string) => "#" + h).join(" ")}</p></>}
        <ErrorBox error={a.error} />
        {photoNote && ["awaiting_approval", "draft"].includes(s.state) && <p className="text-xs mt-3 text-[var(--color-warn)]">{photoNote}</p>}
        {can(u, "approve") && ["awaiting_approval", "draft"].includes(s.state) && !edit && <div className="mt-3 space-y-2">
          {noPhoto && <label className="flex gap-2 items-start text-xs"><input type="checkbox" checked={okFor === key} onChange={e => setOkFor(e.target.checked ? key : "")} /><span>Želim ovu objavu i bez fotografije.</span></label>}
          <input type="datetime-local" className="input" value={when} onChange={e => setWhen(e.target.value)} />
          <div className="flex flex-wrap gap-2"><button className="btn btn-primary btn-sm" disabled={a.busy} onClick={() => act(`/api/social/${s.id}/approve`, { scheduled_for: new Date(when).toISOString(), confirm_no_photo: noPhoto && okFor === key })}>{t("approve")} i {t("schedule").toLowerCase()}</button>
            <button className="btn btn-ghost btn-sm" onClick={() => setEdit(true)}>{t("edit")}</button>
            <button className="btn btn-danger btn-sm" onClick={() => act(`/api/social/${s.id}/reject`)}>{t("reject")}</button></div></div>}
        {can(u, "edit_content") && ["awaiting_approval", "draft", "approved", "scheduled"].includes(s.state) && assets[i]?.id && !edit &&
          <button className="btn btn-ghost btn-sm mt-2" disabled={a.busy} title="Samo ova slika, bez ponavljanja celog paketa"
            onClick={() => act(`/api/visual-assets/${assets[i].id}/regenerate`)}>Napravi ovu sliku ponovo</button>}
        {can(u, "edit_content") && ["draft", "awaiting_approval"].includes(s.state) &&
          ["instagram_feed", "instagram_carousel", "instagram_story", "facebook", "tiktok"].includes(s.channel) && s.article_id && !edit &&
          <div className="flex flex-wrap gap-2 mt-2">
            <button className="btn btn-ghost btn-sm" disabled={a.busy}
              title="Zadržava iste sačuvane fotografije, redosled i copy. Samo osvežava šablon sa originalnim logom, lokalno bez AI."
              onClick={() => refreshVisual()}>Osveži po Cliché šablonu</button>
            {s.channel === "instagram_carousel" && <>
              <button className="btn btn-ghost btn-sm" disabled={a.busy} onClick={() => refreshVisual({previous: true})}>Vrati prethodne fotografije</button>
              <button className="btn btn-ghost btn-sm" disabled={a.busy} onClick={() => refreshVisual({replace_photos: true})}>Zameni fotografije iz teksta</button>
            </>}
            {s.channel === "tiktok" && ["single", "carousel"].map(mode =>
              <button key={mode} className="btn btn-ghost btn-sm" disabled={a.busy}
                title="Izričito menja izbor fotografija i broj kartica. Ne menja copy niti objavljuje."
                onClick={() => refreshVisual({tiktok_mode: mode, replace_photos: true})}>
                {mode === "single" ? "TikTok: jedan vizual" : "TikTok: karusel"}</button>)}
            {photoChoice && choices.length > 0 && <div className="flex flex-wrap gap-2 w-full">
              <select className="input" aria-label="Izaberi novu fotografiju" value={selectedPhoto} onChange={e => setSelectedPhoto(e.target.value)}>
                <option value="">{singlePhoto ? "Izaberi drugu fotografiju" : "Izaberi naslovnu fotografiju karusela"}</option>
                {choices.map((x: any) => <option key={x.hash} value={x.hash}>{x.label || x.where}</option>)}
              </select>
              <button className="btn btn-ghost btn-sm" disabled={a.busy || !selectedPhoto} onClick={() => refreshVisual({replace_photos: true, photo_hash: selectedPhoto, tiktok_mode: s.channel === "tiktok" && assets.length === 1 ? "single" : "carousel"})}>{singlePhoto ? "Zameni samo fotografiju" : "Zameni naslovnu fotografiju karusela"}</button>
            </div>}
          </div>}
        {s.channel === "instagram_story" && !edit && <StoryHandoff s={s} assets={assets} i={i} onChange={onChange} />}
        {s.state === "scheduled" && <div className="text-xs text-[var(--color-muted)] mt-2">Zakazano: {dt(s.scheduled_for)}</div>}
        {s.channel === "tiktok" && <div className="text-xs text-[var(--color-muted)] mt-2">TikTok foto objava: jedan vizual ili karusel. Zvuk se bira u TikToku. Poziv na čitanje: Ceo tekst na cliche.rs.</div>}
      </div>
    </div>
  );
}

/** Owner 2026-12-25: the API cannot put a clickable Link sticker on a Story, so she saves the frames here and posts
 *  them herself from the Instagram app, with the text's real cliche.rs address (published_link: live publication only,
 *  never the planned slug or a simulation) copied for the sticker. Nothing is sent anywhere from here. */
export function StoryHandoff({ s, assets, i, onChange }: { s: any; assets: any[]; i: number; onChange: () => void }) {
  const [note, setNote] = useState(""); const u = useUser(); const a = useAsync();
  const frames = assets.filter((x: any) => x?.url);
  if (!frames.length) return null;
  const link: string | null = s.published_link || null;
  const name = (n: number) => `cliche-story-${n + 1}`;
  const saveAll = () => frames.forEach((x: any, n: number) => {
    const el = document.createElement("a"); el.href = x.url; el.download = name(n); document.body.appendChild(el); el.click(); el.remove();
  });
  const copy = async () => {
    try { await navigator.clipboard.writeText(link!); setNote("Link kopiran."); }
    catch { setNote("Pregledač nije dozvolio kopiranje: označi adresu ispod i kopiraj je ručno."); }
    setTimeout(() => setNote(""), 4000);
  };
  const pending = ["draft", "awaiting_approval"].includes(s.state);
  return <div className="mt-3 rounded-lg border border-[var(--color-line)] p-2 text-xs grid gap-1.5" data-testid="story-handoff">
    <b>Objavi sama, sa linkom na tekst</b>
    <div className="flex flex-wrap gap-2">
      {assets[i]?.url && <a href={assets[i].url} download={name(i)} className="btn btn-ghost btn-sm">Sačuvaj ovu sliku</a>}
      {frames.length > 1 && <button className="btn btn-ghost btn-sm" onClick={saveAll}>Sačuvaj sve ({frames.length})</button>}
      {link && <button className="btn btn-ghost btn-sm" onClick={copy}>Kopiraj link teksta</button>}
    </div>
    {link ? <span className="break-all text-[var(--color-muted)] select-all">{link}</span>
      : <span className="text-[var(--color-muted)]">Link na tekst se pojavljuje kad tekst bude objavljen na cliche.rs. Pre toga Story nema na šta da vodi.</span>}
    {note && <span>{note}</span>}
    <p className="text-[11px] text-[var(--color-muted)]">U Instagramu: nova priča → izaberi sačuvanu sliku → stiker „Link” → nalepi adresu.</p>
    {(pending || ["approved", "scheduled"].includes(s.state)) && <p className="text-[11px] text-[var(--color-warn)]">
      {pending ? "Ako ovaj Story objavljuješ sama, prvo sačuvaj slike i link, pa klikni dugme ispod. Inače ga može odobriti i „Odobri sve i zakaži po planu”, pa bi otišao još jednom, automatski i bez linka."
        : "Ovaj Story je već odobren i Studio će ga objaviti sam, bez linka. Ako ga objavljuješ sama, prvo sačuvaj slike i link, pa klikni dugme ispod, da ne ode dvaput."}</p>}
    {(pending || ["approved", "scheduled"].includes(s.state)) && can(u, "approve") &&
      <button className="btn btn-ghost btn-sm justify-self-start" disabled={a.busy} onClick={() =>
        confirm("Skloniti ovaj Story iz automatske objave? Nestaje sa spiska, a slike i link sačuvaj pre toga.") &&
        a.run(async () => { await post(`/api/social/${s.id}/story-handoff`, {}); onChange(); })}>
        Objaviću sama — skloni iz automatske objave</button>}
    <ErrorBox error={a.error} />
    {s.state === "published" && <p className="text-[11px] text-[var(--color-muted)]">Ovaj Story je Studio već objavio. Ponovo ga objavi samo ako želiš drugu priču sa linkom.</p>}
  </div>;
}

/** Owner 2026-12-22: „Napravi novu naslovnu“ — only the cover, from the photos already kept with the text. Free: no
 *  agent, no AI, nothing downloaded; the text, its photos and the social posts stay as they are. */
function ReadyCover({ id, onDone }: { id: string; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [rows, setRows] = useState("");
  const [processing, setProcessing] = useState("");
  const a = useAsync();
  if (!open) return <button className="btn btn-ghost btn-sm" onClick={() => setOpen(true)}>Postavi gotovu naslovnu</button>;
  return <div className="rounded-lg border border-[var(--color-line)] p-2 grid gap-1.5 text-xs">
    <b>Gotova naslovna (čist vizual 16:9, najmanje 1600 × 900, bez teksta)</b>
    <input type="file" accept="image/jpeg,image/png,image/webp" onChange={e => setFile(e.target.files?.[0] || null)} />
    <textarea className="input text-xs" rows={4} value={rows} onChange={e => setRows(e.target.value)}
      placeholder={"Jedan proizvod po redu: Brend | Naziv proizvoda | https://stranica-sa-koje-je-fotografija"} />
    <input className="input text-xs" value={processing} onChange={e => setProcessing(e.target.value)}
      placeholder="Šta je urađeno sa fotografijama (npr. pozadina uklonjena, bedž odsečen, dodata senka)" />
    <button className="btn btn-ghost btn-sm" disabled={a.busy || !file} onClick={() => a.run(async () => {
      const parts = rows.split("\n").map(l => l.split("|").map(x => x.trim())).filter(x => x.join("")).map(([brand, product, page_url]) => ({ brand, product, page_url }));
      const bad = parts.findIndex(p => !p.brand || !p.product || !p.page_url);
      if (bad >= 0) throw new Error(`Red ${bad + 1}: upiši brend, naziv proizvoda i adresu stranice (Brend | Naziv | https://…).`);
      const fd = new FormData(); fd.append("file", file!); fd.append("parts", JSON.stringify(parts)); fd.append("processing", processing);
      await api(`/api/articles/${id}/ready-cover`, { method: "POST", form: fd }); setOpen(false); onDone(); })}>Postavi</button>
    <p className="text-[11px] text-[var(--color-muted)]">Besplatno. Menja samo naslovnu; bez tvoje posebne dozvole ne ide na društvene mreže ni u Canvu. Izvori se beleže po proizvodu, a dozvole ostaju nepotvrđene dok ih ne potvrdiš pri odobravanju.</p>
    <ErrorBox error={a.error} /></div>;
}

function NewCover({ id, onDone }: { id: string; onDone: () => void }) {
  const [style, setStyle] = useState("auto");
  const [msg, setMsg] = useState("");
  const a = useAsync();
  return <div className="rounded-lg border border-[var(--color-line)] p-2">
    <div className="flex gap-2">
      <select className="input !py-1 flex-1" value={style} onChange={e => setStyle(e.target.value)} aria-label="Stil naslovne">
        <option value="auto">Automatski (Nina bira)</option>
        <option value="p1">P1 · topla studijska scena</option>
        <option value="p2">P2 · tematska kompozicija</option>
        <option value="p3">P3 · editorial mozaik</option>
      </select>
      <button className="btn btn-ghost btn-sm" disabled={a.busy} onClick={() => a.run(async () => {
        const r = await post(`/api/articles/${id}/new-cover`, { style }); setMsg(`${r.style_label}: ${r.why}`); onDone(); })}>
        Napravi novu naslovnu</button></div>
    <p className="text-[11px] text-[var(--color-muted)] mt-1">Besplatno: od već sačuvanih fotografija proizvoda. Tekst, slike u tekstu i objave za mreže se ne menjaju. Nova naslovna traži ponovnu potvrdu dozvola.</p>
    {msg && <p className="text-xs mt-1">{msg}</p>}
    <ErrorBox error={a.error} />
  </div>;
}
