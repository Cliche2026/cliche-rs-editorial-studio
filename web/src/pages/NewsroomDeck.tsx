// Full-screen presentation after the team has finished: topics, visuals, on the site, on social, plan, sponsoring, decision.
import { ReactNode, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post } from "../api";
import { can, useUser } from "../auth";
import { Face } from "../components/Avatar";
import { ErrorBox, Loading, Score, StateBadge, TestBadge, useAsync } from "../components/ui";
import { BodyWithImages, ThirdPartyNote } from "../components/BodyWithImages";
import { CHANNEL_LABELS } from "../i18n";

type P = { key: string; name: string; title: string; avatar: any; photo?: string };
const SLIDES: [string, string, string][] = [
  ["topics", "Teme", "trend_intelligence"], ["visuals", "Vizuali", "designer"], ["site", "Na sajtu", "web_publisher"],
  ["social", "Na mrežama", "social_media"], ["plan", "Plan objava", "editor_in_chief"], ["promo", "Sponzorisanje", "growth_analytics"],
  ["decision", "Odluka", "editor_in_chief"],
];
const toLocal = (iso: string) => { const d = new Date(iso); const p = (n: number) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; };
const when = (iso: string) => new Date(iso).toLocaleString("sr-Latn-RS", { weekday: "short", day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" });

function Md({ text }: { text: string }) {
  const blocks: ReactNode[] = []; let list: string[] = [];
  const flush = () => { if (list.length) { blocks.push(<ul key={blocks.length} className="list-disc pl-5 my-3 space-y-1">{list.map((l, i) => <li key={i}>{l}</li>)}</ul>); list = []; } };
  for (const raw of (text || "").split("\n")) {
    const l = raw.replace(/\*\*(.+?)\*\*/g, "$1").replace(/\[(.+?)\]\((.+?)\)/g, "$1").trim();
    if (!l) { flush(); continue; }
    if (l.startsWith("- ") || l.startsWith("* ")) { list.push(l.slice(2)); continue; }
    flush();
    if (l.startsWith("### ")) blocks.push(<h3 key={blocks.length} className="serif text-xl mt-5 mb-1">{l.slice(4)}</h3>);
    else if (l.startsWith("## ")) blocks.push(<h2 key={blocks.length} className="serif text-2xl mt-6 mb-2">{l.slice(3)}</h2>);
    else if (l.startsWith("# ")) continue;
    else blocks.push(<p key={blocks.length} className="my-3 leading-[1.75]">{l}</p>);
  }
  flush();
  return <>{blocks}</>;
}

const WARN: Record<string, string> = { qc_warning: "Dušan ne preporučuje objavu", stuck_reason: "Korak je preskočen", qc_note: "Primedbe posle dorada", visual_note: "Slike",
  qc_link_note: "Linkovi proizvoda", product_links: "Linkovi proizvoda", unsafe_links: "Linkovi pre objave" };
function Warnings({ w }: { w?: { kind: string; text: string }[] }) {
  if (!w?.length) return null;
  return <div className="space-y-1.5 my-3">{w.map(x => <div key={x.kind} className={`rounded-lg border px-3 py-2 text-sm ${["qc_note", "qc_link_note", "product_links"].includes(x.kind) ? "border-[#EBD3A0] bg-[#FFF4DC] text-[#7A5A1E]" : "border-[#E8C5BF] bg-[#F8E9E6] text-[#8A3328]"}`}>
    <b>{WARN[x.kind] || x.kind}:</b> {x.text}</div>)}</div>;
}

function Speaker({ p, text }: { p: P; text: string }) {
  return <div className="flex items-center gap-3 mb-5"><Face p={p} size={44} /><div><div className="text-sm font-semibold">{p.name} <span className="text-[var(--color-muted)] font-normal">· {p.title}</span></div>
    <div className="text-[var(--color-ink-2)] text-[15px]">{text}</div></div></div>;
}

export default function Deck({ meetingId, by, onClose }: { meetingId: string; by: Record<string, P>; onClose: () => void }) {
  const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const { data: d, refetch } = useQuery<any>({ queryKey: ["deck", meetingId], queryFn: () => api(`/api/newsroom/meetings/${meetingId}/presentation`) });
  const [s, setS] = useState(0);
  const [art, setArt] = useState(0);
  const [plan, setPlan] = useState<Record<string, string>>({});
  const [comment, setComment] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => { if (d) setPlan(Object.fromEntries(d.plan.map((p: any) => [p.id, toLocal(p.when)]))); }, [d]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "ArrowRight") setS(v => Math.min(SLIDES.length - 1, v + 1)); if (e.key === "ArrowLeft") setS(v => Math.max(0, v - 1)); if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k); document.body.style.overflow = "hidden";
    return () => { window.removeEventListener("keydown", k); document.body.style.overflow = ""; };
  }, []);
  const arts = d?.articles || [];
  const a = arts[Math.min(art, Math.max(0, arts.length - 1))];
  const allVisuals = useMemo(() => arts.flatMap((ar: any) => [...ar.web_assets.filter((v: any) => v.url).map((v: any) => ({ ...v, title: ar.version.headline,
      label: (v.format === "web_inline" ? "U tekstu" : "Sajt") + (v.third_party ? " · tuđa" : "") })),
    ...ar.social.flatMap((so: any) => so.assets.map((v: any) => ({ ...v, title: ar.version.headline, label: CHANNEL_LABELS[so.channel] })))]), [d]);
  const refresh = async () => { await refetch(); qc.invalidateQueries({ queryKey: ["meeting"] }); qc.invalidateQueries({ queryKey: ["newsroom"] }); };
  const approve = (articleId: string | null) => x.run(async () => {
    const r: any = await post(`/api/newsroom/meetings/${meetingId}/approve-all`, { plan: d.plan.filter((p: any) => plan[p.id] && (!articleId || p.article_id === articleId))
      .map((p: any) => ({ kind: p.kind, id: p.id, when: new Date(plan[p.id]).toISOString() })) });
    setMsg(`Odobreno i zakazano: ${r.approved}.${r.errors.length ? ` Nije uspelo: ${r.errors.length}.` : ""}`); await refresh();
  });
  const pending = arts.filter((ar: any) => ["awaiting_approval"].includes(ar.state)).length;

  const picker = arts.length > 1 && ["site", "social"].includes(SLIDES[s][0]) && <div className="flex flex-wrap gap-2 mb-5">{arts.map((ar: any, i: number) =>
    <button key={ar.id} onClick={() => setArt(i)} className={`badge !py-1 !px-3 ${i === art ? "!bg-[var(--color-ink)] !text-[var(--color-ivory)]" : ""}`}>{i + 1}. {ar.version.headline?.slice(0, 40)}</button>)}</div>;

  let body: ReactNode = <Loading />;
  if (d && !arts.length) body = <div className="text-center py-20 text-[var(--color-muted)]">Nijedan tekst nije stigao do kraja.</div>;
  else if (d) switch (SLIDES[s][0]) {
    case "topics": body = <>
      <Speaker p={by.trend_intelligence} text={`Na sastanku smo izabrali ${arts.length === 1 ? "jednu temu" : `${arts.length} teme`}. Evo zašto.`} />
      <div className="grid md:grid-cols-2 gap-4">{arts.map((ar: any) => <div key={ar.id} className="card p-5">
        <div className="kicker">{ar.category || "—"} <TestBadge on={ar.is_test} /></div>
        <div className="serif text-2xl leading-tight mt-1">{ar.topic?.headline || ar.version.headline}</div>
        <p className="text-sm text-[var(--color-ink-2)] mt-1">{ar.topic?.angle}</p>
        {ar.topic && <div className="grid grid-cols-5 gap-2 text-center text-xs mt-4">{[["Relev.", ar.topic.relevance_score], ["Trend", ar.topic.trend_score], ["SEO", ar.topic.seo_score], ["Mreže", ar.topic.social_score], ["Lokal", ar.topic.local_score]].map(([l, v]: any) =>
          <div key={l} className="rounded-lg bg-[var(--color-ivory)] py-2"><div className="text-[var(--color-muted)]">{l}</div><div className="text-lg"><Score v={v} /></div></div>)}</div>}
        {!ar.topic?.relevance_score && <p className="text-xs text-[var(--color-muted)] mt-3">Tvoja tema, bez ocena.</p>}
      </div>)}</div></>; break;
    case "visuals": body = <>
      <Speaker p={by.designer} text={`Napravila sam ${allVisuals.length} vizuala za sajt i mreže.`} />
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">{allVisuals.map((v: any) => <figure key={v.id} className="card overflow-hidden">
        <div className="bg-[var(--color-ivory-2)] aspect-square"><img src={v.url} className="w-full h-full object-contain" alt="" loading="lazy" /></div>
        <figcaption className="p-2 text-[11px] leading-tight"><b>{v.label}</b><br /><span className="text-[var(--color-muted)] line-clamp-1">{v.title}</span></figcaption></figure>)}</div>
      {!allVisuals.length && <p className="text-[var(--color-muted)]">Nema vizuala: tekstovi nisu stigli do mene.</p>}</>; break;
    case "site": { const img = a.web_assets[0]?.url; body = <>
      <Speaker p={by.web_publisher} text="Ovako će tekst izgledati na cliche.rs." />{picker}<Warnings w={a.warnings} />
      <div className="rounded-2xl border border-[var(--color-line)] bg-white overflow-hidden shadow-sm">
        <div className="flex items-center gap-2 px-4 py-2 bg-[var(--color-ivory-2)] border-b border-[var(--color-line)] text-xs text-[var(--color-muted)]">
          <span className="w-2.5 h-2.5 rounded-full bg-[#E2C3BD]" /><span className="w-2.5 h-2.5 rounded-full bg-[#EBD3A0]" /><span className="w-2.5 h-2.5 rounded-full bg-[#C8DCC9]" />
          <span className="ml-3 bg-white rounded px-3 py-0.5 truncate">cliche.rs/{a.version.slug || "novi-tekst"}/</span></div>
        <div className="text-center py-5 border-b border-[var(--color-line)]"><div className="serif text-3xl tracking-[0.25em]">CLICHÉ</div></div>
        <article className="max-w-[720px] mx-auto px-5 py-8">
          <div className="kicker text-center">{a.category}</div>
          <h1 className="serif text-3xl md:text-[44px] leading-[1.1] text-center mt-2">{a.version.headline}</h1>
          {a.version.subtitle && <p className="text-center text-lg text-[var(--color-ink-2)] mt-3">{a.version.subtitle}</p>}
          {img && <><img src={img} className="w-full rounded-lg mt-6" alt="" /><ThirdPartyNote a={a.web_assets[0]} /></>}
          {a.version.intro && <p className="serif text-xl leading-relaxed mt-6">{a.version.intro}</p>}
          <div className="text-[16px] text-[var(--color-ink-2)]"><BodyWithImages parts={a.body_parts} body={a.version.body_md} md={(text, k) => <Md key={k} text={text} />} /></div>
        </article>
      </div>
      <p className="text-xs text-[var(--color-muted)] mt-2">Google prikaz: <b>{a.version.seo_title}</b> · {a.version.meta_description}</p></>; break; }
    case "social": body = <>
      <Speaker p={by.social_media} text="Ovo su objave za Instagram, Facebook i TikTok." />{picker}
      <div className="flex gap-5 overflow-x-auto pb-3">{a.social.map((so: any) => <Phone key={so.id} so={so} />)}</div>
      {!a.social.length && <p className="text-[var(--color-muted)]">Za ovaj tekst još nema objava za mreže.</p>}</>; break;
    case "plan": body = <>
      <Speaker p={by.editor_in_chief} text="Predlog kada šta izlazi. Vreme možeš da promeniš ovde, pre odobrenja." />
      <div className="card divide-y divide-[#F1ECE4]">{d.plan.map((p: any) => <div key={p.id} className="flex flex-wrap items-center gap-3 px-4 py-2.5">
        <input type="datetime-local" className="input !w-[210px]" value={plan[p.id] || ""} disabled={!["awaiting_approval", "draft"].includes(p.state)}
          onChange={e => setPlan({ ...plan, [p.id]: e.target.value })} />
        <span className={`badge ${p.channel === "website" ? "badge-gold" : ""}`}>{CHANNEL_LABELS[p.channel]}</span>
        <span className="flex-1 min-w-[200px] text-sm">{p.title}</span><StateBadge s={p.state} />
      </div>)}</div>
      <p className="text-xs text-[var(--color-muted)] mt-2">Termini za sajt su iz Podešavanja ({"08, 11, 14, 18, 21h"}); Facebook 15 min posle sajta, Instagram posle 1 h, TikTok posle 2 h, story posle 3 h.</p></>; break;
    case "promo": body = <>
      <Speaker p={by.growth_analytics} text="Ove objave predlažemo za promociju. Samo predlog: ništa se ne plaća i nijedna reklama se ne pokreće." />
      <div className="grid md:grid-cols-2 gap-4">{d.sponsoring.map((p: any) => <div key={p.post_id} className="card overflow-hidden flex">
        <div className="w-36 shrink-0 bg-[var(--color-ivory-2)]">{p.image_url && <img src={p.image_url} className="w-full h-full object-cover" alt="" />}</div>
        <div className="p-4 text-sm space-y-1.5"><div className="kicker !text-[10px]">{CHANNEL_LABELS[p.channel]}</div><div className="serif text-xl leading-tight">{p.title}</div>
          <div><span className="text-[var(--color-muted)]">Zašto:</span> {p.why}</div><div><span className="text-[var(--color-muted)]">Kome:</span> {p.audience}</div>
          <div><span className="text-[var(--color-muted)]">Okvirno:</span> {p.budget}</div></div></div>)}</div>
      {!d.sponsoring.length && <p className="text-[var(--color-muted)]">Nema objave koja se ističe za promociju.</p>}
      <p className="text-xs text-[var(--color-muted)] mt-3">{d.sponsoring_note} Ako se odlučiš, promociju pokrećeš sam u Meta Business Suite.</p></>; break;
    case "decision": body = <>
      <Speaker p={by.editor_in_chief} text={pending ? `Tvoja odluka. ${pending === 1 ? "Jedan tekst čeka" : `${pending} teksta čekaju`} odobrenje.` : "Sve je odlučeno. Hvala!"} />
      <div className="space-y-3">{arts.map((ar: any) => { const open = ar.state === "awaiting_approval"; return <div key={ar.id} className="card p-4">
        <div className="flex flex-wrap items-center gap-3">
          <div className="w-20 h-14 rounded bg-[var(--color-ivory-2)] overflow-hidden shrink-0">{ar.web_assets[0] && <img src={ar.web_assets[0].url} className="w-full h-full object-cover" alt="" />}</div>
          <div className="flex-1 min-w-[200px]"><div className="kicker !text-[10px]">{ar.category}</div><div className="serif text-lg leading-tight">{ar.version.headline}</div>
            <div className="text-xs text-[var(--color-muted)]">{ar.qc ? `Dušan: ${ar.qc.recommendation === "pass" ? "u redu" : ar.qc.recommendation === "revise" ? "predlaže doradu" : "ne preporučuje"}` : ""} · sajt {plan[ar.id] ? when(plan[ar.id]) : "—"}
              {" · "}<Link to={`/approvals/${ar.id}`} className="underline" onClick={onClose}>ceo tekst</Link></div></div>
          <StateBadge s={ar.state} />
        </div>
        <Warnings w={ar.warnings} />
        {open && can(u, "approve") && <div className="flex flex-wrap gap-2 mt-3">
          <input className="input flex-1 min-w-[200px]" placeholder="Komentar (obavezan za izmene)" value={comment[ar.id] || ""} onChange={e => setComment({ ...comment, [ar.id]: e.target.value })} />
          <button className="btn btn-danger btn-sm" disabled={x.busy} onClick={() => x.run(async () => { await post(`/api/articles/${ar.id}/reject`, { comment: comment[ar.id] || "" }); await refresh(); })}>Odbij</button>
          <button className="btn btn-ghost btn-sm" disabled={x.busy || !(comment[ar.id] || "").trim()} onClick={() => x.run(async () => { await post(`/api/articles/${ar.id}/revision`, { comment: comment[ar.id] }); await refresh(); })}>Traži izmene</button>
          {can(u, "schedule") && <button className="btn btn-primary btn-sm" disabled={x.busy} onClick={() => approve(ar.id)}>Odobri i zakaži</button>}
        </div>}
      </div>; })}</div>
      <ErrorBox error={x.error} />
      {msg && <div className="rounded-lg border border-[#C8DCC9] bg-[#EAF2EA] text-[#2F5A36] text-sm px-3 py-2 mt-3">{msg}</div>}
      <div className="flex flex-wrap items-center justify-between gap-3 mt-5">
        <span className="text-xs text-[var(--color-muted)] max-w-md">„Odobri sve“ odobrava sve što čeka i zakazuje po planu sa prethodnog slajda. Na sajt i mreže ide tek u zakazano vreme, i samo ako je ta veza uključena uživo.</span>
        <div className="flex gap-2">
          {can(u, "approve") && can(u, "schedule") && pending > 0 && <button className="btn btn-primary" disabled={x.busy} onClick={() => approve(null)}>{x.busy ? "…" : "Odobri sve i zakaži po planu"}</button>}
          <button className="btn btn-ghost" onClick={() => x.run(async () => { await post(`/api/newsroom/meetings/${meetingId}/finish`); await refresh(); onClose(); })}>Završi sastanak</button>
        </div>
      </div></>; break;
  }

  return (
    <div className="fixed inset-0 z-50 bg-[var(--color-ivory)] flex flex-col">
      <header className="border-b border-[var(--color-line)] px-4 md:px-8 py-3 flex items-center gap-4">
        <div className="serif text-xl tracking-[0.2em] hidden md:block">CLICHÉ</div>
        <nav className="flex-1 overflow-x-auto"><div className="flex gap-1 min-w-max">{SLIDES.map(([k, l, who], i) =>
          <button key={k} onClick={() => setS(i)} className={`flex items-center gap-1.5 rounded-full pl-1 pr-3 py-1 text-sm ${i === s ? "bg-[var(--color-ink)] text-[var(--color-ivory)]" : "text-[var(--color-ink-2)] hover:bg-[var(--color-ivory-2)]"}`}>
            {by[who] && <Face p={by[who]} size={22} />}{i + 1}. {l}</button>)}</div></nav>
        <button className="btn btn-ghost btn-sm" onClick={onClose}>Zatvori</button>
      </header>
      <main className="flex-1 overflow-y-auto"><div className="max-w-6xl mx-auto px-4 md:px-8 py-6 md:py-10">
        <div className="kicker mb-1">Prezentacija · {s + 1} od {SLIDES.length}</div>
        <h1 className="text-3xl md:text-4xl mb-6">{SLIDES[s][1]}</h1>
        {body}
      </div></main>
      <footer className="border-t border-[var(--color-line)] px-4 md:px-8 py-3 flex justify-between">
        <button className="btn btn-ghost" disabled={s === 0} onClick={() => setS(s - 1)}>← Nazad</button>
        {s < SLIDES.length - 1 ? <button className="btn btn-primary" onClick={() => setS(s + 1)}>Dalje: {SLIDES[s + 1][1]} →</button> : <span />}
      </footer>
    </div>
  );
}

