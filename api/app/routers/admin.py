"""Knowledge base, sources, budget & costs, analytics, settings, categories, integrations, audit, n8n service API."""
import ipaddress
import uuid
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from .. import db
from ..adapters import canva as canva_ad
from ..adapters.base import EndpointNotAllowed, check_endpoint, integration, missing_secrets, secret, set_status
from ..config import get_settings
from ..security import require, service_auth
from ..services import actions, budget, kb, rss

router = APIRouter(prefix="/api", tags=["admin"])


# ------------------------------------------------------------------ knowledge base
@router.get("/kb")
def kb_list(user: dict = Depends(require("read"))):
    return db.all("""select d.*, v.version_no, length(v.body) chars, c.name_sr category,
                            (select count(*) from kb_chunks k where k.doc_id = d.id) chunks
                       from kb_documents d left join kb_versions v on v.id = d.current_version_id
                       left join categories c on c.id = d.category_id order by d.updated_at desc""")


class KbDoc(BaseModel):
    title: str
    body: str
    kind: str = "guideline"
    category_id: str | None = None
    agent_keys: list[str] = []
    source_url: str | None = None


@router.post("/kb")
def kb_create(body: KbDoc, user: dict = Depends(require("kb"))):
    d = kb.create_document(body.title, body.body, body.kind, body.category_id, body.agent_keys, body.source_url, user["id"])
    db.audit("user", str(user["id"]), "kb.created", "kb", str(d["id"]))
    return d


@router.post("/kb/upload")
async def kb_upload(file: UploadFile = File(...), kind: str = "guideline", user: dict = Depends(require("kb"))):
    raw = await file.read()
    if len(raw) > 2_000_000:
        raise HTTPException(400, "file_too_large")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, "only_text_markdown_supported")
    return kb.create_document(file.filename or "Dokument", text, kind, None, [], None, user["id"])


@router.get("/kb/{doc_id}")
def kb_get(doc_id: str, user: dict = Depends(require("read"))):
    d = db.one("select * from kb_documents where id = %s", [doc_id])
    if not d:
        raise HTTPException(404)
    d["versions"] = db.all("""select v.id, v.version_no, v.change_note, v.created_at, length(v.body) chars, u.name author
                              from kb_versions v left join app_users u on u.id = v.created_by where doc_id = %s order by version_no desc""", [doc_id])
    d["body"] = db.val("select body from kb_versions where id = %s", [d["current_version_id"]])
    return d


@router.get("/kb/{doc_id}/versions/{vid}")
def kb_version(doc_id: str, vid: str, user: dict = Depends(require("read"))):
    return db.one("select * from kb_versions where id = %s and doc_id = %s", [vid, doc_id])


class KbUpdate(BaseModel):
    body: str | None = None
    change_note: str = ""
    title: str | None = None
    active: bool | None = None
    agent_keys: list[str] | None = None
    kind: str | None = None
    category_id: str | None = None


@router.put("/kb/{doc_id}")
def kb_update(doc_id: str, body: KbUpdate, user: dict = Depends(require("kb"))):
    db.exec("""update kb_documents set title = coalesce(%s, title), active = coalesce(%s, active),
               agent_keys = coalesce(%s, agent_keys), kind = coalesce(%s, kind), category_id = coalesce(%s::uuid, category_id) where id = %s""",
            [body.title, body.active, body.agent_keys, body.kind, body.category_id, doc_id])
    if body.body is not None:
        cur = db.val("select v.body from kb_documents d join kb_versions v on v.id = d.current_version_id where d.id = %s", [doc_id])
        if cur != body.body:
            kb.add_version(doc_id, body.body, body.change_note or "Izmena", None, user["id"])
    return {"ok": True}


class KbRestore(BaseModel):
    version_id: str


@router.post("/kb/{doc_id}/restore")
def kb_restore(doc_id: str, body: KbRestore, user: dict = Depends(require("kb"))):
    return kb.restore_version(doc_id, body.version_id, user["id"])


@router.get("/kb-search")
def kb_search(q: str, agent: str = "content_writer", user: dict = Depends(require("read"))):
    return kb.retrieve(agent, q, None, 8)


