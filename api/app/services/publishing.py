"""Human approval actions and publication job processing.
The database enforces the rules (approval hash, transitions, gate); this module is the friendly front door."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from .. import db
from ..adapters import meta as meta_ad
from ..adapters import notify
from ..adapters import tiktok as tiktok_ad
from ..adapters import wordpress as wp_ad
from ..adapters.base import DefiniteFailure, EndpointNotAllowed, UnknownOutcome, is_live
from . import checks, products, social_photos


class ApprovalError(Exception):
    pass


class NotFound(ApprovalError):
    pass


LOCAL_TZ = ZoneInfo("Europe/Belgrade")


def _aware(when: datetime | None) -> datetime | None:
    """A time without a zone is the newsroom's local time (Belgrade), never silently UTC."""
    if when is not None and when.tzinfo is None:
        return when.replace(tzinfo=LOCAL_TZ)
    return when


def _integration(channel: str) -> str:
    """Same mapping as channel_integration() in the database."""
    return {"website": "wordpress", "tiktok": "tiktok"}.get(channel, "meta")


def _mode(channel: str) -> str:
    return "live" if is_live(_integration(channel)) else "simulated"


def unsafe_links_of(version: dict | None) -> list[dict]:
    """Visible links of a version that must not reach the portal as they are (products.unsafe_links): level "opasno"
    (secret, credentials, private/local address) or "provera" (may hold a secret). Studio never removes them."""
    if not version:
        return []
    # every field that goes to the portal (round 4): not only the text, also title, SEO fields, slug and tags
    fields = [version.get(k) or "" for k in ("headline", "subtitle", "intro", "body_md", "seo_title", "meta_description", "slug")]
    return products.unsafe_links(*fields, *(version.get("tags") or []),
                                 checked=products.checked_from_extra(version.get("extra") or {}))


PUBLISHED_FIELDS = "headline, subtitle, intro, body_md, seo_title, meta_description, slug, tags, extra"


def _list(found: list[dict]) -> str:
    return "; ".join(f"„{u['text']}“ ({', '.join(u['reasons'])})" for u in found[:3])


def approve_article(article_id: str, user: dict, comment: str = "", scheduled_for: datetime | None = None,
                    confirm_link_review: bool = False, confirm_photo_ids: list[str] | None = None,
                    confirm_video_ids: list[str] | None = None) -> dict:
    """Owner 2026-12-19, round 3: a dangerous link (secret, credentials, private address) is never approved, whatever
    is ticked: it must be removed or replaced through "Izmeni tekst" (a new version; the original stays in the
    immutable history). A link that only may hold a secret needs her explicit confirmation after a look."""
    scheduled_for = _aware(scheduled_for)
    with db.tx() as c:
        a = c.execute("select * from articles where id = %s for update", [article_id]).fetchone()
        if not a:
            raise NotFound("Tekst ne postoji.")
        if a["state"] != "awaiting_approval":
            raise ApprovalError(f"Tekst nije u stanju za odobrenje (trenutno: {a['state']}).")
        v = c.execute(f"select {PUBLISHED_FIELDS} from article_versions where id = %s", [a["current_version_id"]]).fetchone()
        unsafe = unsafe_links_of(v)
        danger = [u for u in unsafe if u["level"] == products.DANGEROUS] + products.dangerous_in(c.execute(
            """select credit, caption, alt_text, source_url, source_page_url from visual_assets where article_id = %s and active
               and social_post_id is null and format in ('web_featured', 'web_inline', 'web_embed')""", [article_id]).fetchall())
        review = [u for u in unsafe if u["level"] != products.DANGEROUS]
        if danger:
            raise ApprovalError("Tekst ima link sa tajnim podatkom ili privatnom adresom, koji ne sme na portal: "
                                + _list(danger) + ". Ukloni tajni deo ili zameni link kroz „Izmeni tekst“ "
                                "(original ostaje u istoriji verzija), pa odobri ponovo.")
        if review and not confirm_link_review:
            raise ApprovalError("Tekst ima linkove koje treba pogledati pre objave: " + _list(review)
                                + ". Pogledaj ih i potvrdi, ili ih izmeni kroz „Izmeni tekst“.")
        # owner 2026-12-21: no photo taken from someone else (a brand's photo, alone or in a composition) is approved
        # without her check of the real permission, and the check counts only for exactly the photos she looked at:
        # a new or changed photo is a new id, which her earlier confirmation does not name
        need = photos_needing_rights(article_id, c)
        missing = [x for x in need if x["id"] not in set(confirm_photo_ids or [])]
        if missing:
            raise ApprovalError("Tekst ima tuđe fotografije čija dozvola nije potvrđena: "
                                + "; ".join(x["label"] for x in missing[:5]) + ". Proveri stvarne dozvole za te fotografije "
                                "i potvrdi ih, ili ih zameni.")
        # owner 2026-12-25: a video whose readability check could not run or found a frame where the title, category or
        # logo does not read is approved only after she has watched it (by id: a new video is a new confirmation)
        vids = videos_needing_review(article_id, c)
        unseen = [x for x in vids if x["id"] not in set(confirm_video_ids or [])]
        if unseen:
            raise ApprovalError("Video za mreže traži obaveznu ručnu kontrolu: " + "; ".join(x["label"] for x in unseen[:3])
                                + " Pogledaj ceo video i potvrdi, ili ga napravi ponovo.")
        # control of PR 41, point 1: no text goes to the portal without a real cover photo (never a title card)
        if not c.execute("""select 1 from visual_assets where article_id = %s and active and social_post_id is null
                            and format = 'web_featured' and is_primary""", [article_id]).fetchone():
            raise ApprovalError("Tekst nema naslovnu fotografiju. Postavi je („Postavi svoju fotografiju“ ili "
                                "„Postavi gotovu naslovnu“), pa odobri ponovo.")
        h = c.execute("select article_publish_hash(%s) h", [a["current_version_id"]]).fetchone()["h"]
        ap = c.execute("""insert into approvals(content_type, article_id, article_version_id, channel, content_hash, decision,
                          comment, approver_id, scheduled_for) values ('article', %s, %s, 'website', %s, 'approved', %s, %s, %s)
                          returning *""", [article_id, a["current_version_id"], h, comment, user["id"], scheduled_for]).fetchone()
        c.execute("update articles set state = 'approved' where id = %s", [article_id])
        db.audit("user", str(user["id"]), "article.approved", "article", article_id,
                 {"version_id": str(a["current_version_id"]), "hash": h,
                  **({"confirmed_link_review": review} if review else {}),
                  **({"confirmed_photo_rights": [x["id"] for x in need]} if need else {}),
                  **({"confirmed_video_review": [x["id"] for x in vids]} if vids else {})}, c)
    out = {"approval_id": str(ap["id"]), "content_hash": h}
    if scheduled_for:
        out["job"] = schedule_article(article_id, user, scheduled_for)
    return out


