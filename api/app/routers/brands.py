"""Vizuali → Brendovi (PR 35): the brand library — brands, their sources, product pages, history, the owner's
confirmations and rights records, and the first fill from existing Studio data.

Permissions: everyone signed in reads; adding and correcting brands and sources needs "sources" (owner, admin,
editor); confirming or rejecting a source, approving a seller, recording rights, merging brands and starting the
first fill are the OWNER's alone. Every change is written to the audit log."""
from __future__ import annotations

import json
import uuid as _uuidlib
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from .. import db
from ..security import require
from ..services import brand_library as bl
from ..services import brand_store

router = APIRouter(prefix="/api", tags=["brands"])

RIGHTS_LABEL = {"nepoznato": "nepoznato", "u_proveri": "u proveri", "potvrdjeno": "potvrđeno", "odbijeno": "odbijeno"}
PLATFORMS = bl.RIGHTS_PLATFORMS
USES = bl.RIGHTS_USES
ROLE_LABEL = {"owner": "vlasnica", "admin": "administrator", "editor": "urednik"}


def _owner(user: dict) -> None:
    if user["role"] != "owner":
        raise HTTPException(403, "Ovo potvrđuje samo vlasnica.")


def _id(value: str, what: str = "brand_not_found") -> str:
    """A path or filter id: a real UUID, or 404 (never a database error)."""
    try:
        return str(_uuidlib.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(404, what) from None


def _origin(user: dict) -> str:
    """Who added something by hand: the owner, or the staff (never shown as the owner's own act)."""
    return "vlasnica" if user["role"] == "owner" else "urednistvo"


def _active_pauses() -> dict[str, dict]:
    out = {}
    for r in db.all("""select distinct on (pause_key) pause_key, pause_level, pause_until, outcome, note, retry_after_s, created_at
                         from source_checks where mode = 'produkcija' and pause_key is not null
                        order by pause_key, created_at desc"""):
        if r["pause_until"] and r["pause_until"] > datetime.now(timezone.utc):
            out[r["pause_key"]] = r
    return out


def _key_path(k: str) -> str | None:
    """The path a pause key covers ("/press/x" of a page key, "/press" of host+section); None for a domain key."""
    if "://" in k:
        return "/" + k.split("://", 1)[1].split("/", 1)[-1] if "/" in k.split("://", 1)[1] else "/"
    return k[k.index("/"):] if "/" in k else None


def _key_host(k: str) -> str:
    return bl.host_of(k) if "://" in k else k.split("/", 1)[0]


def _owns(s: dict, k: str, siblings: list[str]) -> bool:
    """Whether a pause key belongs to THIS source: same host, under its path prefix, and not under the longer prefix of
    another source of the same host (a press centre's pauses are not the brand site's, and the other way round)."""
    if _key_host(k) != s["host"]:
        return False
    path = _key_path(k)
    if path is None:
        return True   # the domain: shared by every source of the host
    pre = s["path_prefix"] or ""
    if pre and not path.startswith(pre):
        return False
    return not any(len(o) > len(pre) and path.startswith(o) for o in siblings)


def _rights_view(s: dict) -> dict:
    st = bl.rights_state(s["rights_status"], s.get("rights") or {})
    r = s.get("rights") or {}
    limits = []
    if r.get("platforms"):
        limits.append("platforme: " + ", ".join(r["platforms"]))
    if r.get("uses"):
        limits.append("upotreba: " + ", ".join(r["uses"]))
    for k, label in (("scope", "obim"), ("credit_required", "potpis"), ("edit_restrictions", "izmene"), ("valid_until", "važi do")):
        if r.get(k):
            limits.append(f"{label}: {r[k]}")
    return {"rights_state": st, "rights_label": bl.RIGHTS_STATE_LABEL[st], "rights_limits": limits}


def _source_view(s: dict, pauses: dict, siblings: list[str] | None = None) -> dict:
    sib = [x for x in (siblings or []) if x != (s["path_prefix"] or "")]
    mine = {k: r for k, r in pauses.items() if _owns(s, k, sib)}
    # the source as a whole is unavailable only for a pause of the whole domain, or of exactly its own section
    p = mine.get(s["host"]) or (mine.get(s["host"] + s["path_prefix"]) if s["path_prefix"] else None)
    pages = [r for k, r in mine.items() if r["pause_level"] in ("stranica", "fotografija")]
    sections = [k for k, r in mine.items() if r["pause_level"] == "sekcija" and r is not p]
    return {**s, "kind_label": bl.KIND_LABEL.get(s["kind"], s["kind"]), "trust_label": bl.TRUST_LABEL.get(s["trust_status"], ""),
            **_rights_view(s), "from_labels": [bl.FROM_LABEL.get(f, f) for f in s["discovered_from"]],
            "seen_count": len(s.get("seen_articles") or []),
            "edited_label": ROLE_LABEL.get(s.get("edited_role") or "", ""),
            "availability": "privremeno nedostupan" if p else "aktivan",
            "pause": {"until": p["pause_until"], "level": p["pause_level"], "reason": p["note"] or p["outcome"],
                      "outcome": p["outcome"]} if p else None,
            "paused_pages": len(pages), "paused_sections": sections}


def _views(rows: list[dict], pauses: dict) -> list[dict]:
    by_host: dict[str, list[str]] = {}
    for r in db.all("select host, path_prefix from brand_sources where host = any(%s)", [list({x["host"] for x in rows})]) if rows else []:
        by_host.setdefault(r["host"], []).append(r["path_prefix"] or "")
    return [_source_view(r, pauses, by_host.get(r["host"], [])) for r in rows]


def _cats() -> dict[str, str]:
    return {str(r["id"]): r["name_sr"] for r in db.all("select id, name_sr from categories")}


# ------------------------------------------------------------------ list and profile
@router.get("/brands")
def brands(q: str = "", category: str = "", status: str = "", user: dict = Depends(require("read"))):
    if status not in ("", "ceka_potvrdu", "potvrdjen", "pauza"):
        raise HTTPException(400, "Nepoznat filter.")
    cat = None
    if category.strip():
        try:
            cat = str(_uuidlib.UUID(category.strip()))
        except ValueError:
            raise HTTPException(400, "Nepoznata kategorija.") from None
    pauses = _active_pauses()
    cats = _cats()
    # review 18.12., point 8: the category condition is added only when one is chosen (no cast of an empty value)
    where = " and %(cat)s::uuid = any(category_ids)" if cat else ""
    rows = db.all(f"""select * from brands where status = 'aktivan'
                       and (%(q)s = '' or name ilike '%%' || %(q)s || '%%' or norm_name like '%%' || %(n)s || '%%'
                            or exists (select 1 from unnest(alias_norms) a where a like '%%' || %(n)s || '%%')){where}
                     order by lower(name)""", {"q": q.strip(), "n": bl.norm(q), "cat": cat})
    srcs = _views(db.all("select * from brand_sources where brand_id = any(%s)", [[r["id"] for r in rows]]), pauses) if rows else []
    out = []
    for b in rows:
        mine = [s for s in srcs if s["brand_id"] == b["id"]]
        item = {"id": b["id"], "name": b["name"], "aliases": b["aliases"], "parent_company": b["parent_company"],
                "categories": [cats.get(str(c), "") for c in b["category_ids"]],
                "sources": len(mine), "confirmed": sum(1 for s in mine if s["trust_status"] == "potvrdjen"),
                "pending": sum(1 for s in mine if s["trust_status"] in ("otkriven", "verovatan")),
                "rejected": sum(1 for s in mine if s["trust_status"] == "odbijen"),
                "active": sum(1 for s in mine if s["availability"] == "aktivan" and s["trust_status"] != "odbijen"),
                "paused": sum(1 for s in mine if s["availability"] != "aktivan"),
                "last_success_at": max((s["last_success_at"] for s in mine if s["last_success_at"]), default=None),
                "rights": ("zabeležena za deo izvora" if any(s["rights_state"] in ("potvrdjeno", "uskoro_istice") for s in mine)
                           else "istekla" if any(s["rights_state"] == "isteklo" for s in mine)
                           else "u proveri" if any(s["rights_status"] == "u_proveri" for s in mine) else "nepoznato")}
        if status == "ceka_potvrdu" and not item["pending"]:
            continue
        if status == "potvrdjen" and not item["confirmed"]:
            continue
        if status == "pauza" and not item["paused"]:
            continue
        out.append(item)
    return out


@router.get("/brands/pending")
def pending(user: dict = Depends(require("read"))):
    """New sources waiting for the owner (they are already used for research, marked as unconfirmed)."""
    pauses = _active_pauses()
    rows = db.all("""select s.*, b.name brand from brand_sources s join brands b on b.id = s.brand_id
                      where b.status = 'aktivan' and s.trust_status in ('otkriven', 'verovatan')
                      order by s.trust_status desc, b.name, s.host limit 300""")
    return _views(rows, pauses)


@router.get("/brands/{brand_id}")
def brand(brand_id: str, user: dict = Depends(require("read"))):
    brand_id = _id(brand_id)
    b = db.one("select * from brands where id = %s", [brand_id])
    if not b:
        raise HTTPException(404, "brand_not_found")
    pauses = _active_pauses()
    cats = _cats()
    sources = _views(db.all("""select * from brand_sources where brand_id = %s
                                order by case trust_status when 'potvrdjen' then 0 when 'verovatan' then 1
                                when 'otkriven' then 2 else 3 end, kind, host""", [brand_id]), pauses)
    pages = db.all("""select p.*, (select count(*) from visual_assets a where a.source_page_url = p.url) used_photos,
                             (select count(*) from visual_assets a join approvals ap on ap.article_id = a.article_id and ap.valid
                                and ap.decision = 'approved' and ap.content_type = 'article'
                               where a.source_page_url = p.url) approved_photos
                        from brand_product_pages p where p.brand_id = %s
                       order by (p.status = 'uspesna') desc, p.last_success_at desc nulls last, p.product_name limit 200""", [brand_id])
    for g in pages:
        pz = pauses.get(g["url"])
        g["pause"] = {"until": pz["pause_until"], "reason": pz["note"] or pz["outcome"]} if pz else None
    history = db.all("""select c.created_at, c.mode, c.level, c.outcome, c.url, c.http_status, c.relevant, c.usable, c.note,
                               c.pause_level, c.pause_until, u.name by_name
                          from source_checks c left join app_users u on u.id = c.created_by
                         where c.brand_id = %s order by c.created_at desc limit 120""", [brand_id])
    merged = db.all("select id, name from brands where merged_into = %s", [brand_id])
    return {**b, "edited_label": ROLE_LABEL.get(b.get("edited_role") or "", ""), "categories": [{"id": str(c), "name": cats.get(str(c), "")} for c in b["category_ids"]],
            "sources": sources, "pages": pages, "history": history, "merged_from": merged,
            "rights_note": ("Status zvaničnosti i status prava su odvojeni. Prava zabeležena za jedan izvor ili materijal ne "
                            "pokrivaju automatski sve fotografije tog domena ili brenda. U ovoj fazi prava ne menjaju objavljivanje: "
                            "ograničenja (platforme, upotreba, obim, potpis, rok) proveri pre upotrebe.")}


# ------------------------------------------------------------------ brands: add, correct, merge
class BrandIn(BaseModel):
    name: str | None = None
    aliases: list[str] | None = None
    category_ids: list[str] | None = None
    parent_company: str | None = None
    parent_company_note: str | None = None
    owner_notes: str | None = None


def _norms(name: str, aliases: list[str]) -> list[str]:
    return sorted({bl.norm(name)} | {bl.norm(a) for a in aliases if bl.norm(a)})


@router.post("/brands")
def add_brand(body: BrandIn, user: dict = Depends(require("sources"))):
    name = (body.name or "").strip()
    if not bl.norm(name):
        raise HTTPException(400, "Upiši naziv brenda.")
    if brand_store.resolve(name):
        raise HTTPException(409, "Taj brend već postoji (isti naziv ili drugi zapis istog naziva).")
    aliases = [a.strip() for a in (body.aliases or []) if a.strip() and a.strip() != name]
    try:
        with db.tx() as c:
            row = db.one("""insert into brands(name, norm_name, aliases, alias_norms, category_ids, parent_company, parent_company_note,
                                               owner_notes, created_from, owner_edited, edited_by, edited_role)
                            values (%s,%s,%s,%s,%s::uuid[],%s,%s,%s,%s,true,%s,%s) returning *""",
                         [name, bl.norm(name), aliases, _norms(name, aliases), [_id(x, "category_not_found") for x in body.category_ids or []],
                          body.parent_company or None, body.parent_company_note or "", body.owner_notes or "", _origin(user),
                          str(user["id"]), user["role"]], c)
            db.audit("user", str(user["id"]), "brand.create", "brand", row["id"], {"name": name}, conn=c)
    except Exception as e:
        if "P0001" in repr(getattr(e, "sqlstate", "")) or "already belongs" in str(e):
            raise HTTPException(409, "Neki od naziva već pripada drugom brendu.")
        raise
    return row


@router.patch("/brands/{brand_id}")
def edit_brand(brand_id: str, body: BrandIn, user: dict = Depends(require("sources"))):
    brand_id = _id(brand_id)
    b = db.one("select * from brands where id = %s and status = 'aktivan'", [brand_id])
    if not b:
        raise HTTPException(404, "brand_not_found")
    name = (body.name if body.name is not None else b["name"]).strip()
    if not bl.norm(name):
        raise HTTPException(400, "Upiši naziv brenda.")
    aliases = [a.strip() for a in (body.aliases if body.aliases is not None else b["aliases"]) if a.strip() and a.strip() != name]
    if bl.norm(b["name"]) != bl.norm(name) and b["name"] not in aliases:
        aliases.append(b["name"])   # the old name still finds the brand
    vals = {"name": name, "norm": bl.norm(name) if bl.norm(name) != b["norm_name"] and not db.val(
                "select 1 from brands where norm_name = %s and id <> %s", [bl.norm(name), brand_id]) else b["norm_name"],
            "aliases": aliases, "norms": sorted(set(_norms(name, aliases)) | {b["norm_name"]}),
            "cats": [_id(x, "category_not_found") for x in body.category_ids] if body.category_ids is not None else [str(c) for c in b["category_ids"]],
            "pc": body.parent_company if body.parent_company is not None else b["parent_company"],
            "pcn": body.parent_company_note if body.parent_company_note is not None else b["parent_company_note"],
            "notes": body.owner_notes if body.owner_notes is not None else b["owner_notes"], "id": brand_id}
    try:
        with db.tx() as c:
            row = db.one("""update brands set name = %(name)s, norm_name = %(norm)s, aliases = %(aliases)s, alias_norms = %(norms)s,
                                   category_ids = %(cats)s::uuid[], parent_company = nullif(%(pc)s, ''),
                                   parent_company_note = coalesce(%(pcn)s, ''), owner_notes = coalesce(%(notes)s, ''),
                                   owner_edited = true, edited_by = %(by)s, edited_role = %(role)s
                             where id = %(id)s returning *""", {**vals, "by": str(user["id"]), "role": user["role"]}, c)
            db.audit("user", str(user["id"]), "brand.edit", "brand", brand_id,
                     {"before": {k: b[k] for k in ("name", "aliases", "parent_company")}, "after": {k: row[k] for k in ("name", "aliases", "parent_company")}},
                     conn=c)
    except Exception as e:
        if "already belongs" in str(e):
            raise HTTPException(409, "Neki od naziva već pripada drugom brendu. Ako je to isti brend, spoji ih.")
        raise
    return row


class MergeIn(BaseModel):
    into_id: str


def _plain(row: dict) -> dict:
    """A row as plain JSON (for the audit log: a deleted duplicate is kept there in full)."""
    return json.loads(json.dumps(row, default=str))


DECIDED = ("potvrdjen", "odbijen")


def _merge_plan(src: dict, dst: dict) -> dict:
    """What merging src into dst would do, and every conflict that needs the owner (review 18.12., point 2): two owner
    decisions that disagree (confirmed vs rejected), two different rights records, two different kinds both set by hand.
    Nothing is decided automatically in a conflict; rejected rights never become confirmed."""
    a = {(r["host"], r["path_prefix"]): r for r in db.all("select * from brand_sources where brand_id = %s", [src["id"]])}
    b = {(r["host"], r["path_prefix"]): r for r in db.all("select * from brand_sources where brand_id = %s", [dst["id"]])}
    conflicts = []
    for key in sorted(set(a) & set(b)):
        x, y = a[key], b[key]
        where = x["host"] + (x["path_prefix"] or "")
        if x["trust_status"] in DECIDED and y["trust_status"] in DECIDED and x["trust_status"] != y["trust_status"]:
            conflicts.append(f"{where}: izvor je kod „{src['name']}“ {bl.TRUST_LABEL[x['trust_status']]}, a kod „{dst['name']}“ "
                             f"{bl.TRUST_LABEL[y['trust_status']]}")
        if x["rights_status"] != "nepoznato" and y["rights_status"] != "nepoznato" and \
                (x["rights_status"] != y["rights_status"] or (x["rights"] or {}) != (y["rights"] or {})):
            conflicts.append(f"{where}: različito zabeležena prava ({RIGHTS_LABEL[x['rights_status']]} / {RIGHTS_LABEL[y['rights_status']]})")
        if x["owner_edited"] and y["owner_edited"] and x["kind"] != y["kind"]:
            conflicts.append(f"{where}: ručno postavljena različita vrsta izvora ({bl.KIND_LABEL[x['kind']]} / {bl.KIND_LABEL[y['kind']]})")
    pa = db.all("select * from brand_product_pages where brand_id = %s", [src["id"]])
    pb = {(g["url"], g["product_norm"], g["variant_key"], g["id_key"])
          for g in db.all("select url, product_norm, variant_key, id_key from brand_product_pages where brand_id = %s", [dst["id"]])}
    shared_pages = [g for g in pa if (g["url"], g["product_norm"], g["variant_key"], g["id_key"]) in pb]
    return {"from": src["name"], "into": dst["name"], "sources_moved": len(set(a) - set(b)), "sources_shared": len(set(a) & set(b)),
            "pages_moved": len(pa) - len(shared_pages), "pages_shared": len(shared_pages),
            "checks": db.val("select count(*) from source_checks where brand_id = %s", [src["id"]]) or 0,
            "conflicts": conflicts,
            "note": ("Ništa se ne briše bez traga: nazivi postaju drugi zapisi, izvori, stranice proizvoda i istorija prelaze; "
                     "kod zajedničkog izvora ostaju sve potvrde, odbijanja, prava, ograničenja i napomene, a ceo duplirani zapis "
                     "ostaje u istoriji izmena.")}


def _pair(src: dict, dst: dict) -> tuple[dict, dict]:
    if src["id"] == dst["id"]:
        raise HTTPException(400, "Brend ne može da se spoji sam sa sobom.")
    return src, dst


@router.get("/brands/{brand_id}/merge-preview")
def merge_preview(brand_id: str, into_id: str, user: dict = Depends(require("sources"))):
    src = db.one("select * from brands where id = %s and status = 'aktivan'", [_id(brand_id)])
    dst = db.one("select * from brands where id = %s and status = 'aktivan'", [_id(into_id)])
    if not src or not dst:
        raise HTTPException(404, "brand_not_found")
    return _merge_plan(*_pair(src, dst))


@router.post("/brands/{brand_id}/merge")
def merge(brand_id: str, body: MergeIn, user: dict = Depends(require("sources"))):
    """A wrongly duplicated brand joins the right one (owner only, after the preview): its names become aliases, its
    sources, product pages and history move over; the old profile stays as "spojen" (merged). Where both brands have
    the same source, nothing the owner decided is lost: confirmations, rejections, rights, restrictions, notes and
    counters are kept together, and the duplicate row is written to the audit log in full before it goes. A conflict
    (review 18.12., point 2) stops the whole merge until the owner settles it on the sources themselves."""
    _owner(user)
    src = db.one("select * from brands where id = %s and status = 'aktivan'", [_id(brand_id)])
    dst = db.one("select * from brands where id = %s and status = 'aktivan'", [_id(body.into_id)])
    if not src or not dst:
        raise HTTPException(404, "brand_not_found")
    _pair(src, dst)
    plan = _merge_plan(src, dst)
    if plan["conflicts"]:
        raise HTTPException(409, "Spajanje je zaustavljeno, ništa nije promenjeno. Najpre odluči: " + "; ".join(plan["conflicts"]))
    with db.tx() as c:
        db.exec("update brands set status = 'spojen', merged_into = %s, alias_norms = '{}' where id = %s", [dst["id"], src["id"]], c)
        aliases = sorted(set(dst["aliases"]) | {src["name"]} | set(src["aliases"]))
        db.exec("""update brands set aliases = %s, alias_norms = %s, category_ids = array(select distinct unnest(category_ids || %s::uuid[])),
                          parent_company = coalesce(parent_company, %s),
                          owner_notes = trim(owner_notes || case when %s <> '' then E'\\n' || %s else '' end), owner_edited = true,
                          edited_by = %s, edited_role = %s
                    where id = %s""",
                [aliases, sorted(set(dst["alias_norms"]) | set(src["alias_norms"]) | {src["norm_name"]}), src["category_ids"],
                 src["parent_company"], src["owner_notes"], src["owner_notes"], str(user["id"]), user["role"], dst["id"]], c)
        kept = []
        for s in db.all("select * from brand_sources where brand_id = %s", [src["id"]], c):
            same = db.one("select * from brand_sources where brand_id = %s and host = %s and path_prefix = %s",
                          [dst["id"], s["host"], s["path_prefix"]], c)
            if not same:
                db.exec("update brand_sources set brand_id = %s where id = %s", [dst["id"], s["id"]], c)
                continue
            take_trust = same["trust_status"] not in DECIDED and (s["trust_status"] in DECIDED or
                                                                   bl.TRUST_ORDER[s["trust_status"]] > bl.TRUST_ORDER[same["trust_status"]])
            take_rights = same["rights_status"] == "nepoznato" and s["rights_status"] != "nepoznato"
            ev = dict(same["trust_evidence"] or {})
            if s["trust_evidence"]:
                ev[f"spojeno_iz_{src['norm_name']}"] = s["trust_evidence"]
            db.exec("""update brand_sources set
                         trust_status = case when %(tt)s then %(t)s else trust_status end,
                         trust_method = case when %(tt)s then %(tm)s else trust_method end,
                         trust_by = case when %(tt)s then %(tb)s else trust_by end,
                         trust_at = case when %(tt)s then %(ta)s else trust_at end,
                         trust_evidence = %(ev)s,
                         rights_status = case when %(tr)s then %(rs)s else rights_status end,
                         rights = case when %(tr)s then %(r)s else rights end,
                         rights_by = case when %(tr)s then %(rb)s else rights_by end,
                         rights_at = case when %(tr)s then %(ra)s else rights_at end,
                         kind = case when not owner_edited and %(koe)s then %(k)s else kind end,
                         approved_seller = approved_seller or %(seller)s,
                         owner_notes = trim(owner_notes || case when %(n)s <> '' then E'\\n' || %(n)s else '' end),
                         owner_edited = owner_edited or %(koe)s,
                         discovered_from = array(select distinct unnest(discovered_from || %(df)s::text[])),
                         seen_articles = array(select distinct unnest(seen_articles || %(sa)s::uuid[])),
                         success_count = success_count + %(sc)s, fail_count = fail_count + %(fc)s,
                         relevant_total = relevant_total + %(rt)s,
                         max_width = greatest(max_width, %(mw)s),
                         last_success_at = greatest(last_success_at, %(ls)s), last_checked_at = greatest(last_checked_at, %(lc)s),
                         updated_at = now()
                       where id = %(id)s""",
                    {"tt": take_trust, "t": s["trust_status"], "tm": s["trust_method"], "tb": s["trust_by"], "ta": s["trust_at"],
                     "ev": Jsonb(ev), "tr": take_rights, "rs": s["rights_status"], "r": Jsonb(s["rights"] or {}), "rb": s["rights_by"],
                     "ra": s["rights_at"], "koe": s["owner_edited"], "k": s["kind"], "seller": s["approved_seller"],
                     "n": s["owner_notes"], "df": s["discovered_from"], "sa": s["seen_articles"], "sc": s["success_count"],
                     "fc": s["fail_count"], "rt": s["relevant_total"], "mw": s["max_width"], "ls": s["last_success_at"],
                     "lc": s["last_checked_at"], "id": same["id"]}, c)
            db.exec("update source_checks set brand_source_id = %s where brand_source_id = %s", [same["id"], s["id"]], c)
            db.exec("update brand_product_pages set brand_source_id = %s where brand_source_id = %s", [same["id"], s["id"]], c)
            kept.append(_plain(s))
            db.exec("delete from brand_sources where id = %s", [s["id"]], c)
        # product pages both brands have (same page, product and variant): counters joined, the duplicate kept in the log
        for g in db.all("select * from brand_product_pages where brand_id = %s", [src["id"]], c):
            # the same identity only (review 18.12., 2nd round, point 2): contradicting identifiers stay separate rows
            same = db.one("""select id from brand_product_pages where brand_id = %s and url = %s and product_norm = %s
                                and variant_key = %s and id_key = %s""",
                          [dst["id"], g["url"], g["product_norm"], g["variant_key"], g["id_key"]], c)
            if not same:
                db.exec("update brand_product_pages set brand_id = %s where id = %s", [dst["id"], g["id"]], c)
                continue
            db.exec("""update brand_product_pages set success_count = success_count + %s, fail_count = fail_count + %s,
                              status = case when status = 'uspesna' or %s = 'uspesna' then 'uspesna' else status end,
                              identifiers = %s || identifiers, max_width = greatest(max_width, %s),
                              last_success_at = greatest(last_success_at, %s), last_checked_at = greatest(last_checked_at, %s)
                        where id = %s""",
                    [g["success_count"], g["fail_count"], g["status"], Jsonb(g["identifiers"] or {}), g["max_width"],
                     g["last_success_at"], g["last_checked_at"], same["id"]], c)
            db.exec("update source_checks set product_page_id = %s where product_page_id = %s", [same["id"], g["id"]], c)
            kept.append(_plain(g))
            db.exec("delete from brand_product_pages where id = %s", [g["id"]], c)
        db.exec("update source_checks set brand_id = %s where brand_id = %s", [dst["id"], src["id"]], c)
        db.audit("user", str(user["id"]), "brand.merge", "brand", dst["id"],
                 {"merged": src["name"], "into": dst["name"], "plan": plan, "joined_rows": kept}, conn=c)
    return db.one("select * from brands where id = %s", [dst["id"]])


# ------------------------------------------------------------------ sources
class SourceIn(BaseModel):
    url: str
    kind: str = "zvanicni"
    country: str = ""
    owner_notes: str = ""
    confirm: bool = False


@router.post("/brands/{brand_id}/sources")
def add_source(brand_id: str, body: SourceIn, user: dict = Depends(require("sources"))):
    b = db.one("select * from brands where id = %s and status = 'aktivan'", [_id(brand_id)])
    if not b:
        raise HTTPException(404, "brand_not_found")
    if body.kind not in bl.KIND_LABEL:
        raise HTTPException(400, "Nepoznata vrsta izvora.")
    url = bl.clean_url(body.url if "://" in body.url else "https://" + body.url.strip())
    host = bl.host_of(url)
    if not host:
        raise HTTPException(400, "Upiši ispravnu adresu (npr. https://www.lancome.fr).")
    if body.confirm:
        _owner(user)
    prefix = (bl.press_prefix(url) or bl.section_of(url)) if body.kind in ("press", "media_biblioteka") and \
        (url.rstrip("/").count("/") > 2) else ""
    prefix = "" if prefix == "/" else prefix
    with db.tx() as c:
        row = brand_store.upsert_source(b["id"], host, prefix, kind=body.kind, trust="potvrdjen" if body.confirm else "otkriven",
                                        country=(body.country or bl.country_of(host)).lower()[:2], origins=[_origin(user)], article_id=None,
                                        trust_method="vlasnica" if body.confirm else "",
                                        evidence={"pravilo": "dodala i potvrdila vlasnica"} if body.confirm else None,
                                        like=url, conn=c)
        db.exec("""update brand_sources set owner_edited = true, kind = %s, owner_notes = %s, edited_by = %s, edited_role = %s,
                          trust_by = case when %s then %s::uuid else trust_by end where id = %s""",
                [body.kind, body.owner_notes, str(user["id"]), user["role"], body.confirm, str(user["id"]), row["id"]], c)
        db.audit("user", str(user["id"]), "brand_source.create", "brand_source", row["id"],
                 {"brand": b["name"], "url": row["url"], "confirm": body.confirm}, conn=c)
    return db.one("select * from brand_sources where id = %s", [row["id"]])


class SourceEdit(BaseModel):
    trust_status: str | None = None
    kind: str | None = None
    country: str | None = None
    approved_seller: bool | None = None
    owner_notes: str | None = None
    reason: str = ""


@router.patch("/brand-sources/{source_id}")
def edit_source(source_id: str, body: SourceEdit, user: dict = Depends(require("sources"))):
    source_id = _id(source_id, "source_not_found")
    s = db.one("select * from brand_sources where id = %s", [source_id])
    if not s:
        raise HTTPException(404, "source_not_found")
    if body.trust_status is not None or body.approved_seller is not None:
        _owner(user)   # confirming, rejecting and approving a seller are the owner's alone
    if body.trust_status is not None and body.trust_status not in bl.TRUST_ORDER:
        raise HTTPException(400, "Nepoznat status.")
    if body.kind is not None and body.kind not in bl.KIND_LABEL:
        raise HTTPException(400, "Nepoznata vrsta izvora.")
    with db.tx() as c:
        row = db.one("""update brand_sources set
                          trust_status = coalesce(%(t)s, trust_status),
                          trust_method = case when %(t)s::text is not null then 'vlasnica' else trust_method end,
                          trust_evidence = case when %(t)s::text is not null then %(ev)s else trust_evidence end,
                          trust_by = case when %(t)s::text is not null then %(u)s::uuid else trust_by end,
                          trust_at = case when %(t)s::text is not null then now() else trust_at end,
                          kind = coalesce(%(k)s, kind), country = coalesce(lower(%(c)s), country),
                          approved_seller = coalesce(%(seller)s, approved_seller), owner_notes = coalesce(%(n)s, owner_notes),
                          owner_edited = true, edited_by = %(u)s::uuid, edited_role = %(role)s, updated_at = now()
                        where id = %(id)s returning *""",
                     {"t": body.trust_status, "ev": Jsonb({"pravilo": f"vlasnica: {bl.TRUST_LABEL.get(body.trust_status or '', '')}",
                                                           "napomena": bl.scrub(body.reason)[:300]}),
                      "u": str(user["id"]), "role": user["role"], "k": body.kind, "c": body.country, "seller": body.approved_seller, "n": body.owner_notes,
                      "id": source_id}, c)
        db.audit("user", str(user["id"]), "brand_source.edit", "brand_source", source_id,
                 {"before": {k: s[k] for k in ("trust_status", "kind", "country", "approved_seller")},
                  "after": {k: row[k] for k in ("trust_status", "kind", "country", "approved_seller")}, "reason": bl.scrub(body.reason)[:300],
                  "role": user["role"]}, conn=c)
    return row


class RightsIn(BaseModel):
    rights_status: str
    license_type: str = ""
    evidence_url: str = ""
    evidence_note: str = ""
    credit_required: str = ""
    valid_until: str = ""
    scope: str = ""
    edit_restrictions: str = ""
    platforms: list[str] = []
    uses: list[str] = []


@router.patch("/brand-sources/{source_id}/rights")
def edit_rights(source_id: str, body: RightsIn, user: dict = Depends(require("sources"))):
    """Rights recorded by the owner for THIS source's terms. Never automatic, never inherited by other sources or by
    every photo of the brand; publishing is not changed by it in this phase."""
    _owner(user)
    source_id = _id(source_id, "source_not_found")
    s = db.one("select * from brand_sources where id = %s", [source_id])
    if not s:
        raise HTTPException(404, "source_not_found")
    if body.rights_status not in RIGHTS_LABEL:
        raise HTTPException(400, "Nepoznat status prava.")
    data = body.model_dump()
    problems = bl.rights_problems(body.rights_status, data)
    if problems:
        raise HTTPException(400, "Prava nisu sačuvana: " + "; ".join(problems) + ".")
    # stored safely: the evidence address without tokens, the date in one form (review 18.12., points 4 and 7)
    data["evidence_url"] = bl.clean_url(data["evidence_url"]) if data["evidence_url"].strip() else ""
    day = bl.parse_day(data["valid_until"])
    data["valid_until"] = day.isoformat() if day else ""
    for k in ("license_type", "evidence_note", "credit_required", "scope", "edit_restrictions"):
        data[k] = bl.scrub(data[k].strip())[:500]
    rights = {k: v for k, v in data.items() if k != "rights_status" and v not in ("", [], None)}
    with db.tx() as c:
        row = db.one("""update brand_sources set rights_status = %s, rights = %s, rights_by = %s, rights_at = now(), updated_at = now()
                         where id = %s returning *""", [body.rights_status, Jsonb(rights), str(user["id"]), source_id], c)
        db.audit("user", str(user["id"]), "brand_source.rights", "brand_source", source_id,
                 {"before": {"status": s["rights_status"], "rights": s["rights"]}, "after": {"status": body.rights_status, "rights": rights}},
                 conn=c)
    return row


@router.post("/brand-sources/{source_id}/retry")
def retry(source_id: str, user: dict = Depends(require("sources"))):
    """"Probaj ponovo" (review 18.12., point 3): ends the pauses of THIS source only — its domain pause, its own section
    and pages under its path prefix, never the pauses of another source or section of the same host. Not for a rejected
    source; never a robots.txt rule, and never before a wait the site itself asked for (Retry-After) has passed."""
    source_id = _id(source_id, "source_not_found")
    s = db.one("select * from brand_sources where id = %s", [source_id])
    if not s:
        raise HTTPException(404, "source_not_found")
    if s["trust_status"] == "odbijen":
        raise HTTPException(409, "Izvor je odbijen. Najpre promeni status izvora.")
    siblings = [r["path_prefix"] or "" for r in db.all("select distinct path_prefix from brand_sources where host = %s and id <> %s",
                                                      [s["host"], source_id]) if (r["path_prefix"] or "") != (s["path_prefix"] or "")]
    pauses = {k: r for k, r in _active_pauses().items() if _owns(s, k, siblings)}
    if s["path_prefix"]:   # a section's source does not lift a pause of the whole domain (other sources share it)
        pauses = {k: r for k, r in pauses.items() if r["pause_level"] != "domen"}
    kept = {k: ("robots.txt pravilo sajta" if r["outcome"] == "robots" else "sajt je tražio da se sačeka (Retry-After)")
            for k, r in pauses.items() if r["outcome"] in ("robots", "previse_zahteva")}
    clear = {k: r for k, r in pauses.items() if k not in kept}
    if not clear:
        if kept:
            raise HTTPException(409, "Pauza ne može ručno da se ukloni: " + "; ".join(sorted(set(kept.values()))) + ". Ističe sama.")
        return {"cleared": 0, "kept": []}
    with db.tx() as c:
        for k, r in clear.items():
            db.exec("""insert into source_checks(mode, brand_id, brand_source_id, url, host, level, outcome, note, pause_level, pause_key,
                                                 created_by)
                       values ('produkcija', %s, %s, %s, %s, %s, 'rucno', %s, %s, %s, %s)""",
                    [s["brand_id"], s["id"], s["url"], s["host"], r["pause_level"],
                     f"{ROLE_LABEL.get(user['role'], user['role'])}: probaj ponovo", r["pause_level"], k, str(user["id"])], c)
        db.audit("user", str(user["id"]), "brand_source.retry", "brand_source", source_id,
                 {"cleared": sorted(clear), "kept": kept, "role": user["role"]}, conn=c)
    return {"cleared": len(clear), "kept": [f"{k}: {why}" for k, why in kept.items()]}


# ------------------------------------------------------------------ first fill (owner, point 11)
@router.get("/brands-backfill/preview")
def backfill_preview(all_brands: bool = False, user: dict = Depends(require("sources"))):
    return brand_store.preview(pilot_only=not all_brands)


class BackfillIn(BaseModel):
    all_brands: bool = False


@router.post("/brands-backfill/apply")
def backfill_apply(body: BackfillIn, user: dict = Depends(require("sources"))):
    _owner(user)
    return brand_store.apply(pilot_only=not body.all_brands, user=user)
