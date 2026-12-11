import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post } from "../api";
import { can, useUser } from "../auth";
import { AvatarSpec, Face } from "../components/Avatar";
import { Card, Empty, ErrorBox, Loading, Page, Score, StateBadge, TestBadge, dt, useAsync } from "../components/ui";

type Person = {
  key: string; name: string; first: string; gender: "m" | "f"; title: string; avatar: AvatarSpec; photo?: string;
  status: "ok" | "working" | "waiting" | "away"; lines: string[]; badges: { tone: string; text: string }[]; working_on: string[];
  assign: { kind: "article" | "directive" | "action"; label?: string; action: string; action_label: string } | null;
};
type Overview = {
  hours: number; people: Person[]; requests: any[];
  table: { plan_date: string | null; articles: number; horoscopes: number; awaiting: number; social_drafts: number };
};
type Item = { task_id: string; article_id: string | null; title: string; category: string | null; state: string; who: string | null;
  label: string; step: number; ready: boolean; error: string | null; retry_task_id: string | null; image_url: string | null };
type Meeting = { id: string; status: "topics" | "working" | "presentation"; items: Item[]; steps: string[]; topics?: any[]; fresh_scan?: boolean; note: string;
  writer?: { limit: number; used: number; left: number } };

const STATUS: Record<string, [string, string]> = {
  ok: ["#4F7A55", "Slobodan"], working: ["#B4823A", "Radi"], waiting: ["#B89B6A", "Čeka tebe"], away: ["#A39B90", "Pauza"],
};
const PERIODS: [number, string][] = [[24, "Od juče"], [72, "Poslednja 3 dana"], [168, "Poslednjih 7 dana"]];
const TONE: Record<string, string> = { ok: "badge-ok", gold: "badge-gold", err: "badge-err" };
const plural = (n: number, one: string, few: string, many: string) =>
  `${n} ${n % 10 === 1 && n % 100 !== 11 ? one : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? few : many}`;

function Seat({ p, active, speaking, onClick, size = 84 }: { p: Person; active: boolean; speaking: boolean; onClick: () => void; size?: number }) {
  return (
    <button onClick={onClick} className="group text-center w-[128px] focus:outline-none">
      <div className="relative mx-auto transition-transform group-hover:-translate-y-0.5" style={{ width: size, height: size }}>
        <div className={`rounded-full p-[3px] bg-white shadow-[0_6px_16px_rgba(0,0,0,.14)] transition-all duration-300 ${speaking ? "ring-4 ring-[var(--color-champagne)]/60 scale-110" : active ? "ring-2 ring-[var(--color-ink)]" : ""}`}>
          <Face p={p} size={size - 6} />
        </div>
        <span title={STATUS[p.status]?.[1]} className={`absolute right-0.5 bottom-1 w-4 h-4 rounded-full border-2 border-white ${p.status === "working" ? "animate-pulse" : ""}`} style={{ background: STATUS[p.status]?.[0] }} />
      </div>
      <div className="text-[14px] font-semibold mt-1.5 leading-tight">{p.name}</div>
      <div className="text-[11px] text-[var(--color-muted)] leading-tight">{p.title}</div>
      {p.working_on?.length > 0 && <div className="text-[10.5px] text-[var(--color-warn)] leading-tight mt-0.5 line-clamp-1">radi: {p.working_on[0]}</div>}
    </button>
  );
}

