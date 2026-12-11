"""Read-only analytics: GA4 Data API, Search Console, Meta Insights, plus internal Studio metrics.
Without credentials each source writes clearly flagged simulated rows (is_simulated = true), which the dashboard
labels "SIMULACIJA"; a missing value is stored as NULL and shown as unavailable, never as zero."""
import base64
import hashlib
import json
import time
from urllib.parse import quote
from datetime import date, timedelta

import httpx
import jwt

from .. import db
from .base import integration, is_live, secret, set_status

TOKEN_URL = "https://oauth2.googleapis.com/token"


def service_account() -> dict:
    """The key is stored on the server as base64 (one line, written by `studio.sh google-key`) or as raw JSON."""
    raw = (secret("GOOGLE_SERVICE_ACCOUNT_JSON") or "").strip()
    if raw and not raw.startswith("{"):
        raw = base64.b64decode(raw).decode()
    return json.loads(raw or "{}")


def _google_token(scope: str) -> str:
    """Service account if one is stored, otherwise the owner's Google sign-in (read-only scopes)."""
    from . import google_oauth
    if not secret("GOOGLE_SERVICE_ACCOUNT_JSON") and google_oauth.configured():
        return google_oauth.access_token()
    sa = service_account()
    now = int(time.time())
    assertion = jwt.encode({"iss": sa["client_email"], "scope": scope, "aud": TOKEN_URL, "iat": now, "exp": now + 3600},
                           sa["private_key"], algorithm="RS256")
    r = httpx.post(TOKEN_URL, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def _store(source: str, metric: str, day: date, value, dim: str = "total", dim_val: str = "", simulated: bool = False) -> None:
    db.exec("""insert into analytics_metrics(source, metric, dimension, dimension_value, date, value, is_simulated)
               values (%s,%s,%s,%s,%s,%s,%s)
               on conflict (source, metric, dimension, dimension_value, date, is_simulated)
               do update set value = excluded.value, fetched_at = now()""", [source, metric, dim, dim_val, day, value, simulated])


def _sim(seed: str, lo: int, hi: int) -> int:
    return lo + int(hashlib.md5(seed.encode()).hexdigest(), 16) % (hi - lo)


def collect_ga4(day: date) -> dict:
    if not is_live("ga4"):
        for m, lo, hi in [("sessions", 3500, 6500), ("users", 2800, 5200), ("pageviews", 6000, 11000),
                          ("avg_engagement_sec", 40, 95)]:
            _store("ga4", m, day, _sim(f"ga4{m}{day}", lo, hi), simulated=True)
        for cat in ["Moda", "Lepota", "Lifestyle", "Horoskop", "Zabava", "Man's World", "Zdravlje"]:
            _store("ga4", "pageviews", day, _sim(f"ga4c{cat}{day}", 300, 2500), "category", cat, True)
        return {"simulated": True}
    pid = integration("ga4")["config"]["property_id"]
    tok = _google_token("https://www.googleapis.com/auth/analytics.readonly")
    body = {"dateRanges": [{"startDate": day.isoformat(), "endDate": day.isoformat()}],
            "metrics": [{"name": "sessions"}, {"name": "totalUsers"}, {"name": "screenPageViews"},
                        {"name": "userEngagementDuration"}]}
    r = httpx.post(f"https://analyticsdata.googleapis.com/v1beta/properties/{pid}:runReport", json=body,
                   headers={"Authorization": f"Bearer {tok}"}, timeout=60)
    if r.status_code >= 400:
        set_status("ga4", "error", r.text[:200])
        return {"error": r.text[:200]}
    rows = r.json().get("rows", [])
    vals = [float(v["value"]) for v in rows[0]["metricValues"]] if rows else [None] * 4
    for m, v in zip(["sessions", "users", "pageviews", "engagement_sec_total"], vals):
        _store("ga4", m, day, v)
    body2 = {**body, "dimensions": [{"name": "pagePath"}], "metrics": [{"name": "screenPageViews"}], "limit": 50,
             "orderBys": [{"metric": {"metricName": "screenPageViews"}, "desc": True}]}
    r2 = httpx.post(f"https://analyticsdata.googleapis.com/v1beta/properties/{pid}:runReport", json=body2,
                    headers={"Authorization": f"Bearer {tok}"}, timeout=60)
    for row in r2.json().get("rows", []) if r2.status_code < 400 else []:
        _store("ga4", "pageviews", day, float(row["metricValues"][0]["value"]), "page", row["dimensionValues"][0]["value"])
    set_status("ga4", "connected")
    return {"simulated": False, "rows": len(rows)}


def collect_gsc(day: date) -> dict:
    if not is_live("gsc"):
        for m, lo, hi in [("clicks", 400, 1200), ("impressions", 12000, 40000)]:
            _store("gsc", m, day, _sim(f"gsc{m}{day}", lo, hi), simulated=True)
        _store("gsc", "avg_position", day, _sim(f"gscpos{day}", 12, 28), simulated=True)
        return {"simulated": True}
    site = integration("gsc")["config"]["site_url"]
    tok = _google_token("https://www.googleapis.com/auth/webmasters.readonly")
    r = httpx.post(f"https://www.googleapis.com/webmasters/v3/sites/{quote(site, safe='')}/searchAnalytics/query",
                   json={"startDate": day.isoformat(), "endDate": day.isoformat(), "dimensions": ["query"], "rowLimit": 50},
                   headers={"Authorization": f"Bearer {tok}"}, timeout=60)
    if r.status_code >= 400:
        set_status("gsc", "error", r.text[:200])
        return {"error": r.text[:200]}
    rows = r.json().get("rows", [])
    _store("gsc", "clicks", day, sum(x["clicks"] for x in rows) if rows else None)
    _store("gsc", "impressions", day, sum(x["impressions"] for x in rows) if rows else None)
    for x in rows[:25]:
        _store("gsc", "clicks", day, x["clicks"], "query", x["keys"][0])
    set_status("gsc", "connected")
    return {"simulated": False, "rows": len(rows)}


def check(key: str) -> dict:
    """Free read-only access check for GA4 / Search Console (no data is stored)."""
    sa = service_account()
    if key == "ga4":
        pid = integration("ga4")["config"].get("property_id")
        if not pid:
            return {"ok": False, "error": "U podešavanjima upiši property_id (samo broj, npr. 123456789)."}
        tok = _google_token("https://www.googleapis.com/auth/analytics.readonly")
        r = httpx.get(f"https://analyticsdata.googleapis.com/v1beta/properties/{pid}/metadata",
                      headers={"Authorization": f"Bearer {tok}"}, timeout=30)
    else:
        site = integration("gsc")["config"].get("site_url")
        tok = _google_token("https://www.googleapis.com/auth/webmasters.readonly")
        r = httpx.get(f"https://www.googleapis.com/webmasters/v3/sites/{quote(site, safe='')}",
                      headers={"Authorization": f"Bearer {tok}"}, timeout=30)
    ok = r.status_code == 200
    set_status(key, "connected" if ok else "error", None if ok else r.text[:200])
    return {"ok": ok, "service_account": sa.get("client_email") or "(Google prijava vlasnika)", **({} if ok else {"error": r.text[:300]})}


def collect_meta(day: date) -> dict:
    from . import meta
    if not is_live("meta"):
        for m, lo, hi in [("ig_reach", 2000, 9000), ("ig_views", 4000, 15000), ("ig_engaged", 150, 800),
                          ("fb_reach", 800, 4000)]:
            _store("meta", m, day, _sim(f"meta{m}{day}", lo, hi), simulated=True)
        return {"simulated": True}
    data = meta.insights()
    for item in data.get("data", []):
        _store("meta", "ig_" + item["name"], day, (item.get("total_value") or {}).get("value"))
    return {"simulated": False}


def collect_internal(day: date) -> dict:
    r = db.one("""select
        (select count(*) from publications where published_at::date = %(d)s and channel = 'website') web,
        (select count(*) from publications where published_at::date = %(d)s and channel <> 'website') social,
        (select count(*) from article_versions where created_at::date = %(d)s) versions,
        (select count(*) from topics where created_at::date = %(d)s) topics,
        (select coalesce(sum(cost_eur),0) from cost_events where created_at::date = %(d)s and not is_test) cost""", {"d": day})
    for k, v in r.items():
        _store("internal", k, day, v)
    return r


def collect_all(day: date | None = None) -> dict:
    day = day or date.today() - timedelta(days=1)
    return {"ga4": collect_ga4(day), "gsc": collect_gsc(day), "meta": collect_meta(day),
            "internal": collect_internal(day), "date": day.isoformat()}
