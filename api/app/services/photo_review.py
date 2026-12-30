"""Nina's photos under the owner's eye (owner 2026-12-25).

audit()       free look at the visuals an article already has: which stay, which no longer fit (their product left the
              text, an AI picture stands where an original should) and what is missing. A changed headline alone is no
              reason to make photos again, and nothing the owner put in herself is ever flagged.
save()        the relevant photos Nina found but did not use (identity or permission not certain) are kept as
              suggestions with a small preview instead of being thrown away.
use()         the owner takes one: it goes into the text or on the cover as somebody else's photo. Her choice is an
              editorial one; the real permission is still confirmed at approval, exactly as for every other photo.
"""
from __future__ import annotations

import re
from datetime import datetime

from .. import db
from . import images, photo_checks, storage

MAX_SAVED = 24           # suggestions kept per article
PER_SLOT = 4             # ... and per place
LICENCE_NOTE = {"pixabay": "Pixabay licenca: besplatno i za sajt i za mreže.",
                "pexels": "Pexels licenca: besplatno i za sajt i za mreže."}
PHOTO_WORDS = re.compile(r"foto|slik|naslovn|vizual|kadar|kadr|pozadin|ilustracij", re.I)


# ------------------------------------------------------------------ what is there already
def by_owner(asset: dict) -> bool:
    """A photo she put in herself (from her computer or Canva): never judged and never replaced by an agent."""
    rep = asset.get("render_report") or {}
    src = (rep.get("input") or {}).get("from")
    # PR 64 review: a photo from a link she sent is hers too (Nina checked it when placing it); never dropped by an audit.
    # Owner 2026-12-29 (V12): a photo Nina FOUND that she took from the suggestions is not hers (see chosen_by_owner)
    return asset["origin"] == "owner_upload" or src in ("računar", "canva") or rep.get("from") == OWNER_LINK


def kept_by_owner(asset: dict) -> bool:
    """Never replaced by Nina: a photo she put there herself or one she chose from the suggestions (a chosen photo in
    the text is still processed editorially, see audit; a cover she chose stays as it is)."""
    return by_owner(asset) or chosen_by_owner(asset)


def chosen_by_owner(asset: dict) -> bool:
    """Owner 2026-12-29 (V12): a photo Nina found that the owner took from the suggestions. Her choice stays (no other
    source replaces it and it is never dropped), but it still gets Nina's editorial processing: a catalogue look is
    stylized from it (the original is kept), or the place is reported as unresolved."""
    return ((asset.get("render_report") or {}).get("input") or {}).get("from") == "predlog"


OWNER_LINK = "direktan link vlasnice"


def product_labels(v: dict) -> list[tuple[str, str]]:
    """(label, folded name) of the text's products."""
    out = []
    for p in ((v.get("extra") or {}).get("products") or []):
        if isinstance(p, dict) and (p.get("name") or p.get("brand")):
            out.append((f"{p.get('brand') or ''} {p.get('name') or ''}".strip(), images._fold(p.get("name") or p.get("brand") or "")))
    return out


def editorial_beauty(v: dict) -> bool:
    """A technique article with one incidental recommendation is not a product roundup.
    Keep the exception narrow: a colour-eyeliner headline, not a named brand or product.
    """
    products = [p for p in ((v.get("extra") or {}).get("products") or [])
                if isinstance(p, dict) and (p.get("name") or p.get("brand"))]
    title = images._fold(v.get("headline") or "")
    if len(products) != 1 or not re.search(r"\bajlajner\w*\b", title) or not re.search(r"\b(boji|bojama|smink\w*|tehnik\w*)\b", title):
        return False
    return not any(images._fold(products[0].get(k) or "") in title for k in ("name", "brand") if products[0].get(k))


def _shows(asset_text: str, products: list[tuple[str, str]]) -> str:
    """The product of the text this photo is labelled with, or ""."""
    t = f" {images._fold(asset_text)} "
    return next((label for label, name in sorted(products, key=lambda x: -len(x[1])) if name and f" {name} " in t), "")