def videos_needing_review(article_id: str, conn=None) -> list[dict]:
    """The article's active Reels/TikTok videos marked for the owner's mandatory manual review (owner 2026-12-25)."""
    rows = db.all("""select id, format, render_report from visual_assets
                     where article_id = %s and active and mime = 'video/mp4'
                       and coalesce(render_report->>'manual_review', 'false') = 'true'
                     order by created_at""", [article_id], conn)
    names = {"reels_video": "Reels", "tiktok_video": "TikTok"}
    from . import video_check
    out = []
    for r in rows:
        look = (r["render_report"] or {}).get("readability") or {}
        why = video_check.summary(look.get("clip") or {}, look.get("export") or {}) if look else None
        out.append({"id": str(r["id"]), "label": f"{names.get(r['format'], r['format'])} video. "
                    + (why or "Obavezna ručna kontrola videa.")})
    return out


def photos_needing_rights(article_id: str, conn=None) -> list[dict]:
    """The article's active web photos taken from someone else whose permission only the owner can confirm: a brand's
    photo (featured, in the text, or a composition of several). Not: Cliché's own and AI photos, Pixabay/Pexels (their
    licence is known), Instagram embeds (nothing is copied)."""
    rows = db.all("""select id, format, credit, alt_text, source_page_url, composition from visual_assets
                     where article_id = %s and active and social_post_id is null and third_party
                       and format in ('web_featured', 'web_inline') and origin <> 'stock_photo'
                       and coalesce(source_page_url, '') !~ '(pixabay|pexels)\\.com'
                     order by is_primary desc, sort, created_at""", [article_id], conn)
    out = []
    for r in rows:
        comp = r["composition"] or {}
        what = (f"stilizovana fotografija u tekstu ({r['alt_text'] or '?'}; obrada: {comp.get('processing_note') or 'zamenjena pozadina'})"
                if comp and comp.get("kind") == "u_tekstu" else
                f"naslovna kompozicija ({len(comp.get('parts') or [])} fotografije)" if comp else
                "naslovna fotografija" if r["format"] == "web_featured" else f"fotografija u tekstu ({r['alt_text'] or '?'})")
        out.append({"id": str(r["id"]), "label": f"{what}, {r['credit']}", "source_page_url": r["source_page_url"] or "",
                    "composition": bool(comp)})
    return out


