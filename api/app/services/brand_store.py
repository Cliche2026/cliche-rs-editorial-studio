"""The brand library in the database (PR 35): loading what one search needs, recording what it learned, the first fill
from existing Studio data, and the owner's edits. Logic without the database is in services/brand_library."""
from __future__ import annotations

import psycopg
from datetime import datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from .. import db
from . import images
from . import brand_library as bl
from . import product_sources as ps

UNSET = object()


# ------------------------------------------------------------------ brands
def resolve(name_or_norm: str, conn=None) -> dict | None:
    """The active brand that answers to this name (any spelling or alias), following a merge."""
    n = bl.norm(name_or_norm)
    for canon, alts in bl.KNOWN_ALIASES.items():
        if n in {bl.norm(a) for a in alts}:
            n2 = canon
            break
    else:
        n2 = n
    row = db.one("""select * from brands where norm_name = any(%s) or alias_norms && %s
                    order by (status = 'aktivan') desc, created_at limit 1""", [[n, n2], [n, n2]], conn)
    seen = 0
    while row and row["status"] == "spojen" and row["merged_into"] and seen < 5:
        row = db.one("select * from brands where id = %s", [row["merged_into"]], conn)
        seen += 1
    return row


def ensure_brand(name: str, *, category_ids: list[str] | None = None, spellings: list[str] | None = None,
                 created_from: str = "nina", conn=None) -> dict:
    """The brand's row, created when missing. A new spelling of the same brand becomes an alias; the owner's own name
    for the brand is never replaced."""
    row = resolve(name, conn)
    n = bl.norm(name)
    canon_norm = row["norm_name"] if row else next((c for c, alts in bl.KNOWN_ALIASES.items()
                                                    if n in {bl.norm(a) for a in alts}), n)
    spell = [s for s in dict.fromkeys([name] + list(spellings or [])) if s]
    cats = [c for c in (category_ids or []) if c]
    if not row:
        shown = bl.pilot_name(canon_norm) or name
        for s in spell:
            shown = shown if bl.pilot_name(canon_norm) else bl.better_name(shown, s)
        aliases = sorted({s for s in spell if s != shown} | set(bl.KNOWN_ALIASES.get(canon_norm, [])))
        norms = sorted({canon_norm} | {bl.norm(a) for a in aliases})
        return db.one("""insert into brands(name, norm_name, aliases, alias_norms, category_ids, created_from)
                         values (%s,%s,%s,%s,%s::uuid[],%s)
                         on conflict (norm_name) do update set updated_at = now() returning *""",
                      [shown, canon_norm, aliases, norms, cats, created_from], conn)
    changes: dict = {}
    if not row["owner_edited"]:
        shown = row["name"]
        for s in spell:
            if bl.norm(s) == row["norm_name"]:
                shown = bl.better_name(shown, s) if not bl.pilot_name(row["norm_name"]) else shown
        if shown != row["name"]:
            changes["name"] = shown
    new_aliases = sorted(set(row["aliases"]) | {s for s in spell if s != changes.get("name", row["name"])})
    new_norms = sorted(set(row["alias_norms"]) | {bl.norm(s) for s in spell})
    if new_aliases != sorted(row["aliases"]) or new_norms != sorted(row["alias_norms"]):
        changes["aliases"], changes["alias_norms"] = new_aliases, new_norms
    new_cats = sorted({str(c) for c in row["category_ids"]} | set(cats))
    if new_cats != sorted(str(c) for c in row["category_ids"]):
        changes["category_ids"] = new_cats
    if not changes:
        return row
    sets = ", ".join(f"{k} = %s" + ("::uuid[]" if k == "category_ids" else "") for k in changes)
    try:
        return db.one(f"update brands set {sets} where id = %s returning *", list(changes.values()) + [row["id"]], conn)
    except Exception:  # noqa: BLE001 - an alias that belongs to another brand: keep the row as it was
        if conn is not None:
            raise
        return row


