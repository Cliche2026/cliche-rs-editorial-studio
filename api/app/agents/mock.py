"""Test-mode output generators. Plausible Serbian Latin structure, always marked [TEST],
so the whole pipeline (DB, QC routing, visuals, approvals, publishing) can be exercised without paid calls."""
import hashlib
import re
from datetime import date, timedelta

T = "[TEST] "

SIGNS = ["ovan", "bik", "blizanci", "rak", "lav", "devica", "vaga", "skorpija", "strelac", "jarac", "vodolija", "ribe"]
MOODS = ["mirniji ritam", "nova energija", "jasnija komunikacija", "neočekivan susret", "kreativni zamah",
         "potreba za odmorom", "lepa vest", "hrabra odluka", "toplina doma", "sitna radost", "fokus na sebe", "lagani preokret"]


def _h(s: str) -> int:
    return int(hashlib.sha1(s.encode()).hexdigest(), 16)


def slugify(s: str) -> str:
    tr = str.maketrans({"č": "c", "ć": "c", "š": "s", "ž": "z", "đ": "dj", "Č": "c", "Ć": "c", "Š": "s", "Ž": "z", "Đ": "dj"})
    s = s.translate(tr).lower()
    s = re.sub(r"\[test\]\s*", "", s)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:80]


def _trend(ctx: dict) -> dict:
    items = ctx.get("items") or []
    cats = ctx.get("categories") or ["Moda", "Lepota", "Lifestyle", "Zabava", "Zdravlje", "Man's World"]
    n = min(int(ctx.get("count", 18)), max(len(items), 6))
    today = date.fromisoformat(ctx.get("date") or date.today().isoformat())
    topics = []
    for i in range(n):
        it = items[i % len(items)] if items else {"title": f"Trend {i+1}", "url": f"https://example.com/trend-{i+1}",
                                                  "published_at": today.isoformat(), "source": "Test izvor"}
        from ..services.rss import SAMPLE_SR
        sample = SAMPLE_SR.get(it["title"].replace("[SIMULACIJA] ", ""))
        slug_names = {"moda": "Moda", "lepota": "Lepota", "lifestyle": "Lifestyle", "zabava": "Zabava",
                      "mans-world": "Man's World", "zdravlje": "Zdravlje"}
        cat = slug_names.get(sample[0]) if sample else None
        cat = cat if cat in cats else cats[(i + _h(it["title"])) % len(cats)]
        short = it["title"] if len(it["title"]) <= 70 else it["title"][:70].rsplit(" ", 1)[0]
        headline = sample[1] if sample else f"{short}: šta to znači za Beograd"
        base = _h(it["title"] + str(i))
        topics.append({
            "headline": f"{T}{headline}",
            "category": cat, "section": "",
            "angle": "Lokalni ugao: kako se trend uklapa u beogradski stil i šta je dostupno kod nas.",
            "description": f"Test nominacija zasnovana na izvoru „{it.get('source', 'izvor')}“. Prava analiza stiže kada se uključi AI model.",
            "sources": [{"url": it["url"], "title": it["title"], "publication": it.get("source", ""),
                         "published_at": it.get("published_at") or today.isoformat()}],
            "relevance_score": 55 + base % 40, "trend_score": 50 + (base >> 3) % 45, "seo_score": 45 + (base >> 5) % 50,
            "social_score": 50 + (base >> 7) % 45, "local_score": 40 + (base >> 9) % 55,
            "originality": "Ugao je prilagođen srpskoj publici; nema istog teksta u arhivi (test procena).",
            "originality_score": 60 + (base >> 11) % 35,
            "recommended_date": (today + timedelta(days=1 + i % 3)).isoformat(),
            "est_cost_eur": 0.12,
        })
    return {"topics": topics, "notes": T + "Test režim: teme su izvedene iz stvarnih naslova izvora bez AI analize."}