# ------------------------------------------------------------------ sources
@router.get("/sources")
def sources(user: dict = Depends(require("read"))):
    return db.all("""select s.*, (select count(*) from source_items i where i.source_id = s.id and i.fetched_at > now() - interval '7 days') items_7d
                     from sources s order by trust desc, name""")


class Source(BaseModel):
    name: str
    url: str
    kind: str = "rss"
    language: str = "en"
    region: str = "international"
    category_hint: str | None = None
    trust: int = 3
    enabled: bool = True


@router.post("/sources")
def add_source(body: Source, user: dict = Depends(require("sources"))):
    if not body.url.startswith("https://"):
        raise HTTPException(400, "https_only")
    if urlsplit(body.url).hostname in ("localhost",) or _private_literal(body.url):
        raise HTTPException(400, "private_address_not_allowed")
    r = db.one("""insert into sources(name, url, kind, language, region, category_hint, trust, enabled) values (%s,%s,%s,%s,%s,%s,%s,%s)
                  on conflict (url) do nothing returning id""", list(body.model_dump().values()))
    if not r:
        raise HTTPException(409, "exists")
    return {"id": str(r["id"])}


class SourcePatch(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    trust: int | None = None
    category_hint: str | None = None
    language: str | None = None
    region: str | None = None


@router.patch("/sources/{sid}")
def patch_source(sid: str, body: SourcePatch, user: dict = Depends(require("sources"))):
    db.exec("""update sources set name = coalesce(%s, name), enabled = coalesce(%s, enabled), trust = coalesce(%s, trust),
               category_hint = coalesce(%s, category_hint), language = coalesce(%s, language), region = coalesce(%s, region) where id = %s""",
            [body.name, body.enabled, body.trust, body.category_hint, body.language, body.region, sid])
    return {"ok": True}


@router.delete("/sources/{sid}")
def delete_source(sid: str, user: dict = Depends(require("sources"))):
    db.exec("delete from sources where id = %s", [sid])
    return {"ok": True}


@router.post("/sources/{sid}/test")
def test_source(sid: str, user: dict = Depends(require("sources"))):
    s = db.one("select * from sources where id = %s", [sid]) if _is_uuid(sid) else None
    if not s:
        raise HTTPException(404, "source_not_found")
    return rss.fetch_source(s)


def _is_uuid(v: str) -> bool:
    try:
        uuid.UUID(str(v))
        return True
    except ValueError:
        return False


def _private_literal(url: str) -> bool:
    """IP-literal hosts in the private range are refused at once; names are checked on every fetch."""
    try:
        return not ipaddress.ip_address((urlsplit(url).hostname or "").strip("[]")).is_global
    except ValueError:
        return False


# ------------------------------------------------------------------ budget
@router.get("/budget")
def budget_view(user: dict = Depends(require("read"))):
    st = budget.status()
    by_agent = db.all("""select a.key, a.name_sr, a.monthly_budget_eur, coalesce(sum(c.cost_eur) filter (where not c.is_test),0) spent,
                                count(c.*) filter (where c.is_test) test_calls
                           from agents a left join cost_events c on c.agent_key = a.key and c.created_at >= date_trunc('month', now())
                          group by a.key, a.name_sr, a.monthly_budget_eur, a.number order by a.number""")
    by_provider = db.all("""select provider, model, kind, count(*) calls, coalesce(sum(cost_eur),0) eur, bool_and(is_test) test
                            from cost_events where created_at >= date_trunc('month', now()) group by 1,2,3 order by eur desc""")
    daily = db.all("""select created_at::date as day, coalesce(sum(cost_eur) filter (where not is_test),0) eur, count(*) calls
                      from cost_events where created_at > now() - interval '30 days' group by 1 order by 1""")
    articles = db.all("""select a.id, a.title, coalesce(sum(r.actual_cost_eur),0) eur from articles a
                         join article_versions v on v.article_id = a.id join agent_runs r on r.id = v.run_id
                         where a.created_at >= date_trunc('month', now()) group by a.id, a.title order by eur desc limit 15""")
    return {"status": st, "settings": db.setting("budget"), "by_agent": by_agent, "by_provider": by_provider, "daily": daily,
            "articles": articles, "production": db.setting("production"),
            "prices": db.all("select * from model_prices order by provider, kind, input_per_m_usd")}


@router.put("/budget/settings")
def budget_settings(body: dict, user: dict = Depends(require("budget"))):
    cur = db.setting("budget", {})
    new = {**cur, **{k: v for k, v in body.items() if k in ("monthly_limit_eur", "economy_from_eur", "critical_from_eur", "usd_eur",
                                                          "fixed_monthly", "batch_where_possible")}}
    if not (0 < float(new["economy_from_eur"]) <= float(new["critical_from_eur"]) <= float(new["monthly_limit_eur"])):
        raise HTTPException(400, "thresholds_must_increase")
    db.set_setting("budget", new, user["id"])
    db.audit("user", str(user["id"]), "budget.settings", None, None, new)
    return new


class Price(BaseModel):
    provider: str
    model: str
    kind: str = "text"
    input_per_m_usd: float
    cached_input_per_m_usd: float = 0
    output_per_m_usd: float
    per_image_usd: float | None = None
    tier: str | None = None
    source_url: str | None = None


@router.put("/budget/prices")
def upsert_price(body: Price, user: dict = Depends(require("budget"))):  # prices decide what the 40 EUR limit sees
    db.exec("""insert into model_prices(provider, model, kind, input_per_m_usd, cached_input_per_m_usd, output_per_m_usd, per_image_usd,
               tier, source_url, verified_at) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,current_date)
               on conflict (provider, model) do update set kind = excluded.kind, input_per_m_usd = excluded.input_per_m_usd,
               cached_input_per_m_usd = excluded.cached_input_per_m_usd, output_per_m_usd = excluded.output_per_m_usd,
               per_image_usd = excluded.per_image_usd, tier = excluded.tier, source_url = excluded.source_url, verified_at = current_date""",
            list(body.model_dump().values()))
    db.audit("user", str(user["id"]), "price.updated", "model_price", f"{body.provider}/{body.model}", body.model_dump())
    return {"ok": True}


# ------------------------------------------------------------------ analytics
@router.get("/analytics")
def analytics(days: int = 30, user: dict = Depends(require("read"))):
    series = db.all("""select source, metric, date, sum(value) value, bool_or(is_simulated) simulated from analytics_metrics
                       where date > current_date - %s and dimension = 'total' group by 1,2,3 order by 3""", [days])
    by_cat = db.all("""select dimension_value category, sum(value) value, bool_or(is_simulated) simulated from analytics_metrics
                       where date > current_date - %s and dimension = 'category' group by 1 order by 2 desc nulls last""", [days])
    top_pages = db.all("""select dimension_value page, sum(value) value from analytics_metrics where date > current_date - %s
                          and dimension = 'page' group by 1 order by 2 desc nulls last limit 20""", [days])
    queries = db.all("""select dimension_value query, sum(value) clicks from analytics_metrics where date > current_date - %s
                        and source = 'gsc' and dimension = 'query' group by 1 order by 2 desc nulls last limit 20""", [days])
    published = db.all("""select channel::text, mode, count(*) n from publications where published_at > now() - make_interval(days => %s)
                          group by 1,2""", [days])
    agents = db.all("""select a.key, a.name_sr, count(r.*) runs, count(r.*) filter (where r.status='succeeded') ok,
                              coalesce(sum(r.actual_cost_eur),0) cost from agents a left join agent_runs r on r.agent_id = a.id
                              and r.created_at > now() - make_interval(days => %s) group by a.key, a.name_sr, a.number order by a.number""", [days])
    qc = db.one("""select count(*) total, count(*) filter (where recommendation='pass') pass,
                          count(*) filter (where recommendation='revise') revise from quality_reviews
                   where created_at > now() - make_interval(days => %s)""", [days])
    approvals = db.one("""select count(*) filter (where decision='approved') approved, count(*) filter (where decision='rejected') rejected,
                                 count(*) filter (where decision='revision_requested') revisions from approvals
                          where created_at > now() - make_interval(days => %s)""", [days])
    modes = {r["key"]: r["mode"] for r in db.all("select key, mode::text from integrations where key in ('ga4','gsc','meta')")}
    return {"series": series, "by_category": by_cat, "top_pages": top_pages, "queries": queries, "published": published,
            "agents": agents, "qc": qc, "approvals": approvals, "modes": modes,
            "reports": db.all("select * from reports order by created_at desc limit 10")}


# ------------------------------------------------------------------ settings & categories
SETTING_KEYS_OWNER = {"publishing_paused", "paused_channels", "commercial_agents_allowed", "production",
                      "publish_slots", "qc_max_revisions", "agents_paused", "canva_masters", "canva_limits"}
SETTING_KEYS_ADMIN = {"agents_paused", "qc_max_revisions", "brand", "timezone"}
SETTING_KEYS_OWNER = SETTING_KEYS_OWNER | {"domestic_shops", "photo_edit"}   # owner 2026-12-22: shops for beauty links


@router.get("/settings")
def get_settings_(user: dict = Depends(require("read"))):
    out = {r["key"]: r["value"] for r in db.all("select key, value from settings where key not like 'scheduler_%%' and key not like 'budget_last%%'")}
    from ..services import shops
    out["domestic_shops_in_use"] = shops.domestic_shops()   # owner 2026-12-22: the list Milica gets (hers or the default)
    return out


@router.put("/settings/{key}")
def put_setting(key: str, body: dict, user: dict = Depends(require("settings"))):
    allowed = SETTING_KEYS_OWNER if user["role"] == "owner" else SETTING_KEYS_ADMIN
    if key not in allowed:
        raise HTTPException(403, "setting_not_allowed_for_role")
    db.set_setting(key, body.get("value"), user["id"])
    db.audit("user", str(user["id"]), "setting.updated", "setting", key, {"value": body.get("value")})
    return {"ok": True}


@router.get("/categories")
def categories(user: dict = Depends(require("read"))):
    return db.all("select * from categories order by kind, sort")


class Category(BaseModel):
    kind: str = "category"
    slug: str
    name_sr: str
    name_en: str
    wp_category_id: int | None = None
    description: str = ""
    target_share: float = 0
    active: bool = True
    sort: int = 50


@router.post("/categories")
def add_category(body: Category, user: dict = Depends(require("settings"))):
    r = db.one("""insert into categories(kind, slug, name_sr, name_en, wp_category_id, description, target_share, active, sort)
                  values (%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""", list(body.model_dump().values()))
    return {"id": str(r["id"])}


@router.put("/categories/{cid}")
def update_category(cid: str, body: Category, user: dict = Depends(require("settings"))):
    db.exec("""update categories set kind=%s, slug=%s, name_sr=%s, name_en=%s, wp_category_id=%s, description=%s, target_share=%s,
               active=%s, sort=%s where id = %s""", list(body.model_dump().values()) + [cid])
    return {"ok": True}


# ------------------------------------------------------------------ integrations
@router.get("/integrations")
def integrations(user: dict = Depends(require("integrations_view"))):
    rows = db.all("select key, name, mode::text, config, secret_names, is_publishing, live_authorized_at, status, last_check_at, last_error from integrations order by key")
    for r in rows:
        r["missing_secrets"] = missing_secrets(r["key"])
    return rows


class IntegrationPatch(BaseModel):
    mode: str | None = None
    config: dict | None = None


@router.put("/integrations/{key}")
def put_integration(key: str, body: IntegrationPatch, user: dict = Depends(require("integrations_view"))):
    i = integration(key)
    if body.config is not None:
        if user["role"] not in ("owner", "admin"):
            raise HTTPException(403)
        urls = {k: v for k, v in body.config.items() if k.endswith("url") and k != "site_url"}
        for k, v in urls.items():
            try:
                check_endpoint(str(v))
            except EndpointNotAllowed as e:
                raise HTTPException(400, f"endpoint_not_allowed:{k}: {e}")
        if i["mode"] == "live" and (user["role"] != "owner" or (get_settings().require_owner_2fa and not user["totp_enabled"])):
            # settings of a live integration are the owner's decision (admin cannot change where keys go or what goes live)
            raise HTTPException(403, "owner_with_2fa_required_for_live_settings")
        db.exec("update integrations set config = config || %s, updated_at = now() where key = %s", [Jsonb(body.config), key])
        if i["mode"] == "live":
            # the owner's live authorisation covered the old settings: re-stamp it, and a new address needs a new go-live
            if urls:
                db.exec("update integrations set mode = 'test', live_authorized_by = null, live_authorized_at = null where key = %s", [key])
            else:
                db.exec("update integrations set live_authorized_by = %s, live_authorized_at = now() where key = %s", [user["id"], key])
        db.audit("user", str(user["id"]), "integration.config", "integration", key,
                 {"keys": sorted(body.config), "was_live": i["mode"] == "live", "endpoint_changed": bool(urls)})
    if body.mode is not None:
        if body.mode not in ("disabled", "test", "live"):
            raise HTTPException(400)
        if body.mode == "live":
            # live mode costs money (AI) or publishes (WordPress/Meta): only the Client Owner, with 2FA
            if user["role"] != "owner" or (get_settings().require_owner_2fa and not user["totp_enabled"]):
                raise HTTPException(403, "owner_with_2fa_required_for_live")
            miss = missing_secrets(key)
            if miss:
                raise HTTPException(400, "missing_secrets:" + ",".join(miss))
            db.exec("update integrations set mode = 'live', live_authorized_by = %s, live_authorized_at = now() where key = %s",
                    [user["id"], key])
            from ..services import publishing
            cancelled = publishing.cancel_test_jobs_on_go_live(key, user)
            db.audit("user", str(user["id"]), "integration.mode", "integration", key, {"mode": "live", "test_jobs_cancelled": cancelled})
            return {"ok": True, "test_jobs_cancelled": cancelled}
        else:
            if body.mode != "live" and i["mode"] == "live" and user["role"] not in ("owner", "admin"):
                raise HTTPException(403)
            db.exec("update integrations set mode = %s::integration_mode, live_authorized_by = null, live_authorized_at = null where key = %s",
                    [body.mode, key])
        db.audit("user", str(user["id"]), "integration.mode", "integration", key, {"mode": body.mode})
    return {"ok": True}


@router.post("/integrations/{key}/check")
def check_integration(key: str, user: dict = Depends(require("integrations_view"))):
    import httpx
    miss = missing_secrets(key)
    if miss and key not in ("wp_archive",):
        set_status(key, "missing_credentials", ", ".join(miss))
        return {"ok": False, "missing": miss}
    try:
        if key == "openai":
            r = httpx.get("https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {secret('OPENAI_API_KEY')}"}, timeout=20)
            ok = r.status_code == 200
            models = sorted(m["id"] for m in r.json().get("data", [])) if ok else []
            set_status(key, "connected" if ok else "error", None if ok else r.text[:200])
            return {"ok": ok, "models": models[:200]}
        if key == "wordpress":
            from ..adapters.wordpress import _auth, _base
            r = httpx.get(f"{_base()}/users/me", params={"context": "edit"}, headers=_auth(), timeout=20)
            if r.status_code != 200:
                set_status(key, "error", r.text[:200])
                code = (r.json() if r.headers.get("content-type", "").startswith("application/json") else {}).get("code")
                hint = {"rest_not_logged_in": "WordPress nije prijavio Studio. Proveri da lozinka za aplikaciju postoji "
                                              "na korisniku cliche-studio (wp-admin → Korisnici) i da je Cliché Studio "
                                              "Helper aktivan, pa je ponovo unesi: studio.sh secret WP_APP_PASSWORD.",
                        "incorrect_password": "Pogrešna lozinka aplikacije: napravi novu u wp-admin i ponovo je unesi "
                                              "(studio.sh secret WP_APP_PASSWORD).",
                        "invalid_username": "Nepoznat korisnik: proveri WP_USERNAME (studio.sh secret WP_USERNAME)."}.get(code)
                return {"ok": False, "status": r.status_code, "code": code, "notes": [hint] if hint else [], "error": r.text[:300]}
            from ..adapters.wordpress import readiness
            with httpx.Client(timeout=20, headers=_auth()) as c:
                res = readiness(r.json(), c)
            set_status(key, "connected" if res["ok"] else "error", None if res["ok"] else " ".join(res["notes"])[:200])
            return res
        if key == "meta":
            r = httpx.get(f"https://graph.facebook.com/{integration('meta')['config'].get('graph_version', 'v24.0')}/me",
                          params={"access_token": secret("META_PAGE_TOKEN"), "fields": "id,name"}, timeout=20)
            ok = r.status_code == 200
            set_status(key, "connected" if ok else "error", None if ok else r.text[:200])
            return {"ok": ok, "me": r.json()}
        if key == "tiktok":
            from ..adapters import tiktok
            mode = integration("tiktok")["config"].get("post_mode", "MEDIA_UPLOAD")
            if mode == "DIRECT_POST":
                info = tiktok.creator_info()
                result = {"account": info.get("creator_username"), "privacy_options": info.get("privacy_level_options")}
            else:
                info = tiktok.basic_profile()
                result = {"account": info.get("display_name")}
            set_status(key, "connected")
            return {"ok": True, **result, "post_mode": mode}
        if key == "pixabay":
            r = httpx.get("https://pixabay.com/api/", params={"key": secret("PIXABAY_API_KEY") or "", "q": "fashion", "per_page": 3},
                          timeout=20)
            ok = r.status_code == 200
            set_status(key, "connected" if ok else "error", None if ok else r.text[:200])
            return {"ok": ok, "remaining_this_minute": r.headers.get("X-RateLimit-Remaining")}
        if key == "pexels":
            r = httpx.get("https://api.pexels.com/v1/search", params={"query": "fashion", "per_page": 1},
                          headers={"Authorization": secret("PEXELS_API_KEY") or ""}, timeout=20)
            ok = r.status_code == 200
            set_status(key, "connected" if ok else "error", None if ok else r.text[:200])
            return {"ok": ok, "remaining_this_month": r.headers.get("X-Ratelimit-Remaining")}
        if key == "canva":
            return canva_ad.capabilities()
        if key == "linkbio":
            from ..adapters import linkbio
            return linkbio.check()
        if key == "n8n":
            last = db.one("""select count(*) n, max(started_at) last_at, count(*) filter (where status::text = 'failed') failed
                             from workflow_executions where started_at > now() - interval '24 hours'""")
            ok = last["n"] > 0
            set_status(key, "connected" if ok else "error", None if ok else "no n8n calls in the last 24h")
            return {"ok": ok, "calls_24h": last["n"], "failed_24h": last["failed"], "last_call": last["last_at"]}
        if key in ("ga4", "gsc"):
            from ..adapters import analytics
            return analytics.check(key)
        if key == "wp_archive":
            from ..adapters.wordpress import import_archive
            return import_archive(pages=1)
    except Exception as e:
        set_status(key, "error", str(e)[:200])
        return {"ok": False, "error": str(e)[:300]}
    return {"ok": True, "note": "no live check for this integration"}


