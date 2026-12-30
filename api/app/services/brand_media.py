"""Nina's library of Instagram posts and Reels of the products (owner 2026-12-28, Nina V10).

For a text about concrete products Nina looks, once, at the brands' OFFICIAL Instagram accounts through the official
Graph API (Business Discovery, read with the Studio's own connected professional account and its token). Nothing else:
no scraping, no login, no other platform; Instagram's own limits stand (one call per account, and an account that was
searched is not searched again for REFRESH_DAYS; a refusal from Instagram ends the search, it is never retried here).

* official: an account counts as the brand's own only when the website on its profile is the brand's own site
  (product_sources.is_brand_host, or a source the owner confirmed in the brand library). A handle is tried only when
  it was found official earlier for this brand, or as the brand's plain name.
* exact product: the caption must name the product of the text (product_match.judge): "tacan" (name and variant) or
  "model" (the model, the variant not visible in the words). Anything else is not kept.
* kept per post: link, account, brand, product, kind (objava, reel, video, karusel), caption, date, whether Instagram
  gives a file, the match and the rights status ('nepoznato' until the owner decides). One row per post (permalink),
  so a post is never stored or offered twice; each text that found it is added to it.
* a video file is saved to the Studio only after the owner marked that very post 'dozvoljeno' (allow()). Instagram
  gives no file address for a reel whose owner turned downloads off or for a video with licensed music: it stays a link.

No AI call is made here. Graph API reads are free.
"""
from __future__ import annotations

import re
from datetime import datetime

import httpx
from psycopg.types.json import Jsonb

from .. import db
from . import brand_library, product_match, product_sources, storage

REFRESH_DAYS = 14
RETRY_HOURS = 24                   # a failed search (expired token, Instagram refusal) pauses only this long
MEDIA_LIMIT = 30                   # newest posts read per account (one call)
MAX_ACCOUNTS = 3                   # brands looked at for one text
HANDLE_SUFFIXES = ("beauty", "parfums", "fragrances")
MAX_HANDLES = 3                    # handles tried for one brand (each is one free call, never repeated for 14 days)
MAX_VIDEO_BYTES = 300 * 1024 * 1024
KIND = {"REELS": "reel", "VIDEO": "video", "IMAGE": "objava", "CAROUSEL_ALBUM": "karusel"}
HANDLE = re.compile(r"^[A-Za-z0-9_.]{1,30}$")
FIELDS = ("business_discovery.username({u}){{username,name,website,media.limit(%d){{id,caption,media_type,"
          "media_product_type,media_url,permalink,timestamp}}}}" % MEDIA_LIMIT)
RIGHTS = ("nepoznato", "u_proveri", "dozvoljeno", "odbijeno")