export default function Newsroom() {
  const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const [hours, setHours] = useState(24);
  const [selected, setSelected] = useState<string>("content_writer");
  const [speaking, setSpeaking] = useState<number | null>(null);
  const timer = useRef<number | null>(null);
  const { data: cur } = useQuery<Meeting | null>({ queryKey: ["meeting"], queryFn: () => api("/api/newsroom/meetings/current"),
    refetchInterval: q => (q.state.data?.status === "working" ? 5_000 : 30_000) });
  const { data, isLoading, error } = useQuery<Overview>({ queryKey: ["newsroom", hours], queryFn: () => api(`/api/newsroom/meeting?hours=${hours}`),
    refetchInterval: cur?.status === "working" ? 8_000 : 30_000 });
  const { data: cats } = useQuery<any[]>({ queryKey: ["categories"], queryFn: () => api("/api/categories") });
  useEffect(() => () => { if (timer.current) window.clearInterval(timer.current); }, []);
  const refresh = () => { qc.invalidateQueries({ queryKey: ["meeting"] }); qc.invalidateQueries({ queryKey: ["newsroom"] }); };

  if (isLoading || !data) return <><ErrorBox error={error} /><Loading /></>;
  const people = data.people;
  const by = Object.fromEntries(people.map(p => [p.key, p]));
  const sel = by[selected] || people[0];
  const current = speaking != null ? people[speaking] : null;
  const phase = cur?.status || "idle";

  const stopRound = () => { if (timer.current) window.clearInterval(timer.current); timer.current = null; setSpeaking(null); };
  const round = () => {
    stopRound(); setSpeaking(0);
    let i = 0;
    timer.current = window.setInterval(() => {
      i += 1;
      if (i >= people.length) { stopRound(); return; }
      setSpeaking(i);
    }, 3200);
  };
  const start = () => x.run(async () => { await post("/api/newsroom/meetings"); refresh(); round(); });
  const choose = (k: string) => { stopRound(); setSelected(k); };

  const t = data.table;
  const ready = cur?.items.filter(i => i.ready).length || 0;
  let centre;
  if (current) centre = <>
    <div className="flex items-center gap-2 justify-center mb-2"><Face p={current} size={34} /><span className="kicker !text-[#E2D2B0]">{current.name} · {current.title}</span></div>
    <div className="serif text-lg lg:text-[22px] leading-snug max-w-[90%] mx-auto">{current.lines.join(" ")}</div></>;
  else if (phase === "topics") centre = <>
    <div className="kicker !text-[#E2D2B0]">Luka predstavlja teme</div>
    <div className="serif text-2xl lg:text-3xl">{plural(cur?.topics?.length || 0, "predlog", "predloga", "predloga")}</div>
    <div className="text-[13px] opacity-85 mt-1.5">Štikliraj teme ispod stola i klikni „Podeli zadatke“.</div></>;
  else if (phase === "working") centre = <>
    <div className="kicker !text-[#E2D2B0]">Ekipa radi</div>
    <div className="serif text-2xl lg:text-3xl">{ready} od {cur!.items.length} spremno</div>
    <div className="w-48 h-1.5 rounded-full bg-white/20 mt-3 mx-auto overflow-hidden"><div className="h-full bg-[#E2D2B0] transition-all" style={{ width: `${(ready / Math.max(1, cur!.items.length)) * 100}%` }} /></div>
    <div className="text-[12px] opacity-75 mt-2">Prezentacija stiže čim svi završe.</div></>;
  else if (phase === "presentation") centre = <>
    <div className="kicker !text-[#E2D2B0]">Prezentacija</div>
    <div className="serif text-2xl lg:text-3xl">Ekipa je spremna</div>
    <div className="text-[13px] opacity-85 mt-1.5">{plural(cur!.items.length, "tekst čeka", "teksta čekaju", "tekstova čeka")} tvoju odluku, ispod stola.</div></>;
  else centre = <>
    <div className="kicker !text-[#E2D2B0]">Cliché redakcija</div>
    <div className="serif text-2xl lg:text-3xl">{t.plan_date ? "Plan za danas" : "Spremni za sastanak"}</div>
    <div className="text-[13px] opacity-85 mt-1.5">
      {plural(t.articles, "tekst", "teksta", "tekstova")} · {t.horoscopes} horoskop · {plural(t.social_drafts, "objava", "objave", "objava")} za mreže
      <br />{t.awaiting > 0 ? <Link to="/approvals" className="underline">{t.awaiting} čeka tvoje odobrenje</Link> : "Ništa ne čeka tvoje odobrenje"}
    </div></>;

  const n = people.length;
  const dateLabel = new Date().toLocaleDateString("sr-Latn-RS", { weekday: "long", day: "numeric", month: "long" });
  const canRun = can(u, "edit_content");
  return (
    <Page kicker="Redakcija" title={phase === "idle" ? "Kolegijum" : phase === "topics" ? "Sastanak: izbor tema" : phase === "working" ? "Ekipa radi" : "Prezentacija"} actions={<>
      <select className="input !w-auto !py-1.5 !rounded-full text-sm" value={hours} onChange={e => setHours(Number(e.target.value))} title="Period za izveštaje">
        {PERIODS.map(([h, l]) => <option key={h} value={h}>{l}</option>)}
      </select>
      {speaking != null && <button className="btn btn-ghost btn-sm" onClick={stopRound}>Preskoči uvod</button>}
      {phase === "idle" && canRun && <button className="btn btn-primary btn-sm" disabled={x.busy} onClick={start}>▶ Počni sastanak</button>}
      {phase !== "idle" && speaking == null && <button className="btn btn-ghost btn-sm" onClick={round}>Ko je šta uradio</button>}</>}>
      <p className="text-sm text-[var(--color-muted)] -mt-4 mb-5">{dateLabel} · {n} članova redakcije · izveštaji su iz stvarnog rada i sastanak ne troši budžet</p>
      <ErrorBox error={x.error} />
      <div className="grid xl:grid-cols-[1fr_380px] gap-5">
        <div className="min-w-0 space-y-5">
          {/* the table (desktop) */}
          <div className="hidden md:block relative h-[640px] rounded-[18px] border border-[var(--color-line)] overflow-hidden" style={{ background: "radial-gradient(ellipse at center,#F3EEE6 0,#FAF7F2 70%)" }}>
            <div className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 w-[56%] h-[42%] rounded-[50%]"
              style={{ background: "linear-gradient(160deg,#5b4632,#3d2f22)", boxShadow: "0 18px 40px rgba(60,40,20,.25), inset 0 0 0 10px #6e5640" }}>
              <div className="absolute inset-0 flex flex-col items-center justify-center text-center text-[#F3EEE6] px-12">{centre}</div>
            </div>
            {people.map((p, i) => {
              const a = -Math.PI / 2 + (i * 2 * Math.PI) / n;
              return <div key={p.key} className="absolute -translate-x-1/2 -translate-y-1/2" style={{ left: `${50 + 40 * Math.cos(a)}%`, top: `${50 + 39 * Math.sin(a)}%` }}>
                <Seat p={p} active={p.key === sel.key} speaking={speaking === i} onClick={() => choose(p.key)} />
              </div>;
            })}
          </div>
          {/* the table (phone) */}
          <div className="md:hidden">
            <div className="rounded-[40px] text-[#F3EEE6] text-center px-5 py-6 mb-4" style={{ background: "linear-gradient(160deg,#5b4632,#3d2f22)" }}>{centre}</div>
            <div className="grid grid-cols-3 gap-y-4 justify-items-center">
              {people.map((p, i) => <Seat key={p.key} p={p} size={72} active={p.key === sel.key} speaking={speaking === i} onClick={() => choose(p.key)} />)}
            </div>
          </div>

          {phase === "topics" && <TopicPicker m={cur!} luka={by.trend_intelligence} cats={cats || []} done={refresh} />}
          {phase === "working" && <Progress m={cur!} by={by} done={refresh} />}
          {phase === "presentation" && <Presentation m={cur!} by={by} done={refresh} />}
        </div>

        <div className="space-y-5 min-w-0">
          <Card title="Zapisnik">
            <div className="divide-y divide-[#F1ECE4] max-h-[520px] overflow-y-auto -mr-2 pr-2">
              {people.filter((_, i) => speaking == null || i <= speaking).map(p => (
                <button key={p.key} onClick={() => choose(p.key)} className={`w-full text-left flex gap-3 py-2.5 ${p.key === current?.key ? "bg-[var(--color-ivory)] -mx-2 px-2 rounded-lg" : ""}`}>
                  <Face p={p} size={40} className="shrink-0" />
                  <div className="min-w-0">
                    <div className="text-[13px]"><b>{p.name}</b> <span className="text-[11px] text-[var(--color-muted)]">{p.title}</span>{" "}
                      {p.badges.map((b, j) => <span key={j} className={`badge ${TONE[b.tone] || ""} !py-0 ml-1`}>{b.text}</span>)}</div>
                    <p className="text-[13px] leading-snug text-[var(--color-ink-2)] mt-0.5">{p.lines.join(" ")}</p>
                  </div>
                </button>))}
            </div>
          </Card>
          {can(u, "agents_run") && <AssignCard p={sel} people={people} onPick={setSelected} cats={cats || []} done={refresh} />}
          <Requests list={data.requests} by={by} done={refresh} />
        </div>
      </div>
    </Page>
  );
}