def shows(asset: dict, version: dict) -> str:
    return _shows(f"{asset['alt_text']} {asset['caption'] or ''}", product_labels(version))


def headings(body_md: str) -> list[str]:
    return [m.group(2).strip() for m in re.finditer(r"^(#{2,4})\s+(.*)$", body_md or "", re.M)]


def _section_gone(placement: str, heads: list[str]) -> bool:
    key = images._norm(placement or "")
    if not key or (placement or "").startswith("¶"):
        return False
    return not any(key == images._norm(x) or (images._norm(x) and (key in images._norm(x) or images._norm(x) in key)) for x in heads)


def catalogue(asset: dict, art: str = "") -> bool:
    """A photo of Nina's in the text with the catalogue look (owner 2026-12-28): someone else's photo, not stylized,
    showing the product alone on a white or plain background. Reads the saved file only (free). A studio shot of a
    person or a campaign (as Nina saw it when she placed it, or as its words say) is not a catalogue photo."""
    if asset["format"] != "web_inline" or asset["origin"] not in ("source_image", "stock_photo") or asset.get("composition") \
            or by_owner(asset) or not asset.get("storage_path"):
        return False
    from . import inline_art
    if inline_art.studio_shot_ok(art, f"{asset.get('alt_text') or ''} {asset.get('caption') or ''}",
                                 bool((asset.get("render_report") or {}).get("person"))):
        return False
    try:
        return inline_art.look(storage.read(asset["storage_path"]))["look"] == "katalog"
    except Exception:  # noqa: BLE001 - a file that can't be read is judged elsewhere
        return False


def audit(article: dict, version: dict, *, asked: bool = False, everything: bool = False, inline_only: bool = False) -> dict:
    """What stays and what does not. asked: a revision she started (AI pictures are then also looked at again, since an
    original may exist now). everything: she asked for the photos themselves, so every photo of Nina's is looked at
    again (it may well stay). Reads the database only.
    flagged: [{"asset", "why", "drop"}]; drop = it must not stay even when nothing better is found (a wrong product).
    inline_only: „Samo fotografije u tekstu“ (owner 2026-12-28) — the cover is never questioned; a catalogue photo in the
    text is (catalogue = True on its entry)."""
    assets = db.all("""select * from visual_assets where article_id = %s and active and social_post_id is null
                       and format in ('web_featured', 'web_inline', 'web_embed') order by is_primary desc, sort, created_at""",
                    [article["id"]])
    products = product_labels(version) if article["kind"] == "article" and not editorial_beauty(version) else []
    heads = headings(version.get("body_md"))
    from . import inline_art
    cat = article.get("category") or (db.val("select name_sr from categories where id = %s", [article["category_id"]])
                                      if article.get("category_id") else "") or ""
    art = inline_art.category_key(cat, version.get("headline") or "",
                                  (version.get("extra") or {}).get("products") or [])
    keep, flagged, cover_asset, cover_why, cover_drop, shown = [], [], None, "", False, set()
    for a in assets:
        if a["format"] == "web_featured":
            if not a["is_primary"]:
                continue
            cover_asset = a
            parts = [p.get("product") or "" for p in ((a.get("composition") or {}).get("parts") or [])]
            gone = [p for p in parts if p and products and not _shows(p, products)]
            if kept_by_owner(a) or (a.get("composition") or {}).get("kind") == "gotova" or inline_only:
                continue
            if gone:
                cover_why, cover_drop = f"na naslovnoj je proizvod kojeg više nema u tekstu ({', '.join(gone)})", True
            elif asked and (a.get("composition") or {}).get("style") in ("p1", "p2", "p3"):
                cover_why = "stara kompozicija umesto jedne editorial fotografije"
            elif everything:
                cover_why = "tražila si nove fotografije"
            elif asked and a["origin"] == "ai_generated" and article["kind"] == "article":
                cover_why = "naslovna je AI slika; tražena je originalna fotografija"
            continue
        why, drop, cat = "", False, False
        label = _shows(f"{a['alt_text']} {a['caption'] or ''}", products)
        if by_owner(a):
            pass
        elif chosen_by_owner(a):
            if (asked or everything) and catalogue(a, art):
                why, cat = "kataloška fotografija (izabrala si je iz predloga): ide na editorial obradu", True
        elif products and a["origin"] == "source_image" and not label:
            why, drop = "proizvod sa fotografije više nije u tekstu", True
        elif (asked or everything) and catalogue(a, art):
            why, cat = "kataloška fotografija na beloj ili jednobojnoj pozadini", True
        elif everything:
            why = "tražila si nove fotografije"
        elif asked and products and a["origin"] in ("ai_generated", "stock_photo"):
            why = "umesto stvarnog proizvoda stoji AI ili opšta fotografija"
        elif asked and article["kind"] == "article" and a["origin"] == "ai_generated":
            why = "AI slika; tražena je originalna fotografija"
        elif asked and article["kind"] == "article" and _section_gone(a["placement"], heads):
            why = "odeljak uz koji je stajala je promenjen"
        if why:
            flagged.append({"asset": a, "why": why, "drop": drop, "product": label, "catalogue": cat,
                            "chosen": chosen_by_owner(a)})
        else:
            keep.append(a)
        if label and not drop:
            shown.add(label)
    missing = [label for label, _ in products if label not in shown]
    return {"keep": keep, "flagged": flagged, "cover": cover_asset, "cover_why": cover_why, "cover_drop": cover_drop,
            "missing_products": missing, "products": [p for p, _ in products], "any": bool(assets), "everything": everything,
            "inline_only": inline_only}