def _eic(ctx: dict) -> dict:
    topics = sorted(ctx.get("topics") or [], key=lambda t: -(t.get("relevance_score") or 0))
    k = int(ctx.get("articles_per_day", 4))
    seen_cats: dict = {}
    selected, rejected = [], []
    for t in topics:
        cat = t.get("category") or ""
        if len(selected) < k and seen_cats.get(cat, 0) < 2 and (t.get("duplicate_score") or 0) < 0.6:
            seen_cats[cat] = seen_cats.get(cat, 0) + 1
            selected.append({"topic_id": t["id"], "priority": 2 if len(selected) else 1, "kind": "article",
                             "brief": f"{T}Napiši tekst „{t['headline']}“. Ugao: {t.get('angle', '')} Oko 1000 reči, "
                                      "lokalni kontekst, proveri sve činjenice u izvorima.",
                             "target_words": 1000, "publish_slot": ["08:00", "11:00", "14:00", "18:00"][len(selected) % 4],
                             "reason": "Najviša relevantnost uz ravnotežu kategorija (test logika)."})
        else:
            rejected.append({"topic_id": t["id"], "reason": "Van dnevnog kapaciteta ili kategorija već zastupljena (test)."})
    return {"summary": f"{T}Plan za {ctx.get('date', '')}: {len(selected)} tekstova, horoskop za sutra je zakazan.",
            "selected": selected, "rejected": rejected,
            "category_balance_note": "Ravnoteža kategorija praćena na osnovu poslednjih 7 dana.",
            "bottlenecks": [], "instruction_proposals": []}


_SENT = [
    "Kada govorimo o temi „{t}“, ne govorimo o prolaznoj modi, već o promeni načina na koji biramo, trošimo i živimo",
    "U Beogradu se to već vidi u malim konceptualnim radnjama, na terasama Dorćola i u načinu na koji se oblačimo za posao",
    "Premium ne znači skupo, već promišljeno: manje stvari, bolji materijali i jasniji lični stil",
    "Izvori koje navodimo ukazuju na nekoliko pravaca koji će obeležiti sezonu, a mi smo ih prilagodili domaćem kontekstu",
    "Prvi korak je jednostavan: pogledajte šta već imate i izdvojite komade koje zaista nosite",
    "Drugi korak traži malo više hrabrosti, jer podrazumeva jedan upečatljiv detalj koji menja celu kombinaciju",
    "Treći korak je strpljenje, jer se dobar stil gradi sezonama, a ne jednim odlaskom u kupovinu",
    "Domaći dizajneri sve češće nude komade koji se lako uklapaju u ovaj pravac, uz pristupačnije cene od uvoznih brendova",
    "Stilisti savetuju da se trend testira kroz aksesoare pre nego što se uloži u veće komade",
    "Za večernje izlaske dovoljno je pojačati jednu teksturu, dok dnevna varijanta ostaje svedena",
    "Na društvenim mrežama trend se pojavljuje u stotinama varijacija, ali najbolje izgleda u svom najjednostavnijem obliku",
    "Ono što ga razlikuje od prethodnih sezona jeste naglasak na trajnosti i kvalitetu izrade",
    "Kod nas se ovaj pristup savršeno uklapa u ritam grada koji voli eleganciju bez napora",
    "Cliché preporuka je da birate ono što ćete nositi i za pet godina, a ne samo ove zime",
    "Ako tražite inspiraciju, prošetajte Kosančićevim vencem ili svratite u neku od novih galerija na Savamali",
    "Važno je i kako se osećate u onome što nosite, jer samopouzdanje ostaje najvažniji modni detalj",
    "Cene variraju, ali dobar izbor postoji u gotovo svakom budžetu, od domaćih radionica do premium butika",
    "Na kraju, trend treba da služi vama, a ne obrnuto, i upravo je to suština uredničkog pristupa",
]
_FILL = ["Detalj koji pravi razliku često je sasvim mali", "Ovaj pristup traži meru i jasnu ideju",
         "Rezultat je izgled koji deluje opušteno, ali promišljeno", "Upravo tu leži njegova privlačnost za urbanu publiku"]


def _paragraphs(topic: str, n: int) -> list[str]:
    out = []
    for i in range(n):
        sents = [_SENT[(i * 3 + k) % len(_SENT)].format(t=topic) + f" ({i + 1}.{k + 1})" for k in range(3)]
        out.append(T + ". ".join(sents) + ". " + _FILL[i % len(_FILL)] + f", što je posebno važno u delu {i + 1}.")
    return out


