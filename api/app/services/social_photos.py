"""Which photos may go on which social network (owner 2026-12-25).

The posts are the visual continuation of the article: its cover comes first, then the photos in the text. Whether a photo
may be used is decided per photo, per network and per kind of processing, never by "it is a brand's photo":
  own (Cliché, AI) and free-library photos     every network, Canva allowed
  somebody else's photo                        only with a permission SHE recorded for exactly that file and network
                                               (photo_permissions); Canva only when the permission says so
  no recorded origin                           the same as somebody else's
A permission for the portal is not a permission for the networks. A photo is known by the hash of its exact file."""
import hashlib
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .. import db
from . import photo_checks, storage

PLATFORMS = {"instagram": "Instagram", "facebook": "Facebook", "tiktok": "TikTok"}
STOCK_PAGE = ("pixabay.com", "pexels.com")


STOCK_PAGE_OF = {"pixabay": "https://pixabay.com/", "pexels": "https://www.pexels.com/"}


def platform_of(channel: str) -> str:
    return "instagram" if channel.startswith("instagram") else channel


def _today() -> date:
    return datetime.now(ZoneInfo("Europe/Belgrade")).date()


# ------------------------------------------------------------------ permissions
def permission(sha: str, platform: str, on: date | None = None, conn=None) -> dict | None:
    """The permission in force for this file on this network on the given day."""
    return db.one("""select * from photo_permissions where content_hash = %s and platform = %s and revoked_at is null
                     and (valid_until is null or valid_until >= %s)""", [sha, platform, on or _today()], conn)


def _is_stock(row: dict) -> bool:
    return row["origin"] == "stock_photo" or any(s in (row.get("source_page_url") or "") for s in STOCK_PAGE)


def _item(data: bytes, path: str, *, kind: str, where: str, label: str = "", credit: str = "", page_url: str = "",
          image_url: str = "", stock: str = "") -> dict:
    return {"data": data, "path": path, "sha": hashlib.sha256(data).hexdigest(), "kind": kind, "where": where, "label": label,
            "credit": credit, "page_url": page_url, "image_url": image_url, "stock": stock}


# ------------------------------------------------------------------ what there is
def of_article(article_id: str) -> list[dict]:
    """The article's photos in the order the posts should take them: the cover, the photos in the text, and a composed
    cover last (a collage is a poor vertical picture). Nothing is judged here."""
    from ..agents import handlers as h
    out, last = [], []
    own = h.social_photo(article_id)   # Cliché's own (or free-library) cover photo, kept in full size
    lib = db.val("select meta->'social_photo'->>'from' from articles where id = %s", [article_id]) if own else ""
    # Legacy simulated horoscope covers were stored as "nina"/own, even
    # though the active web cover was only a drawn test placeholder. Never
    # use those on networks; a manually uploaded or real AI/stock cover wins.
    if own and lib == "nina" and db.val("""select exists(
            select 1 from articles a join visual_assets va on va.article_id = a.id
            where a.id = %s and a.kind = 'horoscope' and va.active
              and va.social_post_id is null and va.format = 'web_featured'
              and va.origin in ('placeholder', 'template_render'))""", [article_id]):
        own = None
    if own and lib not in STOCK_PAGE_OF:
        out.append(_item(own[0], own[1], kind="own", where="naslovna", label="Naslovna fotografija", credit="Cliché"))
    for r in db.all("""select * from visual_assets where article_id = %s and active and social_post_id is null
                       and format in ('web_featured', 'web_inline') and mime like 'image/%%' and origin <> 'placeholder'
                       order by (format = 'web_featured') desc, sort, created_at""", [article_id]):
        cover = r["format"] == "web_featured"
        if cover and out:
            continue
        third, stock = bool(r["third_party"]), _is_stock(r)
        if cover and not third and not stock and r["origin"] in ("template_render", "canva"):
            continue   # a drawn card, not a photo
        path = r["storage_path"]
        if cover and not r["composition"]:   # the photo the cover was cut from is larger and better for vertical formats
            src = (((r["render_report"] or {}).get("input") or {}).get("photos") or {}).get("IMAGE")
            path = src if src and storage.resolve(src) else path
        if not storage.resolve(path):
            continue
        # a cover she uploaded before the choice "moja/tuđa" has no recorded origin; everything else not third-party is ours
        kind = "stock" if stock else "third" if third else "unknown" if cover and r["origin"] == "owner_upload" else "own"
        (last if r["composition"] else out).append(_item(
            storage.read(path), path, kind=kind, where="naslovna" if cover else "u tekstu", label=r["alt_text"] or "",
            credit=(r["credit"] or "").removeprefix("Foto: "), page_url=r["source_page_url"] or "", image_url=r["source_url"] or "",
            stock=("pexels" if "pexels" in (r["source_page_url"] or "") else "pixabay") if stock else ""))
    if own and lib in STOCK_PAGE_OF and not any(x["where"] == "naslovna" for x in out):   # normally the cover's own row names its author
        out.insert(0, _item(own[0], own[1], kind="stock", where="naslovna", label="Naslovna fotografija", credit=lib.capitalize(),
                            page_url=STOCK_PAGE_OF[lib], stock=lib))
    return _unique(out + last)