def needs_work(article: dict, version: dict) -> bool:
    """Must Nina work on this article's visuals now? Used by the pipeline instead of comparing headlines."""
    from . import revision
    rev = revision.active(article)
    if (article.get("meta") or {}).get("visuals_stale"):   # a horoscope that got another theme
        return True
    spec = article.get("design_spec") or {}
    asked = bool(rev and rev["scope"] in ("full", "photos", "inline"))
    a = audit(article, version, asked=asked, inline_only=bool(rev and rev["scope"] == "inline"))
    no_cover_known = str(spec.get("cover_missing")).lower() == "true"
    if a["cover"] is None and not no_cover_known:
        return True
    if a["cover_drop"] or any(x["drop"] for x in a["flagged"]):
        return True
    tried = spec.get("products_searched")
    if a["products"] and isinstance(tried, list):   # a product nobody has looked for yet
        if any(p not in tried for p in a["missing_products"]):
            return True
    if asked:   # one paid look per revision, only when there is something to improve or she wrote about the photos
        return bool(a["cover"] is None or a["cover_why"] or a["flagged"] or a["missing_products"]
                    or PHOTO_WORDS.search(rev.get("comment") or ""))
    return False


def no_longer_shown(article_id: str) -> str:
    """One sentence about photos of products that left the text, or ""."""
    a = db.one("select * from articles where id = %s", [article_id])
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    f = audit(a, v)
    names = [x["asset"]["alt_text"] for x in f["flagged"] if x["drop"]]
    out = f"ovih proizvoda više nema u tekstu, a njihove fotografije su ostale: {', '.join(names)}." if names else ""
    if (a["meta"] or {}).get("visuals_stale"):
        out += "tema horoskopa je promenjena, a slike su ostale od prethodne teme."
    return out + (f" {f['cover_why'][:1].upper()}{f['cover_why'][1:]}." if f["cover_drop"] else "")