class NotConnected(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ Graph API
def _meta() -> tuple[str, str, str]:
    """(graph version, the Studio's IG user id, token), or NotConnected with the reason."""
    from ..adapters.base import integration, secret
    try:
        i = integration("meta")
    except RuntimeError as e:
        raise NotConnected("Meta veza nije podešena") from e
    cfg = i.get("config") or {}
    token = secret("META_PAGE_TOKEN")
    if i.get("mode") != "live":
        raise NotConnected("Meta veza nije u režimu Uživo: Instagram se ne pretražuje (ništa se ne simulira)")
    if not cfg.get("ig_user_id") or not token:
        raise NotConnected("Meta veza nema Instagram nalog ili token")
    return cfg.get("graph_version") or "v24.0", str(cfg["ig_user_id"]), token


def _clean_detail(text: str, tok: str) -> str:
    """PR 64 review: Meta's or the network's message as shown to the owner, never with the token in it (the real value
    first, then anything that looks like an access token or a secret parameter), cut after cleaning."""
    from . import photo_checks
    text = text or ""
    if tok and len(tok) >= 8:   # the whole token first, then any long piece of it (a message may cut it)
        text = text.replace(tok, "…")
        for n in (40, 24, 16):
            for i in range(0, max(1, len(tok) - n + 1)):
                piece = tok[i:i + n]
                if len(piece) == n and piece in text:
                    text = text.replace(piece, "…")
    text = re.sub(r"\bEA[A-Za-z0-9]{12,}", "…", text)
    text = re.sub(r"(?i)(access_token|token|client_secret|appsecret_proof)=[^&\s\"']+", r"\1=…", text)
    return photo_checks.scrub_text(text)[:200]


# owner 2026-12-29 (V12): Meta error #10 ("Application does not have permission for this action") on Business Discovery.
# Meta's reference (IG User > business_discovery, Instagram API with Facebook Login): a Facebook User/Page token with
# instagram_basic, instagram_manage_insights and pages_read_engagement; ads_read or ads_management too when the token's
# user got the Page role through Business Manager. Without App Review (Advanced Access) these work only for people who
# have a role on the Studio's Meta app. Checked against developers.facebook.com on 2026-12-29.
NEEDED_PERMISSIONS = ("instagram_basic", "instagram_manage_insights", "pages_read_engagement", "pages_show_list")


def permission_steps(code=None) -> list[str]:
    """The exact steps for a refused permission (Meta #10, #200, #3): what to grant and where."""
    return [
        "Meta greška #10 znači da aplikacija Studija nema dozvolu za ovaj poziv. Business Discovery traži token sa dozvolama: "
        + ", ".join(NEEDED_PERMISSIONS) + " (a ads_read ako ti je uloga na Facebook stranici dodeljena preko Business Managera).",
        "1) developers.facebook.com → tvoja aplikacija → Use cases / Products: dodaj „Instagram API with Facebook Login“ "
        "(Instagram Graph API) ako ga nema.",
        "2) App roles: tvoj Facebook nalog mora imati ulogu Admin ili Developer u aplikaciji (bez Meta App Review dozvole rade "
        "samo za ljude sa ulogom u aplikaciji).",
        "3) Graph API Explorer: izaberi aplikaciju, „Get User Access Token“ sa dozvolama " + ", ".join(NEEDED_PERMISSIONS)
        + ", ads_read; pri prijavi označi Cliché Facebook stranicu i Cliché Instagram nalog.",
        "4) Instagram Cliché mora biti profesionalni nalog (Business ili Creator) povezan sa tom Facebook stranicom "
        "(Meta Business Suite → Podešavanja → Nalozi → Instagram).",
        "5) Zameni kratkotrajni token dugotrajnim, pa uzmi token stranice (GET /me/accounts) i upiši ga kao META_PAGE_TOKEN; "
        "u Meta vezi proveri ig_user_id (GET /{page-id}?fields=instagram_business_account).",
        "6) Klikni ponovo „Proveri Instagram vezu“. Ako aplikacija treba da radi i za naloge bez uloge, potrebni su "
        "Business Verification i App Review (Advanced Access) za instagram_basic i pages_read_engagement.",
    ]


def connection_status(call=None) -> dict:
    """Owner 2026-12-29: is the library really connected? {"ok", "mode", "steps": [what is missing], "detail"}. One free
    Graph API call: Business Discovery of the Studio's own Instagram account (the same call the library makes)."""
    from ..adapters.base import integration, secret
    steps, detail, mode = [], "", ""
    try:
        i = integration("meta")
        mode = i.get("mode") or ""
        cfg = i.get("config") or {}
    except RuntimeError:
        return {"ok": False, "mode": "", "steps": ["U Integracijama podesi Meta (Instagram + Facebook) vezu."], "detail": ""}
    if mode != "live":
        steps.append("Meta veza je u probnom režimu: u Integracijama je prebaci na „Uživo“ (u probnom se Instagram ne pretražuje).")
    if not cfg.get("ig_user_id"):
        steps.append("U Meta vezi nedostaje ID Instagram profesionalnog naloga Cliché (ig_user_id).")
    try:
        token = secret("META_PAGE_TOKEN")
    except Exception:  # noqa: BLE001
        token = ""
    if not token:
        steps.append("Nedostaje tajni ključ META_PAGE_TOKEN (token Facebook stranice povezane sa Instagram nalogom).")
    if steps:
        return {"ok": False, "mode": mode, "steps": steps, "detail": ""}
    own, tok = "", token
    try:
        version, ig, tok = _meta()
        r = (call or (lambda: httpx.get(f"https://graph.facebook.com/{version}/{ig}", params={"fields": "username", "access_token": tok},
                                        timeout=20)))()
        if r.status_code >= 400:
            try:
                err = r.json().get("error") or {}
            except ValueError:
                err = {}
            code, detail = err.get("code"), _clean_detail(str(err.get("message") or r.text), tok)
            if code == 190:
                steps.append("Token je istekao ili je opozvan: napravi novi dugotrajni token stranice i upiši ga kao META_PAGE_TOKEN.")
            elif code in (10, 200, 3) or "permission" in detail.lower():
                steps += permission_steps(code)
            else:
                steps.append(f"Instagram je odbio poziv (kod {code}).")
            return {"ok": False, "mode": mode, "steps": steps, "detail": detail}
        own = (r.json() or {}).get("username") or ""
        # the same Business Discovery call the library makes, on the Studio's own account (always a business account)
        test = (call or (lambda: httpx.get(f"https://graph.facebook.com/{version}/{ig}",
                                           params={"fields": f"business_discovery.username({own}){{username,media_count}}",
                                                   "access_token": tok}, timeout=20)))()
        if test.status_code >= 400:
            try:
                detail = _clean_detail(str((test.json().get("error") or {}).get("message") or test.text), tok)
            except ValueError:
                detail = _clean_detail(test.text, tok)
            try:
                code2 = (test.json().get("error") or {}).get("code")
            except ValueError:
                code2 = None
            steps.append(f"Nalog @{own} je povezan, ali Business Discovery ne radi" + (f" (Meta greška #{code2})" if code2 else "") + ".")
            steps += permission_steps(code2)
            return {"ok": False, "mode": mode, "steps": steps, "detail": detail, "account": own}
    except NotConnected as e:
        return {"ok": False, "mode": mode, "steps": [str(e)], "detail": ""}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "mode": mode, "steps": ["Instagram nije odgovorio (mreža ili privremena greška): pokušaj ponovo."],
                "detail": _clean_detail(str(e), tok)}
    found = db.val("select count(*) from brand_media")
    searched = db.val("select count(*) from brand_media_searches")
    return {"ok": True, "mode": mode, "steps": [], "account": own, "detail": "",
            "library": {"posts": found, "accounts_searched": searched}}


