"""Content reset empties test content but keeps setup, real costs and the audit log."""
from app import db, reset_content
from app.services import actions
from test_pipeline import owner_picks


def test_reset_content_empties_studio_and_keeps_setup():
    actions.run("trend_scan"); owner_picks(actions.run("daily_plan")["result"]["recommended"]); actions.run("tick")
    assert db.val("select count(*) from articles") > 0
    db.exec("insert into cost_events(provider, kind, cost_eur, is_test) values ('openai', 'llm', 0.42, false)")
    keep = {t: db.val(f"select count(*) from {t}") for t in ("app_users", "agents", "agent_versions", "integrations", "design_templates", "sources")}
    audits = db.val("select count(*) from audit_logs")
    r = reset_content.reset()
    assert all(v == 0 for v in r["now"].values())
    assert db.val("select count(*) from agent_runs") == 0
    assert db.val("select coalesce(sum(cost_eur),0) from cost_events where not is_test") >= 0.42
    assert db.val("select count(*) from cost_events where is_test") == 0
    assert keep == {t: db.val(f"select count(*) from {t}") for t in keep}
    assert db.val("select count(*) from audit_logs") == audits + 1
    assert db.val("select count(*) from pipeline_transitions") > 30  # rules survive the reset
    actions.run("trend_scan"); owner_picks(actions.run("daily_plan")["result"]["recommended"]); actions.run("tick")  # whole pipeline works again afterwards
    assert db.val("select count(*) from articles where state <> 'writing'") > 0
    assert db.val("select count(*) from topics") > 0