# ------------------------------------------------------------------ photos already approved in other articles
def library(product: dict, article_id: str, limit: int = 2) -> list[dict]:
    """Photos of exactly this product that she approved with an earlier article: the first place Nina looks. The
    permission is confirmed again for the new article."""
    name, brand = images._fold(product.get("name") or ""), images._fold(product.get("brand") or "")
    if len(name) < 4:
        return []
    rows = db.all("""select va.*, a.title from visual_assets va join articles a on a.id = va.article_id
                     where va.article_id <> %s and va.social_post_id is null and va.format = 'web_inline' and va.active
                       and va.third_party and va.origin <> 'stock_photo' and a.state in ('approved', 'scheduled', 'published')
                     order by a.updated_at desc limit 400""", [article_id])
    out, seen = [], set()
    for r in rows:
        t = f" {images._fold((r['alt_text'] or '') + ' ' + (r['caption'] or ''))} "
        if f" {name} " not in t or (brand and f" {brand} " not in t) or r["content_hash"] in seen:
            continue
        try:   # a photo Nina stylized is offered from its original: the new text checks and processes it again
            data = storage.read((r.get("composition") or {}).get("source_path") or r["storage_path"])
            preview = images.thumbnail(data)
        except (FileNotFoundError, images.ImageRejected):
            continue
        seen.add(r["content_hash"])
        page = r["source_page_url"] or ""
        out.append({"kind": "image", "image_url": r["source_url"] or page, "page_url": page, "data": data, "preview": preview, "w": r["width"], "h": r["height"],
                    "width": r["width"], "height": r["height"], "alt": r["alt_text"] or "", "page_title": "",
                    "publisher": (r["credit"] or "").removeprefix("Foto: "), "host": images._base_host(page.split("/")[2]) if page.count("/") >= 2 else "",
                    "library_asset": str(r["id"]),
                    "match": {"level": "tacno", "reason": f"fotografija ovog proizvoda koju je vlasnica već odobrila uz „{r['title'][:80]}“"}})
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------ suggestions for the owner
def _rights(c: dict) -> tuple[str, str]:
    if c.get("stock"):
        return "potvrdjeno", LICENCE_NOTE.get(c["stock"], "Besplatna licenca.")
    if c.get("refused_rights"):
        return "zabranjeno", c["refused_rights"]
    r = c.get("rights") or {}
    note = "Dozvola za ovu fotografiju nije utvrđena; proveri uslove na izvoru ili traži dozvolu brenda."
    if r.get("source_state") in ("potvrdjeno", "uskoro_istice"):
        note = f"U biblioteci {r['source_label']}, ali dozvola za baš ovu fotografiju nije potvrđena."
    return "nije_utvrdjeno", note


REASON = {"tacan": "Nina je izabrala drugu fotografiju za ovo mesto",
          "slican": "isti brend, ali moguće drugi model ili varijanta: proveri pre korišćenja",
          "nesigurno": "Nina ne može sa sigurnošću da potvrdi šta je na fotografiji",
          "neprovereno": "Nina je nije izabrala"}


def save(article_id: str, slots: list[dict], by_id: dict, per_slot: dict, picks: dict, run_id: str | None) -> int:
    """Keeps what was offered and not used. A photo she already dismissed or used is never suggested again; a photo the
    page itself proves to be another product is not relevant and is left out."""
    from .product_sources import proven_other
    used = set(picks.values())
    rows, seen = [], set()
    looked = {i: x for s in slots for i, x in (s.get("looked") or {}).items()}
    for s in sorted(slots, key=lambda s: s["slot"] == "featured"):   # a product's photo belongs to that product's place
        ids = list(dict.fromkeys(list(per_slot.get(s["slot"]) or []) + [i for i in s.get("refused", []) if i in by_id]))
        n = 0
        for i in ids:
            c = by_id[i]
            if i in used or i in seen or c["kind"] != "image" or c.get("existing") or n >= PER_SLOT or len(rows) >= MAX_SAVED \
                    or proven_other(c) or not c.get("image_url"):
                continue
            seen.add(i)
            n += 1
            rows.append((s, i, c))
    with db.tx() as t:
        old = t.execute("delete from photo_candidates where article_id = %s and status = 'predlog' returning preview_path, full_path",
                        [article_id]).fetchall()
        for s, i, c in rows:
            clean = photo_checks.safe_url(c["image_url"])
            identity = looked.get(i) or "neprovereno"
            state, note = _rights(c)
            stamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
            prev = storage.save(f"assets/{article_id}/predlog-{stamp}.jpg", c["preview"])[0] if c.get("preview") and state != "zabranjeno" else None
            same = clean == c["image_url"]
            full = storage.save(f"assets/{article_id}/predlog-{stamp}-ceo.jpg", c["data"])[0] if not same and c.get("data") and state != "zabranjeno" else None
            bi = s.get("bi") or {}
            t.execute("""insert into photo_candidates(article_id, product, placement, proposed_use, image_url, page_url, publisher,
                         credit, license, stock, preview_path, full_path, width, height, identity, rights_state, rights_note, reason,
                         downloadable, run_id)
                         values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict (article_id, image_url) do nothing""",
                      [article_id, (bi.get("alt_text") or s.get("want") or "")[:200], (bi.get("after_heading") or "")[:200],
                       "naslovna" if s["slot"] == "featured" else "u_tekstu", clean, photo_checks.safe_url(c.get("page_url") or ""),
                       c.get("publisher") or c.get("host") or "", images.credit_for(c), images.license_for(c), c.get("stock"), prev, full,
                       c.get("w") or c.get("width"), c.get("h") or c.get("height"), identity, state, note, REASON[identity],
                       same or bool(full), run_id])
    for r in old:
        for p in (r["preview_path"], r["full_path"]):
            if p and (f := storage.resolve(p)):
                f.unlink()
    return len(rows)