# ------------------------------------------------------------------ sources and product pages
def upsert_source(brand_id, host: str, prefix: str, *, kind: str, trust: str, country: str, origins: list[str],
                  article_id: str | None, trust_method: str = "", evidence: dict | None = None, like: str = "", conn=None) -> dict:
    """Add a source or what is new about it. Trust only rises (otkriven -> verovatan, or a recorded automatic
    confirmation); a confirmed or rejected source and anything the owner edited stay exactly as they are."""
    art = [article_id] if article_id else []
    return db.one("""
        insert into brand_sources(brand_id, host, path_prefix, url, kind, country, trust_status, trust_method, trust_evidence,
                                  trust_at, discovered_from, first_article_id, seen_articles)
        values (%(b)s, %(h)s, %(p)s, %(u)s, %(k)s, %(c)s, %(t)s, %(tm)s, %(ev)s, case when %(t)s = 'potvrdjen' then now() end,
                %(o)s, %(a)s, %(arts)s::uuid[])
        on conflict (brand_id, host, path_prefix) do update set
          discovered_from = array(select distinct x from unnest(brand_sources.discovered_from || excluded.discovered_from) x order by 1),
          seen_articles = case when %(a)s::uuid is null or %(a)s::uuid = any(brand_sources.seen_articles) then brand_sources.seen_articles
                               else brand_sources.seen_articles || %(a)s::uuid end,
          trust_status = case when brand_sources.owner_edited or brand_sources.trust_status in ('potvrdjen', 'odbijen')
                                   then brand_sources.trust_status
                              when excluded.trust_status = 'potvrdjen' then 'potvrdjen'
                              when excluded.trust_status = 'verovatan' then 'verovatan'
                              else brand_sources.trust_status end,
          trust_method = case when not brand_sources.owner_edited and brand_sources.trust_status not in ('potvrdjen', 'odbijen')
                                   and excluded.trust_method <> '' then excluded.trust_method else brand_sources.trust_method end,
          -- evidence is kept for a later check (hreflang of a confirmed site): added, never replacing earlier evidence
          trust_evidence = case when not brand_sources.owner_edited and brand_sources.trust_status not in ('potvrdjen', 'odbijen')
                                     and excluded.trust_evidence <> '{}'::jsonb
                                then brand_sources.trust_evidence || excluded.trust_evidence else brand_sources.trust_evidence end,
          trust_at = case when not brand_sources.owner_edited and brand_sources.trust_status not in ('potvrdjen', 'odbijen')
                               and excluded.trust_status = 'potvrdjen' then now() else brand_sources.trust_at end,
          kind = case when brand_sources.owner_edited or brand_sources.kind <> 'nepoznat' then brand_sources.kind else excluded.kind end,
          country = case when brand_sources.country = '' then excluded.country else brand_sources.country end,
          first_article_id = coalesce(brand_sources.first_article_id, excluded.first_article_id),
          updated_at = now()
        returning *""", {"b": brand_id, "h": host, "p": prefix, "u": bl.base_of(host, prefix, like=like), "k": kind, "c": country,
                         "t": trust, "tm": trust_method, "ev": Jsonb(evidence or {}), "o": sorted(set(origins)), "a": article_id,
                         "arts": art}, conn)


def upsert_page(brand_id, source_id, g: dict, *, article_id: str | None, success: bool = False, failed: bool = False,
                relevant: int = 0, when=None, w: int | None = None, h: int | None = None, count: bool = True, conn=None) -> dict:
    """A product page: created as a candidate, marked successful when it gave a relevant usable photo. count=False
    (the first fill) never adds to the counters twice when it runs again.
    Review 18.12. (2nd round), point 2: the same address, name and variant with CONTRADICTING identifiers (two GTINs or
    two MPNs that share no value) is never merged into one row: a compatible existing row is updated, otherwise a new
    row is made with its own id_key. Only identifiers of the same kind are compared (GTIN family with each other, MPN
    with MPN); SKU is a shop's own code and is never compared."""
    ids = g.get("identifiers") or {}
    mine = bl.comparable_ids(ids)
    ik = bl.id_key(ids)
    for r in db.all("""select id_key, identifiers from brand_product_pages
                        where brand_id = %s and url = %s and product_norm = %s and variant_key = %s
                        order by (id_key = '') desc, created_at""",
                    [brand_id, g["url"], g.get("product_norm") or "", g.get("variant_key") or ""], conn):
        # third review: only the SAME identity joins a row (a shared identifier, or none on either side); a GTIN-only
        # and an MPN-only record stay two rows — no conflict is not proof of the same variant
        if bl.same_identity(mine, bl.comparable_ids(r["identifiers"])):
            ik = r["id_key"]
            break
    return db.one("""
        insert into brand_product_pages(brand_id, brand_source_id, url, host, product_name, product_norm, variant, variant_key,
                                        volume, id_key, identifiers, found_via, status, success_count, fail_count, relevant_last,
                                        max_width, max_height, first_article_id, last_checked_at, last_success_at)
        values (%(b)s, %(s)s, %(u)s, %(h)s, %(n)s, %(pn)s, %(v)s, %(vk)s, %(vol)s, %(ik)s, %(ids)s, %(fv)s,
                case when %(ok)s then 'uspesna' when %(bad)s then 'bez_rezultata' else 'kandidat' end,
                case when %(ok)s then 1 else 0 end, case when %(bad)s then 1 else 0 end, %(rel)s, %(w)s, %(hh)s, %(a)s,
                case when %(ok)s or %(bad)s then coalesce(%(when)s, now()) end, case when %(ok)s then coalesce(%(when)s, now()) end)
        on conflict (brand_id, url, product_norm, variant_key, id_key) do update set
          brand_source_id = coalesce(brand_product_pages.brand_source_id, excluded.brand_source_id),
          product_name = case when brand_product_pages.product_name = '' then excluded.product_name else brand_product_pages.product_name end,
          variant = case when brand_product_pages.variant = '' then excluded.variant else brand_product_pages.variant end,
          -- an identifier already known is never replaced by another one (another value = another product row)
          identifiers = excluded.identifiers || brand_product_pages.identifiers,
          status = case when %(ok)s then 'uspesna' when %(bad)s and brand_product_pages.status <> 'uspesna' then 'bez_rezultata'
                        else brand_product_pages.status end,
          success_count = brand_product_pages.success_count + case when %(ok)s and %(cnt)s then 1
                                                                   when %(ok)s and brand_product_pages.success_count = 0 then 1 else 0 end,
          fail_count = brand_product_pages.fail_count + case when %(bad)s and %(cnt)s then 1 else 0 end,
          relevant_last = case when %(ok)s or %(bad)s then excluded.relevant_last else brand_product_pages.relevant_last end,
          max_width = greatest(brand_product_pages.max_width, excluded.max_width),
          max_height = case when coalesce(excluded.max_width, 0) > coalesce(brand_product_pages.max_width, 0)
                            then excluded.max_height else brand_product_pages.max_height end,
          last_checked_at = greatest(brand_product_pages.last_checked_at, excluded.last_checked_at),
          last_success_at = greatest(brand_product_pages.last_success_at, excluded.last_success_at),
          updated_at = now()
        returning *""", {"b": brand_id, "s": source_id, "u": g["url"], "h": g["host"], "n": g.get("product_name") or "",
                         "pn": g.get("product_norm") or "", "v": g.get("variant") or "", "vk": g.get("variant_key") or "",
                         "vol": g.get("volume") or "", "ik": ik, "ids": Jsonb(ids),
                         "fv": g.get("found_via") or "", "ok": success, "bad": failed and not success, "rel": relevant,
                         "w": w, "hh": h, "a": article_id, "when": when, "cnt": count}, conn)