def discover_account(handle: str) -> dict:
    """One Business Discovery call. Returns the account with its newest media. Raises on any refusal."""
    version, ig, token = _meta()
    r = httpx.get(f"https://graph.facebook.com/{version}/{ig}", params={"fields": FIELDS.format(u=handle), "access_token": token},
                  timeout=20)
    if r.status_code >= 400:
        code = ""
        try:
            err = r.json().get("error") or {}
            msg, code = err.get("message") or r.text, err.get("code") or ""
        except ValueError:
            msg = r.text
        raise RuntimeError(f"Instagram {r.status_code}{f' (code {code})' if code else ''}: {str(msg)[:160]}")
    return r.json().get("business_discovery") or {}


# ------------------------------------------------------------------------------------------------ helpers
def _host(url: str) -> str:
    return brand_library.host_of(url or "") or ""


def official(account: dict, brand: str, brand_id: str | None = None) -> bool:
    """The account's own website is the brand's site (by its name, or a source of the brand she confirmed)."""
    host = _host(account.get("website") or "")
    if not host:
        return False
    if product_sources.is_brand_host(host, brand):
        return True
    if brand_id:
        return bool(db.val("""select 1 from brand_sources where brand_id = %s and host = %s and trust_status = 'potvrdjen'""",
                           [brand_id, host]))
    return False


def match(product: dict, caption: str) -> tuple[str, str]:
    """('tacan' | 'model' | '', reason) from the caption's words: the exact product, or its model only."""
    ident = product_match.Identity(product)
    if ident.empty or not caption:
        return "", ""
    j = product_match.judge(ident, caption)
    if j["level"] == "tacno":
        return "tacan", j.get("reason") or "opis objave navodi baš ovaj proizvod"
    if j["level"] == "delimicno" and (j.get("variant") or {}).get("status") != "druga" and j.get("strength", 0) >= 2:
        return "model", (j.get("reason") or "opis objave navodi model") + "; varijanta se iz opisa ne vidi"
    return "", ""


