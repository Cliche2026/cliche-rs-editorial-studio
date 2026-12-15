"""Owner 2026-12-15: on the approval page a tick decides whether the article goes first in the cliche.rs homepage hero
(the hero shows the newest sticky posts), so a ticked article is published as a sticky post."""
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app import db
from app.adapters import wordpress
from app.services import pipeline, publishing


class FakeWP:
    """Nothing on the site yet; records the created post."""
    def __init__(self):
        self.posts = []

    def __call__(self, *a, **k):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, url, params=None, **_):
        return _R([])

    def post(self, url, json=None, **_):
        if url.endswith("/posts"):
            self.posts.append(json)
            return _R({"id": 77, "link": "https://cliche.rs/novi/", "status": "publish", "sticky": bool(json.get("sticky"))})
        return _R({"id": 5, "source_url": "https://cliche.rs/wp-content/uploads/x.png"})


class _R:
    status_code = 200

    def __init__(self, d):
        self._d = d

    def json(self):
        return self._d


@pytest.fixture
def wp_live(monkeypatch):
    monkeypatch.setattr(wordpress, "is_live", lambda k: True)
    monkeypatch.setattr(wordpress, "_auth", lambda: {})
    fake = FakeWP()
    monkeypatch.setattr(wordpress.httpx, "Client", fake)
    return fake


@pytest.mark.parametrize("hero", [True, False])
def test_ticked_article_goes_out_as_sticky_post(wp_live, hero):
    job = {"mode": "live", "idempotency_key": f"website:hero-{hero}:x:live", "channel": "website"}
    res = wordpress.publish(job, {"slug": f"hero-{hero}", "headline": "H", "body_md": "b", "hero": hero})
    assert wp_live.posts[-1].get("sticky", False) is hero
    assert res.response["hero"] is hero


def test_simulation_shows_the_hero_choice():
    res = wordpress.publish({"mode": "simulated", "idempotency_key": "website:sim:hero"},
                            {"slug": "s", "headline": "H", "body_md": "b", "hero": True})
    assert res.response["would_post"]["hero"] is True


def _waiting_article(owner) -> str:
    a = db.one("select id from articles where state = 'awaiting_approval' and kind = 'article' order by created_at limit 1")
    if a:
        return str(a["id"])
    from app.routers.content import TopicDecision, topic_decision
    from app.agents import handlers as h
    h.trend_scan(fetch=False)
    plan = h.daily_plan()
    for t in plan["recommended"][:1]:
        topic_decision(t, TopicDecision(status="selected"), owner)
    pipeline.tick(rounds=6)
    return str(db.val("select id from articles where state = 'awaiting_approval' and kind = 'article' order by created_at limit 1"))


def test_choice_is_part_of_the_approval_and_reaches_the_payload(owner):
    aid = _waiting_article(owner)
    out = publishing.approve_article(aid, owner, "OK", datetime.now(timezone.utc) + timedelta(days=30), hero=True)
    assert out["hero"] is True
    ap = db.one("select * from approvals where id = %s", [out["approval_id"]])
    assert ap["hero"] is True
    job = db.one("select * from publication_jobs where approval_id = %s", [ap["id"]])
    payload = db.val("select build_publication_payload(j) from publication_jobs j where j.id = %s", [job["id"]])
    assert payload["hero"] is True
    # what the owner approved can't be changed behind the approval
    with pytest.raises(psycopg.errors.RaiseException, match="immutable"):
        db.exec("update approvals set hero = false where id = %s", [ap["id"]])
    publishing.unschedule_article(aid, owner)


def test_api_default_is_not_hero():
    from app.routers.content import ApproveBody
    assert ApproveBody().hero is False