# ------------------------------------------------------------------ one search
def load(v: dict, mode: str = "produkcija") -> bl.SearchMemory:
    """What the library knows about the brands of this text, read once before the search (no network).
    Review 18.12., point 7: when the full read fails, the owner's rejections and the active pauses are read again on
    their own and the search runs with only those (marked "degraded", reported); if even that fails, the error goes up
    and the search does not run without them — a source the owner rejected is never used because the library was down."""
    try:
        return _load(v, mode)
    except Exception as e:  # noqa: BLE001
        why = f"biblioteka brendova nije učitana ({type(e).__name__}): korišćena su samo odbijanja vlasnice i pauze"
        return _load_minimal(v, mode, why)


def active_pause_rows() -> dict[str, dict]:
    """The pause in force for every key, read by the search and the Brendovi screen (fourth review, point 3).
    Several pauses of one key (e.g. two parallel requests that got different Retry-After values) never shorten each
    other: the LONGEST one still running wins. A pause ends early only by an explicit later success or the owner's
    "Probaj ponovo" — and never one the site itself asked for (Retry-After), nor a robots.txt or 429 pause."""
    out = {}
    for r in db.all("""
        with clears as (select pause_key, max(created_at) at from source_checks
                         where mode = 'produkcija' and pause_key is not null and outcome in ('uspeh', 'rucno')
                         group by pause_key)
        select distinct on (s.pause_key) s.pause_key, s.pause_level, s.pause_until, s.outcome, s.note, s.retry_after_s, s.created_at
          from source_checks s left join clears c on c.pause_key = s.pause_key
         where s.mode = 'produkcija' and s.pause_key is not null and s.pause_until > now()
           and (s.retry_after_s is not null or s.outcome in ('previse_zahteva', 'robots')
                or s.created_at > coalesce(c.at, '-infinity'))
         order by s.pause_key, s.pause_until desc"""):
        out[r["pause_key"]] = r
    return out


def _active_pauses() -> dict:
    return {k: {"until": r["pause_until"], "level": r["pause_level"], "outcome": r["outcome"], "note": r["note"]}
            for k, r in active_pause_rows().items()}


def _load_minimal(v: dict, mode: str, why: str) -> bl.SearchMemory:
    rows = db.all("""select s.*, b.norm_name brand_norm from brand_sources s join brands b on b.id = s.brand_id
                      where s.trust_status = 'odbijen'""")
    brands = {r["brand_norm"]: {"norm_name": r["brand_norm"], "alias_norms": []} for r in rows}
    for r in db.all("select norm_name, alias_norms from brands where status = 'aktivan'"):
        if r["norm_name"] in brands:
            brands[r["norm_name"]]["alias_norms"] = r["alias_norms"]
    return bl.SearchMemory(mode, brands=brands, sources=rows, pages=[], pauses=_active_pauses(), web_sources=[],
                           article_id=str(v.get("article_id")) if v.get("article_id") else None, degraded=why)


def _load(v: dict, mode: str) -> bl.SearchMemory:
    names = [b for b in ps.text_brands(v) if b]
    rows = {}
    for n in names:
        r = resolve(n)
        if r:
            rows[r["id"]] = r
    brands = {r["norm_name"]: r for r in rows.values()}
    ids = list(rows)
    norm_of = {r["id"]: r["norm_name"] for r in rows.values()}
    sources = [{**s, "brand_norm": norm_of[s["brand_id"]]} for s in db.all("select * from brand_sources where brand_id = any(%s)", [ids])] if ids else []
    pages = [{**g, "brand_norm": norm_of[g["brand_id"]]} for g in db.all("select * from brand_product_pages where brand_id = any(%s)", [ids])] if ids else []
    # every rejected source of every brand: a text may link a rejected shop of a brand the library resolves differently
    sources += [{**s, "brand_norm": s.pop("bn")} for s in db.all(
        """select s.*, b.norm_name bn from brand_sources s join brands b on b.id = s.brand_id
            where s.trust_status = 'odbijen' and not (s.brand_id = any(%s))""", [ids or []])]
    pauses = _active_pauses()
    web: list[str] = []
    if v.get("article_id"):
        for r in db.all("""select r.output->'_web'->'sources' s from article_versions av join agent_runs r on r.id = av.run_id
                            where av.article_id = %s and r.output ? '_web' order by av.version_no desc""", [v["article_id"]]):
            for u in r["s"] or []:
                if isinstance(u, str) and u not in web:
                    web.append(u)
    return bl.SearchMemory(mode, brands=brands, sources=sources, pages=pages, pauses=pauses, web_sources=web[:200],
                           article_id=str(v.get("article_id")) if v.get("article_id") else None)