def schedule_article(article_id: str, user: dict, when: datetime) -> dict:
    when = _aware(when)
    with db.tx() as c:
        a = c.execute("select * from articles where id = %s for update", [article_id]).fetchone()
        ap = c.execute("""select * from approvals where article_id = %s and channel = 'website' and valid and decision = 'approved'
                          and article_version_id = %s order by created_at desc limit 1""",
                       [article_id, a["current_version_id"]]).fetchone()
        if not ap:
            raise ApprovalError("Nema važećeg odobrenja za trenutnu verziju.")
        mode = _mode("website")
        key = f"website:{article_id}:{ap['id']}:{mode}"
        existing = c.execute("select * from publication_jobs where idempotency_key = %s", [key]).fetchone()
        if existing:
            if existing["state"] == "pending":
                c.execute("update publication_jobs set scheduled_for = %s where id = %s", [when, existing["id"]])
            return {"job_id": str(existing["id"]), "mode": existing["mode"], "state": existing["state"]}
        j = c.execute("""insert into publication_jobs(channel, content_type, article_id, article_version_id, approval_id, content_key,
                         idempotency_key, mode, scheduled_for, created_by) values ('website','article',%s,%s,%s,%s,%s,%s,%s,%s)
                         returning *""", [article_id, a["current_version_id"], ap["id"], article_id, key, mode, when, user["id"]]).fetchone()
        c.execute("update approvals set scheduled_for = %s where id = %s", [when, ap["id"]])
        if a["state"] == "approved":
            c.execute("update articles set state = 'scheduled', scheduled_for = %s where id = %s", [when, article_id])
        else:
            c.execute("update articles set scheduled_for = %s where id = %s", [when, article_id])
        db.audit("user", str(user["id"]), "article.scheduled", "article", article_id, {"when": when.isoformat(), "mode": mode}, c)
    return {"job_id": str(j["id"]), "mode": mode, "state": "pending"}


def cancel_test_jobs_on_go_live(integration_key: str, user: dict) -> int:
    """Review 2, finding 8: jobs scheduled while a channel was in test mode stay simulated forever. When the channel
    goes live they are cancelled (never silently turned live), the content goes back to 'approved' and the owner is
    told to schedule it again."""
    channels = {"wordpress": ["website"], "meta": ["instagram_feed", "instagram_carousel", "instagram_story", "facebook"],
                "tiktok": ["tiktok"]}.get(integration_key, [])
    if not channels:
        return 0
    with db.tx() as c:
        jobs = c.execute("""update publication_jobs set state = 'cancelled',
                              last_error = 'otkazano: zakazano u test režimu, kanal je prebačen uživo — zakažite ponovo'
                            where state = 'pending' and mode = 'simulated' and channel::text = any(%s)
                            returning id, content_type, article_id, social_post_id""", [channels]).fetchall()
        for j in jobs:
            if j["content_type"] == "article":
                c.execute("update articles set state = 'approved', scheduled_for = null where id = %s and state = 'scheduled'",
                          [j["article_id"]])
            else:
                c.execute("update social_posts set state = 'approved', scheduled_for = null where id = %s and state = 'scheduled'",
                          [j["social_post_id"]])
        if jobs:
            db.audit("user", str(user["id"]), "publish.test_jobs_cancelled_on_go_live", "integration", integration_key,
                     {"jobs": [str(j["id"]) for j in jobs]}, c)
            c.execute("""insert into notifications(level, title, body, link) values ('warning', %s, %s, '/approvals')""",
                      [f"Otkazano {len(jobs)} test objava", "Bile su zakazane dok je kanal bio u test režimu. "
                       "Sadržaj je i dalje odobren; zakažite ga ponovo da bi izašao uživo."])
    return len(jobs)


def unschedule_article(article_id: str, user: dict) -> None:
    with db.tx() as c:
        c.execute("""update publication_jobs set state = 'cancelled', last_error = 'otkazao vlasnik'
                     where article_id = %s and content_type = 'article' and state = 'pending'""", [article_id])
        c.execute("update articles set state = 'approved', scheduled_for = null where id = %s and state = 'scheduled'", [article_id])
        db.audit("user", str(user["id"]), "article.unscheduled", "article", article_id, {}, c)


