"""„Osveži društvene mreže“ (owner 2026-12-25): new posts for a text that is already on the site.

One click takes a published article of the Studio, or an older cliche.rs post that only the archive knows, and makes a new
package of posts for approval. The article itself is never touched: not its text, photos, address, date or state, and
nothing is sent to WordPress (an older post is only read, through the public REST API). Posts already published, approved
or scheduled stay as they are; older drafts are set aside only when the new ones are ready. Nothing is published here.
Exactly one refresh per text can be open (unique index), so a second click never starts, or pays for, another one.

rebuild() makes only the pictures again, from the same texts and with the photos that are allowed now: free, no agent."""
import logging
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from .. import db
from . import images, social_photos, storage

MAX_ATTEMPTS = 3
STALE_MIN = 30
TOPICALITY = {"aktuelno": "Tema je i dalje aktuelna", "proveriti": "Proveri pre objave", "zastarelo": "Tema je zastarela"}
PENDING = ("draft", "awaiting_approval")
log = logging.getLogger("studio")


def _errors():
    from .publishing import ApprovalError, NotFound
    return ApprovalError, NotFound


# ------------------------------------------------------------------ what can be refreshed
def _horoscope_over(extra: dict | None) -> bool:
    """A horoscope whose period has passed is not refreshed."""
    ex = extra or {}
    try:
        start = date.fromisoformat(ex.get("date") or "")
    except ValueError:
        return False
    if ex.get("period") == "monthly":
        end = (start.replace(day=1) + timedelta(days=32)).replace(day=1)
    elif ex.get("period") == "yearly":
        end = date(start.year + 1, 1, 1)
    else:
        end = start + timedelta(days=7 if ex.get("period") == "weekly" else 1)
    return datetime.now(ZoneInfo("Europe/Belgrade")).date() >= end


def subject(article_id: str | None = None, wp_post_id: int | None = None) -> dict:
    """{article_id | wp_post_id, title, url, published_at} of something that is really published, or a clear refusal."""
    ApprovalError, NotFound = _errors()
    if not article_id and wp_post_id is not None:
        # an "older post" the Studio itself published is refreshed as its article (its photos and their origin are known)
        article_id = db.val("""select a.id::text from publications p join articles a on a.id::text = p.content_key
                               where p.channel = 'website' and p.mode = 'live' and p.external_id = %s and a.state = 'published'""", [str(wp_post_id)])
    if article_id:
        a = db.one("""select a.*, a.state::text state, v.headline, v.slug, v.extra from articles a join article_versions v on v.id = a.current_version_id
                      where a.id = %s""", [article_id])
        if not a:
            raise NotFound("Tekst ne postoji.")
        if a["state"] != "published":
            raise ApprovalError("„Osveži društvene mreže“ je za objavljene tekstove. Za tekst na odobravanju koristi „Traži izmene“.")
        if a["kind"] == "horoscope" and _horoscope_over(a["extra"]):
            raise ApprovalError("Period ovog horoskopa je prošao, pa se objave za njega ne osvežavaju.")
        p = db.one("""select external_id, external_url, mode, published_at from publications where content_type = 'article' and channel = 'website'
                      and content_key = %s order by (mode = 'live') desc, published_at desc limit 1""", [str(article_id)]) or {}
        return {"article_id": str(article_id), "wp_post_id": None, "title": a["headline"].replace("[TEST] ", ""),
                "url": p.get("external_url") or f"https://cliche.rs/{a['slug']}/", "published_at": p.get("published_at"),
                "external_id": p.get("external_id") if p.get("mode") == "live" else None}
    w = db.one("select * from wp_archive where wp_post_id = %s and not is_simulated", [wp_post_id])
    if not w:
        raise NotFound("Tekst nije u arhivi sajta.")
    return {"article_id": None, "wp_post_id": int(w["wp_post_id"]), "title": w["title"], "url": w["url"],
            "published_at": w["published_at"], "category": (w["categories"] or [""])[0]}


