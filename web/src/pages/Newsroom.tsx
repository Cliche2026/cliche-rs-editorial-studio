import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post } from "../api";
import { can, useUser } from "../auth";
import { Avatar, AvatarSpec } from "../components/Avatar";
import { Card, Empty, ErrorBox, Loading, Page, StateBadge, dt, useAsync } from "../components/ui";

type Person = {
  key: string; name: string; first: string; gender: "m" | "f"; title: string; avatar: AvatarSpec;
  status: "ok" | "working" | "waiting" | "away"; lines: string[]; badges: { tone: string; text: string }[];
  assign: { kind: "article" | "directive" | "action"; label?: string; action: string; action_label: string } | null;
};
type Meeting = {
  hours: number; people: Person[]; requests: any[];
  table: { plan_date: string | null; articles: number; horoscopes: number; awaiting: number; social_drafts: number };
};

const STATUS: Record<string, [string, string]> = {
  ok: ["#4F7A55", "Sve završeno"], working: ["#B4823A", "Radi"], waiting: ["#B89B6A", "Čeka tebe"], away: ["#A39B90", "Pauza"],
};
const PERIODS: [number, string][] = [[24, "Od juče"], [72, "Poslednja 3 dana"], [168, "Poslednjih 7 dana"]];
const TONE: Record<string, string> = { ok: "badge-ok", gold: "badge-gold", err: "badge-err" };

function Dot({ s }: { s: string }) {
  return <span title={STATUS[s]?.[1]} className="absolute right-0 bottom-1 w-3.5 h-3.5 rounded-full border-2 border-white" style={{ background: STATUS[s]?.[0] }} />;
}

function Seat({ p, active, speaking, onClick, size = 76 }: { p: Person; active: boolean; speaking: boolean; onClick: () => void; size?: number }) {
  return (
    <button onClick={onClick} className="group text-center w-[124px] focus:outline-none">
      <div className="relative mx-auto transition-transform group-hover:-translate-y-0.5" style={{ width: size, height: size }}>
        <div className={`rounded-full p-[3px] bg-white shadow-[0_4px_12px_rgba(0,0,0,.12)] transition-all ${speaking ? "ring-4 ring-[var(--color-champagne)]/50 scale-110" : active ? "ring-2 ring-[var(--color-ink)]" : ""}`}>
          <Avatar a={p.avatar} size={size - 6} />
        </div>
        <Dot s={p.status} />
      </div>
      <div className="text-[13px] font-semibold mt-1.5 leading-tight">{p.name}</div>
      <div className="text-[11px] text-[var(--color-muted)] leading-tight">{p.title}</div>
    </button>
  );
}