def reject_article(article_id: str, user: dict, comment: str) -> None:
    with db.tx() as c:
        a = c.execute("select * from articles where id = %s for update", [article_id]).fetchone()
        h = c.execute("select article_publish_hash(%s) h", [a["current_version_id"]]).fetchone()["h"]
        c.execute("""insert into approvals(content_type, article_id, article_version_id, channel, content_hash, decision, comment, approver_id)
                     values ('article', %s, %s, 'website', %s, 'rejected', %s, %s)""",
                  [article_id, a["current_version_id"], h, comment, user["id"]])
        c.execute("update approvals set valid = false, invalidated_reason = 'rejected', invalidated_at = now() where article_id = %s and valid", [article_id])
        if a["state"] in ("approved", "scheduled"):
            c.execute("update publication_jobs set state = 'cancelled' where article_id = %s and state = 'pending'", [article_id])
            c.execute("update articles set state = 'awaiting_approval' where id = %s", [article_id])
        c.execute("update articles set state = 'rejected' where id = %s", [article_id])
        c.execute("update social_posts set state = 'rejected' where article_id = %s and state not in ('published','publishing')", [article_id])
        db.audit("user", str(user["id"]), "article.rejected", "article", article_id, {"comment": comment}, c)


def request_revision(article_id: str, user: dict, comment: str = "", scope: str = "full") -> dict:
    from . import revision
    return revision.request(article_id, user, comment, scope)


EDITABLE = ("headline", "subtitle", "intro", "body_md", "tags", "seo_title", "meta_description", "slug", "category_id")


