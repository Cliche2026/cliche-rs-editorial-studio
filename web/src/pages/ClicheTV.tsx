import { useEffect, useRef, useState } from "react";
import { useUser } from "../auth";

const SCRIPT = "Ćao, ja sam Ana, virtuelna voditeljka Cliché magazina. Danas pričamo o malim detaljima koji mogu da osveže svakodnevni stil. Koji komad garderobe vi najradije nosite?";
const LIMIT_MB = 100;

function useLocalMedia() {
  const [url, setUrl] = useState("");
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);
  return [url, (file?: File) => setUrl(file ? URL.createObjectURL(file) : "")] as const;
}

export default function ClicheTV() {
  const user = useUser();
  if (user.role !== "owner" && user.role !== "admin") return <div className="p-6">Cliché TV pilot je dostupan vlasniku i tehničkom administratoru.</div>;
  return <Pilot />;
}

function Pilot() {
  const [portrait, setPortrait] = useLocalMedia();
  const [clip, setClip] = useLocalMedia();
  const [audio, setAudio] = useLocalMedia();
  const [script, setScript] = useState(SCRIPT);
  const [error, setError] = useState("");
  const [mode, setMode] = useState<"portrait" | "video">("portrait");
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [voiceName, setVoiceName] = useState("");
  const [speaking, setSpeaking] = useState(false);
  const speechActive = useRef<SpeechSynthesisUtterance | null>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const stage = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const synth = window.speechSynthesis;
    if (!synth) return;
    const update = () => setVoices(synth.getVoices().filter(v => v.localService && /^sr(?:[-_]|$)/i.test(v.lang)));
    update();
    synth.addEventListener("voiceschanged", update);
    return () => { synth.removeEventListener("voiceschanged", update); if (speechActive.current) synth.cancel(); };
  }, []);

  const stop = () => {
    if (speechActive.current) { speechActive.current = null; window.speechSynthesis?.cancel(); }
    setSpeaking(false);
    audioRef.current?.pause();
    videoRef.current?.pause();
  };
  const choose = (file: File | undefined, kind: "image" | "video" | "audio", setMedia: (f?: File) => void) => {
    if (!file) return;
    const allowed: Record<typeof kind, string[]> = { image: ["image/png", "image/jpeg", "image/webp"], video: ["video/mp4", "video/webm"], audio: ["audio/mpeg", "audio/wav", "audio/x-wav", "audio/mp4", "audio/ogg"] };
    if (!allowed[kind].includes(file.type) || file.size > LIMIT_MB * 1024 * 1024 || file.size === 0) {
      setError("Izaberi podržanu datoteku do 100 MB."); return;
    }
    stop(); setError(""); setMedia(file);
    if (kind === "video") setMode("video");
    if (kind === "image") setMode("portrait");
  };
  const speak = () => {
    const voice = voices.find(v => v.voiceURI === voiceName);
    if (!voice || !script.trim() || !window.speechSynthesis) return;
    stop(); setError("");
    const utterance = new SpeechSynthesisUtterance(script.trim());
    utterance.voice = voice; utterance.lang = voice.lang; utterance.rate = 0.95;
    speechActive.current = utterance;
    setSpeaking(true);
    utterance.onend = () => { if (speechActive.current === utterance) { speechActive.current = null; setSpeaking(false); } };
    utterance.onerror = () => { if (speechActive.current === utterance) { speechActive.current = null; setSpeaking(false); setError("Lokalni govor nije uspeo. Probaj odobreni audio snimak."); } };
    window.speechSynthesis.speak(utterance);
  };
  const play = async () => {
    stop(); setError("");
    const player = mode === "video" ? videoRef.current : audioRef.current;
    if (!player) return;
    try { player.currentTime = 0; await player.play(); } catch { setError("Reprodukcija nije uspela. Proveri format datoteke."); }
  };
  const fullscreen = async () => {
    try { if (stage.current?.requestFullscreen) await stage.current.requestFullscreen(); else setError("Prikaz preko celog ekrana nije dostupan u ovom pregledaču."); }
    catch { setError("Prikaz preko celog ekrana nije dostupan."); }
  };
  return <div className="p-4 md:p-8 max-w-6xl mx-auto space-y-6">
    <header>
      <span className="badge badge-test">Privatna proba · bez emitovanja</span>
      <h1 className="text-4xl mt-2">Cliché TV</h1>
      <p className="text-sm text-[var(--color-muted)] mt-1">Ana · virtuelna AI voditeljka Cliché magazina</p>
    </header>
    {error && <p role="alert" className="text-sm text-[var(--color-err)]">{error}</p>}
    <div className="grid lg:grid-cols-[380px_1fr] gap-6 items-start">
      <section className="card p-4 space-y-3">
        <div ref={stage} className="relative aspect-[9/16] overflow-hidden rounded-xl bg-[#36151b] text-white flex items-center justify-center">
          {mode === "video" && clip ? <video key={clip} ref={videoRef} src={clip} playsInline preload="metadata" className="absolute inset-0 h-full w-full object-contain" onError={() => setError("Video ne može da se učita.")} /> :
            portrait ? <img src={portrait} alt="Ana, virtuelna voditeljka" className="absolute inset-0 w-full h-full object-contain" onError={() => setError("Fotografija ne može da se učita.")} /> :
              <div className="text-center p-8"><div className="serif text-4xl">cliché</div><p className="mt-2 text-sm">Dodaj odobrenu Aninu fotografiju</p></div>}
          <span className="absolute top-5 left-4 bg-[#36151b]/90 rounded-full px-3 py-1 text-xs">AI voditeljka · TEST</span>
          <div className="absolute bottom-[15%] left-4 right-16 text-white drop-shadow-lg"><h2 className="serif text-3xl">Ana</h2><p className="text-xs tracking-wide">CLICHÉ TV</p></div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button className="btn btn-primary btn-sm" disabled={mode === "video" ? !clip : !audio} onClick={play}>Pusti probu</button>
          <button className="btn btn-danger btn-sm" onClick={stop}>Zaustavi</button>
          <button className="btn btn-ghost btn-sm" onClick={fullscreen}>Ceo ekran</button>
        </div>
        <p className="text-xs text-[var(--color-muted)]">{mode === "portrait" ? "Statična fotografija; nema sinhronizacije usana." : "Reprodukcija učitanog video snimka; nije AI uživo."}</p>
      </section>
      <section className="space-y-4">
        <div className="card p-5 space-y-3">
          <h2 className="text-2xl">Materijal za probu</h2>
          <p className="text-sm text-[var(--color-muted)]">Datoteke ostaju u ovom pregledaču do zatvaranja ili osvežavanja stranice. Ne šalju se na server.</p>
          <label className="label">Odobrena fotografija Ane (PNG, JPG, WebP)<input className="input mt-1" type="file" accept="image/png,image/jpeg,image/webp" onChange={e => { choose(e.target.files?.[0], "image", setPortrait); e.target.value = ""; }} /></label>
          <label className="label">Animirani pilot (MP4, WebM)<input className="input mt-1" type="file" accept="video/mp4,video/webm" onChange={e => { choose(e.target.files?.[0], "video", setClip); e.target.value = ""; }} /></label>
          <label className="label">Novi odobreni glas (MP3, WAV, M4A, OGG)<input className="input mt-1" type="file" accept="audio/mpeg,audio/wav,audio/x-wav,audio/mp4,audio/ogg" onChange={e => { choose(e.target.files?.[0], "audio", setAudio); e.target.value = ""; }} /></label>
          {audio && <audio ref={audioRef} src={audio} preload="metadata" onError={() => setError("Audio ne može da se učita.")} />}
          <div className="flex gap-2 flex-wrap">
            <button className="btn btn-ghost btn-sm" disabled={!portrait} onClick={() => { stop(); setMode("portrait"); }}>Fotografija</button>
            <button className="btn btn-ghost btn-sm" disabled={!clip} onClick={() => { stop(); setMode("video"); }}>Video</button>
            <button className="btn btn-ghost btn-sm" onClick={() => { stop(); setPortrait(); setClip(); setAudio(); setMode("portrait"); setError(""); }}>Ukloni materijal</button>
          </div>
        </div>
        <div className="card p-5 space-y-3">
          <h2 className="text-2xl">Scenarij i proba izgovora</h2>
          <label className="label">Tekst za čitanje<textarea className="input mt-1" rows={5} maxLength={1200} value={script} onChange={e => setScript(e.target.value)} /></label>
          <label className="label">Lokalni srpski glas<select className="input mt-1" value={voiceName} onChange={e => { stop(); setVoiceName(e.target.value); }}>
            <option value="">Izaberi glas</option>{voices.map(v => <option key={v.voiceURI} value={v.voiceURI}>{v.name} ({v.lang})</option>)}</select></label>
          {voices.length === 0 && <p className="text-sm text-[var(--color-muted)]">Nema instaliranog lokalnog srpskog glasa. Učitaj novi odobreni audio ili video. Nema automatskog prelaska na strani glas ili plaćeni servis.</p>}
          <button className="btn btn-primary btn-sm" disabled={!voiceName || !script.trim() || speaking || mode !== "portrait"} onClick={speak}>Testiraj izgovor</button>
          <p className="text-xs text-[var(--color-muted)]">Sistemski glas je samo tehnička proba, ne konačni Anin glas. Ne animira lice.</p>
        </div>
        <div className="card p-5">
          <h2 className="text-2xl mb-2">TikTok LIVE Studio</h2>
          <ol className="list-decimal pl-5 space-y-1 text-sm">
            <li>Ukloni fizičku kameru i utišaj mikrofon u LIVE Studiju.</li>
            <li>Za privatnu probu dodaj Window capture i izaberi ovaj prozor pregledača; po potrebi uključi prikaz preko celog ekrana.</li>
            <li>Proveri sliku i sistemski zvuk u prikazu. Nemoj pokretati Go LIVE.</li>
          </ol>
          <p className="mt-3 text-xs text-[var(--color-muted)]">Link izvor i pravi avatar u realnom vremenu zahtevaju dodatnu integraciju i potvrdu TikTok pravila. Ovaj pilot nema TikTok / AI API pozive, zakazivanje ili objavljivanje.</p>
        </div>
      </section>
    </div>
  </div>;
}
