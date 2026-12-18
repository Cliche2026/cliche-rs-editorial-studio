"""Vizuali → Brendovi (PR 35): the brand library — brands, their sources, product pages, history, the owner's
confirmations and rights records, and the first fill from existing Studio data.

Permissions: everyone signed in reads; adding and correcting brands and sources needs "sources" (owner, admin,
editor); confirming or rejecting a source, approving a seller, recording rights, merging brands and starting the
first fill are the OWNER's alone. Every change is written to the audit log."""
from __future__ import annotations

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
PLATFORMS = ("portal", "instagram", "facebook", "tiktok", "video")
USES = ("urednicka", "organska", "placena")


def _owner(user: dict) -> None:
    if user["role"] != "owner":
        raise HTTPException(403, "Ovo potvrđuje samo vlasnica.")


def _active_pauses() -> dict[str, dict]:
    out = {}
    for r in db.all("""select distinct on (pause_key) pause_key, pause_level, pause_until, outcome, note, created_at
                         from source_checks where mode = 'produkcija' and pause_key is not null
                          and created_at > now() - interval '100 days' order by pause_key, created_at desc"""):
        if r["pause_until"] and r["pause_until"] > datetime.now(timezone.utc):
            out[r["pause_key"]] = r
    return out


def _source_view(s: dict, pauses: dict) -> dict:
    p = pauses.get(s["host"]) or (pauses.get(s["host"] + s["path_prefix"]) if s["path_prefix"] else None)
    pages = [r for k, r in pauses.items() if "://" in k and bl.host_of(k) == s["host"] and r["pause_level"] in ("stranica", "fotografija")
             and (not s["path_prefix"] or ("/" + k.split("://", 1)[1].split("/", 1)[-1]).startswith(s["path_prefix"]))]
    return {**s, "kind_label": bl.KIND_LABEL.get(s["kind"], s["kind"]), "trust_label": bl.TRUST_LABEL.get(s["trust_status"], ""),
            "rights_label": RIGHTS_LABEL.get(s["rights_status"], ""), "from_labels": [bl.FROM_LABEL.get(f, f) for f in s["discovered_from"]],
            "seen_count": len(s.get("seen_articles") or []),
            "availability": "privremeno nedostupan" if p else "aktivan",
            "pause": {"until": p["pause_until"], "level": p["pause_level"], "reason": p["note"] or p["outcome"],
                      "outcome": p["outcome"]} if p else None,
            "paused_pages": len(pages)}


def _cats() -> dict[str, str]:
    return {str(r["id"]): r["name_sr"] for r in db.all("select id, name_sr from categories")}