@router.get("/integrations/linkbio/links")
def linkbio_links(user: dict = Depends(require("integrations_view"))):
    return db.all("""select b.article_id, b.mode, b.state, b.title, b.url, b.error, b.created_at from bio_links b
                     order by b.created_at desc limit 20""")


@router.post("/integrations/linkbio/retry")
def linkbio_retry(user: dict = Depends(require("integrations_view"))):
    if user["role"] not in ("owner", "admin"):
        raise HTTPException(403)
    from ..adapters import linkbio
    return {"results": linkbio.retry_failed()}


@router.get("/integrations/canva/connect")
def canva_connect(user: dict = Depends(require("integrations_view"))):
    if user["role"] not in ("owner", "admin"):
        raise HTTPException(403)
    if missing_secrets("canva")[:2] and not (secret("CANVA_CLIENT_ID") and secret("CANVA_CLIENT_SECRET")):
        raise HTTPException(400, "missing_secrets:CANVA_CLIENT_ID,CANVA_CLIENT_SECRET")
    return {"url": canva_ad.start_oauth()}


@router.get("/integrations/canva/callback")
def canva_callback(code: str, state: str):
    canva_ad.finish_oauth(code, state)
    return RedirectResponse("/settings?canva=connected")


@router.get("/integrations/tiktok/connect")
def tiktok_connect(user: dict = Depends(require("integrations_view"))):
    from ..adapters import tiktok
    if user["role"] not in ("owner", "admin"):
        raise HTTPException(403)
    if not (secret("TIKTOK_CLIENT_KEY") and secret("TIKTOK_CLIENT_SECRET")):
        raise HTTPException(400, "missing_secrets:TIKTOK_CLIENT_KEY,TIKTOK_CLIENT_SECRET")
    db.audit("user", str(user["id"]), "integration.tiktok_connect", "integration", "tiktok", {})
    return {"url": tiktok.start_oauth()}


