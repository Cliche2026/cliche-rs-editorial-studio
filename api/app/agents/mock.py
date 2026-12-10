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
        cat = cats[(i + _h(it["title"])) % len(cats)]
        base = _h(it["title"] + str(i))
        topics.append({
            "headline": f"{T}{it['title'] if len(it['title']) <= 70 else it['title'][:70].rsplit(' ', 1)[0]} — šta to znači za Beograd",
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
    p = _paragraphs(topic, 12)
    body = (f"{p[0]}\n\n{p[1]}\n\n## Zašto baš sada\n\n{p[2]}\n\n{p[3]}\n\n### Šta kažu izvori\n\n{p[4]}\n\n"
            f"## Kako da trend prilagodite sebi\n\n{p[5]}\n\n{p[6]}\n\n### Tri koraka\n\n- {p[7]}\n- {p[8]}\n- {p[9]}\n\n"
            f"## Cliché zaključak\n\n{p[10]}")
    srcs = [{"url": s.get("url"), "title": s.get("title", ""), "publication": s.get("publication", ""),
             "published_at": s.get("published_at", "")} for s in (ctx.get("sources") or []) if s.get("url")]
    head = topic if len(topic) <= 90 else topic[:90].rsplit(" ", 1)[0]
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
            "revision_notes": "Ispravljene sve primedbe kontrole kvaliteta (test)." if revision else ""}


def _horoscope(ctx: dict) -> dict:
    period = ctx.get("period", "daily")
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
    slides = [{"title": title[:60], "text": a.get("subtitle", "")}] + \
             [{"title": b[3:].strip()[:50], "text": ""} for b in body[:4]] + [{"title": "Ceo tekst na cliche.rs", "text": ""}]
    return {"overlay_title": title[:60], "kicker": (a.get("category") or "CLICHÉ").upper(),
            "alt_text": f"Ilustracija uz tekst: {title}", "mood": "elegantno, mirno", "palette": pal,
            "image_prompt": f"Editorial magazine photograph, soft natural light, ivory and champagne tones, theme: {title}",
            "use_ai_image": False, "carousel_slides": slides,
            "story_frames": [{"title": title[:50], "text": a.get("subtitle", "")[:80]}, {"title": "Pročitaj na cliche.rs", "text": ""}]}


def _social(ctx: dict) -> dict:
    a = ctx.get("article") or {}
    title = (a.get("headline") or "").replace(T, "")
    return {"instagram_feed": {"caption": f"{T}{title}\n\n{a.get('social_angle', '')}\n\nCeo tekst je na linku u biju.",
                               "hashtags": ["cliche", "clichemagazin", "beograd", "lifestyle", (a.get("category") or "trend").lower().replace(" ", "").replace("'", "")]},
            "instagram_carousel": {"caption": f"{T}{title} — u {4} slajda.", "hashtags": ["cliche", "beograd"],
                                   "slides": [{"title": title[:60], "text": ""}, {"title": "Zašto baš sada", "text": ""},
                                              {"title": "Kako da ga usvojite", "text": ""}, {"title": "Ceo tekst na cliche.rs", "text": ""}]},
            "instagram_story": {"frames": [{"title": title[:50], "text": "Novo na Cliché"}, {"title": "Pročitaj više", "text": ""}],
                                "link_sticker_text": "Pročitaj"},
            "facebook": {"text": f"{T}{title}. {a.get('subtitle', '')} Pročitajte ceo tekst na cliche.rs."},
            "reel_concept": T + "Brzi pregled tri ključna saveta iz teksta, 15 sekundi."}


def _growth(ctx: dict) -> dict:
    m = ctx.get("metrics") or {}
    return {"summary": f"{T}Izveštaj za period {ctx.get('period', '')}. " +
                       ("Podaci o poseti su simulirani — pravi brojevi stižu kad se poveže GA4." if ctx.get("simulated") else ""),
            "highlights": [{"label": k, "value": str(v), "comment": ""} for k, v in list(m.items())[:6]],
            "recommendations": [{"for_agent": "editor_in_chief", "action": "Zadržati ravnotežu kategorija.",
                                 "reason": "Test preporuka.", "priority": 3}],
            "data_gaps": ["GA4", "Search Console", "Meta Insights"] if ctx.get("simulated") else []}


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