def _where(s: dict) -> tuple[str, object]:
    return ("article_id = %s", s["article_id"]) if s["article_id"] else ("wp_post_id = %s", s["wp_post_id"])


def estimate(article_id: str | None = None, wp_post_id: int | None = None) -> dict:
    """What one refresh usually costs and the upper figure, before anything starts. Free: reads records only."""
    from . import budget
    from .revision import _run_estimate
    s = subject(article_id, wp_post_id)
    parts = [{"label": "Teodora: tekstovi objava", **_run_estimate("social_media", 1)}]
    # Nina looks at free photos only when the text has none that may go on some network
    items = social_photos.of_article(s["article_id"]) if s["article_id"] else []
    look_for = True   # never for a horoscope or a text about real products (no stand-in for a product)
    if s["article_id"]:
        from ..agents.handlers import _is_product_text
        a = db.one("select a.kind, v.extra from articles a join article_versions v on v.id = a.current_version_id where a.id = %s", [s["article_id"]])
        look_for = a["kind"] == "article" and not _is_product_text(a)
    if look_for and any(not social_photos.split(items, p)[0] for p in social_photos.PLATFORMS):
        look = _run_estimate("designer", 1)
        parts.append({"label": "Nina: izbor dozvoljene fotografije", **look})
    col, val = _where(s)
    last = db.one(f"select id, status, finished_at, created_at from social_refreshes where {col} order by created_at desc limit 1", [val])
    return {"title": s["title"], "url": s["url"], "published_at": s["published_at"],
            "parts": [{"label": p["label"], "usual_eur": round(p["usual"], 3), "max_eur": round(p["max"], 3)} for p in parts],
            "usual_eur": round(sum(p["usual"] for p in parts), 2), "max_eur": round(sum(p["max"] for p in parts), 2),
            "price_known": all(p["known"] for p in parts), "remaining_eur": round(budget.status()["remaining_eur"], 2), "last": last}


def request(user: dict, article_id: str | None = None, wp_post_id: int | None = None, comment: str = "") -> dict:
    ApprovalError, _ = _errors()
    s = subject(article_id, wp_post_id)
    try:
        r = db.one("""insert into social_refreshes(article_id, wp_post_id, title, url, comment, requested_by)
                      values (%s,%s,%s,%s,%s,%s) returning id""",
                   [s["article_id"], s["wp_post_id"], s["title"], s["url"], comment.strip()[:1000], user["id"]])
    except psycopg.errors.UniqueViolation:
        raise ApprovalError("Osvežavanje za ovaj tekst je već u toku. Sačekaj da nove objave stignu na odobravanje.") from None
    db.audit("user", str(user["id"]), "social.refresh_requested", "social_refresh", str(r["id"]),
             {"article_id": s["article_id"], "wp_post_id": s["wp_post_id"]})
    return {"refresh_id": str(r["id"])}


# ------------------------------------------------------------------ doing it (pipeline tick)
def run_pending(execution_id: str | None = None, limit: int = 2) -> list[dict]:
    from .pipeline import _safe
    out = []
    db.exec("""update social_refreshes set status = 'neuspelo', finished_at = now(), error = 'prekinuto tokom rada'
               where status = 'u_toku' and started_at < now() - make_interval(mins => %s) and attempts >= %s""", [STALE_MIN, MAX_ATTEMPTS])
    for r in db.all("""select id from social_refreshes where status = 'na_cekanju'
                       or (status = 'u_toku' and started_at < now() - make_interval(mins => %s)) order by created_at limit %s""", [STALE_MIN, limit]):
        rid = str(r["id"])
        got = db.one("""update social_refreshes set status = 'u_toku', started_at = now(), attempts = attempts + 1 where id = %s
                        and (status = 'na_cekanju' or started_at < now() - make_interval(mins => %s)) returning *""", [rid, STALE_MIN])
        if not got:
            continue
        res = _safe(f"social_refresh:{rid}", _run, got, execution_id)
        if res.get("skipped"):   # a limit or the budget: it waits and does not count as an attempt
            db.exec("update social_refreshes set status = 'na_cekanju', attempts = attempts - 1, error = %s where id = %s", [str(res["skipped"])[:300], rid])
        elif not res.get("ok"):
            done = got["attempts"] >= MAX_ATTEMPTS
            db.exec("""update social_refreshes set status = %s, error = %s, finished_at = case when %s then now() end where id = %s""",
                    ["neuspelo" if done else "na_cekanju", str(res.get("error"))[:300], done, rid])
            if done:
                db.notify("Osvežavanje mreža nije uspelo", f"„{got['title']}“: {str(res.get('error'))[:200]} Ranije objave su ostale iste.",
                          "error", "/social")
        out.append(res)
    return out