@router.get("/integrations/tiktok/callback")
def tiktok_callback(code: str | None = None, state: str = "", error: str | None = None):
    from ..adapters import tiktok
    if error or not code:
        return RedirectResponse("/settings?tiktok=denied")
    tiktok.finish_oauth(code, state)
    return RedirectResponse("/settings?tiktok=connected")


@router.get("/integrations/google/connect")
def google_connect(user: dict = Depends(require("integrations_view"))):
    from ..adapters import google_oauth
    if user["role"] not in ("owner", "admin"):
        raise HTTPException(403)
    if not (secret("GOOGLE_OAUTH_CLIENT_ID") and secret("GOOGLE_OAUTH_CLIENT_SECRET")):
        raise HTTPException(400, "missing_secrets:GOOGLE_OAUTH_CLIENT_ID,GOOGLE_OAUTH_CLIENT_SECRET")
    db.audit("user", str(user["id"]), "integration.google_connect", "integration", "google", {})
    return {"url": google_oauth.start_oauth()}


@router.get("/integrations/google/callback")
def google_callback(code: str | None = None, state: str = "", error: str | None = None):
    from ..adapters import google_oauth
    if error or not code:
        return RedirectResponse("/settings?google=denied")
    google_oauth.finish_oauth(code, state)
    return RedirectResponse("/settings?google=connected")