function Phone({ so }: { so: any }) {
  const [i, setI] = useState(0);
  const story = so.channel === "instagram_story"; const fb = so.channel === "facebook";
  const img = so.assets[i]?.url;
  if (so.channel === "tiktok") return <TikTokPhone so={so} i={i} setI={setI} />;
  return (
    <div className="shrink-0 w-[270px]">
      <div className="text-xs font-semibold mb-1.5">{CHANNEL_LABELS[so.channel]} <StateBadge s={so.state} /></div>
      <div className="rounded-[28px] border-[6px] border-[#1d1a17] bg-white overflow-hidden shadow-md">
        {story ? <div className="relative aspect-[9/16] bg-black">{img && <img src={img} className="w-full h-full object-cover" alt="" />}
          <div className="absolute top-2 inset-x-2 flex gap-1">{so.assets.map((_: any, n: number) => <span key={n} className={`h-0.5 flex-1 rounded ${n <= i ? "bg-white" : "bg-white/40"}`} />)}</div>
          <div className="absolute top-4 left-3 flex items-center gap-1.5 text-white text-[11px] font-semibold"><span className="w-6 h-6 rounded-full bg-white text-black grid place-items-center serif text-[9px]">C</span>cliche.rs</div>
          {so.assets.length > 1 && <button className="absolute inset-0" onClick={() => setI((i + 1) % so.assets.length)} aria-label="sledeći" />}</div>
        : <>
          <div className="flex items-center gap-2 px-3 py-2"><span className="w-7 h-7 rounded-full bg-[var(--color-ink)] text-white grid place-items-center serif text-[11px]">C</span>
            <div className="text-[12px] font-semibold leading-tight">{fb ? "Cliché magazin" : "cliche.rs"}{fb && <div className="text-[10px] text-[var(--color-muted)] font-normal">Javno</div>}</div></div>
          {fb && <p className="px-3 pb-2 text-[12px] line-clamp-3">{so.caption}</p>}
          <div className="relative bg-[var(--color-ivory-2)] aspect-square">{img && <img src={img} className="w-full h-full object-cover" alt="" />}
            {so.assets.length > 1 && <><button className="absolute right-1 top-1/2 -translate-y-1/2 w-6 h-6 rounded-full bg-white/80 text-xs" onClick={() => setI((i + 1) % so.assets.length)}>›</button>
              <div className="absolute bottom-2 inset-x-0 flex justify-center gap-1">{so.assets.map((_: any, n: number) => <span key={n} className={`w-1.5 h-1.5 rounded-full ${n === i ? "bg-[#3797F0]" : "bg-white/80"}`} />)}</div></>}</div>
          {!fb && <div className="px-3 py-2 text-[12px]"><div className="text-base mb-1">♡ ◯ ➤</div><b>cliche.rs</b> <span className="line-clamp-4 inline">{so.caption}</span>
            <div className="text-[#00376B] mt-1 line-clamp-2">{(so.hashtags || []).map((h: string) => "#" + h).join(" ")}</div></div>}
          {fb && <div className="px-3 py-2 text-[11px] text-[var(--color-muted)] border-t border-[var(--color-line)]">👍 Sviđa mi se · 💬 Komentar · ↗ Podeli</div>}
        </>}
      </div>
    </div>
  );
}