def _writer(ctx: dict) -> dict:
    topic = (ctx.get("topic") or {}).get("headline") or ctx.get("brief", "Tema")[:60]
    topic = topic.replace(T, "")
    cat = ctx.get("category") or "Lifestyle"
    revision = bool(ctx.get("feedback"))
    p = _paragraphs(topic, 6)   # owner 2026-12-15: about 1.5 minutes of reading
    body = (f"{p[0]}\n\n## Zašto baš sada\n\n{p[1]}\n\n### Šta kažu izvori\n\n{p[2]}\n\n"
            f"## Kako da trend prilagodite sebi\n\n{p[3]}\n\n## Cliché zaključak\n\n{p[4]}")
    srcs = [{"url": s.get("url"), "title": s.get("title", ""), "publication": s.get("publication", ""),
             "published_at": s.get("published_at", "")} for s in (ctx.get("sources") or []) if s.get("url")]
    head = topic if len(topic) <= 110 else topic[:110].rsplit(" ", 1)[0]
    seo = f"{topic[:52]} | Cliché"
    meta = (f"{topic[:70]}: šta trend znači za Beograd, kako ga nositi i šta kažu izvori. Cliché urednički vodič za ovu sezonu i dalje."
            )[:155]
    if len(meta) < 140:
        meta = (meta + " Saveti, ideje i lokalni kontekst za vaš stil.")[:155]
    return {"headline": T + head, "subtitle": "Urednički vodič kroz temu koja obeležava sezonu",
            "intro": T + f"Sve što treba da znate o temi „{topic}“, iz ugla Cliché redakcije.",
            "body_md": body, "category": cat, "tags": [cat.lower(), "trend", "beograd", "cliche"],
            "seo_title": seo[:60], "meta_description": meta, "slug": slugify(topic),
            "sources": srcs, "internal_links": [], "visual_brief": "Editorijalna fotografija, prirodno svetlo, slonovača i šampanj tonovi.",
            "social_angle": f"Da li je „{topic}“ trend koji ćete i vi usvojiti?",
            "products": [],
            "revision_notes": "Ispravljene sve primedbe kontrole kvaliteta (test)." if revision else ""}


def _horoscope_weekly(ctx: dict) -> dict:
    """Test-mode weekly humorous horoscope: a spotlight theme taken from the first site topic, three sign images."""
    d = ctx.get("date") or date.today().isoformat()
    site = ctx.get("site_topics") or []
    topic = site[0] if site else {"title": "decembarski izlasci"}
    spot = ["ovan", "vaga", "ribe"]
    signs = {s: {"general": f"{T}{s.capitalize()} ove nedelje ima plan, rezervni plan i plan za izgovor ({i + 1}).",
                 "theme_take": f"{T}Za znak {s}: manje razmišljanja, više dobrih cipela.",
                 "punchline": f"{T}Ne kasniš, samo stižeš sa stilom."} for i, s in enumerate(SIGNS)}
    return {"period": "weekly", "headline": f"{T}Ova tri znaka ove nedelje čeka novo upoznavanje",
            "intro": T + "Zvezde su se dogovorile, a mi samo prenosimo poruku — uz osmeh.",
            "seo_title": f"Nedeljni horoskop {d} | Cliché"[:60],
            "meta_description": f"Šaljivi nedeljni horoskop za {d}: koja tri znaka čeka novo upoznavanje i šta ostali treba da obuku. Cliché horoskop uz osmeh."[:155],
            "slug": slugify(f"nedeljni horoskop {d}"), "astro_context": "",
            "theme": {"title": "Novo upoznavanje", "format": "spotlight", "site_topic": topic.get("title", ""),
                      **({"related_url": topic["url"]} if topic.get("url") else {})},
            "spotlight": [{"sign": s, "title": "Neko novi u kadru", "text": f"{T}{s.capitalize()} ove nedelje upoznaje nekoga u redu za kafu."}
                          for s in spot],
            "signs": signs, "visual_style": "zivotinje",
            "visuals": [{"slot": "cover", "image_prompt": "A ram in a velvet blazer at a tiny café table, two espresso cups",
                         "caption": f"{T}Kad ti zvezde zakažu sastanak, a ti nisi stigla ni da se našminkaš", "alt_text": "Ovan u sakou"}] +
                       [{"slot": "sign", "sign": s, "image_prompt": f"A {s} in a tailored blazer waiting for a date",
                         "caption": f"{T}{s.capitalize()} na prvom sastanku: savršen, kasni 40 minuta", "alt_text": f"Znak {s}"} for s in spot],
            "social_teaser": T + "Proverite da li ste među srećnicima ✨",
            "disclaimer": "Horoskop je zabavnog karaktera i ne predstavlja predviđanje niti stručni savet."}