def _look_of(r: dict) -> tuple[dict, dict]:
    """(look, article for Teodora) of a refresh: from the Studio's article or from the text read from the site."""
    from ..agents import handlers as h
    src = r["source"] or {}
    if r["article_id"]:
        a = db.one("select * from articles where id = %s", [r["article_id"]])
        v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
        if src.get("title"):   # the title may have been changed on the site after publishing: the real one counts
            v = {**v, "headline": src["title"]}
        cat = db.val("select name_sr from categories where id = %s", [a["category_id"]]) if a["category_id"] else None
        look = h._social_look(a, v, cat)
        art = {"headline": v["headline"], "subtitle": v["subtitle"], "intro": v["intro"], "social_angle": v["social_angle"],
               "category": cat or "", "kind": a["kind"], "url": r["url"]}
        if look["weekly"]:
            art.update({"ton": "šaljiv i duhovit, sa ukusom (nedeljni horoskop)", "tema": (look["weekly"].get("theme") or {}).get("title", "")})
        body = src.get("text") or v["body_md"]
    else:
        cat = src.get("category") or "Cliché"
        v = {"headline": src["title"], "subtitle": "", "intro": src.get("excerpt") or "", "extra": {}, "body_md": src.get("text") or ""}
        look = {"article_id": None, "kind": "article", "is_test": False, "version": v, "headline": v["headline"], "subtitle": "",
                "intro": v["intro"], "weekly": None, "palette": None, "kicker": cat.upper(), "category": cat, "title": v["headline"],
                "carousel_slides": [], "photos": social_photos.of_archive({**src, "url": r["url"]}), "product_text": False}
        art = {"headline": v["headline"], "subtitle": "", "intro": v["intro"], "social_angle": "", "category": cat, "kind": "article", "url": r["url"]}
        body = v["body_md"]
    look["refresh_id"] = str(r["id"])
    return look, {"article": art, "body_excerpt": body[:2500]}


def _read_site(r: dict, s: dict) -> dict:
    """The text as it is on the site now. An older post must be readable; for a Studio article its own version is enough."""
    from ..adapters import wordpress
    from ..adapters.base import is_live
    if r["article_id"]:
        if not s.get("external_id") or not is_live("wp_archive"):
            return {}
        try:
            p = wordpress.read_post(int(s["external_id"]))
        except Exception as e:  # noqa: BLE001
            log.info("social refresh %s: site text not read (%s)", r["id"], type(e).__name__)
            return {}
        return {"title": p["title"], "text": p["text"]}
    p = wordpress.read_post(int(r["wp_post_id"]))
    photos = []
    for x in p["photos"]:
        try:
            data, _, _ = images.download_image(x["url"])
        except Exception:  # noqa: BLE001  too small, moved or unreadable: simply not offered
            continue
        import hashlib
        path = f"assets/arhiva/{r['wp_post_id']}-{hashlib.sha256(data).hexdigest()[:24]}.jpg"
        if not storage.resolve(path):
            storage.save(path, data)
        photos.append({**x, "path": path})
    return {"title": p["title"], "text": p["text"][:20000], "excerpt": p["excerpt"], "category": s.get("category") or "", "photos": photos}