function TikTokPhone({ so, i, setI }: { so: any; i: number; setI: (n: number) => void }) {
  const img = so.assets[i]?.url; const n = so.assets.length;
  return (
    <div className="shrink-0 w-[270px]">
      <div className="text-xs font-semibold mb-1.5">{CHANNEL_LABELS[so.channel]} · foto objava <StateBadge s={so.state} /></div>
      <div className="rounded-[28px] border-[6px] border-[#1d1a17] bg-black overflow-hidden shadow-md">
        <div className="relative aspect-[9/16]">{img && <img src={img} className="w-full h-full object-contain" alt="" />}
          <div className="absolute top-3 inset-x-0 text-center text-white/90 text-[11px] font-semibold">Prati · <span className="border-b-2 border-white pb-0.5">Za tebe</span></div>
          <div className="absolute right-2 bottom-24 flex flex-col items-center gap-3 text-white text-[15px]">
            <span className="w-8 h-8 rounded-full bg-white text-black grid place-items-center serif text-[11px]">C</span><span>♥</span><span>💬</span><span>↗</span></div>
          <div className="absolute left-3 right-12 bottom-3 text-white text-[11px] leading-snug drop-shadow">
            <div className="font-semibold mb-0.5">@cliche.rs</div>
            <div className="line-clamp-3">{so.caption}</div>
            <div className="font-semibold line-clamp-1">{(so.hashtags || []).map((h: string) => "#" + h.replace(/^#/, "")).join(" ")}</div>
            <div className="mt-1 opacity-80">♫ zvuk se bira u TikToku</div></div>
          {n > 1 && <><button className="absolute inset-0" onClick={() => setI((i + 1) % n)} aria-label="sledeći" />
            <div className="absolute bottom-[92px] inset-x-0 flex justify-center gap-1 pointer-events-none">{so.assets.map((_: any, k: number) =>
              <span key={k} className={`w-1.5 h-1.5 rounded-full ${k === i ? "bg-white" : "bg-white/40"}`} />)}</div></>}
        </div>
      </div>
    </div>
  );
}
