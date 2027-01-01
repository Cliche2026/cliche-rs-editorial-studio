import { createContext, useContext } from "react";

type Dict = Record<string, [string, string]>; // key: [sr, en]
const D: Dict = {
  overview: ["Pregled", "Overview"], newsroom: ["Redakcija", "Newsroom"], calendar: ["Kalendar", "Calendar"], topics: ["Teme", "Topics"],
  pipeline: ["Tok sadržaja", "Pipeline"], approvals: ["Odobravanje", "Approvals"], visuals: ["Vizuali", "Visual Studio"],
  tv: ["Cliché TV", "Cliché TV"], social: ["Društvene mreže", "Social media"], analytics: ["Analitika", "Analytics"], agents: ["AI agenti", "AI agents"],
  budget: ["Budžet i troškovi", "Budget & costs"], kb: ["Baza znanja", "Knowledge base"], settings: ["Podešavanja", "Settings"],
  publishing: ["Objave", "Publishing"], more: ["Više", "More"], logout: ["Odjava", "Log out"],
  todayPlan: ["Današnji urednički plan", "Today's editorial plan"], nominated: ["Nominovane teme", "Nominated topics"],
  awaiting: ["Čeka tvoje odobrenje", "Awaiting your approval"], scheduled: ["Zakazane objave", "Scheduled publications"],
  visualPreviews: ["Vizuali", "Visual previews"], socialPreviews: ["Objave za mreže", "Social previews"],
  websiteAnalytics: ["Sajt (7 dana)", "Website (7 days)"], socialAnalytics: ["Mreže (7 dana)", "Social (7 days)"],
  costs: ["Operativni troškovi", "Operational costs"], agentStatus: ["Status agenata", "Agent status"],
  noPlan: ["Plan za danas još nije napravljen.", "No plan for today yet."], makePlan: ["Napravi plan sada", "Create plan now"],
  runProduction: ["Pokreni proizvodnju", "Run production"], scan: ["Skeniraj izvore", "Scan sources"],
  approve: ["Odobri", "Approve"], reject: ["Odbij", "Reject"], revision: ["Traži izmene", "Request revision"],
  schedule: ["Zakaži", "Schedule"], publishNow: ["Odobri i objavi odmah", "Approve & publish now"], edit: ["Izmeni", "Edit"],
  save: ["Sačuvaj", "Save"], cancel: ["Otkaži", "Cancel"], preview: ["Pregled", "Preview"], versions: ["Verzije", "Versions"],
  sources: ["Izvori", "Sources"], seo: ["SEO", "SEO"], qc: ["Kontrola kvaliteta", "Quality control"], cost: ["Trošak", "Cost"],
  testMode: ["TEST REŽIM", "TEST MODE"], simulated: ["SIMULACIJA", "SIMULATED"], live: ["UŽIVO", "LIVE"],
  testBanner: ["Test režim: AI i objave su simulirani, ništa ne izlazi na cliche.rs ni na mreže.", "Test mode: AI and publishing are simulated; nothing reaches cliche.rs or social media."],
  pausedBanner: ["Objavljivanje je pauzirano.", "Publishing is paused."],
  runNow: ["Pokreni agenta", "Run agent now"], testAgent: ["Testiraj", "Test agent"], compare: ["Uporedi modele", "Compare models"],
  instructions: ["Instrukcije", "Instructions"], model: ["Model", "Model"], scheduleTab: ["Raspored", "Schedule"],
  limits: ["Limiti i budžet", "Limits & budget"], history: ["Istorija", "History"], performance: ["Učinak", "Performance"],
  feedback: ["Povratne informacije", "Feedback"], rollback: ["Vrati ovu verziju", "Roll back to this"],
  enable: ["Uključi", "Enable"], disable: ["Isključi", "Disable"], pause: ["Pauziraj", "Pause"],
  enabled: ["Uključen", "Enabled"], paused: ["Pauziran", "Paused"], disabled: ["Isključen", "Disabled"],
  email: ["E-pošta", "Email"], password: ["Lozinka", "Password"], login: ["Prijava", "Sign in"], code2fa: ["Kod iz aplikacije za potvrdu", "Authenticator code"],
  loading: ["Učitavanje…", "Loading…"], empty: ["Ništa za prikaz.", "Nothing to show."], all: ["Sve", "All"],
  remaining: ["Preostalo", "Remaining"], spent: ["Potrošeno", "Spent"], limit: ["Limit", "Limit"], level: ["Nivo", "Level"],
  notifications: ["Obaveštenja", "Notifications"], category: ["Kategorija", "Category"], status: ["Status", "Status"],
};

export type Lang = "sr" | "en";
export const LangCtx = createContext<{ lang: Lang; setLang: (l: Lang) => void }>({ lang: "sr", setLang: () => {} });
export function useT() {
  const { lang } = useContext(LangCtx);
  return (k: string) => (D[k] ? D[k][lang === "sr" ? 0 : 1] : k);
}
export function useLang() { return useContext(LangCtx); }

export const STATE_LABELS: Record<string, [string, string]> = {
  planned: ["Planirano", "Planned"], writing: ["Pisanje", "Writing"], qc_review: ["Kontrola kvaliteta", "QC review"],
  revision: ["Revizija", "Revision"], visuals: ["Vizuali", "Visuals"], social_prep: ["Priprema za mreže", "Social prep"],
  awaiting_approval: ["Čeka odobrenje", "Awaiting approval"], approved: ["Odobreno", "Approved"], scheduled: ["Zakazano", "Scheduled"],
  publishing: ["Objavljuje se", "Publishing"], published: ["Objavljeno", "Published"], rejected: ["Odbijeno", "Rejected"],
  failed: ["Greška", "Failed"], needs_human_decision: ["Tvoja odluka", "Needs your decision"],
  draft: ["Nacrt", "Draft"], pending: ["Na čekanju", "Pending"], claimed: ["Preuzeto", "Claimed"], submitted: ["Poslato", "Submitted"],
  succeeded: ["Uspešno", "Succeeded"], cancelled: ["Otkazano", "Cancelled"], unknown: ["Nepoznat ishod", "Unknown outcome"],
  nominated: ["Nominovano", "Nominated"], selected: ["Izabrano", "Selected"], deferred: ["Odloženo", "Deferred"], used: ["Iskorišćeno", "Used"],
  in_progress: ["U toku", "In progress"], done: ["Gotovo", "Done"], running: ["Radi", "Running"], blocked: ["Blokirano budžetom", "Blocked"],
};
export const CHANNEL_LABELS: Record<string, string> = {
  website: "cliche.rs", instagram_feed: "Instagram objava", instagram_carousel: "Instagram karusel",
  instagram_story: "Instagram Story", facebook: "Facebook", tiktok: "TikTok",
};
export function useStateLabel() {
  const { lang } = useContext(LangCtx);
  return (s: string) => (STATE_LABELS[s] ? STATE_LABELS[s][lang === "sr" ? 0 : 1] : s);
}