def _run(r: dict, execution_id: str | None = None) -> dict:
    from ..agents import handlers as h
    s = subject(str(r["article_id"]) if r["article_id"] else None, r["wp_post_id"])   # still published?
    src = {**(r["source"] or {}), **_read_site(r, s)}
    r = {**r, "source": src}
    db.exec("update social_refreshes set source = %s where id = %s", [Jsonb(src), r["id"]])
    look, task = _look_of(r)
    col, val = ("s.article_id = %s", r["article_id"]) if r["article_id"] else \
        ("s.refresh_id in (select id from social_refreshes where wp_post_id = %s)", r["wp_post_id"])
    earlier = db.all(f"""select s.channel::text channel, s.caption from social_posts s where {col} and s.state <> 'draft' and s.caption <> ''
                         and s.refresh_id is distinct from %s order by s.created_at desc, s.id limit 8""", [val, r["id"]])
    # (never the half-made posts of this very refresh: a repeated attempt must ask the same thing and pay only once)
    task["osvezavanje"] = {"id": str(r["id"]), "objavljeno": str(s["published_at"] or "")[:10], "primedba_urednice": r["comment"],
                           "danas": datetime.now(ZoneInfo("Europe/Belgrade")).date().isoformat(),
                           "ranije_objave": [{**x, "caption": x["caption"][:400]} for x in earlier]}
    user_id = str(r["requested_by"]) if r["requested_by"] else None
    # a repeated attempt uses the texts already paid for, whatever she changed in the meantime
    run_id = src.get("social_run")
    o = db.val("select output from agent_runs where id = %s and status = 'succeeded'", [run_id]) if run_id else None
    if not o:
        res = h._social_run(task, task["article"], trigger="manual", user_id=user_id, execution_id=execution_id)
        o, run_id = res.output, res.run_id
        src = {**src, "social_run": str(run_id)}
        db.exec("update social_refreshes set source = %s where id = %s", [Jsonb(src), r["id"]])
    alt = src.get("alternative")
    if alt is None and look["kind"] == "article" and h._networks_without_photo(look):
        alt = h._social_alternative(look, task["article"], trigger="manual", user_id=user_id, execution_id=execution_id)
        src = {**src, "alternative": alt}   # kept, so a repeated attempt never pays for the look again
        db.exec("update social_refreshes set source = %s where id = %s", [Jsonb(src), r["id"]])
    left = db.all(f"""select distinct s.channel::text channel from social_posts s where {col} and s.state in ('approved', 'scheduled')""", [val])
    notes = _make(look, o, run_id, r["url"], alt, old_sql=col, old_val=val)
    if left:
        notes.append("Ranije odobrene i zakazane objave nisu menjane; proveri da se termini ne poklope.")
    src["extras"] = _extras(look, o, alt, (src.get("extras") or {}))
    t = o.get("topicality") or {}
    topic = f"{TOPICALITY[t['status']]}. {t.get('reason') or ''}".strip() if t.get("status") in TOPICALITY else ""
    old = t.get("status") in ("proveriti", "zastarelo")
    db.exec("""update social_refreshes set status = 'gotovo', finished_at = now(), error = '', note = %s, topicality = %s, run_id = %s, source = %s
               where id = %s""", [" ".join(notes), topic, run_id, Jsonb(src), r["id"]])
    db.notify("Nove objave čekaju tvoje odobrenje", f"„{look['headline']}“" + (f": {topic}" if old else ": osvežene objave za mreže su spremne."),
              "warning" if old else "info", "/social")
    return {"refresh_id": str(r["id"]), "run_id": run_id}