def _brand_row(name: str) -> dict | None:
    n = brand_library.norm(name)
    if not n:
        return None
    return db.one("""select id, name from brands where status = 'aktivan' and (norm_name = %s or %s = any(alias_norms)) limit 1""",
                  [n, n])


def _handles(brand: str, row: dict | None) -> list[str]:
    out = []
    if row and (known := db.val("""select account from brand_media_searches where brand_id = %s and official
                                   order by searched_at desc limit 1""", [row["id"]])):
        out.append(known)
    plain = brand_library.norm(brand)
    if plain:
        out.append(plain)
        # owner 2026-12-29: brands often keep their products on a separate official account (tomfordbeauty, …);
        # each is accepted only when its profile's website is the brand's own site
        out += [plain + x for x in HANDLE_SUFFIXES]
    return [h for h in dict.fromkeys(out) if HANDLE.match(h)][:MAX_HANDLES]


def _recent(account: str) -> dict | None:
    """The account's last search while it still counts: a good one for REFRESH_DAYS, a failed one (expired token,
    refusal) only for RETRY_HOURS, so a renewed token works the next day and a broken one is not hammered."""
    return db.one("""select * from brand_media_searches where account = %s
                     and searched_at > now() - (case when ok then %s else %s end)::interval""",
                  [account.lower(), f"{REFRESH_DAYS} days", f"{RETRY_HOURS} hours"])


_KEEP_FIELDS = ("id", "caption", "media_type", "media_product_type", "permalink", "timestamp")


def _searched(account: str, brand_id, ok: bool, is_official: bool, result: str, found: int,
              media: list[dict] | None = None) -> None:
    kept = [{k: m.get(k) for k in _KEEP_FIELDS} | {"has_file": bool(m.get("media_url"))}
            for m in (media or []) if isinstance(m, dict)]
    db.exec("""insert into brand_media_searches(account, brand_id, searched_at, ok, official, result, found, media)
               values (%s, %s, now(), %s, %s, %s, %s, %s)
               on conflict (account) do update set brand_id = excluded.brand_id, searched_at = now(), ok = excluded.ok,
                 official = excluded.official, result = excluded.result, found = excluded.found, media = excluded.media""",
            [account.lower(), brand_id, ok, is_official, result[:300], found, Jsonb(kept)])


def _ts(v: str | None):
    if not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00").replace("+0000", "+00:00"))
    except ValueError:
        return None


def _keep(media: list[dict], products: list[dict], brand: str, brand_id, account: str, is_official: bool,
          article_id: str | None) -> int:
    """Store the posts that show one of the text's products. Returns how many were new or newly linked to the text."""
    n = 0
    for m in media:
        link = m.get("permalink") or ""
        if not link.startswith("https://www.instagram.com/"):
            continue
        best = ("", "", None)
        for p in products:
            level, why = match(p, m.get("caption") or "")
            if level and (not best[0] or (level == "tacan" and best[0] != "tacan")):
                best = (level, why, p)
        if not best[0]:
            continue
        p = best[2]
        label = f"{p.get('brand') or ''} {p.get('name') or ''}".strip()
        kind = KIND.get(m.get("media_product_type") if m.get("media_product_type") == "REELS" else m.get("media_type"), "objava")
        row = db.one("""insert into brand_media(brand_id, brand_name, product, product_norm, media_kind, external_id, permalink,
                        account, official, caption, posted_at, file_available, match_level, match_reason, article_ids)
                        values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, %s)
                        on conflict (permalink) do update set
                          file_available = excluded.file_available, updated_at = now(),
                          article_ids = case when %s::uuid is null or %s::uuid = any(brand_media.article_ids)
                                             then brand_media.article_ids else brand_media.article_ids || %s::uuid end
                        returning id""",
                     [brand_id, brand, label, brand_library.product_norm(p.get("brand") or "", p.get("name") or ""), kind,
                      str(m.get("id") or ""), link, account, is_official, (m.get("caption") or "")[:2000], _ts(m.get("timestamp")),
                      bool(m.get("media_url") or m.get("has_file")), best[0], best[1][:300], [article_id] if article_id else [],
                      article_id, article_id, article_id])
        n += 1 if row else 0
    return n