@router.get("/audit")
def audit(limit: int = 200, user: dict = Depends(require("settings"))):
    return db.all("select * from audit_logs order by id desc limit %s", [min(limit, 1000)])


# ------------------------------------------------------------------ pipeline controls (dashboard)
@router.post("/pipeline/{action}")
def pipeline_action(action: str, user: dict = Depends(require("agents_run"))):
    if action not in actions.ACTIONS:
        raise HTTPException(404)
    if action == "publish_due" and "publish_control" not in user["permissions"]:
        raise HTTPException(403)
    try:
        res = actions.run(action, trigger="manual", user_id=user["id"]) if action in ("trend_scan", "trend_quick", "daily_plan",
                                                                                      "report_daily", "report_weekly", "report_monthly") \
            else actions.run(action)
    except (budget.BudgetBlocked,) as e:
        raise HTTPException(409, str(e))
    db.audit("user", str(user["id"]), "pipeline.action", None, action)
    return res


# ------------------------------------------------------------------ n8n service API (HMAC-signed)
n8n = APIRouter(prefix="/api/n8n", tags=["n8n"])


class Envelope(BaseModel):
    workflow: str
    execution_id: str | None = None
    idempotency_key: str
    payload: dict = {}


@n8n.post("/run/{action}")
def n8n_run(action: str, env: Envelope, svc: dict = Depends(service_auth)):
    if action not in actions.ACTIONS and action != "dispatch":
        raise HTTPException(404)
    ex = db.one("select * from workflow_executions where idempotency_key = %s", [env.idempotency_key])
    if ex:
        return {"duplicate": True, "status": ex["status"], "result": ex["result"]}
    row = db.one("""insert into workflow_executions(workflow, execution_id, idempotency_key, payload) values (%s,%s,%s,%s)
                    on conflict (idempotency_key) do nothing returning id""",
                 [env.workflow, env.execution_id, env.idempotency_key, Jsonb(env.payload)])
    if not row:
        return {"duplicate": True}
    try:
        res = actions.dispatch() if action == "dispatch" else actions.run(action)
        db.exec("update workflow_executions set status = 'succeeded', result = %s, finished_at = now() where id = %s",
                [Jsonb(res), row["id"]])
        return {"ok": True, "result": res}
    except Exception as e:
        db.exec("update workflow_executions set status = 'failed', error = %s, finished_at = now() where id = %s", [str(e)[:1000], row["id"]])
        raise HTTPException(500, str(e)[:300])


class N8nError(BaseModel):
    workflow: str
    execution_id: str | None = None
    node: str | None = None
    message: str


@n8n.post("/error")
def n8n_error(body: N8nError, svc: dict = Depends(service_auth)):
    from ..adapters import notify
    notify.send(f"n8n greška: {body.workflow}", f"{body.node or ''}: {body.message[:500]}", "error", "/settings")
    db.audit("workflow", body.execution_id, "n8n.error", "workflow", body.workflow, body.model_dump())
    return {"ok": True}


@n8n.get("/health")
def n8n_health(svc: dict = Depends(service_auth)):
    return {"ok": True, "time": datetime.now(timezone.utc).isoformat(), "budget": budget.status()["level"]}