def of_archive(source: dict) -> list[dict]:
    """The photos of an older post, as read from the site. Their origin is not recorded anywhere, so each needs hers."""
    return _unique([_item(storage.read(p["path"]), p["path"], kind="unknown", where="naslovna" if i == 0 else "u tekstu",
                          label=p.get("alt") or "", credit=p.get("credit") or "", page_url=source.get("url") or "",
                          image_url=p.get("url") or "")
                    for i, p in enumerate(source.get("photos") or []) if storage.resolve(p["path"])])


def alternatives(saved: list[dict] | None) -> list[dict]:
    """Free-library photos Nina chose for the posts because the article's own photos may not go on a network."""
    return [_item(storage.read(p["path"]), p["path"], kind="stock", where="zamena", label=p.get("alt") or "", credit=p.get("credit") or "",
                  page_url=p.get("page_url") or "", image_url=p.get("image_url") or "", stock=p.get("stock") or "pixabay")
            for p in saved or [] if storage.resolve(p["path"])]


def _unique(items: list[dict]) -> list[dict]:
    seen, out = set(), []
    for x in items:
        if x["sha"] not in seen:
            seen.add(x["sha"])
            out.append(x)
    return out


# ------------------------------------------------------------------ what may be used
def split(items: list[dict], platform: str) -> tuple[list[dict], list[dict]]:
    """(usable, blocked) photos for one network. Usable ones carry canva_ok; blocked ones say what is missing."""
    ok, no = [], []
    for x in items:
        if x["kind"] in ("own", "stock"):
            ok.append({**x, "canva_ok": True, "permission": None})
            continue
        p = permission(x["sha"], platform)
        if p and p["edit_allowed"]:
            ok.append({**x, "canva_ok": bool(p["canva_allowed"]), "permission": str(p["id"])})
        else:
            no.append({**x, "missing": "dozvola za obradu (kadar, naslov i logo preko fotografije)" if p else f"dozvola za {PLATFORMS[platform]}"})
    return ok, no


def source_of(photo: dict | None) -> dict | None:
    """How a social visual names somebody else's (or a library's) photo; None for Cliché's own."""
    if not photo or photo["kind"] == "own":
        return None
    return {"page_url": photo["page_url"], "image_url": photo["image_url"], "publisher": photo["credit"] or "izvor nije zabeležen",
            "canva_ok": photo["canva_ok"], **({"stock": photo["stock"]} if photo["stock"] else {"rights": photo["sha"]})}


def missing_note(items: list[dict], platforms: list[str]) -> str:
    """One readable sentence per blocked photo: what is missing before it may go on the networks."""
    lines: dict[str, list[str]] = {}
    for pf in platforms:
        for x in split(items, pf)[1]:
            name = f"{x['where']}{': ' + x['label'][:60] if x['label'] else ''}{' (' + x['credit'][:40] + ')' if x['credit'] else ''}"
            lines.setdefault(name, []).append(x["missing"])
    return "; ".join(f"{k} — nedostaje {', '.join(dict.fromkeys(v))}" for k, v in lines.items())


def report(items: list[dict], preview) -> list[dict]:
    """For the screen: every photo with its state per network. preview(path) gives the address of the picture."""
    out = []
    for x in items:
        nets = {}
        for pf in PLATFORMS:
            p = None if x["kind"] in ("own", "stock") else db.one(
                "select * from photo_permissions where content_hash = %s and platform = %s and revoked_at is null", [x["sha"], pf])
            expired = bool(p and p["valid_until"] and p["valid_until"] < _today())
            nets[pf] = {"allowed": x["kind"] in ("own", "stock") or bool(p and p["edit_allowed"] and not expired), "expired": expired,
                        "permission": {k: p[k] for k in ("id", "evidence", "edit_allowed", "canva_allowed", "valid_until")} if p else None}
        out.append({"hash": x["sha"], "kind": x["kind"], "where": x["where"], "label": x["label"], "credit": x["credit"],
                    "page_url": photo_checks.safe_url(x["page_url"]) or "", "url": preview(x["path"]), "networks": nets})
    return out