def _auth_error(msg: str) -> bool:
    """The Studio's own token (Graph API error code 190), not a refusal of one account (e.g. "missing permissions"
    for an account that does not exist or is not a business account)."""
    m = msg.lower()
    return "(code 190)" in m or "error validating access token" in m or "session has expired" in m


def _permission_error(msg: str) -> bool:
    """Meta #10 (or #200 for a missing scope): the Studio's app is refused the call, for every account alike."""
    m = msg.lower()
    return "(code 10)" in m or "(code 200)" in m or "does not have permission for this action" in m


# ------------------------------------------------------------------------------------------------ for one text
def discover_for_article(article_id: str | None, products: list[dict], *, call=None) -> dict:
    """Look at the official accounts of the text's brands (each at most once in REFRESH_DAYS). Never raises.
    call: the Graph API reader (tests give a stand-in). Returns {"found", "searched", "skipped", "notes"}."""
    call = call or discover_account
    products = [p for p in products if isinstance(p, dict) and (p.get("name") or p.get("brand"))]
    out = {"found": 0, "searched": 0, "skipped": 0, "notes": []}
    brands = list(dict.fromkeys((p.get("brand") or "").strip() for p in products if (p.get("brand") or "").strip()))
    for brand in brands[:MAX_ACCOUNTS]:
        row = _brand_row(brand)
        bid = str(row["id"]) if row else None
        mine = [p for p in products if (p.get("brand") or "").strip() == brand]
        for handle in _handles(brand, row):
            done = _recent(handle)
            if done:   # never searched twice: the posts it showed then are matched again for this text's products
                out["skipped"] += 1
                if done["ok"] and done["official"]:
                    out["found"] += _keep(done.get("media") or [], mine, brand, bid, done["account"], True, article_id)
                    break
                continue
            try:
                acc = call(handle)
            except NotConnected as e:
                out["notes"].append(f"Instagram: {e}.")
                return out
            except Exception as e:  # noqa: BLE001 - a refusal of this account pauses it for RETRY_HOURS only
                out["searched"] += 1
                if _auth_error(str(e)):   # the Studio's own token: nothing is recorded, the next text tries again
                    out["notes"].append("Instagram: veza sa Instagramom ne radi (token istekao ili odbijen); "
                                        "pretraga se ponavlja kad se veza obnovi.")
                    return out
                if _permission_error(str(e)):   # the Studio's app lacks a permission: no account is to blame
                    out["notes"].append("Instagram: Meta greška #10, aplikacija Studija nema dozvolu za Business Discovery. "
                                        "Koraci: Integracije → „Proveri Instagram vezu“. Nijedan nalog nije pauziran.")
                    out["permission"] = permission_steps(10)
                    return out
                _searched(handle, bid, False, False, str(e), 0)
                continue
            out["searched"] += 1
            is_official = official(acc, brand, bid)
            if not is_official:
                _searched(handle, bid, True, False, "nalog nije zvanični nalog brenda (sajt na profilu nije sajt brenda)", 0)
                continue
            media = (acc.get("media") or {}).get("data") or []
            found = _keep(media, mine, brand, bid, acc.get("username") or handle, True, article_id)
            _searched(handle, bid, True, True, f"pronađeno {found}", found, media)
            out["found"] += found
            break
    if out["found"]:
        out["notes"].append(f"Instagram: u biblioteku je dodato {out['found']} objava/Reels snimaka zvaničnih naloga "
                            "(prava korišćenja nisu utvrđena; odlučuješ u biblioteci).")
    return out


def listed(*, article_id: str | None = None, product: str | None = None, limit: int = 100) -> list[dict]:
    q, args = "select * from brand_media where true", []
    if article_id:
        q += " and %s::uuid = any(article_ids)"
        args.append(article_id)
    if product:
        q += " and product_norm = %s"
        args.append(brand_library.norm(product))
    q += " order by (match_level = 'tacan') desc, posted_at desc nulls last limit %s"
    args.append(max(1, min(500, limit)))
    return db.all(q, args)