def _recent_refusals(host: str, conn) -> list[dict]:
    return db.all("""select url from source_checks where mode = 'produkcija' and host = %s and level = 'stranica'
                       and outcome in ('odbijeno', 'zastita') and created_at > now() - interval '7 days'""", [host], conn)


def _streak(key: str, conn) -> int:
    return 1 + (db.val("""select count(*) from source_checks where mode = 'produkcija' and pause_key = %s and pause_until is not null
                           and created_at > now() - interval '120 days'
                           and created_at > coalesce((select max(created_at) from source_checks where mode = 'produkcija'
                                                       and pause_key = %s and outcome in ('uspeh', 'rucno')), '-infinity')""",
                        [key, key], conn) or 0)


NO_END = datetime(9999, 12, 31, tzinfo=timezone.utc)


def pause_until(pause_s: int | None):
    """When a pause ends. Review 18.12. (2nd round), point 6: a Retry-After longer than a date can hold (or longer than
    bl.FOREVER) is a pause without an end ("dok sajt ne dozvoli", 9999-12-31), never a cap that would try earlier."""
    if not pause_s:
        return None
    if pause_s >= bl.FOREVER:
        return NO_END
    try:
        return datetime.now(timezone.utc) + timedelta(seconds=pause_s)
    except OverflowError:
        return NO_END


def _check_row(conn, memory: bl.SearchMemory, brand_id, source_id, page_id, url: str, level: str, outcome: str, *,
               code=None, retry=None, relevant=0, usable=0, w=None, h=None, note="", pause_level=None, pause_key=None,
               pause_s=None) -> None:
    until = pause_until(pause_s)
    db.exec("""insert into source_checks(mode, brand_id, brand_source_id, product_page_id, article_id, url, host, level, outcome,
                                         http_status, retry_after_s, relevant, usable, max_width, max_height, note, pause_level,
                                         pause_key, pause_until, run_id)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            [memory.mode, brand_id, source_id, page_id, memory.article_id, bl.clean_url(url) or "", bl.host_of(url), level, outcome,
             # any Retry-After at or past FOREVER is kept as FOREVER: the same meaning ("bez roka"), and it always fits the column
             code, min(retry, bl.FOREVER) if retry is not None else None, relevant, usable, w, h, bl.scrub(note)[:300], pause_level if until or outcome in ("uspeh", "rucno") else None,
             pause_key if until or outcome in ("uspeh", "rucno") else None, until, getattr(memory, "run_id", None)], conn)


def record(memory: bl.SearchMemory | None, searches: list, v: dict) -> dict:
    """After a search: every page, sitemap and failed photo becomes a check; production also earns pauses, counts
    successes and failures, remembers product pages that worked and new sources Nina met. A test writes only its own
    rows (mode "test"): no pause, no counter, no new source. Never raises: the library must never stop Nina.

    Everything is written in ONE transaction that first claims the search's run_id in brand_library_runs (primary
    key, fourth review, point 2): a second save of the same search — in parallel or later — waits for the first and
    then writes nothing, also for a search that produced no check at all. The answer is honest:
      saved=True  — written now, or already written before (already_saved, with the counts stored then);
      saved=False — rolled back for certain, nothing of it is in the library;
      saved=None  — unknown (the database could not be asked again after a lost answer): never reported as
                    "nothing written"; saving the same search again later is safe."""
    if memory is None:
        return {}
    last = ""
    # read BEFORE the transaction (it uses its own connection): inside, the save holds exactly one pool connection
    # (fifth review, point 2: a save that needs a second connection while holding one can exhaust a small pool)
    # sixth review: if even this read fails, NO transaction was started — "not saved" is then certain, and it is
    # reported as a result (record() never raises into Nina's step or the photo test)
    try:
        media = ps.media_hosts_for(v)
    except Exception as e:  # noqa: BLE001
        return _settle(memory.run_id, f"biblioteka brendova nije dostupna ({type(e).__name__}: {bl.scrub(str(e))[:160]}); "
                                      "upis nije ni započet")
    for _attempt in (1, 2):
        done = {"checks": 0, "pages": 0, "sources": 0}
        try:
            with db.tx() as c:
                claimed = db.val("""insert into brand_library_runs(run_id, mode, article_id) values (%s, %s, %s)
                                    on conflict (run_id) do nothing returning true""",
                                 [memory.run_id, memory.mode, memory.article_id], c)
                if not claimed:   # already saved by another call: certain, whatever happens to the read below
                    return _already(memory.run_id, c)   # same connection: one pool connection per save, never two
                _record(c, memory, searches, v, done, media=media)
                db.exec("update brand_library_runs set checks = %s, pages = %s, sources = %s where run_id = %s",
                        [done["checks"], done["pages"], done["sources"], memory.run_id], c)
            return {**done, "saved": True}
        except (psycopg.OperationalError, psycopg.errors.SerializationFailure, psycopg.errors.DeadlockDetected) as e:
            last = f"{type(e).__name__}: {bl.scrub(str(e))[:160]}"
            # the answer may have been lost after the commit: ask the database before trying again
            known = _was_saved(memory.run_id)
            if known is True:
                return _already(memory.run_id)    # outside any transaction: one connection
            if known is None:
                return {"checks": 0, "pages": 0, "sources": 0, "saved": None,
                        "error": f"ishod upisa u biblioteku brendova nije poznat ({last}); ponovni upis iste pretrage je "
                                 "bezbedan i ništa ne duplira"}
            continue
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}: {bl.scrub(str(e))[:160]}"
            break
    return _settle(memory.run_id, f"biblioteka brendova nije sačuvala ovu pretragu ({last})")


def _settle(run_id: str, why: str) -> dict:
    """The honest answer after a failed attempt (sixth review): the run row exists only after a commit, so the database
    decides — saved (by this or an earlier call), certainly not saved, or unknown when it can't be asked."""
    known = _was_saved(run_id)
    if known is True:
        return _already(run_id)
    if known is False:
        return {"checks": 0, "pages": 0, "sources": 0, "saved": False, "error": f"{why}; ništa iz nje nije upisano"}
    return {"checks": 0, "pages": 0, "sources": 0, "saved": None,
            "error": f"{why}; ishod upisa nije poznat (baza trenutno ne odgovara), ponovni upis iste pretrage je bezbedan"}


