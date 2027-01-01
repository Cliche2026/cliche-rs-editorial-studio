import "@fontsource/cormorant-garamond/500.css";
import "@fontsource/cormorant-garamond/600.css";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import "./index.css";
import { api, getToken, post, setToken } from "./api";
import { Lang, LangCtx, useLang, useT } from "./i18n";
import { User, UserCtx } from "./auth";
import Login from "./pages/Login";
import Overview from "./pages/Overview";
import Topics from "./pages/Topics";
import Pipeline from "./pages/Pipeline";
import Approvals, { ApprovalDetail } from "./pages/Approvals";
import Agents, { AgentDetail } from "./pages/Agents";
import Budget from "./pages/Budget";
import Knowledge from "./pages/Knowledge";
import Settings from "./pages/Settings";
import Visuals from "./pages/Visuals";
import Social from "./pages/Social";
import Analytics from "./pages/Analytics";
import CalendarPage from "./pages/Calendar";
import Publishing from "./pages/Publishing";
import Newsroom from "./pages/Newsroom";
import ClicheTV from "./pages/ClicheTV";

const qc = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: true, staleTime: 15_000, retry: 1 } } });

const NAV: [string, string, string][] = [
  ["/", "overview", "◎"], ["/redakcija", "newsroom", "☕"], ["/approvals", "approvals", "✓"], ["/calendar", "calendar", "▦"], ["/topics", "topics", "✦"],
  ["/pipeline", "pipeline", "≡"], ["/visuals", "visuals", "◧"], ["/social", "social", "◌"], ["/tv", "tv", "▣"], ["/publishing", "publishing", "↗"],
  ["/analytics", "analytics", "◔"], ["/agents", "agents", "◈"], ["/budget", "budget", "€"], ["/kb", "kb", "❏"], ["/settings", "settings", "⚙"],
];