// ---------------------------------------------------------------- 1. topics with scores
function TopicPicker({ m, luka, cats, done }: { m: Meeting; luka: Person; cats: any[]; done: () => void }) {
  const x = useAsync(); const u = useUser();
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [own, setOwn] = useState<{ headline: string; note: string; category_id: string }[]>([]);
  const [note, setNote] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const topics = m.topics || [];
  const toggle = (id: string) => setPicked(s => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const count = picked.size + own.filter(o => o.headline.trim().length >= 5).length;
  const assign = () => x.run(async () => {
    await post(`/api/newsroom/meetings/${m.id}/assign`, { topic_ids: [...picked], own: own.filter(o => o.headline.trim().length >= 5), note });
    done();
  });
  return (
    <Card title={<span className="flex items-center gap-2"><Face p={luka} size={32} />Luka: predlozi tema</span>} actions={
      <button className="text-xs underline text-[var(--color-muted)]" onClick={() => x.run(async () => { await post(`/api/newsroom/meetings/${m.id}/finish?cancel=true`); done(); })}>Otkaži sastanak</button>}>
      {!m.fresh_scan && <div className="rounded-lg bg-[var(--color-ivory)] border border-[var(--color-line)] p-3 mb-3 text-sm flex flex-wrap items-center gap-3 justify-between">
        <span>Danas još nisam skenirao izvore{topics.length ? ", ovo su teme od prethodnih dana" : ""}.</span>
        {can(u, "agents_run") && <button className="btn btn-ghost btn-sm" disabled={x.busy} onClick={() => x.run(async () => { await post(`/api/newsroom/meetings/${m.id}/scan`); done(); })}>
          {x.busy ? "Skeniram…" : "Skeniraj sada"}</button>}
      </div>}
      {topics.length === 0 ? <Empty>Nema predloga. Klikni „Skeniraj sada“ ili dodaj svoju temu ispod.</Empty> :
        <div className="space-y-2">{topics.map(tp => {
          const on = picked.has(tp.id);
          return <div key={tp.id} className={`rounded-xl border p-3 transition-colors ${on ? "border-[var(--color-ink)] bg-[var(--color-ivory)]" : "border-[var(--color-line)]"}`}>
            <div className="flex flex-wrap gap-3 items-start">
              <input type="checkbox" className="mt-1.5 w-4 h-4 accent-[#111]" checked={on} onChange={() => toggle(tp.id)} />
              <div className="flex-1 min-w-[220px] cursor-pointer" onClick={() => toggle(tp.id)}>
                <div className="kicker !text-[10px]">{tp.section || tp.category || "—"} <TestBadge on={tp.is_test} /></div>
                <div className="serif text-xl leading-tight">{tp.headline}</div>
                <div className="text-sm text-[var(--color-ink-2)] mt-0.5">{tp.angle}</div>
                {tp.duplicate_score >= 0.45 && <span className="badge badge-err mt-1" title={tp.duplicate_of}>moguć duplikat {Math.round(tp.duplicate_score * 100)}%</span>}
              </div>
              <div className="grid grid-cols-5 gap-3 text-center text-xs">
                {[["Relev.", tp.relevance_score], ["Trend", tp.trend_score], ["SEO", tp.seo_score], ["Mreže", tp.social_score], ["Lokal", tp.local_score]].map(([l, v]: any) =>
                  <div key={l}><div className="text-[var(--color-muted)]">{l}</div><Score v={v} /></div>)}
              </div>
              <button className="text-xs underline text-[var(--color-muted)] self-center" onClick={() => setOpen(open === tp.id ? null : tp.id)}>{open === tp.id ? "manje" : "više"}</button>
            </div>
            {open === tp.id && <div className="mt-2 pt-2 border-t border-[var(--color-line)] text-sm grid md:grid-cols-2 gap-3">
              <div>{tp.description}<div className="label mt-2">Originalnost</div>{tp.originality_score ?? "—"} · procena troška €{tp.est_cost_eur ?? "—"}</div>
              <div><div className="label">Izvori</div>{(tp.sources || []).length === 0 ? "—" : tp.sources.slice(0, 4).map((s: any, i: number) =>
                <div key={i} className="truncate"><a className="underline" href={s.url} target="_blank" rel="noreferrer noopener">{s.title || s.url}</a></div>)}</div>
            </div>}
          </div>;
        })}</div>}
      <div className="mt-4 space-y-2">
        <div className="label !mb-0">Tvoje teme</div>
        {own.map((o, i) => <div key={i} className="grid md:grid-cols-[1fr_1fr_170px_auto] gap-2">
          <input className="input" placeholder="Naslov ili tema" value={o.headline} onChange={e => setOwn(own.map((y, j) => j === i ? { ...y, headline: e.target.value } : y))} />
          <input className="input" placeholder="Ugao ili napomena (nije obavezno)" value={o.note} onChange={e => setOwn(own.map((y, j) => j === i ? { ...y, note: e.target.value } : y))} />
          <select className="input" value={o.category_id} onChange={e => setOwn(own.map((y, j) => j === i ? { ...y, category_id: e.target.value } : y))}>
            <option value="">Kategorija</option>{cats.filter(c => c.kind === "category").map(c => <option key={c.id} value={c.id}>{c.name_sr}</option>)}</select>
          <button className="btn btn-ghost btn-sm" onClick={() => setOwn(own.filter((_, j) => j !== i))}>×</button>
        </div>)}
        <button className="btn btn-ghost btn-sm" onClick={() => setOwn([...own, { headline: "", note: "", category_id: "" }])}>+ Dodaj svoju temu</button>
      </div>
      <label className="label mt-4">Napomena za ekipu (nije obavezno)</label>
      <input className="input" value={note} onChange={e => setNote(e.target.value)} placeholder="npr. kraći tekstovi, više lokalnih primera" />
      {m.writer && <p className={`text-xs mt-3 ${count > m.writer.left ? "text-[var(--color-err)]" : "text-[var(--color-muted)]"}`}>
        Milica danas može još {m.writer.left} od {m.writer.limit} zadataka (svaka dorada se računa kao zadatak).
        {count > m.writer.left && " Ostatak će uraditi sutra, ili joj povećaj dnevni limit na strani AI agenti."}</p>}
      <ErrorBox error={x.error} />
      <div className="flex flex-wrap items-center justify-between gap-3 mt-4">
        <span className="text-xs text-[var(--color-muted)]">Svaka izabrana tema postaje tekst sa vizualima i objavama za mreže. Ništa ne izlazi bez tvog odobrenja.</span>
        <button className="btn btn-primary" disabled={x.busy || count === 0} onClick={assign}>{x.busy ? "…" : `Podeli zadatke (${count})`}</button>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- 2. the team at work
function Progress({ m, by, done }: { m: Meeting; by: Record<string, Person>; done: () => void }) {
  const x = useAsync(); const u = useUser();
  return (
    <Card title="Ko šta radi" actions={can(u, "agents_run") && <button className="btn btn-ghost btn-sm" disabled={x.busy}
      title="Ako nešto stoji duže od par minuta" onClick={() => x.run(async () => { await post(`/api/newsroom/meetings/${m.id}/work`); done(); })}>Pogurni rad</button>}>
      <div className="space-y-3">{m.items.map(i => {
        const p = i.who ? by[i.who] : null;
        return <div key={i.task_id} className="rounded-xl border border-[var(--color-line)] p-3">
          <div className="flex items-center gap-3">
            {p ? <Face p={p} size={36} className={i.ready ? "" : "ring-2 ring-[var(--color-warn)]/40"} /> : <div className={`w-9 h-9 rounded-full grid place-items-center shrink-0 ${i.error || i.state === "failed" ? "bg-[#F8E9E6] text-[var(--color-err)] font-semibold" : "bg-[var(--color-ivory-2)]"}`}>{i.error || i.state === "failed" ? "!" : "✓"}</div>}
            <div className="min-w-0 flex-1">
              <div className="kicker !text-[10px]">{i.category || "—"}</div>
              <div className="serif text-lg leading-tight truncate">{i.title}</div>
              <div className="text-xs text-[var(--color-muted)]">{p ? `${p.name}: ${i.label.toLowerCase()}` : i.label}</div>
              {i.error && <div className="text-xs text-[var(--color-err)] mt-0.5">{i.error}</div>}
            </div>
            {i.retry_task_id && can(u, "agents_run") && <button className="btn btn-ghost btn-sm shrink-0" disabled={x.busy}
              onClick={() => x.run(async () => { await post(`/api/tasks/${i.retry_task_id}/retry`); await post(`/api/newsroom/meetings/${m.id}/work`); done(); })}>Pokušaj ponovo</button>}
          </div>
          <div className="grid grid-cols-5 gap-1 mt-3">{m.steps.map((s, k) =>
            <div key={s}><div className={`h-1.5 rounded-full ${k < i.step || (i.ready && i.step === 4) ? "bg-[var(--color-ok)]" : k === i.step ? "bg-[var(--color-warn)] animate-pulse" : "bg-[var(--color-line)]"}`} />
              <div className="text-[10.5px] text-[var(--color-muted)] mt-1 hidden sm:block">{s}</div></div>)}</div>
        </div>;
      })}</div>
      <ErrorBox error={x.error} />
      <div className="flex justify-end mt-3"><button className="text-xs underline text-[var(--color-muted)]"
        onClick={() => x.run(async () => { await post(`/api/newsroom/meetings/${m.id}/finish`); done(); })}>Završi sastanak bez prezentacije</button></div>
    </Card>
  );
}

// ---------------------------------------------------------------- 3. presentation for approval
function Presentation({ m, by, done }: { m: Meeting; by: Record<string, Person>; done: () => void }) {
  const u = useUser(); const x = useAsync(); const qc = useQueryClient();
  const items = m.items.filter(i => i.article_id);
  const [k, setK] = useState(0);
  const [comment, setComment] = useState("");
  const [withSocial, setWithSocial] = useState(true);
  const it = items[Math.min(k, items.length - 1)];
  const { data: d } = useQuery<any>({ queryKey: ["article", it?.article_id], queryFn: () => api(`/api/articles/${it!.article_id}`), enabled: !!it });
  const after = () => { setComment(""); qc.invalidateQueries({ queryKey: ["article"] }); done(); if (k < items.length - 1) setK(k + 1); };
  const approve = () => x.run(async () => {
    await post(`/api/articles/${it.article_id}/approve`, {});
    if (withSocial) for (const s of d?.social || []) if (s.state_t === "awaiting_approval") await post(`/api/social/${s.id}/approve`, {}).catch(() => {});
    after();
  });
  const revise = () => x.run(async () => { await post(`/api/articles/${it.article_id}/revision`, { comment }); after(); });
  const reject = () => x.run(async () => { await post(`/api/articles/${it.article_id}/reject`, { comment }); after(); });
  const decided = items.filter(i => !["awaiting_approval", "needs_human_decision"].includes(i.state)).length;
  if (!it) return <Card title="Prezentacija"><Empty>Nijedan tekst nije stigao do kraja.</Empty>
    <button className="btn btn-primary btn-sm mt-3" onClick={() => x.run(async () => { await post(`/api/newsroom/meetings/${m.id}/finish`); done(); })}>Završi sastanak</button></Card>;
  const v = d?.version; const img = d?.assets?.find((a: any) => a.is_primary)?.url || d?.assets?.[0]?.url || it.image_url;
  const qc0 = d?.reviews?.[0];
  const open = ["awaiting_approval", "needs_human_decision"].includes(d?.article?.state || it.state);
  return (
    <Card title={<span className="flex items-center gap-2"><Face p={by.editor_in_chief} size={32} />Prezentacija · {k + 1} od {items.length}</span>} actions={
      <div className="flex gap-1"><button className="btn btn-ghost btn-sm" disabled={k === 0} onClick={() => setK(k - 1)}>←</button>
        <button className="btn btn-ghost btn-sm" disabled={k >= items.length - 1} onClick={() => setK(k + 1)}>→</button></div>}>
      <div className="grid md:grid-cols-[1.1fr_1fr] gap-5">
        <div className="rounded-xl overflow-hidden bg-[var(--color-ivory-2)] aspect-[4/3] grid place-items-center">{img ? <img src={img} className="w-full h-full object-cover" alt="" />
          : <span className="text-sm text-[var(--color-muted)] flex items-center gap-2"><Face p={by.designer} size={28} />Nina još nije radila vizual za ovaj tekst</span>}</div>
        <div className="min-w-0">
          <div className="kicker">{d?.article?.category || it.category} <StateBadge s={d?.article?.state || it.state} /> <TestBadge on={d?.article?.is_test} /></div>
          <h3 className="serif text-2xl md:text-3xl leading-tight mt-1">{v?.headline || it.title}</h3>
          {v?.subtitle && <p className="text-[var(--color-ink-2)] mt-1">{v.subtitle}</p>}
          {v?.intro && <p className="text-sm text-[var(--color-ink-2)] mt-3 line-clamp-5">{v.intro}</p>}
          <div className="flex flex-wrap gap-3 mt-3 text-xs text-[var(--color-muted)]">
            {qc0 && <span className="flex items-center gap-1.5"><Face p={by.quality_control} size={20} />Dušan: {qc0.recommendation === "pass" ? "u redu" : qc0.recommendation === "revise" ? "predlaže doradu" : "ne preporučuje"}</span>}
            {d && <span>{(v?.body_md || "").split(/\s+/).filter(Boolean).length} reči · trošak €{Number(d.cost_eur || 0).toFixed(3)}</span>}
            <Link to={`/approvals/${it.article_id}`} className="underline">Ceo tekst i izmene</Link>
          </div>
          {qc0?.summary && <p className="text-xs text-[var(--color-ink-2)] mt-2 line-clamp-3">{qc0.summary}</p>}
        </div>
      </div>
      {d?.social?.length > 0 && <div className="mt-5">
        <div className="label flex items-center gap-1.5"><Face p={by.social_media} size={20} />Teodora: objave za mreže</div>
        <div className="flex gap-3 overflow-x-auto pb-1">{d.social.map((s: any) => (
          <div key={s.id} className="w-44 shrink-0 rounded-lg border border-[var(--color-line)] overflow-hidden bg-white">
            <div className="aspect-square bg-[var(--color-ivory-2)]">{s.assets?.[0]?.url && <img src={s.assets[0].url} className="w-full h-full object-cover" alt="" />}</div>
            <div className="p-2"><div className="text-[10px] kicker">{s.channel_t.replace("_", " ")}</div><div className="text-[11.5px] line-clamp-3 text-[var(--color-ink-2)]">{s.caption}</div></div>
          </div>))}</div>
      </div>}
      {can(u, "approve") && open ? <div className="mt-5 pt-4 border-t border-[var(--color-line)] space-y-3">
        <input className="input" value={comment} onChange={e => setComment(e.target.value)} placeholder="Komentar za ekipu (obavezan za izmene)" />
        <div className="flex flex-wrap items-center gap-2 justify-between">
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={withSocial} onChange={e => setWithSocial(e.target.checked)} />Odobri i objave za mreže</label>
          <div className="flex flex-wrap gap-2">
            <button className="btn btn-danger btn-sm" disabled={x.busy} onClick={reject}>Odbij</button>
            <button className="btn btn-ghost btn-sm" disabled={x.busy || !comment.trim()} onClick={revise}>Traži izmene</button>
            <button className="btn btn-primary btn-sm" disabled={x.busy} onClick={approve}>Odobri</button>
          </div>
        </div>
        <p className="text-xs text-[var(--color-muted)]">Odobreno ide Marku. Vreme objave biraš u Kalendaru ili u punom pregledu teksta.</p>
      </div> : <div className="mt-5 pt-4 border-t border-[var(--color-line)] text-sm text-[var(--color-muted)]">Odluka je doneta za ovaj tekst.</div>}
      <ErrorBox error={x.error} />
      <div className="flex items-center justify-between mt-4 text-sm">
        <span className="text-[var(--color-muted)]">Odlučeno: {decided} od {items.length}</span>
        <button className="btn btn-ghost btn-sm" onClick={() => x.run(async () => { await post(`/api/newsroom/meetings/${m.id}/finish`); done(); })}>Završi sastanak</button>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- side: tasks outside the meeting
function AssignCard({ p, people, onPick, cats, done }: { p: Person; people: Person[]; onPick: (k: string) => void; cats: any[]; done: () => void }) {
  const u = useUser(); const x = useAsync();
  const [text, setText] = useState("");
  const [cat, setCat] = useState("");
  const [now, setNow] = useState(false);
  const [ok, setOk] = useState<string | null>(null);
  useEffect(() => { setOk(null); x.setError(null); }, [p.key]);
  const a = p.assign;
  if (!a) return null;
  const writes = a.kind !== "action";
  const allowed = !writes || can(u, "edit_content");
  const submit = () => x.run(async () => {
    await post("/api/newsroom/assign", { agent_key: p.key, text, run_now: now, category_id: cat || null, target_words: a.kind === "article" ? 1000 : null });
    setText(""); setNow(false);
    setOk(a.kind === "article" ? "Zadatak je kod Milice. Tekst stiže tebi na odobrenje kad bude gotov."
      : a.kind === "directive" ? (now ? "Novi plan je napravljen i uzeo je u obzir tvoje uputstvo." : "Uputstvo je zapisano. Ulazi u sledeći plan (svako jutro u 7:15).")
      : "Urađeno. Rezultat vidiš u zapisniku.");
    done();
  });
  return (
    <Card title="Zadaj zadatak">
      <div className="flex items-center gap-2 mb-3">
        <Face p={p} size={36} className="shrink-0" />
        <select className="input" value={p.key} onChange={e => onPick(e.target.value)}>
          {people.map(q => <option key={q.key} value={q.key}>{q.name} · {q.title}</option>)}
        </select>
      </div>
      {a.kind === "action" ? <>
        <p className="text-sm text-[var(--color-ink-2)] mb-3">{p.name} radi po rasporedu. Ako hoćeš odmah, klikni ispod. Za nove tekstove je Milica, a za uputstva o planu Vesna.</p>
        <button className="btn btn-primary btn-sm w-full justify-center" disabled={x.busy} onClick={submit}>{x.busy ? "Radi…" : a.action_label}</button>
      </> : <>
        <textarea className="input min-h-[80px]" value={text} onChange={e => setText(e.target.value)} disabled={!allowed}
          placeholder={a.kind === "article" ? "npr. Tekst o zimskim maskama za lice, akcenat na suvu kožu" : "npr. Ove nedelje više lepote, manje zabave"} />
        {a.kind === "article" && <select className="input mt-2" value={cat} onChange={e => setCat(e.target.value)}><option value="">Kategoriju bira sama</option>
          {cats.filter(c => c.kind === "category").map(c => <option key={c.id} value={c.id}>{c.name_sr}</option>)}</select>}
        <label className="flex items-center gap-2 text-sm mt-2"><input type="checkbox" checked={now} onChange={e => setNow(e.target.checked)} />
          {a.kind === "article" ? "Počni odmah" : "Napravi novi plan odmah"}</label>
        <div className="flex justify-end mt-2"><button className="btn btn-primary btn-sm" disabled={x.busy || !allowed || text.trim().length < 5} onClick={submit}>{x.busy ? "…" : "Dodeli"}</button></div>
      </>}
      <ErrorBox error={x.error} />
      {ok && <div className="rounded-lg border border-[#C8DCC9] bg-[#EAF2EA] text-[#2F5A36] text-sm px-3 py-2 mt-3">{ok}</div>}
    </Card>
  );
}

function Requests({ list, by, done }: { list: any[]; by: Record<string, Person>; done: () => void }) {
  const u = useUser(); const x = useAsync();
  const LABEL: Record<string, string> = { open: "U radu", done: "Gotovo", failed: "Nije uspelo", cancelled: "Otkazano" };
  if (!list.length) return null;
  return (
    <Card title="Tvoji zadaci">
      <div className="divide-y divide-[#F1ECE4]">
        {list.slice(0, 10).map(r => {
          const p = by[r.agent_key];
          return <div key={r.id} className="py-2 flex gap-2.5 text-sm">
            {p && <Face p={p} size={28} className="shrink-0" />}
            <div className="min-w-0 flex-1">
              <div className="text-[12px] text-[var(--color-muted)]">{p?.name} · {dt(r.created_at)}</div>
              <div className="leading-snug">{r.text || p?.assign?.action_label}</div>
              {r.status === "failed" && r.result && <div className="text-xs text-[var(--color-err)]">{r.result}</div>}
            </div>
            <div className="flex flex-col items-end gap-1 shrink-0">
              {r.article_state ? <StateBadge s={r.article_state} /> : <span className={`badge ${r.status === "done" ? "badge-ok" : r.status === "failed" ? "badge-err" : ""}`}>{LABEL[r.status] || r.status}</span>}
              {r.status === "open" && can(u, "edit_content") && !r.article_state &&
                <button className="text-[11px] underline text-[var(--color-muted)]" disabled={x.busy}
                  onClick={() => x.run(async () => { await post(`/api/newsroom/requests/${r.id}/cancel`); done(); })}>Otkaži</button>}
            </div>
          </div>;
        })}
      </div>
    </Card>
  );
}