# seventh review: how long the check may wait for another save of the same search that is still running
SAVE_WAIT_S = 10


class _Probe(Exception):
    """Carries the probe's answer out of a transaction that must roll back."""


def _was_saved(run_id: str) -> bool | None:
    """Whether this search's save is committed (True/False), or None when it can't be told.
    A plain read can't see a save that is still running in another call (seventh review), so the check TRIES to
    claim the run_id itself and always rolls back: the primary key makes it wait for a running save until that one
    commits (True) or rolls back (False). Waiting longer than SAVE_WAIT_S, or a database that can't be asked, is None
    (unknown) — never "certainly not saved"."""
    try:
        with db.tx() as c:
            c.execute(f"set local lock_timeout = '{int(SAVE_WAIT_S * 1000)}ms'")
            free = db.val("""insert into brand_library_runs(run_id, mode) values (%s, 'test')
                             on conflict (run_id) do nothing returning true""", [run_id], c)
            raise _Probe(bool(free))     # never kept: the probe's own row is rolled back
    except _Probe as p:
        return not p.args[0]
    except Exception:  # noqa: BLE001 - lock wait over, connection lost, pool empty: unknown
        return None


def _already(run_id: str, conn=None) -> dict:
    """The search IS saved (its run row exists). Its counts are read if possible; if that read fails the answer is
    still "saved", with unknown counts (None) — never "nothing written" (sixth review)."""
    try:
        r = db.one("select checks, pages, sources from brand_library_runs where run_id = %s", [run_id], conn) or {}
    except Exception as e:  # noqa: BLE001
        return {"checks": None, "pages": None, "sources": None, "saved": True, "already_saved": True,
                "error": f"pretraga je sačuvana, ali broj zapisa trenutno nije moguće pročitati ({type(e).__name__})"}
    return {"checks": r.get("checks", 0), "pages": r.get("pages", 0), "sources": r.get("sources", 0),
            "saved": True, "already_saved": True}