def _make(look: dict, o: dict, run_id: str | None, url: str, alt: list[dict] | None, *, old_sql: str, old_val, skip: set[str] | None = None,
          keep: dict[str, dict] | None = None) -> list[str]:
    """The new posts first; only when all of them are made are the earlier drafts set aside. A failure leaves what was."""
    from ..agents import handlers as h
    before = {x["id"] for x in db.all(f"select s.id from social_posts s where {old_sql}", [old_val])}
    try:
        created, notes = h._social_package(look, o, run_id, url, alt, skip=skip, keep=keep)
    except Exception:
        half = [x["id"] for x in db.all(f"select s.id from social_posts s where {old_sql}", [old_val]) if x["id"] not in before]
        db.exec("update social_posts set state = 'rejected' where id = any(%s) and state in ('draft', 'awaiting_approval')", [half])
        raise
    db.exec(f"""update social_posts s set state = 'rejected' where {old_sql} and s.state in ('draft', 'awaiting_approval')
                and not s.id = any(%s::uuid[])""", [old_val, created])
    return notes


def _extras(look: dict, o: dict, alt: list[dict] | None, previous: dict) -> dict:
    from ..agents import handlers as h
    out = {"reel_concept": o.get("reel_concept", ""), "tiktok_video_concept": (o.get("tiktok") or {}).get("video_concept", "")}
    if look["kind"] == "article":
        try:
            out["reel_cover"] = h._reel_cover(look, previous.get("reel_cover") or {}, alt)
        except Exception as e:  # noqa: BLE001  extra material: it never stops the posts
            log.info("reel cover not made: %s", type(e).__name__)
    return out


# ------------------------------------------------------------------ only the pictures again (free)
def photos_of(article_id: str | None = None, refresh_id: str | None = None) -> list[dict]:
    _, NotFound = _errors()
    if article_id:
        if not db.val("select 1 from articles where id = %s", [article_id]):
            raise NotFound("Tekst ne postoji.")
        return social_photos.of_article(article_id)
    r = db.one("select * from social_refreshes where id = %s", [refresh_id])
    if not r:
        raise NotFound("Osvežavanje nije pronađeno.")
    return social_photos.of_article(str(r["article_id"])) if r["article_id"] else social_photos.of_archive({**(r["source"] or {}), "url": r["url"]})