def _horoscope(ctx: dict) -> dict:
    out = _horoscope_new(ctx)
    return {**out, "changed_parts": ["ovan"]} if ctx.get("revision") else out


def _horoscope_new(ctx: dict) -> dict:
    period = ctx.get("period", "daily")
    if period == "weekly":
        return _horoscope_weekly(ctx)
    d = ctx.get("date") or date.today().isoformat()
    eph = ctx.get("ephemeris") or {}
    moon = (eph.get("moon") or {}).get("sign_sr", "")
    signs = {}
    for i, s in enumerate(SIGNS):
        m = MOODS[(_h(d + s) + i) % len(MOODS)]
        signs[s] = {"general": f"{T}Dan donosi {m}. {('Mesec u znaku ' + moon + ' pojačava intuiciju.') if moon else ''}".strip(),
                    "love": f"{T}{s.capitalize()} u ljubavi: iskren razgovor otvara vrata bliskosti, posebno uveče ({i + 1}).",
                    "career": f"{T}{s.capitalize()} na poslu: jedan fokusiran zadatak vredi više od pet započetih ({i + 1}).",
                    "wellbeing": f"{T}{s.capitalize()} i blagostanje: kratka šetnja i rano veče vraćaju balans ({i + 1}).",
                    "inspiration": f"{T}„Mir je najelegantniji modni detalj.“"}
    label = {"daily": "Dnevni", "weekly": "Nedeljni", "monthly": "Mesečni", "yearly": "Godišnji", "love": "Ljubavni"}.get(period, "Dnevni")
    return {"period": period, "headline": f"{T}{label} horoskop za {d}", "intro": T + "Šta vam zvezde poručuju — uz osmeh.",
            "seo_title": f"{label} horoskop {d} | Cliché"[:60],
            "meta_description": f"{label} horoskop za sve znakove za {d}: ljubav, posao, blagostanje i inspiracija. Cliché horoskop za vaš dan, uz osmeh i bez stresa."[:155],
            "slug": slugify(f"{label} horoskop {d}"), "astro_context": T + (f"Mesec je u znaku {moon}." if moon else ""),
            "signs": signs, "social_teaser": T + "Proverite šta vam donosi dan ✨",
            "disclaimer": "Horoskop je zabavnog karaktera i ne predstavlja predviđanje niti stručni savet."}


def _qc(ctx: dict) -> dict:
    checks = ctx.get("checks") or []
    v = ctx.get("version") or {}
    high = [c for c in checks if not c.get("ok") and c.get("severity") == "high"]
    med = [c for c in checks if not c.get("ok") and c.get("severity") == "medium"]
    force_revise = "[REVISE]" in (v.get("headline") or "")
    rec = "revise" if (high or med or force_revise) else "pass"
    issues = [{"severity": c["severity"], "type": c["check"], "location": "", "problem": c.get("message", ""),
               "suggestion": "Ispraviti prema pravilu."} for c in high + med]
    if force_revise:
        issues.append({"severity": "medium", "type": "test", "location": "naslov", "problem": "Test: zatražena revizija",
                       "suggestion": "Ukloniti oznaku [REVISE] iz naslova."})
    return {"scores": {"accuracy": 80, "language": 82, "tone": 85, "structure": 84, "seo": 78, "originality": 80},
            "issues": issues, "risk_level": "high" if high else ("medium" if issues else "low"),
            "recommendation": rec, "summary": T + ("Tekst je spreman za odobrenje." if rec == "pass" else "Potrebne su ispravke."),
            "seo_suggestions": {}}