def _record(c, memory: bl.SearchMemory, searches: list, v: dict, done: dict, media: set[str] | None = None) -> None:
    prod = memory.mode == "produkcija"
    media = ps.media_hosts_for(v) if media is None else media
    others = ps.text_brands(v)
    article = memory.article_id
    for s in searches:
        s.finish()   # the final state of every page (idempotent)
        brand = s.brand
        if not brand:
            continue
        b = ensure_brand(brand, category_ids=[str(v["category_id"])] if v.get("category_id") else [], conn=c) if prod else resolve(brand, c)
        bid = b["id"] if b else None
        relevant_by_page: dict[str, list] = {}
        for cand in s.usable:
            relevant_by_page.setdefault(cand["page_url"], []).append(cand)
        host_result: dict[str, str] = {}
        for att in s.attempts:
            url = att.get("final_url") or att.get("url") or ""
            if not url or att.get("library_skip") or att.get("kind") in ("medij", "drugi_brend") or att.get("ok") is None:
                continue
            role = att.get("role") or ""
            result = att.get("result") or ""
            level = "mapa" if role.startswith("mapa sajta") else "stranica"
            if att.get("ok"):
                found = relevant_by_page.get(url, [])
                rel = [x for x in found if ps.ProductSearch.relevant(x)]
                outcome = "uspeh" if rel else "bez_rezultata"
                code = retry = None
            else:
                outcome, code, retry = bl.outcome_of(result)
                if outcome == "ogranicenje":
                    continue
                rel, found = [], []
            if outcome == "robots":
                level = "robots"
            host = bl.host_of(url)
            d = bl.describe(url, brand, media, others)
            src = None
            if d and bid and prod:
                src = upsert_source(bid, host, d["prefix"] if d["kind"] == "press" else "", kind=d["kind"], trust=d["trust"],
                                    country=d["country"], origins=["nina"], article_id=article, like=url, conn=c)
                done["sources"] += 1
            elif bid:
                src = db.one("select * from brand_sources where brand_id = %s and host = %s order by length(path_prefix) desc limit 1",
                             [bid, host], c)
            page_id = None
            w = max((x.get("width") or 0 for x in rel), default=None) or None
            h = next((x.get("height") for x in rel if x.get("width") == w), None) if w else None
            if prod and bid and level == "stranica" and (rel or ps._names(url, s.ident) == 2 or att.get("page_kind") == "product"):
                label, vkey, vol = bl.variant_of(s.product)
                g = {"url": bl.clean_url(url), "host": host, "product_name": s.product.get("name") or "",
                     "product_norm": bl.product_norm(brand, s.product.get("name") or ""),
                     "variant": label, "variant_key": vkey, "volume": vol,
                     "identifiers": {k: s.product[k] for k in ps.pm.ID_KEYS if s.product.get(k)}, "found_via": role[:120]}
                if g["url"] and (rel or outcome in ("bez_rezultata", "nije_pronadjeno", "odbijeno", "zastita")):
                    row = upsert_page(bid, src["id"] if src else None, g, article_id=article, success=bool(rel),
                                      failed=not rel, relevant=len(rel), w=w, h=h, conn=c)
                    page_id = row["id"]
                    done["pages"] += 1
            pause_level = pause_key_ = pause_s = None
            if prod and outcome not in ("uspeh", "bez_rezultata"):
                if outcome in ("odbijeno", "zastita") and level == "stranica":
                    refused: dict[str, set[str]] = {}
                    for r in _recent_refusals(host, c) + [{"url": url}]:
                        refused.setdefault(bl.section_of(r["url"]), set()).add(bl.safe_key(r["url"]))
                    pause_level = bl.escalate(refused, bl.section_of(url))
                elif outcome == "previse_zahteva":
                    pause_level = "domen"
                elif outcome == "greska_servera" and retry is not None:
                    pause_level = "domen"    # 503 + Retry-After: the service asked the whole host to wait
                elif outcome in ("greska_servera", "mreza"):
                    recent = db.val("""select count(*) from source_checks where mode = 'produkcija' and host = %s
                                         and outcome in ('greska_servera', 'mreza') and created_at > now() - interval '1 day'""", [host], c) or 0
                    pause_level = "domen" if recent >= 2 else "stranica"
                elif outcome == "robots" and "nije dostupan" in result:
                    pause_level = "domen"
                elif outcome == "nije_pronadjeno" and level == "stranica":
                    pause_level = "stranica"
                if pause_level:
                    who = bl.answering_host(result)
                    target = f"https://{who}/" if pause_level == "domen" and who and who != host else url
                    pause_key_ = bl.pause_key(pause_level, target)
                    pause_s = bl.pause_for(pause_level, outcome, streak=_streak(pause_key_, c), retry_after=retry,
                                           robots_unreadable="nije dostupan" in result)
            elif prod and outcome == "uspeh":
                pause_level, pause_key_ = "stranica", bl.pause_key("stranica", url)
            _check_row(c, memory, bid, src["id"] if src else None, page_id, url, level, outcome, code=code, retry=retry,
                       relevant=len(rel), usable=len(found), w=w, h=h, note=result, pause_level=pause_level,
                       pause_key=pause_key_, pause_s=pause_s)
            done["checks"] += 1
            if src and outcome != "robots":
                host_result[src["id"]] = "uspeh" if outcome == "uspeh" or host_result.get(src["id"]) == "uspeh" else "neuspeh"
            if src and prod and rel:
                db.exec("""update brand_sources set relevant_total = relevant_total + %s,
                              max_width = greatest(max_width, %s), max_height = case when coalesce(%s, 0) > coalesce(max_width, 0)
                              then %s else max_height end where id = %s""", [len(rel), w, w, h, src["id"]], c)
        # photos: a missing or refused photo address is remembered on its own (never its page or domain)
        for r in s.rejected:
            if r.get("stage") != "preuzimanje" or not r.get("image_url"):
                continue
            outcome, code, retry = bl.outcome_of(r.get("reason") or "")
            # fourth review, point 3: a photo address that answered 429, or 503 with Retry-After, pauses the DOMAIN
            # that answered (after a redirect: the target) for the time the site asked
            wait = outcome == "previse_zahteva" or (outcome == "greska_servera" and retry is not None)
            if not wait and (outcome not in ("nije_pronadjeno", "odbijeno", "zastita") or not bl.clean_url(r["image_url"])):
                continue
            if wait:
                who = bl.answering_host(r.get("reason") or "") or bl.host_of(r["image_url"])
                key = bl.pause_key("domen", f"https://{who}/")
                level, pause_s = "domen", bl.pause_for("domen", outcome, streak=_streak(key, c), retry_after=retry)
            else:
                key = bl.pause_key("fotografija", r["image_url"])
                level, pause_s = "fotografija", bl.pause_for("fotografija", outcome, streak=_streak(key, c))
            _check_row(c, memory, bid, None, None, r["image_url"], "fotografija", outcome, code=code, retry=retry,
                       note=r.get("reason") or "", pause_level=level if prod else None, pause_key=key if prod else None,
                       pause_s=pause_s if prod else None)
            done["checks"] += 1
        if prod:
            for sid, res in host_result.items():
                db.exec(f"""update brand_sources set last_checked_at = now(),
                              {'success_count = success_count + 1, last_success_at = now()' if res == 'uspeh' else 'fail_count = fail_count + 1'},
                              updated_at = now() where id = %s""", [sid], c)
    if prod:
        # country versions listed by an owner-confirmed site (hreflang): strong evidence, so "verovatan" with that
        # evidence kept for the owner — never a final confirmation from one link (review 18.12., point 7)
        for o in memory.observed:
            b = resolve(o["brand"], c)
            if not b:
                continue
            host = o["host"]
            upsert_source(b["id"], host, "", kind="regionalni" if bl.country_of(host) else "zvanicni", trust="verovatan",
                          country=bl.country_of(host), origins=["izbor_zemalja"], article_id=article, trust_method="izbor_zemalja",
                          like=o["href"],
                          evidence={"hreflang": {"pravilo": "sajt koji je potvrdila vlasnica ga navodi kao svoju verziju za drugu "
                                                            "zemlju (hreflang); jak dokaz, ali ne konačna potvrda",
                                                 "stranica": o["from_url"], "hreflang": o["hreflang"], "adresa": o["href"]}}, conn=c)
        done["sources"] += _remember_research(c, memory, v)