export default function Newsroom() {
  const u = useUser(); const qc = useQueryClient(); const x = useAsync();
  const [hours, setHours] = useState(24);
  const [selected, setSelected] = useState<string>("content_writer");
  const [speaking, setSpeaking] = useState<number | null>(null);
  const timer = useRef<number | null>(null);
  const { data, isLoading, error } = useQuery<Meeting>({ queryKey: ["newsroom", hours], queryFn: () => api(`/api/newsroom/meeting?hours=${hours}`), refetchInterval: 30_000 });
  const { data: cats } = useQuery<any[]>({ queryKey: ["categories"], queryFn: () => api("/api/categories") });
  useEffect(() => () => { if (timer.current) window.clearInterval(timer.current); }, []);

  if (isLoading || !data) return <><ErrorBox error={error} /><Loading /></>;
  const people = data.people;
  const sel = people.find(p => p.key === selected) || people[0];
  const current = speaking != null ? people[speaking] : null;

  const startMeeting = () => {
    if (timer.current) window.clearInterval(timer.current);
    setSpeaking(0); setSelected(people[0].key);
    let i = 0;
    timer.current = window.setInterval(() => {
      i += 1;
      if (i >= people.length) { window.clearInterval(timer.current!); timer.current = null; setSpeaking(null); return; }
      setSpeaking(i); setSelected(people[i].key);
    }, 3800);
  };
  const stopMeeting = () => { if (timer.current) window.clearInterval(timer.current); timer.current = null; setSpeaking(null); };
  const choose = (k: string) => { stopMeeting(); setSelected(k); document.getElementById("zadatak")?.scrollIntoView({ behavior: "smooth", block: "nearest" }); };

  const t = data.table;
  const centre = current
    ? <><div className="flex items-center gap-2 justify-center mb-1"><Avatar a={current.avatar} size={30} /><span className="kicker !text-[#E2D2B0]">{current.name}</span></div>
        <div className="serif text-lg lg:text-xl leading-snug max-w-[88%] mx-auto">{current.lines.join(" ")}</div></>
    : <><div className="kicker !text-[#E2D2B0]">Cliché redakcija</div>
        <div className="serif text-2xl lg:text-3xl">{t.plan_date ? "Plan za danas" : "Plan još nije napravljen"}</div>
        <div className="text-[13px] opacity-85 mt-1.5">
          {t.articles} {t.articles === 1 ? "tekst" : t.articles >= 2 && t.articles <= 4 ? "teksta" : "tekstova"} · {t.horoscopes} horoskop · {t.social_drafts} objava za mreže
          <br />{t.awaiting > 0 ? <Link to="/approvals" className="underline">{t.awaiting} čeka tvoje odobrenje</Link> : "Ništa ne čeka tvoje odobrenje"}
        </div></>;

  const n = people.length;
  const dateLabel = new Date().toLocaleDateString("sr-Latn-RS", { weekday: "long", day: "numeric", month: "long" });
  return (
    <Page kicker="Redakcija" title={speaking != null ? "Sastanak je u toku" : "Kolegijum"} actions={<>
      <select className="input !w-auto !py-1.5 !rounded-full text-sm" value={hours} onChange={e => setHours(Number(e.target.value))}>
        {PERIODS.map(([h, l]) => <option key={h} value={h}>{l}</option>)}
      </select>
      {speaking != null
        ? <button className="btn btn-ghost btn-sm" onClick={stopMeeting}>■ Prekini</button>
        : <button className="btn btn-primary btn-sm" onClick={startMeeting}>▶ Pokreni sastanak</button>}</>}>
      <p className="text-sm text-[var(--color-muted)] -mt-4 mb-5 capitalize-first">{dateLabel} · {n} članova redakcije · izveštaji su iz stvarnog rada agenata i sastanak ne troši budžet</p>
      <div className="grid lg:grid-cols-[1fr_380px] gap-5">
        <div className="min-w-0">
          {/* the table (desktop) */}
          <div className="hidden md:block relative h-[620px] rounded-[18px] border border-[var(--color-line)]" style={{ background: "radial-gradient(ellipse at center,#F3EEE6 0,#FAF7F2 70%)" }}>
            <div className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 w-[58%] h-[44%] rounded-[50%]"
              style={{ background: "linear-gradient(160deg,#5b4632,#3d2f22)", boxShadow: "0 18px 40px rgba(60,40,20,.25), inset 0 0 0 10px #6e5640" }}>
              <div className="absolute inset-0 flex flex-col items-center justify-center text-center text-[#F3EEE6] px-10">{centre}</div>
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
              {people.map((p, i) => <Seat key={p.key} p={p} size={64} active={p.key === sel.key} speaking={speaking === i} onClick={() => choose(p.key)} />)}
            </div>
          </div>
          <div className="flex flex-wrap gap-3 mt-3 text-xs text-[var(--color-muted)]">
            {Object.entries(STATUS).map(([k, [c, l]]) => <span key={k} className="inline-flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-full" style={{ background: c }} />{l}</span>)}
          </div>
        </div>

        <div className="space-y-5 min-w-0">
          <Card title="Zapisnik sastanka">
            <div className="divide-y divide-[#F1ECE4] max-h-[460px] overflow-y-auto -mr-2 pr-2">
              {people.filter((_, i) => speaking == null || i <= speaking).map(p => (
                <button key={p.key} onClick={() => choose(p.key)} className={`w-full text-left flex gap-3 py-2.5 ${p.key === current?.key ? "bg-[var(--color-ivory)] -mx-2 px-2 rounded-lg" : ""}`}>
                  <Avatar a={p.avatar} size={36} className="shrink-0 border border-[var(--color-line)]" />
                  <div className="min-w-0">
                    <div className="text-[13px]"><b>{p.name}</b> <span className="text-[11px] text-[var(--color-muted)]">{p.title}</span>{" "}
                      {p.badges.map((b, j) => <span key={j} className={`badge ${TONE[b.tone] || ""} !py-0 ml-1`}>{b.text}</span>)}</div>
                    <p className="text-[13px] leading-snug text-[var(--color-ink-2)] mt-0.5">{p.lines.join(" ")}</p>
                  </div>
                </button>))}
            </div>
          </Card>
          {can(u, "agents_run") && <AssignCard p={sel} people={people} onPick={setSelected} cats={cats || []} x={x}
            done={() => qc.invalidateQueries({ queryKey: ["newsroom"] })} />}
          <Requests list={data.requests} people={people} x={x} done={() => qc.invalidateQueries({ queryKey: ["newsroom"] })} />
        </div>
      </div>
    </Page>
  );
}