function Shell({ user }: { user: User }) {
  const t = useT();
  const loc = useLocation();
  const [more, setMore] = useState(false);
  const { data: ov } = useQuery({ queryKey: ["shell"], queryFn: () => api("/api/overview"), refetchInterval: 60_000 });
  const { lang, setLang } = useLang();
  const anyLive = ov && Object.entries(ov.modes || {}).some(([k, m]) => ["openai", "wordpress", "meta"].includes(k) && m === "live");
  const awaiting = (ov?.counts?.awaiting || 0) + (ov?.counts?.social_awaiting || 0);
  useEffect(() => setMore(false), [loc.pathname]);
  const link = ([to, key, icon]: [string, string, string]) => (
    <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) =>
      `flex items-center gap-3 px-3 py-2 rounded-lg text-sm ${isActive ? "bg-[var(--color-ink)] text-[var(--color-ivory)]" : "text-[var(--color-ink-2)] hover:bg-[var(--color-ivory-2)]"}`}>
      <span className="w-4 text-center opacity-80">{icon}</span><span className="flex-1">{t(key)}</span>
      {key === "approvals" && awaiting > 0 && <span className="badge badge-gold !py-0">{awaiting}</span>}
    </NavLink>);
  return (
    <div className="min-h-full md:flex">
      <aside className="hidden md:flex flex-col w-60 shrink-0 border-r border-[var(--color-line)] h-screen sticky top-0 p-4 gap-1 overflow-y-auto">
        <div className="px-3 pb-5 pt-2"><div className="serif text-3xl tracking-[0.2em]">CLICHÉ</div><div className="kicker !text-[10px]">Editorial Studio</div></div>
        {NAV.map(link)}
        <div className="mt-auto pt-4 text-xs text-[var(--color-muted)] px-3 space-y-2">
          <div>{user.name} · {user.role === "owner" ? "Vlasnik" : user.role === "admin" ? "Tehnički administrator" : user.role}</div>
          <div className="flex gap-2">
            <button className={`badge ${lang === "sr" ? "badge-gold" : ""}`} onClick={() => setLang("sr")}>SR</button>
            <button className={`badge ${lang === "en" ? "badge-gold" : ""}`} onClick={() => setLang("en")}>EN</button>
            <button className="badge" onClick={async () => { await post("/api/auth/logout").catch(() => {}); setToken(null); location.href = "/login"; }}>{t("logout")}</button>
          </div>
        </div>
      </aside>
      <main className="flex-1 min-w-0 pb-24 md:pb-0">
        <header className="md:hidden sticky top-0 z-30 bg-[var(--color-ivory)]/95 backdrop-blur border-b border-[var(--color-line)] px-4 py-3 flex items-center justify-between">
          <div className="serif text-2xl tracking-[0.2em]">CLICHÉ</div>
          <div className="flex gap-2"><button className="badge" onClick={() => setLang(lang === "sr" ? "en" : "sr")}>{lang.toUpperCase()}</button></div>
        </header>
        {ov && !anyLive && <div className="bg-[#FFF4DC] border-b border-[#EBD3A0] text-[#7A5A1E] text-xs md:text-sm px-4 py-2 text-center">{t("testBanner")}</div>}
        {ov?.publishing_paused && <div className="bg-[#F8E9E6] text-[#8A3328] text-sm px-4 py-2 text-center">{t("pausedBanner")}</div>}
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/redakcija" element={<Newsroom />} />
          <Route path="/approvals" element={<Approvals />} />
          <Route path="/approvals/:id" element={<ApprovalDetail />} />
          <Route path="/calendar" element={<CalendarPage />} />
          <Route path="/topics" element={<Topics />} />
          <Route path="/pipeline" element={<Pipeline />} />
          <Route path="/visuals" element={<Visuals />} />
          <Route path="/social" element={<Social />} />
          <Route path="/tv" element={<ClicheTV />} />
          <Route path="/publishing" element={<Publishing />} />
          <Route path="/analytics" element={<Analytics />} />
          <Route path="/agents" element={<Agents />} />
          <Route path="/agents/:key" element={<AgentDetail />} />
          <Route path="/budget" element={<Budget />} />
          <Route path="/kb" element={<Knowledge />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<Navigate to="/" />} />
        </Routes>
      </main>
      <nav className="md:hidden fixed bottom-0 inset-x-0 z-40 bg-[var(--color-ivory)] border-t border-[var(--color-line)] grid grid-cols-5 pb-[env(safe-area-inset-bottom)]">
        {NAV.slice(0, 4).map(([to, key, icon]) => (
          <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) => `flex flex-col items-center py-2 text-[11px] ${isActive ? "text-[var(--color-ink)] font-semibold" : "text-[var(--color-muted)]"}`}>
            <span className="text-lg leading-none relative">{icon}{key === "approvals" && awaiting > 0 && <span className="absolute -top-1 -right-3 badge badge-gold !px-1.5 !py-0 !text-[10px]">{awaiting}</span>}</span>{t(key)}
          </NavLink>))}
        <button onClick={() => setMore(!more)} className="flex flex-col items-center py-2 text-[11px] text-[var(--color-muted)]"><span className="text-lg leading-none">⋯</span>{t("more")}</button>
      </nav>
      {more && <div className="md:hidden fixed inset-0 z-30 bg-black/30" onClick={() => setMore(false)}>
        <div className="absolute bottom-16 inset-x-3 card p-3 grid grid-cols-2 gap-1" onClick={e => e.stopPropagation()}>{NAV.slice(4).map(link)}
          <button className="btn btn-ghost btn-sm col-span-2 justify-center mt-2" onClick={async () => { setToken(null); location.href = "/login"; }}>{t("logout")}</button></div>
      </div>}
    </div>
  );
}

function Root() {
  const [lang, setLangRaw] = useState<Lang>((localStorage.getItem("studio_lang") as Lang) || "sr");
  const [user, setUser] = useState<User | null>(null);
  const [checked, setChecked] = useState(false);
  const setLang = (l: Lang) => { localStorage.setItem("studio_lang", l); setLangRaw(l); post("/api/auth/locale", { locale: l }).catch(() => {}); };
  useEffect(() => {
    if (!getToken()) { setChecked(true); return; }
    api<User>("/api/auth/me").then(u => { setUser(u); if (!localStorage.getItem("studio_lang")) setLangRaw(u.locale as Lang); }).catch(() => {}).finally(() => setChecked(true));
  }, []);
  useEffect(() => { document.documentElement.lang = lang === "sr" ? "sr-Latn" : "en"; }, [lang]);
  if (!checked) return null;
  return (
    <LangCtx.Provider value={{ lang, setLang }}>
      <BrowserRouter>
        {user ? <UserCtx.Provider value={user}><Shell user={user} /></UserCtx.Provider>
          : <Routes><Route path="*" element={<Login onLogin={(u: User) => setUser(u)} />} /></Routes>}
      </BrowserRouter>
    </LangCtx.Provider>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><QueryClientProvider client={qc}><Root /></QueryClientProvider></StrictMode>);