def _remember_research(c, memory: bl.SearchMemory, v: dict) -> int:
    """Review 18.12., point 5: every production search also keeps the useful addresses of Milica's ALREADY PAID research
    for this text (agent_runs.output._web.sources), classified locally, even those Nina did not need to open: as
    otkriven or verovatan sources and candidate product pages. Nothing is opened, nothing is confirmed, a rejected
    source stays rejected, media and unrelated addresses are dropped. Milica's work is only read."""
    if memory.degraded or not memory.web_sources:
        return 0
    h = bl.harvest(v, [{"_web": {"sources": memory.web_sources}}], media=ps.media_hosts_for(v), category_id=v.get("category_id"))
    n = 0
    ids: dict[str, str] = {}
    for s in h["sources"]:
        if "milicina_pretraga" not in s["from"]:
            continue
        name = h["brands"].get(s["brand"], {}).get("name") or s["brand"]
        if s["brand"] not in ids:
            ids[s["brand"]] = ensure_brand(name, category_ids=[str(v["category_id"])] if v.get("category_id") else [], conn=c)["id"]
        upsert_source(ids[s["brand"]], s["host"], s["prefix"], kind=s["kind"], trust=s["trust"], country=s["country"],
                      origins=["milicina_pretraga"], article_id=memory.article_id, like=s["url"], conn=c)
        n += 1
    for g in h["pages"]:
        if g["found_via"] != "Miličino istraživanje" or g["brand"] not in ids:
            continue
        src = db.one("select id from brand_sources where brand_id = %s and host = %s order by length(path_prefix) desc limit 1",
                     [ids[g["brand"]], g["host"]], c)
        upsert_page(ids[g["brand"]], src["id"] if src else None, g, article_id=memory.article_id, count=False, conn=c)
    return n


# ------------------------------------------------------------------ first fill (owner, point 11)
def _articles(pilot_only: bool) -> list[dict]:
    rows = db.all("""select a.id article_id, a.category_id, v.* from articles a join article_versions v on v.id = a.current_version_id
                      where a.kind = 'article' order by a.created_at""")
    return rows


def _writer_outputs(article_id) -> list[dict]:
    return [r["output"] for r in db.all("""select r.output from article_versions av join agent_runs r on r.id = av.run_id
                                             where av.article_id = %s and r.output is not null order by av.version_no""", [article_id])]


def _assets(article_id) -> list[dict]:
    return db.all("""select a.origin, a.third_party, a.source_page_url, a.alt_text, a.caption, a.active, a.width, a.height,
                            a.created_at,
                            exists(select 1 from approvals p where p.article_id = a.article_id and p.valid
                                    and p.decision = 'approved' and p.content_type = 'article') approved
                       from visual_assets a where a.article_id = %s and a.social_post_id is null""", [article_id])


def gather(pilot_only: bool = True) -> dict:
    """Every article's harvest, merged by brand (aliases resolved). Reads only the database."""
    pilot = {bl.norm(p) for p in bl.PILOT}
    known = {bl.norm(a): c for c, alts in bl.KNOWN_ALIASES.items() for a in alts}

    def canon(n: str) -> str:
        r = resolve(n)
        return r["norm_name"] if r else known.get(n, n)
    merged = {"brands": {}, "sources": {}, "pages": {}, "stats": {"articles": 0, "milica_urls": 0, "milica_unique": 0,
                                                                    "milica_media": 0, "milica_kept": 0, "milica_product_pages": 0}}
    for a in _articles(pilot_only):
        h = bl.harvest(a, _writer_outputs(a["article_id"]), _assets(a["article_id"]), category_id=a.get("category_id"))
        merged["stats"]["articles"] += 1
        included = {n for n in h["brands"] if not pilot_only or canon(n) in pilot}
        if included:
            # review 18.12., point 8: Milica's addresses count only for texts about the brands being filled, and only the
            # ones kept for those brands (a pilot preview never adds up addresses of unrelated texts)
            for k in ("milica_urls", "milica_unique", "milica_media"):
                merged["stats"][k] += h["stats"][k]
            merged["stats"]["milica_kept"] += len(set().union(*[h["stats"]["kept_by_brand"].get(n, set()) for n in included]))
            merged["stats"]["milica_product_pages"] += len(set().union(*[h["stats"]["pages_by_brand"].get(n, set()) for n in included]))
            merged["stats"]["articles_with_brands"] = merged["stats"].get("articles_with_brands", 0) + 1
        for n, b in h["brands"].items():
            cn = canon(n)
            if pilot_only and cn not in pilot:
                continue
            m = merged["brands"].setdefault(cn, {"name": b["name"], "spellings": set(), "categories": set(), "articles": set()})
            m["name"] = bl.better_name(m["name"], b["name"])
            m["spellings"] |= set(b["spellings"])
            m["categories"] |= set(b["categories"])
            m["articles"].add(str(a["article_id"]))
        for s in h["sources"]:
            cn = canon(s["brand"])
            if cn not in merged["brands"]:
                continue
            key = (cn, s["host"], s["prefix"])
            m = merged["sources"].setdefault(key, {**s, "brand": cn, "from": set(), "articles": set()})
            if bl.TRUST_ORDER[s["trust"]] > bl.TRUST_ORDER[m["trust"]]:
                m["trust"], m["kind"] = s["trust"], s["kind"]
            m["from"] |= set(s["from"])
            m["articles"].add(str(a["article_id"]))
        for g in h["pages"]:
            cn = canon(g["brand"])
            if cn not in merged["brands"]:
                continue
            key = (cn, g["url"], g["product_norm"], g["variant_key"], g.get("id_key", ""))
            m = merged["pages"].setdefault(key, {**g, "brand": cn, "article": str(a["article_id"])})
            for k in ("success", "chosen", "approved"):
                m[k] = m[k] or g[k]
            if g.get("when") and (not m.get("when") or g["when"] > m["when"]):
                m["when"] = g["when"]
            if (g.get("w") or 0) > (m.get("w") or 0):
                m["w"], m["h"] = g["w"], g["h"]
    return merged