def listed(article_id: str) -> list[dict]:
    return db.all("""select * from photo_candidates where article_id = %s and status = 'predlog'
                     order by proposed_use, product, (rights_state = 'zabranjeno'), created_at""", [article_id])


def dismiss(article_id: str, cid: str, user: dict) -> None:
    with db.tx() as c:
        if not c.execute("""update photo_candidates set status = 'odbaceno', updated_at = now()
                            where id = %s and article_id = %s and status = 'predlog' returning id""", [cid, article_id]).fetchone():
            raise LookupError("Predlog više nije na listi.")
        db.audit("user", str(user["id"]), "photo_candidate.dismissed", "article", article_id, {"candidate": cid}, conn=c)


def _download(r: dict) -> tuple[bytes, int, int]:
    try:
        return images.download_image(r["image_url"])
    except Exception:
        from ..config import get_settings
        key = get_settings().secret("PIXABAY_API_KEY") if r["stock"] == "pixabay" else None
        if not key:
            raise
        return images.download_image(images.pixabay_again(r["page_url"], key))


def use(article_id: str, cid: str, user: dict, *, place: str = "u_tekstu", identity_checked: bool = False) -> dict:
    """She takes a suggestion. A photo from a refused source can't be taken; one whose product Nina could not confirm
    needs her explicit look first. Nothing is enlarged. Free: no agent, no AI."""
    from ..agents.handlers import retire_social_photo, save_social_photo
    from ..routers.content import _withdraw_posts_with_photo   # the same rule as for a photo replaced by hand
    from . import master_look
    if place not in ("naslovna", "u_tekstu"):
        raise ValueError("Izaberi: naslovna ili u tekstu.")
    r = db.one("select * from photo_candidates where id = %s and article_id = %s and status = 'predlog'", [cid, article_id])
    if not r:
        raise LookupError("Predlog više nije na listi.")
    if r["rights_state"] == "zabranjeno":
        raise PermissionError(f"Ova fotografija ne sme da se koristi: {r['rights_note']}")
    if r["identity"] != "tacan" and not r["stock"] and not identity_checked:
        raise PermissionError("Nina nije sigurna šta je na fotografiji. Pogledaj izvor i potvrdi da je to baš taj proizvod ili mesto.")
    if not r["downloadable"]:
        raise PermissionError("Sajt ne dozvoljava ponovno preuzimanje ove fotografije; otvori izvor i dodaj je sa računara.")
    try:
        data, w, h = images.normalize(storage.read(r["full_path"])) if r["full_path"] else _download(r)
    except FileNotFoundError as e:
        raise ValueError("Sačuvana fotografija više ne postoji; otvori izvor.") from e
    except images.ImageRejected as e:
        raise ValueError(f"Fotografija ne može da se preuzme: {e}") from e
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Izvor trenutno ne vraća fotografiju: {str(e)[:120]}") from e
    origin = "stock_photo" if r["stock"] else "source_image"
    stamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
    if place == "naslovna":
        if w < 1600 or h < 900:
            raise ValueError(f"Fotografija je {w}×{h}: premala je za naslovnu (treba najmanje 1600×900, ne uvećava se). Može u tekst.")
        path, hsh = storage.save(f"assets/{article_id}/cover-{stamp}.jpg", master_look.clean_cover(data))
        full, _ = storage.save(f"assets/{article_id}/cover-src-{stamp}.jpg", data)
    else:
        path, hsh = storage.save(f"assets/{article_id}/inline-{stamp}.jpg", data)
        full = path
    withdrawn = 0
    try:
        with db.tx() as c:
            a = c.execute("select state::text state from articles where id = %s for update", [article_id]).fetchone()
            if a["state"] in ("publishing", "published"):
                raise PermissionError("Objavljen tekst se ne menja.")
            if not c.execute("""update photo_candidates set status = 'iskorisceno', updated_at = now() where id = %s
                                and status = 'predlog' returning id""", [cid]).fetchone():
                raise PermissionError("Predlog je upravo iskorišćen.")
            placement, sort, alt = r["placement"], 0, r["product"]
            if place == "naslovna":
                old = c.execute("""update visual_assets set active = false where article_id = %s and social_post_id is null and active
                                   and format = 'web_featured' returning storage_path, sort""", [article_id]).fetchall()
                retire_social_photo(article_id, conn=c)   # the posts follow the cover she chose
            else:   # the photo that stands at the same place gives way, unless she put it there herself
                old = [x for x in c.execute("""select * from visual_assets where article_id = %s and social_post_id is null and active
                                               and format in ('web_inline', 'web_embed') and placement = %s and placement <> ''""",
                                            [article_id, placement]).fetchall()]
                if any(by_owner(x) for x in old):
                    old, placement = [], ""
                if old:
                    c.execute("update visual_assets set active = false where id = any(%s)", [[x["id"] for x in old]])
                    sort = old[0]["sort"]
                else:
                    sort = c.execute("""select coalesce(max(sort), 0) + 1 n from visual_assets where article_id = %s and active
                                        and social_post_id is null and format in ('web_inline', 'web_embed')""", [article_id]).fetchone()["n"]
            for x in old:
                if x["storage_path"]:
                    withdrawn += _withdraw_posts_with_photo(c, article_id, x["storage_path"])
            tpl = c.execute("select id from design_templates where key = 'web_featured'").fetchone()
            new = c.execute("""insert into visual_assets(article_id, template_id, format, width, height, storage_path, mime, origin, license,
                               credit, alt_text, content_hash, is_primary, placement, sort, source_url, source_page_url, third_party,
                               render_report)
                               values (%s,%s,%s,%s,%s,%s,'image/jpeg',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true,%s) returning id""",
                            [article_id, tpl["id"] if place == "naslovna" else None, "web_featured" if place == "naslovna" else "web_inline",
                             1600 if place == "naslovna" else w, 900 if place == "naslovna" else h, path, origin, r["license"], r["credit"],
                             alt, hsh, place == "naslovna", "" if place == "naslovna" else placement, sort, r["image_url"] or None,
                             r["page_url"] or None,
                             db.Jsonb({"input": {"from": "predlog", "candidate": cid, "identity_checked": identity_checked,
                                                 "photos": {"IMAGE": full}}})]).fetchone()
            db.audit("user", str(user["id"]), "photo_candidate.used", "article", article_id,
                     {"candidate": cid, "asset_id": str(new["id"]), "place": place, "identity": r["identity"],
                      "identity_checked": identity_checked, "page": r["page_url"]}, conn=c)
    except Exception:
        for p in {path, full}:
            if f := storage.resolve(p):
                f.unlink()
        raise
    if place == "naslovna" and r["stock"]:   # its licence covers the networks (the horoscope's cards read it from here)
        save_social_photo(article_id, data, r["stock"])
    return {"asset_id": str(new["id"]), "place": place, "withdrawn_posts": withdrawn, "needs_permission": not r["stock"]}

