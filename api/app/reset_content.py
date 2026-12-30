"""Empty the Studio's editorial content (test/demo runs) before real work starts.

Removes: newsroom meetings and owner requests, topics, scanned source items, plans, tasks, articles and versions, QC reviews, visuals, social posts,
approvals, publication jobs/records, agent runs and feedback, reports, notifications, workflow-execution logs,
simulated analytics, test cost entries and budget reservations, and rendered files in storage.
Keeps: users, settings, categories, agents and their instructions, knowledge base, sources, WordPress archive,
the brand library (brands, their sources, product pages and production checks; only photo-test rows are removed),
design templates, integrations and secrets, model prices, zodiac data, real analytics, real (non-test) costs,
and the audit log (append-only; the reset itself is recorded there).

Usage: python -m app.reset_content            (asks to type OBRIŠI)
       python -m app.reset_content --yes      (no question; for scripts and tests)
"""
import shutil
import sys
from pathlib import Path

from . import db
from .config import get_settings

CONTENT_TABLES = [
    "photo_edits", "photo_candidates", "photo_permissions", "social_refreshes", "bio_links", "meetings", "owner_requests", "publications", "publication_jobs", "approvals", "social_posts", "visual_assets", "quality_reviews",
    "article_versions", "articles", "tasks", "editorial_plans", "topics", "source_items", "agent_feedback",
    "instruction_proposals", "reports", "budget_reservations", "cost_events", "agent_runs", "notifications",
    "workflow_executions",
]


def counts() -> dict:
    return {t: db.val(f"select count(*) from {t}") for t in ("topics", "articles", "visual_assets", "social_posts", "approvals")}


def reset() -> dict:
    assert "pipeline_transitions" not in CONTENT_TABLES  # rules, not content
    before = counts()
    if db.val("select count(*) from publications where mode::text = 'live'"):
        raise SystemExit("Postoje stvarno objavljeni sadržaji; reset je namenjen samo test sadržaju. Ništa nije obrisano.")
    with db.tx() as c:
        # real (paid) costs must stay so the monthly budget remains correct; keep them without the run link
        c.execute("create temp table keep_costs on commit drop as select * from cost_events where not is_test")
        c.execute("update keep_costs set run_id = null")
        # TRUNCATE (not DELETE): approvals/publications are delete-protected row by row on purpose
        c.execute("truncate " + ", ".join(CONTENT_TABLES))
        c.execute("insert into cost_events select * from keep_costs")
        c.execute("delete from analytics_metrics where is_simulated")
        # PR 35: the brand library (brands, sources, product pages, production history, the owner's confirmations and
        # rights records) is knowledge, not test content: it stays. Only the photo test's own rows go.
        c.execute("delete from source_checks where mode = 'test'")
        c.execute("delete from brand_library_runs where mode = 'test'")
        db.audit("system", None, "content.reset", "studio", None, {"removed": before}, conn=c)
    storage = Path(get_settings().storage_dir)
    for sub in ("assets", "previews"):
        shutil.rmtree(storage / sub, ignore_errors=True)
    return {"removed": before, "now": counts()}


if __name__ == "__main__":
    if "--yes" not in sys.argv:
        print("Ovo briše sve članke, teme, planove, vizuale, objave za mreže i odobravanja iz Studija.")
        print("Nalozi, podešavanja, agenti, integracije i ključevi ostaju.")
        if input("Za potvrdu upiši OBRIŠI: ").strip() != "OBRIŠI":
            print("Otkazano, ništa nije obrisano.")
            sys.exit(1)
    r = reset()
    print("Obrisano:", ", ".join(f"{k} {v}" for k, v in r["removed"].items()))
    print("Studio je prazan i spreman za nove teme.")