def for_product(product: dict, *, kinds: tuple[str, ...] = ("objava", "reel", "video", "karusel")) -> list[dict]:
    """What the library already holds for exactly this product (no search): official, exact, not refused."""
    norm = brand_library.product_norm(product.get("brand") or "", product.get("name") or "")
    return db.all("""select * from brand_media where product_norm = %s and official and match_level = 'tacan'
                     and rights_status <> 'odbijeno' and media_kind = any(%s) order by posted_at desc nulls last""",
                  [norm, list(kinds)])


# ------------------------------------------------------------------------------------------------ the owner decides
def set_rights(media_id: str, status: str, note: str, user: dict, *, call=None, fetch=None) -> dict:
    """Her decision about one post. 'dozvoljeno' with a note of where the permission comes from; a video is then
    saved to the Studio (fresh file address from Instagram, never a stored one). A withdrawn permission removes the
    saved file. Returns the row."""
    if status not in RIGHTS:
        raise ValueError("Status prava: nepoznato, u_proveri, dozvoljeno ili odbijeno.")
    note = (note or "").strip()
    if status == "dozvoljeno" and len(note) < 5:
        raise ValueError("Upiši odakle je dozvola (ugovor, mejl brenda, licenca), bar 5 znakova.")
    r = db.one("select * from brand_media where id = %s", [media_id])
    if not r:
        raise LookupError("Objava nije u biblioteci.")
    old_path = r["storage_path"]
    with db.tx() as c:
        c.execute("""update brand_media set rights_status = %s, rights_note = %s, rights_by = %s, rights_at = now(), updated_at = now(),
                     storage_path = case when %s = 'dozvoljeno' then storage_path end,
                     saved_at = case when %s = 'dozvoljeno' then saved_at end where id = %s""",
                  [status, note[:500], user["id"], status, status, media_id])
        db.audit("user", str(user["id"]), "brand_media.rights", "brand_media", media_id, {"status": status, "note": note[:200]}, conn=c)
    if status != "dozvoljeno" and old_path and (f := storage.resolve(old_path)):
        f.unlink()
    if status == "dozvoljeno" and r["media_kind"] in ("reel", "video") and not r["storage_path"]:
        save_video(media_id, call=call, fetch=fetch)
    return db.one("select * from brand_media where id = %s", [media_id])


def save_video(media_id: str, *, call=None, fetch=None) -> dict:
    """Save an allowed video. The address is asked from Instagram again (addresses expire); none = it stays a link."""
    call = call or discover_account
    r = db.one("select * from brand_media where id = %s", [media_id])
    if not r or r["rights_status"] != "dozvoljeno":
        raise PermissionError("Video se čuva samo kad je dozvola upisana.")
    try:
        acc = call(r["account"])
        m = next((x for x in ((acc.get("media") or {}).get("data") or []) if x.get("permalink") == r["permalink"]), None)
        url = (m or {}).get("media_url")
        if not url:
            raise RuntimeError("Instagram ne daje datoteku ovog videa (preuzimanje isključeno ili licencirana muzika); ostaje link")
        data = (fetch or _fetch)(url)
        path, _ = storage.save(f"media-library/{media_id}.mp4", data)
        kept = db.val("""update brand_media set storage_path = %s, saved_at = now(), save_error = '', file_available = true
                         where id = %s and rights_status = 'dozvoljeno' returning id""", [path, media_id])
        if not kept:   # the permission was withdrawn while the file was downloading: nothing stays on disk
            if f := storage.resolve(path):
                f.unlink()
    except NotConnected as e:
        db.exec("update brand_media set save_error = %s where id = %s", [str(e)[:300], media_id])
    except Exception as e:  # noqa: BLE001
        db.exec("update brand_media set save_error = %s where id = %s", [str(e)[:300], media_id])
    return db.one("select * from brand_media where id = %s", [media_id])


def _fetch(url: str) -> bytes:
    with httpx.stream("GET", url, timeout=60, follow_redirects=True) as r:
        r.raise_for_status()
        if "video" not in (r.headers.get("content-type") or ""):
            raise RuntimeError("Instagram nije vratio video")
        buf = bytearray()
        for chunk in r.iter_bytes():
            buf += chunk
            if len(buf) > MAX_VIDEO_BYTES:
                raise RuntimeError("video je veći od 300 MB")
    return bytes(buf)