def edit_article(article_id: str, user: dict, changes: dict, note: str = "", base_version_id: str | None = None) -> dict:
    """Owner edit: new immutable version (author = human), approvals invalidated by the DB, deterministic checks rerun.
    base_version_id: „Vrati ovu verziju“ (owner 2026-12-25), the new version is a copy of an earlier one. Free.
    A revision that has not started yet is stopped: what she wrote herself is never overwritten by a paid rewrite."""
    from . import revision
    with db.tx() as c:
        a = c.execute("select * from articles where id = %s for update", [article_id]).fetchone()
        if a["state"] in ("publishing", "published"):
            raise ApprovalError("Objavljen tekst se ne menja ovde.")
        if a["state"] == "revision":
            revision.stop(c, a)
        v = c.execute("select * from article_versions where id = %s and article_id = %s",
                      [base_version_id or a["current_version_id"], article_id]).fetchone()
        if not v:
            raise NotFound("Verzija ne postoji.")
        new = {k: changes.get(k, v[k]) for k in EDITABLE}
        if "category_id" in changes:
            if a["state"] not in ("awaiting_approval", "needs_human_decision", "approved", "scheduled"):
                raise ApprovalError("Kategorija se menja na tekstu spremnom za pregled, ne tokom izrade.")
            # Published taxonomy is selected from real active WordPress categories, never a rubric.
            cat = c.execute("""select id from categories where id::text = %s and kind = 'category'
                              and active and wp_category_id is not null""", [str(new["category_id"])]).fetchone()
            if not cat or a["kind"] != "article":
                raise ApprovalError("Izaberi postojeću kategoriju ili podkategoriju portala.")
            new["category_id"] = cat["id"]
        category_changed = ("category_id" in changes or base_version_id is not None) and str(new["category_id"]) != str(a["category_id"])
        if category_changed and c.execute("""select 1 from social_posts where article_id = %s
                                             and state in ('approved', 'scheduled', 'publishing') limit 1""", [article_id]).fetchone():
            raise ApprovalError("Prvo zaustavi odobrene ili zakazane objave za mreže; promena kategorije traži njihov novi pregled.")
        c.execute("""insert into article_versions(article_id, version_no, author_kind, author_user_id, headline, subtitle, intro, body_md,
                     category_id, tags, seo_title, meta_description, slug, sources, internal_links, visual_brief, social_angle, extra, change_note)
                     values (%s,0,'human',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  [article_id, user["id"], new["headline"], new["subtitle"], new["intro"], new["body_md"], new["category_id"],
                   list(new["tags"]), new["seo_title"], new["meta_description"], new["slug"], Jsonb(v["sources"]),
                   Jsonb(v["internal_links"]), v["visual_brief"], v["social_angle"], Jsonb(v["extra"]), note or "Izmena vlasnika"])
        if category_changed:
            c.execute("""update articles set category_id = %s,
                          meta = coalesce(meta, '{}'::jsonb) || %s where id = %s""",
                      [new["category_id"], Jsonb({"social_note": "Kategorija je promenjena. Osveži slike objava po Cliché šablonu pre odobravanja mreža (bez AI poziva)."}), article_id])
        state = c.execute("select state::text from articles where id = %s", [article_id]).fetchone()["state"]
        if state == "awaiting_approval":
            c.execute("update articles set state = 'qc_review' where id = %s", [article_id])
        db.audit("user", str(user["id"]), "article.restored" if base_version_id else "article.edited", "article",
                 article_id, {"fields": [k for k in changes if k in EDITABLE], **({"from_version": v["version_no"]} if base_version_id else {})}, c)
    from ..agents.handlers import review
    r = review(article_id, deterministic_only=True)
    with db.tx() as c:
        st = c.execute("select state::text from articles where id = %s", [article_id]).fetchone()["state"]
        if st == "qc_review":
            c.execute("update articles set state = %s where id = %s",
                      ["awaiting_approval" if r["recommendation"] == "pass" else "needs_human_decision", article_id])
    return r


def restore_version(article_id: str, user: dict, version_id: str) -> dict:
    v = db.one("select id, version_no from article_versions where id = %s and article_id = %s", [version_id, article_id])
    if not v:
        raise NotFound("Verzija ne postoji.")
    if db.val("select current_version_id::text from articles where id = %s", [article_id]) == str(v["id"]):
        raise ApprovalError("Ova verzija je već aktivna.")
    return edit_article(article_id, user, {}, f"Vraćena verzija {v['version_no']}", base_version_id=str(v["id"]))


def approve_social(post_id: str, user: dict, scheduled_for: datetime | None = None, comment: str = "",
                   confirm_no_photo: bool = False) -> dict:
    scheduled_for = _aware(scheduled_for)
    with db.tx() as c:
        s = c.execute("select * from social_posts where id = %s for update", [post_id]).fetchone()
        if not s:
            raise NotFound("Objava ne postoji.")
        if s["state"] not in ("awaiting_approval", "draft"):
            raise ApprovalError(f"Objava nije u stanju za odobrenje ({s['state']}).")
        danger = products.dangerous_in({"caption": s["caption"], "hashtags": s["hashtags"], "slides": s["slides"],
                                        "link_url": s["link_url"]})
        if danger:   # round 4: the same rule for social posts (single, "Odobri sve" and scheduled all pass here)
            raise ApprovalError("Objava ima link sa tajnim podatkom ili privatnom adresom: " + _list(danger)
                                + ". Izmeni objavu, pa je odobri ponovo.")
        _photo_gate(s, scheduled_for, c)
        if str(s["channel"]) == "tiktok" and s["article_id"] is not None and not s["asset_ids"] and s["run_id"]:
            raise ApprovalError("TikTok objava nema nijednu sliku. Upiši dozvolu u „Fotografije za mreže“ i napravi slike ponovo.")
        # owner 2026-12-25: a post that stayed without a photo (no permission) never slips through "Odobri sve"
        if not confirm_no_photo and social_photos.without_photo(s, c):
            raise ApprovalError("Objava je bez fotografije jer nijedna fotografija teksta još nema dozvolu za ovu mrežu. Potvrdi "
                                "dozvolu i napravi slike ponovo, ili posebno potvrdi objavu bez fotografije.")
        h = c.execute("select social_post_hash(%s) h", [post_id]).fetchone()["h"]
        ap = c.execute("""insert into approvals(content_type, article_id, social_post_id, social_version_no, channel, content_hash,
                          decision, comment, approver_id, scheduled_for) values ('social_post', %s, %s, %s, %s, %s, 'approved', %s, %s, %s)
                          returning *""", [s["article_id"], post_id, s["version_no"], s["channel"], h, comment, user["id"],
                                           scheduled_for]).fetchone()
        c.execute("update social_posts set state = 'approved' where id = %s", [post_id])
        db.audit("user", str(user["id"]), "social.approved", "social_post", post_id, {"hash": h}, c)
    out = {"approval_id": str(ap["id"])}
    if scheduled_for:
        out["job"] = schedule_social(post_id, user, scheduled_for)
    return out


def _photo_gate(post: dict, when: datetime | None, c=None) -> None:
    """Owner 2026-12-25: every photo of the post has a permission in force for this network on the day it goes out."""
    social_photos.restore_legacy_tiktok_rights(post, when, c)
    if why := social_photos.blocked_now(post, when, c):
        raise ApprovalError("Fotografija nema važeću dozvolu za ovu mrežu: " + " ".join(why) + " Potvrdi dozvolu ili napravi slike ponovo.")


RESCHEDULE_REFUSED = {
    "claimed": "Objava je upravo pokrenuta; termin više nije moguće promeniti.",
    "submitted": "Objava je poslata na kanal; termin više nije moguće promeniti.",
    "unknown": "Ishod objave se proverava; termin nije moguće promeniti dok se ne potvrdi.",
    "succeeded": "Objava je već objavljena; termin nije moguće promeniti.",
    "failed": "Objava nije uspela; pokrenite je ponovo umesto promene termina.",
    "cancelled": "Ova objava je otkazana; odobrite je ponovo.",
}


def schedule_social(post_id: str, user: dict, when: datetime) -> dict:
    when = _aware(when)
    with db.tx() as c:
        s = c.execute("select * from social_posts where id = %s for update", [post_id]).fetchone()
        ap = c.execute("""select * from approvals where social_post_id = %s and valid and decision = 'approved' and social_version_no = %s
                          order by created_at desc limit 1""", [post_id, s["version_no"]]).fetchone()
        if not ap:
            raise ApprovalError("Nema važećeg odobrenja za ovu verziju objave.")
        _photo_gate(s, when, c)
        mode = _mode(s["channel"])
        key = f"{s['channel']}:{post_id}:{ap['id']}:{mode}"
        ex = c.execute("select * from publication_jobs where idempotency_key = %s for update", [key]).fetchone()
        if ex:
            # same approval = same job (no duplicates); only a job that has not started may get a new time
            if ex["state"] != "pending" or s["state"] not in ("approved", "scheduled"):
                raise ApprovalError(RESCHEDULE_REFUSED.get(str(ex["state"]), "Termin ove objave više nije moguće promeniti."))
            c.execute("update publication_jobs set scheduled_for = %s where id = %s", [when, ex["id"]])
            c.execute("update social_posts set state = 'scheduled', scheduled_for = %s where id = %s", [when, post_id])
            c.execute("update approvals set scheduled_for = %s where id = %s", [when, ap["id"]])
            db.audit("user", str(user["id"]), "social.rescheduled", "social_post", post_id,
                     {"from": ex["scheduled_for"].isoformat(), "to": when.isoformat()}, c)
            return {"job_id": str(ex["id"]), "mode": ex["mode"], "state": "pending", "scheduled_for": when.isoformat()}
        j = c.execute("""insert into publication_jobs(channel, content_type, social_post_id, approval_id, content_key, idempotency_key,
                         mode, scheduled_for, created_by, article_id) values (%s,'social_post',%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
                      [s["channel"], post_id, ap["id"], post_id, key, mode, when, user["id"], s["article_id"]]).fetchone()
        c.execute("update social_posts set state = 'scheduled', scheduled_for = %s where id = %s", [when, post_id])
    return {"job_id": str(j["id"]), "mode": mode, "state": "pending"}


def reject_social(post_id: str, user: dict, comment: str = "") -> None:
    with db.tx() as c:
        c.execute("update publication_jobs set state = 'cancelled' where social_post_id = %s and state = 'pending'", [post_id])
        c.execute("update approvals set valid = false, invalidated_reason = 'rejected', invalidated_at = now() where social_post_id = %s and valid", [post_id])
        s = c.execute("select state::text from social_posts where id = %s", [post_id]).fetchone()
        if s["state"] in ("approved", "scheduled"):
            pass
        c.execute("update social_posts set state = 'rejected' where id = %s", [post_id])
        db.audit("user", str(user["id"]), "social.rejected", "social_post", post_id, {"comment": comment}, c)


def handoff_story(post_id: str, user: dict) -> None:
    """Cancel only an unsent Instagram Story, serializing with the publication worker."""
    with db.tx() as c:
        # Claiming a job locks the job before the post; use the same order.
        c.execute("select id from publication_jobs where social_post_id = %s order by id for update", [post_id]).fetchall()
        s = c.execute("select channel::text, state::text from social_posts where id = %s for update", [post_id]).fetchone()
        if not s:
            raise NotFound("Objava ne postoji.")
        if s["channel"] != "instagram_story":
            raise ApprovalError("Ručno preuzimanje je dostupno samo za Instagram Story.")
        if s["state"] not in ("draft", "awaiting_approval", "approved", "scheduled"):
            raise ApprovalError("Story je već pokrenut, objavljen ili uklonjen. Osveži stranicu.")
        # Recheck after acquiring the post lock in case scheduling created a job concurrently.
        jobs = c.execute("select state::text from publication_jobs where social_post_id = %s for update", [post_id]).fetchall()
        if any(j["state"] in ("claimed", "submitted", "unknown", "succeeded") for j in jobs) or c.execute(
                "select 1 from publications where content_type = 'social_post' and content_key = %s limit 1",
                [post_id]).fetchone():
            raise ApprovalError("Story je već pokrenut ili možda objavljen. Ne objavljuj ga ručno dok ne proveriš.")
        c.execute("update publication_jobs set state = 'cancelled' where social_post_id = %s and state = 'pending'", [post_id])
        c.execute("""update approvals set valid = false, invalidated_reason = 'manual_story_handoff', invalidated_at = now()
                     where social_post_id = %s and valid""", [post_id])
        c.execute("update social_posts set state = 'rejected' where id = %s", [post_id])
        db.audit("user", str(user["id"]), "social.story_handoff", "social_post", post_id,
                 {"comment": "Story objavljuje vlasnica ručno, sa link-stikerom"}, c)


def edit_social(post_id: str, user: dict, caption: str | None, hashtags: list[str] | None) -> None:
    with db.tx() as c:
        s = c.execute("select * from social_posts where id = %s for update", [post_id]).fetchone()
        if s["state"] in ("publishing", "published"):
            raise ApprovalError("Objavljena objava se ne menja.")
        c.execute("update social_posts set caption = %s, hashtags = %s where id = %s",
                  [caption if caption is not None else s["caption"], hashtags if hashtags is not None else s["hashtags"], post_id])
        if s["state"] == "rejected":
            c.execute("update social_posts set state = 'awaiting_approval' where id = %s", [post_id])
        db.audit("user", str(user["id"]), "social.edited", "social_post", post_id, {}, c)


# ------------------------------------------------------------------ job processing (WF09 / WF10)
ADAPTERS = {"website": wp_ad}


def _adapter(channel: str):
    return {"wordpress": wp_ad, "tiktok": tiktok_ad}.get(_integration(channel), meta_ad)


def process_job(job_id: str, worker: str = "api") -> dict:
    with db.tx() as c:
        gate = c.execute("select claim_publication_job(%s, %s) r", [job_id, worker]).fetchone()["r"]
    if not gate["ok"]:
        return gate
    job = db.one("select * from publication_jobs where id = %s", [job_id])
    # rounds 3-4: last line of defence, on exactly what would be sent (every field of the payload, article or social
    # post): a dangerous address stops the publication before anything leaves the server. The text is not changed.
    danger = products.dangerous_in(gate["payload"] or {}, skip=("path", "idempotency_key", "hash", "sources"))  # sources: never sent
    if danger:
        db.exec("select fail_publication_job(%s, %s, true)", [job_id, ("nebezbedan link: " + _list(danger))[:500]])
        notify.send("Objava zaustavljena", "Sadržaj ima link sa tajnim podatkom ili privatnom adresom. Izmeni ga i "
                    "odobri ponovo.", "error", "/approvals")
        return {"ok": False, "reason": "unsafe_link", "error": _list(danger)}
    # owner 2026-12-25: a permission may have been withdrawn or have run out since the approval
    if job["content_type"] == "social_post":
        why = social_photos.blocked_now(db.one("select channel::text channel, asset_ids from social_posts where id = %s", [job["social_post_id"]]))
        if why:
            db.exec("select fail_publication_job(%s, %s, true)", [job_id, ("fotografija bez dozvole: " + " ".join(why))[:500]])
            notify.send("Objava zaustavljena", "Fotografija više nema važeću dozvolu za ovu mrežu. " + " ".join(why), "error", "/social")
            return {"ok": False, "reason": "photo_permission", "error": " ".join(why)}
    # configuration problems are found BEFORE the job counts as sent: nothing left the server, so the outcome is a
    # definite failure that can be retried after the fix, never an "unknown" that needs reconciling (review 3)
    try:
        if job["channel"] == "website" and job["mode"] == "live":
            wp_ad._base()
    except EndpointNotAllowed as e:
        db.exec("select fail_publication_job(%s, %s, true)", [job_id, f"adresa sajta nije dozvoljena: {e}"[:500]])
        return {"ok": False, "reason": "failed", "error": str(e)}
    db.exec("select mark_publication_submitted(%s)", [job_id])
    try:
        res = _adapter(job["channel"]).publish(job, gate["payload"])
    except DefiniteFailure as e:
        db.exec("select fail_publication_job(%s, %s, true)", [job_id, str(e)[:500]])
        return {"ok": False, "reason": "failed", "error": str(e)}
    except (UnknownOutcome, Exception) as e:
        db.exec("select fail_publication_job(%s, %s, false)", [job_id, f"{type(e).__name__}: {str(e)[:480]}"])
        return {"ok": False, "reason": "unknown_outcome", "error": str(e)}
    db.exec("select complete_publication_job(%s, %s, %s, %s)", [job_id, res.external_id, res.url, Jsonb(res.response)])
    if job["mode"] == "live":
        notify.send("Objavljeno", f"{job['channel']}: {res.url or res.external_id}", "success", "/publishing")
    if job["channel"] == "website" and job.get("article_id"):
        from ..adapters import linkbio  # the new article goes to the top of the Instagram bio link page
        linkbio.article_published(str(job["article_id"]), (gate["payload"] or {}).get("headline", ""), res.url, job["mode"],
                                  (res.response or {}).get("featured_image_url") or None)
    return {"ok": True, "external_id": res.external_id, "url": res.url, "mode": job["mode"]}


ARTICLE_PUBLISHED = """exists (select 1 from publications p where p.content_type = 'article' and p.channel = 'website'
                                and p.content_key = s.article_id::text and p.mode = j.mode)"""


def cancel_orphan_social_jobs() -> int:
    """Social jobs whose article will never be on the site in their mode are cancelled, with the reason, so they
    neither wait forever nor block the queue (review 3): the article was rejected, or the website runs in the other
    mode (e.g. WordPress live while Meta is still in test)."""
    website_mode = _mode("website")
    rows = db.all(f"""update publication_jobs j set state = 'cancelled', last_error = case
                         when a.state = 'rejected' then 'otkazano: članak je odbijen'
                         else 'otkazano: sajt radi u režimu ' || %s || ', a ova objava u režimu ' || j.mode end
                       from social_posts s join articles a on a.id = s.article_id
                      where j.social_post_id = s.id and j.state = 'pending' and j.content_type = 'social_post'
                        and not {ARTICLE_PUBLISHED}
                        and (a.state = 'rejected' or j.mode <> %s)
                     returning j.id, j.social_post_id""", [website_mode, website_mode])
    for r in rows:
        db.exec("update social_posts set state = 'approved', scheduled_for = null where id = %s and state = 'scheduled'",
                [r["social_post_id"]])
    if rows:
        notify.send(f"Otkazano {len(rows)} objava za mreže", "Njihov članak neće izaći na sajtu u istom režimu "
                    "(odbijen ili drugi režim). Pogledajte Objavljivanje.", "warning", "/publishing")
    return len(rows)


def process_due(limit: int = 20, worker: str = "api") -> list[dict]:
    db.exec("select sweep_stale_publication_jobs(10)")
    cancel_orphan_social_jobs()
    # social posts still waiting for their article are not taken at all, so they can never fill the batch and
    # hold back other due work (review 3)
    due = db.all(f"""select j.id from publication_jobs j left join social_posts s on s.id = j.social_post_id
                     where j.state = 'pending' and j.scheduled_for <= now()
                       and (j.content_type <> 'social_post' or s.article_id is null or {ARTICLE_PUBLISHED})
                     order by j.scheduled_for limit %s""", [limit])
    return [{"job_id": str(j["id"]), **process_job(str(j["id"]), worker)} for j in due]


def reconcile_job(job_id: str, user: dict) -> dict:
    """For jobs whose outcome is unknown: ask the channel whether the content exists, then record the truth.
    Three answers: confirmed published (recorded once), confirmed not published (job 'failed', a controlled retry
    is possible) or still undecided (job stays 'unknown', retry stays blocked, check again later)."""
    job = db.one("select * from publication_jobs where id = %s", [job_id])
    if job["state"] != "unknown":
        raise ApprovalError("Provera se radi samo za objave sa nepoznatim ishodom.")
    found = None
    try:
        found = _adapter(job["channel"]).reconcile(job)
    except DefiniteFailure as e:
        db.exec("select resolve_unknown_publication_job(%s, %s)", [job_id, f"provereno: nije objavljeno — {e}"[:500]])
        result = {"found": False, "pending": False, "error": str(e)}
    except (UnknownOutcome, EndpointNotAllowed) as e:
        result = {"found": False, "pending": True, "error": str(e)}
    else:
        result = {}
    if found:
        db.exec("select complete_publication_job(%s, %s, %s, %s)", [job_id, found.external_id, found.url, Jsonb(found.response)])
        result = {"found": True, "pending": False, "url": found.url}
    elif not result:
        result = {"found": False, "pending": True}
    if result.get("pending"):
        db.exec("update publication_jobs set last_error = %s where id = %s and state = 'unknown'",
                ["provera: kanal još obrađuje objavu; proverite ponovo kasnije" + (f" ({result['error']})" if result.get("error") else ""),
                 job_id])
    db.audit("user", str(user["id"]), "publish.reconciled", "publication_job", job_id, result)
    return result


def retry_job(job_id: str, user: dict) -> None:
    db.exec("select retry_publication_job(%s)", [job_id])
    db.audit("user", str(user["id"]), "publish.retry", "publication_job", job_id, {})


def deterministic_summary(v: dict, kind: str) -> list[dict]:
    return checks.run(v, kind)


def now() -> datetime:
    return datetime.now(timezone.utc)