function AssignCard({ p, people, onPick, cats, x, done }: { p: Person; people: Person[]; onPick: (k: string) => void; cats: any[]; x: ReturnType<typeof useAsync>; done: () => void }) {
  const u = useUser();
  const [text, setText] = useState("");
  const [cat, setCat] = useState("");
  const [words, setWords] = useState(1000);
  const [now, setNow] = useState(false);
  const [ok, setOk] = useState<string | null>(null);
  useEffect(() => { setOk(null); x.setError(null); }, [p.key]);
  const a = p.assign;
  if (!a) return null;
  const writes = a.kind !== "action";
  const allowed = !writes || can(u, "edit_content");
  const submit = () => x.run(async () => {
    await post("/api/newsroom/assign", { agent_key: p.key, text, run_now: now, category_id: cat || null, target_words: a.kind === "article" ? words : null });
    setText(""); setNow(false);
    setOk(a.kind === "article" ? (now ? `${p.first} je počela sa radom. Tekst stiže na odobrenje kad prođe kontrolu i vizuale.` : `Zadatak je u ${p.first === "Milica" ? "Miličinom" : p.first} redu. Tekst stiže tebi na odobrenje kad bude gotov.`)
      : a.kind === "directive" ? (now ? "Novi plan je napravljen i uzeo je u obzir tvoje uputstvo." : "Uputstvo je zapisano. Ulazi u sledeći plan (svako jutro u 7:15).")
      : "Urađeno. Rezultat vidiš u zapisniku i na stranama Teme, Tok sadržaja i Odobravanje.");
    done();
  });
  return (
    <Card title={<span id="zadatak">Zadaj zadatak</span>}>
      <label className="label">Kome</label>
      <div className="flex items-center gap-2 mb-3">
        <Avatar a={p.avatar} size={32} className="shrink-0 border border-[var(--color-line)]" />
        <select className="input" value={p.key} onChange={e => onPick(e.target.value)}>
          {people.map(q => <option key={q.key} value={q.key}>{q.name} · {q.title}</option>)}
        </select>
      </div>
      {a.kind === "action" ? <>
        <p className="text-sm text-[var(--color-ink-2)] mb-3">{p.first} radi svoj posao po rasporedu. Ako hoćeš da to uradi odmah, klikni ispod. Za nove tekstove zaduži Milicu, a za uputstva o planu Vesnu.</p>
        <button className="btn btn-primary btn-sm w-full justify-center" disabled={x.busy} onClick={submit}>{x.busy ? "Radi…" : a.action_label}</button>
      </> : <>
        <label className="label">{a.kind === "article" ? "Šta da napiše" : "Uputstvo za Vesnu"}</label>
        <textarea className="input min-h-[84px]" value={text} onChange={e => setText(e.target.value)} disabled={!allowed}
          placeholder={a.kind === "article" ? "npr. Tekst o zimskim maskama za lice, akcenat na suvu kožu" : "npr. Ove nedelje više tekstova o lepoti, manje zabave"} />
        {a.kind === "article" && <div className="grid grid-cols-2 gap-2 mt-2">
          <div><label className="label">Kategorija</label>
            <select className="input" value={cat} onChange={e => setCat(e.target.value)}><option value="">Neka izabere sama</option>
              {cats.filter(c => c.kind === "category").map(c => <option key={c.id} value={c.id}>{c.name_sr}</option>)}</select></div>
          <div><label className="label">Dužina (reči)</label>
            <input type="number" className="input" min={300} max={3000} step={100} value={words} onChange={e => setWords(Number(e.target.value))} /></div>
        </div>}
        <label className="flex items-center gap-2 text-sm mt-3"><input type="checkbox" checked={now} onChange={e => setNow(e.target.checked)} />
          {a.kind === "article" ? "Počni odmah (inače ulazi u sledeću proizvodnju)" : "Napravi novi plan odmah"}</label>
        <div className="flex items-center justify-between gap-3 mt-3">
          <span className="text-xs text-[var(--color-muted)]">Ništa ne ide na sajt ni mreže bez tvog odobrenja.</span>
          <button className="btn btn-primary btn-sm" disabled={x.busy || !allowed || text.trim().length < 5} onClick={submit}>{x.busy ? "…" : "Dodeli"}</button>
        </div>
        {!allowed && <p className="text-xs text-[var(--color-muted)] mt-2">Tvoja uloga ne može da zadaje uređivačke zadatke.</p>}
      </>}
      <ErrorBox error={x.error} />
      {ok && <div className="rounded-lg border border-[#C8DCC9] bg-[#EAF2EA] text-[#2F5A36] text-sm px-3 py-2 mt-3">{ok}</div>}
    </Card>
  );
}

function Requests({ list, people, x, done }: { list: any[]; people: Person[]; x: ReturnType<typeof useAsync>; done: () => void }) {
  const u = useUser();
  const by = Object.fromEntries(people.map(p => [p.key, p]));
  const LABEL: Record<string, string> = { open: "U radu", done: "Gotovo", failed: "Nije uspelo", cancelled: "Otkazano" };
  return (
    <Card title="Tvoji zadaci">
      {list.length === 0 ? <Empty>Još nisi zadao nijedan zadatak za stolom.</Empty> :
        <div className="divide-y divide-[#F1ECE4]">
          {list.slice(0, 12).map(r => {
            const p = by[r.agent_key];
            return <div key={r.id} className="py-2 flex gap-2.5 text-sm">
              {p && <Avatar a={p.avatar} size={28} className="shrink-0 border border-[var(--color-line)]" />}
              <div className="min-w-0 flex-1">
                <div className="text-[12px] text-[var(--color-muted)]">{p?.first} · {dt(r.created_at)}</div>
                <div className="leading-snug">{r.text || p?.assign?.action_label}</div>
                {r.article_title && <Link to="/pipeline" className="text-xs underline text-[var(--color-champagne-2)]">{r.article_title}</Link>}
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
        </div>}
    </Card>
  );
}
