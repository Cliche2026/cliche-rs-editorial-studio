"""Owner 2026-12-25 (PR 52): a Story she posts herself carries a Link sticker to the text. The Studio offers only the
text's real, live cliche.rs address (published_link), never the planned slug or a simulated publication, and a Story
she takes over leaves the automatic queue (pending job cancelled), so it cannot go out twice."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import db
from app.agents import handlers as h
from app.main import app
from app.services import publishing

from test_social_refresh import _article, _photo, _posts, _publish, quiet


def _api(owner):
    from app.security import make_token
    c = TestClient(app)
    c.headers["Authorization"] = f"Bearer {make_token(owner)}"
    return c


def _story(rows, sid):
    return next(x for x in rows if str(x["id"]) == sid)


def test_no_link_before_the_text_is_live_and_simulation_does_not_count(owner):
    api = _api(owner)
    aid = _article()
    _photo(aid, "naslovna", (10, 120, 10), fmt="web_featured", origin="ai_generated", third=False)
    h.prepare_social(aid)
    story = _posts("article_id", aid)["instagram_story"]
    sid = str(story["id"])
    assert story["link_url"]                                    # the planned slug is stored from the start ...
    listed = _story(api.get("/api/social?state=awaiting_approval").json(), sid)
    assert listed["published_link"] is None                     # ... but is never offered for the sticker
    _publish(aid)                                               # test mode: a simulated publication only
    assert db.val("select mode from publications where content_key = %s", [aid]) == "simulated"
    detail = api.get(f"/api/articles/{aid}").json()
    assert _story(detail["social"], sid)["published_link"] is None
    from app.routers.content import STORY_LINK                 # live rows only; a live publication can't be forged here
    assert "p.mode = 'live'" in STORY_LINK and "p.external_url is not null" in STORY_LINK


def test_taking_over_a_scheduled_story_cancels_its_automatic_post(owner):
    api = _api(owner)
    aid = _article()
    _photo(aid, "naslovna", (10, 120, 10), fmt="web_featured", origin="ai_generated", third=False)
    h.prepare_social(aid)
    sid = str(_posts("article_id", aid)["instagram_story"]["id"])
    _publish(aid)
    publishing.approve_social(sid, {"id": owner["id"]}, datetime.now(timezone.utc) + timedelta(hours=2))
    assert db.val("select state::text from social_posts where id = %s", [sid]) in ("approved", "scheduled")
    r = api.post(f"/api/social/{sid}/story-handoff", json={})
    assert r.status_code == 200, r.text
    assert db.val("select state::text from social_posts where id = %s", [sid]) == "rejected"
    assert db.val("select count(*) from publication_jobs where social_post_id = %s and state = 'pending'", [sid]) == 0
    assert sid not in {str(x["id"]) for x in api.get("/api/social").json()}

def test_stale_story_handoff_refuses_already_claimed_job(owner):
    api = _api(owner)
    aid = _article()
    _photo(aid, "naslovna", (10, 120, 10), fmt="web_featured", origin="ai_generated", third=False)
    h.prepare_social(aid)
    posts = _posts("article_id", aid)
    sid = str(posts["instagram_story"]["id"])
    _publish(aid)
    result = publishing.approve_social(sid, owner, datetime.now(timezone.utc) - timedelta(minutes=1))
    job_id = result["job"]["job_id"]
    claimed = db.val("select claim_publication_job(%s, 'test')", [job_id])
    assert claimed["ok"], claimed
    r = api.post(f"/api/social/{sid}/story-handoff", json={})
    assert r.status_code == 409, r.text
    assert db.val("select state::text from social_posts where id = %s", [sid]) == "publishing"
    assert db.val("select state::text from publication_jobs where id = %s", [job_id]) == "claimed"
    other = api.post(f"/api/social/{posts['facebook']['id']}/story-handoff", json={})
    assert other.status_code == 409
