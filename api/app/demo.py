"""Demo: one full editorial day in TEST mode, for showing the owner how the agents work.

Run it against a separate database so real data is never touched:
  DATABASE_URL=postgresql://.../studio_demo python -m app.demo --owner-email x --owner-password y --out demo.json
Everything is simulated (no AI calls, no publishing). Every output is labelled [TEST] / SIMULACIJA."""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from . import db
from .adapters import analytics
from .agents import handlers as h
from .seed import seed
from .services import pipeline, publishing


def run_day(owner_email: str) -> dict:
    owner = db.one("select * from app_users where email = %s", [owner_email])
    today = h.today_local()
    steps = []

    def step(label, fn):
        t0 = datetime.now(timezone.utc)
        out = fn()
        steps.append({"step": label, "seconds": round((datetime.now(timezone.utc) - t0).total_seconds(), 2)})
        return out

    # analytics for the previous day (simulated without GA4/Meta credentials) so the report can compare
    for d in (1,):
        analytics.collect_all(today - timedelta(days=d))
    step("Trendovi: skeniranje izvora", lambda: h.trend_scan(fetch=False))
    step("Glavni urednik: dnevni plan", h.daily_plan)
    step("Proizvodnja: pisac, horoskop, QC, dizajn, mreže", lambda: pipeline.tick(rounds=6))

    # owner decisions, as they would be made in the dashboard
    waiting = db.all("""select id, title from articles where state = 'awaiting_approval' and kind = 'article'
                        order by created_at""")
    now = datetime.now(timezone.utc) - timedelta(seconds=1)
    decisions = []
    for i, a in enumerate(waiting[:3]):
        if i < 2:
            publishing.approve_article(str(a["id"]), owner, "Odobreno (demo)", now)
            decisions.append({"title": a["title"], "decision": "odobreno i objavljeno (simulacija)"})
            post = db.one("select id from social_posts where article_id = %s and channel = 'instagram_feed'", [a["id"]])
            if post:
                publishing.approve_social(str(post["id"]), owner, now)
        else:
            publishing.request_revision(str(a["id"]), owner, "Uvod je predug, dodaj lokalni ugao (demo).")
            decisions.append({"title": a["title"], "decision": "vraćeno na doradu"})
    step("Objavljivanje odobrenog (simulacija)", lambda: publishing.process_due())
    step("Pisac: dorada vraćenog teksta", lambda: pipeline.tick(rounds=3))
    analytics.collect_all(today)
    rep = step("Rast i analitika: dnevni izveštaj", lambda: h.growth_report("daily", trigger="manual", end=today))
    return {"date": today.isoformat(), "steps": steps, "decisions": decisions, "report_id": rep["report_id"]}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--owner-email", required=True)
    p.add_argument("--owner-password", required=True)
    p.add_argument("--out")
    a = p.parse_args()
    seed(a.owner_email, a.owner_password, "Vlasnik")
    res = run_day(a.owner_email)
    out = json.dumps(res, ensure_ascii=False, indent=2, default=str)
    (open(a.out, "w").write(out) if a.out else sys.stdout.write(out + "\n"))