def _design(ctx: dict) -> dict:
    a = ctx.get("article") or {}
    title = (a.get("headline") or "Cliché").replace(T, "")
    pal = ["ivory", "noir", "champagne", "blush", "sage"][_h(title) % 5]
    body = [p for p in (a.get("body_md") or "").split("\n") if p.startswith("## ")]
    if ctx.get("pick"):  # choosing among previews: the first offered photo per slot, never the same one twice
        used, picks = set(), []
        for slot, ids in (ctx.get("per_slot") or {}).items():
            c = next((i for i in ids if i not in used), "none")
            used.add(c)
            picks.append({"slot": slot, "candidate_id": c, "reason": "test", "identity": "tacan"})
        return {"picks": picks}
    fashion = "moda" in (a.get("category") or "").lower()
    slides = [{"title": _cut(title, 60), "text": a.get("subtitle", "")}] + \
             [{"title": b[3:].strip()[:50], "text": ""} for b in body[:4]] + [{"title": "Ceo tekst na cliche.rs", "text": ""}]
    return {"overlay_title": _cut(title, 60), "kicker": (a.get("category") or "CLICHÉ").upper(),
            "alt_text": f"Ilustracija uz tekst: {title}", "mood": "elegantno, mirno", "palette": pal,
            "image_prompt": f"Editorial magazine photograph, soft natural light, ivory and champagne tones, theme: {title}",
            "use_ai_image": True, "carousel_slides": slides,
            "featured_photo": {"source": "ai", "visual_style": "editorial_photo",
                               "image_prompt": f"Editorial magazine photograph, theme: {title}"}, "brand_pages": [],
            "body_images": [{"after_heading": b[3:].strip(), "source": "ai", "stock_query": b[3:].strip(),
                             "image_prompt": f"Editorial photograph illustrating: {b[3:].strip()}", "visual_style": "still_life",
                             "alt_text": f"Ilustracija: {b[3:].strip()}", "caption": ""}
                            for n, b in enumerate(body[:3 if fashion else 2])],
            "story_frames": [{"title": title[:50], "text": a.get("subtitle", "")[:80]}, {"title": "Pročitaj na cliche.rs", "text": ""}]}


def _social(ctx: dict) -> dict:
    a = ctx.get("article") or {}
    title = (a.get("headline") or "").replace(T, "")
    extra = {"topicality": {"status": "aktuelno", "reason": T + "tema nije vezana za datum."}} if ctx.get("osvezavanje") else {}
    return {**extra, "instagram_feed": {"caption": f"{T}{title}\n\n{a.get('social_angle', '')}\n\nCeo tekst je na linku u biju.",
                               "hashtags": ["cliche", "clichemagazin", "beograd", "lifestyle", (a.get("category") or "trend").lower().replace(" ", "").replace("'", "")]},
            "instagram_carousel": {"caption": f"{T}{title} — u {4} slajda.", "hashtags": ["cliche", "beograd"],
                                   "slides": [{"title": _cut(title, 60), "text": ""}, {"title": "Zašto baš sada", "text": ""},
                                              {"title": "Kako da ga usvojite", "text": ""}, {"title": "Ceo tekst na cliche.rs", "text": ""}]},
            "instagram_story": {"frames": [{"title": title[:50], "text": "Novo na Cliché"}, {"title": "Pročitaj više", "text": ""}]},
            "facebook": {"text": f"{T}{title}. {a.get('subtitle', '')} Pročitajte ceo tekst na cliche.rs."},
            "tiktok": {"title": _cut(title, 80), "caption": f"{T}{title} — tri stvari koje treba da znate. Ceo tekst je na cliche.rs (link u profilu).",
                       "hashtags": ["cliche", "beograd", "fyp", (a.get("category") or "trend").lower().replace(" ", "").replace("'", "")],
                       "slides": [{"title": _cut(title, 60), "text": ""}, {"title": "Prvo", "text": "Šta se promenilo"},
                                  {"title": "Drugo", "text": "Kako da probate"}, {"title": "Ceo tekst na cliche.rs", "text": "Link je u profilu"}],
                       "video_concept": T + "Ruke, proizvod i tekst na ekranu: tri brza kadra po 3 sekunde, trend zvuk."},
            "reel_concept": T + "Brzi pregled tri ključna saveta iz teksta, 15 sekundi."}


