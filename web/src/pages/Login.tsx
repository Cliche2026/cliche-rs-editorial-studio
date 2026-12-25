import { useState } from "react";
import { api, setToken } from "../api";
import { useT } from "../i18n";
import { ErrorBox } from "../components/ui";

export default function Login({ onLogin }: { onLogin: (u: any) => void }) {
  const t = useT();
  const [email, setEmail] = useState(""); const [password, setPassword] = useState(""); const [code, setCode] = useState("");
  const [needs, setNeeds] = useState(false); const [err, setErr] = useState<any>(null); const [busy, setBusy] = useState(false);
  const submit = async (e: any) => {
    e.preventDefault(); setBusy(true); setErr(null);
    try {
      const r: any = await api("/api/auth/login", { method: "POST", body: { email, password, code: needs ? code : undefined } });
      if (r.needs_totp) { setNeeds(true); return; }
      setToken(r.token); onLogin(r.user); history.replaceState(null, "", "/");
    } catch (e: any) {
      const known: Record<string, string> = {
        invalid_credentials: "Pogrešna e-pošta ili lozinka.",
        invalid_code: "Pogrešan kod.",
        too_many_attempts: "Previše neuspešnih pokušaja. Sačekajte 15 minuta pa pokušajte ponovo.",
      };
      setErr(known[e.message] || e);
    }
    finally { setBusy(false); }
  };
  return (
    <div className="min-h-full flex items-center justify-center p-6">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4">
        <div className="text-center mb-8"><div className="serif text-5xl tracking-[0.25em]">CLICHÉ</div><div className="kicker mt-2">Editorial Studio</div></div>
        {!needs ? <>
          <div><label className="label">{t("email")}</label><input className="input" type="email" autoComplete="username" value={email} onChange={e => setEmail(e.target.value)} required /></div>
          <div><label className="label">{t("password")}</label><input className="input" type="password" autoComplete="current-password" value={password} onChange={e => setPassword(e.target.value)} required /></div>
        </> : <div><label className="label">{t("code2fa")}</label><input className="input text-center text-2xl tracking-[0.4em]" inputMode="numeric" autoFocus value={code} onChange={e => setCode(e.target.value)} /></div>}
        <ErrorBox error={err} />
        <button className="btn btn-primary w-full justify-center" disabled={busy}>{t("login")}</button>
        <nav aria-label="Legal documents" className="text-center text-xs text-[var(--color-muted)] flex justify-center gap-4 pt-3">
          <a href="/terms.html" className="underline">Terms of Service</a>
          <a href="/privacy.html" className="underline">Privacy Policy</a>
        </nav>
      </form>
    </div>
  );
}