def preview(pilot_only: bool = True) -> dict:
    """What the first fill WOULD write (nothing is written). Counts the owner asked for (point 11)."""
    m = gather(pilot_only)
    srcs = list(m["sources"].values())
    pages = list(m["pages"].values())
    existing = {r["norm_name"] for r in db.all("select norm_name from brands")}
    per_brand = []
    for n, b in sorted(m["brands"].items(), key=lambda x: x[1]["name"].lower()):
        mine = [s for s in srcs if s["brand"] == n]
        per_brand.append({"brand": bl.pilot_name(n) or b["name"], "new": n not in existing, "articles": len(b["articles"]),
                          "spellings": sorted(b["spellings"]), "domains": len({s["host"] for s in mine}),
                          "regional": sum(1 for s in mine if s["country"]), "press": sum(1 for s in mine if s["kind"] == "press"),
                          "from_milica": sum(1 for s in mine if "milicina_pretraga" in s["from"]),
                          "product_pages": sum(1 for g in pages if g["brand"] == n),
                          "successful_pages": sum(1 for g in pages if g["brand"] == n and g["success"]),
                          "sources": [{"url": s["url"], "kind": bl.KIND_LABEL[s["kind"]], "trust": bl.TRUST_LABEL[s["trust"]],
                                       "country": s["country"], "from": [bl.FROM_LABEL.get(f, f) for f in sorted(s["from"])]}
                                      for s in sorted(mine, key=lambda s: (-bl.TRUST_ORDER[s["trust"]], s["host"]))]})
    st = m["stats"]
    return {"pilot_only": pilot_only, "pilot": bl.PILOT, "articles": st["articles"],
            "articles_with_brands": st.get("articles_with_brands", 0), "brands": len(m["brands"]),
            "domains": len({s["host"] for s in srcs}), "sources": len(srcs),
            "milica_urls": st["milica_urls"], "milica_unique": st["milica_unique"], "milica_media": st["milica_media"],
            "milica_kept": st["milica_kept"], "milica_product_pages": st["milica_product_pages"],
            "regional": sum(1 for s in srcs if s["country"]), "press": sum(1 for s in srcs if s["kind"] == "press"),
            "product_pages": len(pages), "successful_pages": sum(1 for g in pages if g["success"]),
            "approved_pages": sum(1 for g in pages if g["approved"]), "per_brand": per_brand,
            "note": "Pregled: ništa nije upisano. Nijedna adresa nije otvorena i nijedan AI poziv nije napravljen."}


def apply(pilot_only: bool = True, user: dict | None = None) -> dict:
    """The first fill. Safe to run again: nothing is written twice and every confirmation, rejection or edit of the owner
    stays as it is. One transaction: all or nothing."""
    m = gather(pilot_only)
    out = {"brands": 0, "sources": 0, "pages": 0}
    with db.tx() as c:
        ids = {}
        for n, b in m["brands"].items():
            row = ensure_brand(bl.pilot_name(n) or b["name"], category_ids=sorted(b["categories"]), spellings=sorted(b["spellings"]),
                               created_from="pocetno_punjenje", conn=c)
            ids[n] = row["id"]
            out["brands"] += 1
        src_ids = {}
        for (n, host, prefix), s in m["sources"].items():
            for art in sorted(s["articles"]) or [None]:
                row = upsert_source(ids[n], host, prefix, kind=s["kind"], trust=s["trust"], country=s["country"],
                                    origins=sorted(s["from"]), article_id=art, like=s["url"], conn=c)
            src_ids[(n, host)] = src_ids.get((n, host)) or row["id"]
            out["sources"] += 1
        for (n, _url, _pn, _vk, _ik), g in m["pages"].items():
            upsert_page(ids[n], src_ids.get((n, g["host"])), g, article_id=g.get("article"), success=g["success"],
                        when=g.get("when"), w=g.get("w"), h=g.get("h"), count=False, conn=c)
            out["pages"] += 1
        db.audit("user" if user else "system", str(user["id"]) if user else None, "brand_library.backfill", "brands", None,
                 {**out, "pilot_only": pilot_only}, conn=c)
    return out