# ------------------------------------------------------------------ her decision
def allow(items: list[dict], sha: str, platforms: list[str], user: dict, *, evidence: str, edit_allowed: bool,
          canva_allowed: bool = False, valid_until: date | None = None, article_id: str | None = None) -> int:
    """Records her confirmed permission for one photo of this text. A new record replaces the earlier one on that network."""
    from .publishing import ApprovalError, NotFound
    photo = next((x for x in items if x["sha"] == sha), None)
    if not photo:
        raise NotFound("Ta fotografija nije među fotografijama ovog teksta.")
    if photo["kind"] in ("own", "stock"):
        raise ApprovalError("Ova fotografija već sme na mreže; dozvola nije potrebna.")
    wanted = [p for p in dict.fromkeys(platforms) if p in PLATFORMS]
    if not wanted:
        raise ApprovalError("Izaberi bar jednu mrežu.")
    if len(evidence.strip()) < 5:
        raise ApprovalError("Upiši ko je i kako dao dozvolu (na primer: mejl PR službe od 20. 12.).")
    if valid_until and valid_until < _today():
        raise ApprovalError("Dozvola sa tim datumom je već istekla.")
    if any(s in evidence.lower() for s in ("password=", "token=", "secret=")):
        raise ApprovalError("Ne upisuj link sa tajnim podatkom; opiši dozvolu rečima.")
    with db.tx() as c:
        for p in wanted:
            c.execute("update photo_permissions set revoked_at = now() where content_hash = %s and platform = %s and revoked_at is null", [sha, p])
            c.execute("""insert into photo_permissions(content_hash, platform, edit_allowed, canva_allowed, evidence, valid_until, article_id,
                         confirmed_by) values (%s,%s,%s,%s,%s,%s,%s,%s)""",
                      [sha, p, edit_allowed, canva_allowed and edit_allowed, evidence.strip()[:500], valid_until, article_id, user["id"]])
        db.audit("user", str(user["id"]), "photo.permission_recorded", "photo", sha,
                 {"platforms": wanted, "edit": edit_allowed, "canva": canva_allowed, "until": str(valid_until or "")}, conn=c)
    if not edit_allowed:
        _withdraw(sha, wanted)
    return len(wanted)


def revoke(permission_id: str, user: dict) -> int:
    """Withdraws a permission; every unpublished post on that network made with the photo is withdrawn with it."""
    from .publishing import NotFound
    p = db.one("update photo_permissions set revoked_at = now() where id = %s and revoked_at is null returning content_hash, platform", [permission_id])
    if not p:
        raise NotFound("Dozvola nije pronađena ili je već povučena.")
    db.audit("user", str(user["id"]), "photo.permission_revoked", "photo", p["content_hash"], {"platform": p["platform"]})
    return _withdraw(p["content_hash"], [p["platform"]])


USES = """exists (select 1 from visual_assets va where va.id = any(s.asset_ids)
                  and coalesce(va.render_report->'input'->'rights', '[]'::jsonb) ? %s)"""


def _withdraw(sha: str, platforms: list[str]) -> int:
    with db.tx() as c:
        ids = [r["id"] for r in c.execute(
            f"""select s.id from social_posts s where s.state not in ('published', 'publishing', 'rejected') and {USES}
                and (case when s.channel::text like 'instagram%%' then 'instagram' else s.channel::text end) = any(%s) for update of s""",
            [sha, platforms]).fetchall()]
        if ids:
            c.execute("update publication_jobs set state = 'cancelled' where social_post_id = any(%s) and state = 'pending'", [ids])
            c.execute("""update approvals set valid = false, invalidated_reason = 'photo_permission_revoked', invalidated_at = now()
                         where social_post_id = any(%s) and valid""", [ids])
            c.execute("update social_posts set state = 'rejected' where id = any(%s)", [ids])
        if {"instagram", "tiktok"} & set(platforms):   # a Reel cover goes on both
            c.execute("update articles set meta = meta - 'reel_cover' where meta->'reel_cover'->'rights' ? %s", [sha])
            c.execute("""update social_refreshes set source = source #- '{extras,reel_cover}'
                         where source->'extras'->'reel_cover'->'rights' ? %s""", [sha])
    return len(ids)