def rebuild(user: dict, article_id: str | None = None, refresh_id: str | None = None) -> dict:
    """The pictures of the posts that still wait for her, made again with the photos allowed now. The texts (also the ones
    she edited) stay; approved, scheduled and published posts are not touched; a post she rejected does not return."""
    from ..agents import handlers as h
    from .revision import WORKING
    ApprovalError, NotFound = _errors()
    if refresh_id:
        r = db.one("select * from social_refreshes where id = %s", [refresh_id])
        if not r:
            raise NotFound("Osvežavanje nije pronađeno.")
        if r["status"] != "gotovo":
            raise ApprovalError("Objave se još prave; sačekaj da stignu na odobravanje.")
        article_id = str(r["article_id"]) if r["article_id"] else None
    if article_id:
        st = db.val("select state::text from articles where id = %s", [article_id])
        if not st:
            raise NotFound("Tekst ne postoji.")
        if st in WORKING + ("writing",) or db.val("""select 1 from social_refreshes where article_id = %s
                                                     and status in ('na_cekanju', 'u_toku')""", [article_id]):
            raise ApprovalError("Paket je još u izradi; sačekaj da stigne na odobravanje.")
    scope, val = ("s.refresh_id = %s", refresh_id) if refresh_id else ("s.article_id = %s", article_id)
    with db.tx() as lock:
        if not lock.execute("select pg_try_advisory_xact_lock(hashtext(%s)) ok", [f"social_rebuild:{article_id or refresh_id}"]).fetchone()["ok"]:
            raise ApprovalError("Slike se već prave; sačekaj da se završi.")
        last = db.one(f"""select s.run_id, s.refresh_id, s.link_url from social_posts s where {scope} and s.run_id is not null
                          order by s.created_at desc limit 1""", [val])
        o = db.val("select output from agent_runs where id = %s and status = 'succeeded'", [last["run_id"]]) if last else None
        if not o or "instagram_feed" not in o:
            raise ApprovalError("Za ovaj tekst nema sačuvanih objava od kojih se slike prave ponovo.")
        posts = db.all("""select s.id, s.channel::text channel, s.state::text state, s.caption, s.hashtags,
                                 exists(select 1 from audit_logs l where l.action = 'social.rejected' and l.entity_id = s.id::text) by_her
                          from social_posts s where s.run_id = %s and s.refresh_id is not distinct from %s order by s.created_at""",
                       [last["run_id"], last["refresh_id"]])
        now = {p["channel"]: p for p in posts}   # the newest post of each channel
        skip = {ch for ch, p in now.items() if p["state"] not in PENDING and (p["state"] != "rejected" or p["by_her"])}
        keep = {ch: {"caption": re.sub(r"\n\nFoto: [^\n]*$", "", p["caption"]), "hashtags": p["hashtags"]} for ch, p in now.items() if ch not in skip}
        if last["refresh_id"]:
            r = db.one("select * from social_refreshes where id = %s", [last["refresh_id"]])
            look, _ = _look_of(r)
            alt = (r["source"] or {}).get("alternative")
        else:
            a = db.one("select * from articles where id = %s", [article_id])
            v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
            look = h._social_look(a, v, db.val("select name_sr from categories where id = %s", [a["category_id"]]) if a["category_id"] else None)
            alt = ((a["meta"] or {}).get("social_alternative") or {}).get("photos")
        notes = _make(look, o, str(last["run_id"]), last["link_url"], alt, old_sql="s.run_id = %s", old_val=last["run_id"], skip=skip, keep=keep)
        if last["refresh_id"]:
            src = r["source"] or {}
            db.exec("update social_refreshes set note = %s, source = %s where id = %s",
                    [" ".join(notes), Jsonb({**src, "extras": _extras(look, o, alt, src.get("extras") or {})}), r["id"]])
        else:
            db.exec("update articles set meta = (meta - 'social_note') || %s where id = %s",
                    [Jsonb({**({"social_note": " ".join(notes)} if notes else {}),
                            **{k: x for k, x in _extras(look, o, alt, a["meta"] or {}).items() if k == "reel_cover"}}), article_id])
    db.audit("user", str(user["id"]), "social.visuals_rebuilt", "article" if article_id else "social_refresh", article_id or refresh_id, {})
    return {"ok": True}


# ------------------------------------------------------------------ lists for the screen
def archive(q: str = "", limit: int = 20) -> list[dict]:
    """Older posts of cliche.rs with the state of their last refresh. Free: the Studio's own index of the site."""
    return db.all("""select w.wp_post_id, w.title, w.url, w.published_at, w.categories, r.id refresh_id, r.status, r.finished_at
                       from wp_archive w left join lateral (select id, status, finished_at from social_refreshes r where r.wp_post_id = w.wp_post_id
                                                            order by created_at desc limit 1) r on true
                      where not w.is_simulated and (%(q)s = '' or w.title ilike %(like)s or similarity(w.title, %(q)s) > 0.3)
                      order by case when %(q)s = '' then 0 else -similarity(w.title, %(q)s) end, w.published_at desc nulls last limit %(n)s""",
                  {"q": q.strip(), "like": f"%{q.strip()}%", "n": max(1, min(limit, 50))})


def recent(limit: int = 20) -> list[dict]:
    from ..security import media_url
    rows = db.all("""select id, article_id, wp_post_id, title, url, status, comment, topicality, note, error, created_at, finished_at,
                            source->'extras' extras,
                            (select count(*) from social_posts s where s.refresh_id = r.id and s.state = 'awaiting_approval') waiting
                       from social_refreshes r order by created_at desc limit %s""", [limit])
    for r in rows:
        cover = ((r["extras"] or {}).get("reel_cover") or {}).get("path")
        r["reel_cover_url"] = media_url(cover) if cover else None
    return rows