# ------------------------------------------------------------------ list and profile
@router.get("/brands")
def brands(q: str = "", category: str = "", status: str = "", user: dict = Depends(require("read"))):
    pauses = _active_pauses()
    cats = _cats()
    rows = db.all("""select * from brands where status = 'aktivan'
                       and (%(q)s = '' or name ilike '%%' || %(q)s || '%%' or norm_name like '%%' || %(n)s || '%%'
                            or exists (select 1 from unnest(alias_norms) a where a like '%%' || %(n)s || '%%'))
                       and (%(cat)s = '' or %(cat)s::uuid = any(category_ids))
                     order by lower(name)""", {"q": q.strip(), "n": bl.norm(q), "cat": category})
    srcs = db.all("select * from brand_sources where brand_id = any(%s)", [[r["id"] for r in rows]]) if rows else []
    out = []
    for b in rows:
        mine = [_source_view(s, pauses) for s in srcs if s["brand_id"] == b["id"]]
        item = {"id": b["id"], "name": b["name"], "aliases": b["aliases"], "parent_company": b["parent_company"],
                "categories": [cats.get(str(c), "") for c in b["category_ids"]],
                "sources": len(mine), "confirmed": sum(1 for s in mine if s["trust_status"] == "potvrdjen"),
                "pending": sum(1 for s in mine if s["trust_status"] in ("otkriven", "verovatan")),
                "rejected": sum(1 for s in mine if s["trust_status"] == "odbijen"),
                "active": sum(1 for s in mine if s["availability"] == "aktivan" and s["trust_status"] != "odbijen"),
                "paused": sum(1 for s in mine if s["availability"] != "aktivan"),
                "last_success_at": max((s["last_success_at"] for s in mine if s["last_success_at"]), default=None),
                "rights": ("zabeležena za deo izvora" if any(s["rights_status"] == "potvrdjeno" for s in mine)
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
    return [_source_view(r, pauses) for r in rows]


@router.get("/brands/{brand_id}")
def brand(brand_id: str, user: dict = Depends(require("read"))):
    b = db.one("select * from brands where id = %s", [brand_id])
    if not b:
        raise HTTPException(404, "brand_not_found")
    pauses = _active_pauses()
    cats = _cats()
    sources = [_source_view(s, pauses) for s in db.all("""select * from brand_sources where brand_id = %s
                                                            order by case trust_status when 'potvrdjen' then 0 when 'verovatan' then 1
                                                            when 'otkriven' then 2 else 3 end, kind, host""", [brand_id])]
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
    return {**b, "categories": [{"id": str(c), "name": cats.get(str(c), "")} for c in b["category_ids"]],
            "sources": sources, "pages": pages, "history": history, "merged_from": merged,
            "rights_note": ("Status zvaničnosti i status prava su odvojeni. Prava zabeležena za jedan izvor ili materijal ne "
                            "pokrivaju automatski sve fotografije tog domena ili brenda.")}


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
                                               owner_notes, created_from, owner_edited)
                            values (%s,%s,%s,%s,%s::uuid[],%s,%s,%s,'vlasnica',true) returning *""",
                         [name, bl.norm(name), aliases, _norms(name, aliases), body.category_ids or [], body.parent_company or None,
                          body.parent_company_note or "", body.owner_notes or ""], c)
            db.audit("user", str(user["id"]), "brand.create", "brand", row["id"], {"name": name}, conn=c)
    except Exception as e:
        if "P0001" in repr(getattr(e, "sqlstate", "")) or "already belongs" in str(e):
            raise HTTPException(409, "Neki od naziva već pripada drugom brendu.")
        raise
    return row


@router.patch("/brands/{brand_id}")
def edit_brand(brand_id: str, body: BrandIn, user: dict = Depends(require("sources"))):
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
            "cats": body.category_ids if body.category_ids is not None else [str(c) for c in b["category_ids"]],
            "pc": body.parent_company if body.parent_company is not None else b["parent_company"],
            "pcn": body.parent_company_note if body.parent_company_note is not None else b["parent_company_note"],
            "notes": body.owner_notes if body.owner_notes is not None else b["owner_notes"], "id": brand_id}
    try:
        with db.tx() as c:
            row = db.one("""update brands set name = %(name)s, norm_name = %(norm)s, aliases = %(aliases)s, alias_norms = %(norms)s,
                                   category_ids = %(cats)s::uuid[], parent_company = nullif(%(pc)s, ''),
                                   parent_company_note = coalesce(%(pcn)s, ''), owner_notes = coalesce(%(notes)s, ''),
                                   owner_edited = true
                             where id = %(id)s returning *""", vals, c)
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


@router.post("/brands/{brand_id}/merge")
def merge(brand_id: str, body: MergeIn, user: dict = Depends(require("sources"))):
    """A wrongly duplicated brand joins the right one (owner only): its names become aliases, its sources, product pages
    and history move over; the old profile stays as "spojen" (merged), nothing is deleted. A source both have keeps the
    target's confirmation and rights."""
    _owner(user)
    if brand_id == body.into_id:
        raise HTTPException(400, "Brend ne može da se spoji sam sa sobom.")
    src = db.one("select * from brands where id = %s and status = 'aktivan'", [brand_id])
    dst = db.one("select * from brands where id = %s and status = 'aktivan'", [body.into_id])
    if not src or not dst:
        raise HTTPException(404, "brand_not_found")
    with db.tx() as c:
        db.exec("update brands set status = 'spojen', merged_into = %s, alias_norms = '{}' where id = %s", [dst["id"], src["id"]], c)
        aliases = sorted(set(dst["aliases"]) | {src["name"]} | set(src["aliases"]))
        db.exec("""update brands set aliases = %s, alias_norms = %s, category_ids = array(select distinct unnest(category_ids || %s::uuid[])),
                          owner_notes = trim(owner_notes || case when %s <> '' then E'\\n' || %s else '' end), owner_edited = true
                    where id = %s""",
                [aliases, sorted(set(dst["alias_norms"]) | set(src["alias_norms"]) | {src["norm_name"]}), src["category_ids"],
                 src["owner_notes"], src["owner_notes"], dst["id"]], c)
        for s in db.all("select * from brand_sources where brand_id = %s", [src["id"]], c):
            same = db.one("select id from brand_sources where brand_id = %s and host = %s and path_prefix = %s",
                          [dst["id"], s["host"], s["path_prefix"]], c)
            if same:
                db.exec("""update brand_sources set discovered_from = array(select distinct unnest(discovered_from || %s::text[])),
                                  seen_articles = array(select distinct unnest(seen_articles || %s::uuid[])),
                                  success_count = success_count + %s, fail_count = fail_count + %s,
                                  last_success_at = greatest(last_success_at, %s) where id = %s""",
                        [s["discovered_from"], s["seen_articles"], s["success_count"], s["fail_count"], s["last_success_at"], same["id"]], c)
                db.exec("update source_checks set brand_source_id = %s where brand_source_id = %s", [same["id"], s["id"]], c)
                db.exec("update brand_product_pages set brand_source_id = %s where brand_source_id = %s", [same["id"], s["id"]], c)
                db.exec("delete from brand_sources where id = %s", [s["id"]], c)
            else:
                db.exec("update brand_sources set brand_id = %s where id = %s", [dst["id"], s["id"]], c)
        db.exec("""update brand_product_pages p set brand_id = %s where p.brand_id = %s
                     and not exists (select 1 from brand_product_pages q where q.brand_id = %s and q.url = p.url)""",
                [dst["id"], src["id"], dst["id"]], c)
        db.exec("update source_checks set brand_id = %s where brand_id = %s", [dst["id"], src["id"]], c)
        db.audit("user", str(user["id"]), "brand.merge", "brand", dst["id"], {"merged": src["name"], "into": dst["name"]}, conn=c)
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
    b = db.one("select * from brands where id = %s and status = 'aktivan'", [brand_id])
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
    with db.tx() as c:
        row = brand_store.upsert_source(b["id"], host, prefix, kind=body.kind, trust="potvrdjen" if body.confirm else "otkriven",
                                        country=(body.country or bl.country_of(host)).lower()[:2], origins=["vlasnica"], article_id=None,
                                        trust_method="vlasnica" if body.confirm else "",
                                        evidence={"pravilo": "dodala i potvrdila vlasnica"} if body.confirm else None,
                                        like=url, conn=c)
        db.exec("""update brand_sources set owner_edited = true, kind = %s, owner_notes = %s,
                          trust_by = case when %s then %s::uuid else trust_by end where id = %s""",
                [body.kind, body.owner_notes, body.confirm, str(user["id"]), row["id"]], c)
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
                          owner_edited = true, updated_at = now()
                        where id = %(id)s returning *""",
                     {"t": body.trust_status, "ev": Jsonb({"pravilo": f"vlasnica: {bl.TRUST_LABEL.get(body.trust_status or '', '')}",
                                                           "napomena": body.reason[:300]}),
                      "u": str(user["id"]), "k": body.kind, "c": body.country, "seller": body.approved_seller, "n": body.owner_notes,
                      "id": source_id}, c)
        db.audit("user", str(user["id"]), "brand_source.edit", "brand_source", source_id,
                 {"before": {k: s[k] for k in ("trust_status", "kind", "country", "approved_seller")},
                  "after": {k: row[k] for k in ("trust_status", "kind", "country", "approved_seller")}, "reason": body.reason[:300]}, conn=c)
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
    s = db.one("select * from brand_sources where id = %s", [source_id])
    if not s:
        raise HTTPException(404, "source_not_found")
    if body.rights_status not in RIGHTS_LABEL:
        raise HTTPException(400, "Nepoznat status prava.")
    if body.rights_status == "potvrdjeno" and not (body.license_type.strip() and (body.evidence_url.strip() or body.evidence_note.strip())):
        raise HTTPException(400, "Za potvrđena prava upiši vrstu dozvole i dokaz (adresu ili napomenu).")
    bad = [p for p in body.platforms if p not in PLATFORMS] + [u for u in body.uses if u not in USES]
    if bad:
        raise HTTPException(400, f"Nepoznato: {', '.join(bad)}")
    rights = {k: v for k, v in body.model_dump().items() if k != "rights_status" and v not in ("", [], None)}
    with db.tx() as c:
        row = db.one("""update brand_sources set rights_status = %s, rights = %s, rights_by = %s, rights_at = now(), updated_at = now()
                         where id = %s returning *""", [body.rights_status, Jsonb(rights), str(user["id"]), source_id], c)
        db.audit("user", str(user["id"]), "brand_source.rights", "brand_source", source_id,
                 {"before": {"status": s["rights_status"], "rights": s["rights"]}, "after": {"status": body.rights_status, "rights": rights}},
                 conn=c)
    return row


@router.post("/brand-sources/{source_id}/retry")
def retry(source_id: str, user: dict = Depends(require("sources"))):
    """"Probaj ponovo": ends this source's pauses (domain, section and its pages) so Nina may try it in the next search.
    Not for a rejected source, and never past robots.txt: a robots.txt rule is checked live on every request anyway."""
    s = db.one("select * from brand_sources where id = %s", [source_id])
    if not s:
        raise HTTPException(404, "source_not_found")
    if s["trust_status"] == "odbijen":
        raise HTTPException(409, "Izvor je odbijen. Najpre promeni status izvora.")
    pauses = {k: r for k, r in _active_pauses().items()
              if k == s["host"] or k.startswith(s["host"] + "/") or ("://" in k and bl.host_of(k) == s["host"])}
    if not pauses:
        return {"cleared": 0}
    if any(r["outcome"] == "robots" for r in pauses.values()):
        raise HTTPException(409, "Pauzu zbog robots.txt pravila sajta nije moguće ručno ukloniti; proverava se automatski.")
    with db.tx() as c:
        for k, r in pauses.items():
            db.exec("""insert into source_checks(mode, brand_id, brand_source_id, url, host, level, outcome, note, pause_level, pause_key,
                                                 created_by)
                       values ('produkcija', %s, %s, %s, %s, %s, 'rucno', 'vlasnica: probaj ponovo', %s, %s, %s)""",
                    [s["brand_id"], s["id"], s["url"], s["host"], r["pause_level"], r["pause_level"], k, str(user["id"])], c)
        db.audit("user", str(user["id"]), "brand_source.retry", "brand_source", source_id, {"cleared": sorted(pauses)}, conn=c)
    return {"cleared": len(pauses)}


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