def restore_legacy_tiktok_rights(post: dict, when: datetime | None, conn) -> None:
    """Attach existing TikTok permissions to older cards without altering their content.

    Older refreshes saved the exact IMAGE path in the render input, but not the rights hash.
    The input may use the article's original path or the immutable social-src copy named by its hash.
    Only that recorded file, byte-for-byte equal to an active original of this article, is evidence.
    Never guess from credit, title, URL, position, or the flattened output. Unverifiable
    legacy cards still fail blocked_now. No renderer, Canva, new permission or job is used.
    Called inside the approval/scheduling transaction, with the post already locked.
    """
    if conn is None or str(post.get("channel")) != "tiktok" or not post.get("article_id") or not post.get("id"):
        return
    rows = db.all("""select id, render_report from visual_assets
                     where id = any(%s::uuid[]) and social_post_id = %s and article_id = %s
                       and active and third_party and origin in ('canva', 'template_render')
                       and coalesce(render_report->'input'->'rights', 'null'::jsonb) = 'null'::jsonb
                     for update""", [post.get("asset_ids") or [], post["id"], post["article_id"]], conn)
    if not rows:
        return
    try:
        originals = {x["sha"]: x for x in of_article(str(post["article_id"]))}
    except OSError:
        return  # a missing original is not evidence of a permission
    day = max(_today(), when.astimezone(ZoneInfo("Europe/Belgrade")).date()) if when else _today()
    for row in rows:
        report = row["render_report"]
        inp = report.get("input") if isinstance(report, dict) else None
        if not isinstance(inp, dict):
            continue
        paths = inp.get("photos")
        # A legacy TikTok cover is a single-photo card. A composite/unknown input cannot be inferred.
        if inp.get("template") != "tiktok_cover" or not isinstance(paths, dict) or set(paths) != {"IMAGE"}:
            continue
        path = paths["IMAGE"]
        if not isinstance(path, str):
            continue
        original = storage.resolve(path)
        if not original:
            continue
        try:
            digest = hashlib.sha256(original.read_bytes()).hexdigest()
        except OSError:
            continue
        photo = originals.get(digest)
        if not photo or photo["kind"] not in ("third", "unknown"):
            continue
        # handlers._src_path stores immutable copies under precisely this content-addressed name.
        # A different directory, an incorrectly named snapshot or unrelated file is not proof.
        snapshot = f"assets/{post['article_id']}/social-src-{digest[:24]}.png"
        if path not in (photo["path"], snapshot):
            continue
        grant = permission(digest, "tiktok", day, conn)
        if not grant or not grant["edit_allowed"]:
            continue
        # Record only provenance, leaving the exact storage path, content hash, asset ID, copy and approval hash intact.
        # The normal permission gate now checks the hash again on approval, scheduling and sending.
        db.exec("""update visual_assets set render_report =
                      jsonb_set(render_report, '{input,rights}', to_jsonb(array[%s::text]), true)
                   where id = %s""", [digest, row["id"]], conn)
        db.audit("system", "studio", "photo.legacy_tiktok_rights_restored", "visual_asset",
                 str(row["id"]), {"photo": digest, "platform": "tiktok"}, conn)


def blocked_now(post: dict, when: datetime | None = None, conn=None) -> list[str]:
    """Why this post may not go out (at that time): a photo in it has no permission in force for its network. Checked at
    approval, at scheduling and once more right before sending."""
    day = when.astimezone(ZoneInfo("Europe/Belgrade")).date() if when else _today()
    platform, out = platform_of(str(post["channel"])), []
    for r in db.all("""select credit, origin::text origin, third_party, source_page_url, render_report->'input'->'rights' rights
                       from visual_assets where id = any(%s::uuid[])""", [post["asset_ids"] or []], conn):
        if r["third_party"] and r["rights"] is None and not _is_stock(r):   # made before permissions were recorded per photo
            out.append(f"{r['credit']}: dozvola za ovu fotografiju nije zabeležena; u „Fotografije za mreže“ upiši dozvolu i napravi slike ponovo")
        for sha in r["rights"] or []:
            p = permission(sha, platform, max(day, _today()), conn)
            if not p or not p["edit_allowed"]:
                out.append(f"{r['credit']}: nema važeću dozvolu za {PLATFORMS[platform]}" + (f" na dan {day:%d.%m.%Y}." if when else ""))
    return list(dict.fromkeys(out))


def without_photo(post: dict, conn=None) -> bool:
    """The post was made without a photo because none of the text's photos may go on this network."""
    return bool(db.val("""select exists(select 1 from visual_assets where id = any(%s::uuid[])
                          and render_report->>'photo_missing' = 'true')""", [post["asset_ids"] or []], conn))