def _pl(n: int, one: str, few: str, many: str) -> str:
    """Serbian plural: 1 tekst, 2 teksta, 5 tekstova (11-14 take the 'many' form)."""
    n = int(n)
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} {few}"
    return f"{n} {many}"


def _cut(s: str, n: int) -> str:
    """Shorten at a word boundary (never mid-word) and drop trailing punctuation."""
    if ":" in s and s.index(":") <= n:
        return s[:s.index(":")]
    if len(s) <= n:
        return s
    return s[:n].rsplit(" ", 1)[0].rstrip(":,;—- ")


def _growth(ctx: dict) -> dict:
    """Test-mode Growth & Analytics report: same structure a real model returns, numbers computed from the
    (simulated) metrics and the Studio's real production records."""
    m, prev = ctx.get("metrics") or {}, ctx.get("previous") or {}
    pr = ctx.get("production") or {}
    sim = ctx.get("simulated")
    tag = " (simulacija)" if sim else ""

    def v(k):
        x = m.get(k)
        return None if x is None else float(x)

    def delta(k):
        a, b = m.get(k), prev.get(k)
        if a is None or not b:
            return ""
        d = (float(a) - float(b)) / float(b) * 100
        return f"{'+' if d >= 0 else ''}{d:.0f}% u odnosu na prethodni dan"

    def n(x, d=0):
        return "n/d" if x is None else f"{x:,.{d}f}".replace(",", ".")

    cats = sorted(((k.split("[", 1)[1].rstrip("]"), val) for k, val in m.items() if k.startswith("ga4.pageviews[") and val),
                  key=lambda x: -x[1])
    top, low = (cats[0] if cats else None), (cats[-1] if cats else None)
    pv, ses = v("ga4.pageviews"), v("ga4.sessions")
    eng, clicks, pos = v("ga4.avg_engagement_sec"), v("gsc.clicks"), v("gsc.avg_position")
    ig, ig_eng, fb = v("meta.ig_reach"), v("meta.ig_engaged"), v("meta.fb_reach")
    er = (ig_eng / ig * 100) if ig and ig_eng is not None else None
    cost = sum(float(c.get("eur") or 0) for c in ctx.get("costs") or [])
    published = ctx.get("published") or []
    web_pub = sum(1 for p in published if p.get("channel") == "website")

    summary = (f"{T}Sajt je imao {n(ses)} sesija i {n(pv)} pregleda{tag}"
               + (f" ({delta('ga4.sessions')})" if delta("ga4.sessions") else "") + ". "
               + (f"Najčitanija rubrika bila je {top[0]} sa {n(top[1])} pregleda, a najslabija {low[0]} ({n(low[1])}). " if top else "")
               + f"Redakcija je pronašla {_pl(pr.get('topics_found', 0), 'temu', 'teme', 'tema')}, napisala "
               + f"{_pl(pr.get('articles_written', 0), 'tekst', 'teksta', 'tekstova')} i pripremila "
               + f"{_pl(pr.get('social_drafts', 0), 'objavu', 'objave', 'objava')} za mreže. "
               + f"Odobreno: {pr.get('approved', 0)}, čeka odluku: {pr.get('awaiting_approval_now', 0)}. "
               + f"Na sajtu objavljeno: {web_pub}. AI trošak dana: €{cost:.2f}.")
    highlights = [
        {"label": "Sesije", "value": n(ses), "comment": delta("ga4.sessions") or tag.strip()},
        {"label": "Pregledi stranica", "value": n(pv), "comment": delta("ga4.pageviews")},
        {"label": "Prosečno zadržavanje", "value": f"{n(eng)} s", "comment": "cilj za premium sadržaj je preko 60 s"},
        {"label": "Najčitanija rubrika", "value": top[0] if top else "n/d", "comment": f"{n(top[1])} pregleda" if top else ""},
        {"label": "Google klikovi", "value": n(clicks), "comment": f"prosečna pozicija {n(pos, 1)}"},
        {"label": "Instagram doseg", "value": n(ig), "comment": f"angažman {n(er, 1)}%" if er is not None else ""},
        {"label": "Facebook doseg", "value": n(fb), "comment": delta("meta.fb_reach")},
        {"label": "Proizvodnja", "value": _pl(pr.get('articles_written', 0), 'tekst', 'teksta', 'tekstova'),
         "comment": f"vizuali: {pr.get('visuals', 0)}, objave za mreže: {pr.get('social_drafts', 0)}, QC provere: {pr.get('qc_reviews', 0)}"},
        {"label": "Odluke vlasnika", "value": f"odobreno: {pr.get('approved', 0)}",
         "comment": f"vraćeno na doradu: {pr.get('revisions_requested', 0)}, odbijeno: {pr.get('rejected', 0)}"},
        {"label": "AI trošak", "value": f"€{cost:.2f}", "comment": "test režim ne troši budžet" if sim else ""},
    ]
    recs = []
    if top:
        recs.append({"for_agent": "editor_in_chief", "priority": 1,
                     "action": f"Sutra planirati 1 dodatni tekst iz rubrike {top[0]} u jutarnjem terminu.",
                     "reason": f"Rubrika {top[0]} je donela najviše pregleda ({n(top[1])})."})
    if low and low != top and low[0] == "Horoskop":
        recs.append({"for_agent": "horoscope", "priority": 2,
                     "action": "Dodati praktičan savet dana na početak svakog znaka i objaviti horoskop pre 07:00.",
                     "reason": f"Horoskop je imao najmanje pregleda ({n(low[1])}); jutarnja objava hvata čitaoce na putu do posla."})
    elif low and low != top:
        recs.append({"for_agent": "trend_intelligence", "priority": 2,
                     "action": f"Proširiti izvore za rubriku {low[0]} i predložiti 2 lokalna ugla (Beograd/Srbija).",
                     "reason": f"{low[0]} ima najmanje pregleda ({n(low[1])}); možda temama nedostaje lokalni ugao."})
    if eng is not None and eng < 60:
        recs.append({"for_agent": "content_writer", "priority": 2,
                     "action": "Pojačati uvod: konkretna činjenica ili lokalni detalj u prve dve rečenice, podnaslovi na svakih 200 reči.",
                     "reason": f"Prosečno zadržavanje je {n(eng)} s, ispod cilja od 60 s."})
    if er is not None:
        recs.append({"for_agent": "social_media", "priority": 3,
                     "action": "Za karusele koristiti pitanje u prvom slajdu i poziv na čuvanje objave.",
                     "reason": f"Angažman na Instagramu je {n(er, 1)}%; sačuvane objave najviše utiču na doseg."})
    if pr.get("awaiting_approval_now", 0) >= 3:
        recs.append({"for_agent": "owner", "priority": 1,
                     "action": f"Pregledati sadržaj koji čeka odobrenje ({pr['awaiting_approval_now']}) pre jutarnjih termina.",
                     "reason": "Bez odobrenja nema objava; termini od 08:00 i 11:00 ostaju prazni."})
    return {"summary": summary, "highlights": highlights, "recommendations": recs,
            "data_gaps": ["GA4", "Search Console", "Meta Insights"] if sim else []}


def _from_schema(schema: dict):
    t = schema.get("type")
    if t == "object":
        return {k: _from_schema(v) for k, v in (schema.get("properties") or {}).items() if k in schema.get("required", [])}
    if t == "array":
        return []
    if t == "integer" or t == "number":
        return 0
    if t == "boolean":
        return False
    if "enum" in schema:
        return schema["enum"][0]
    return T


GENERATORS = {"trend_intelligence": _trend, "editor_in_chief": _eic, "content_writer": _writer, "horoscope": _horoscope,
              "quality_control": _qc, "designer": _design, "social_media": _social, "growth_analytics": _growth}


def generate(agent_key: str, ctx: dict, schema: dict) -> dict:
    g = GENERATORS.get(agent_key)
    return g(ctx) if g else _from_schema(schema)
