"""Existing WordPress taxonomy, no additional agent calls for changing category."""
from datetime import datetime, timedelta, timezone

import pytest

from app import db
from app.agents import handlers as h
from app.adapters import wordpress
from app.seed import SUBCATEGORIES
from app.services import publishing
from test_gate import make_article


def test_wordpress_hierarchy_matches_portal():
    for parent, slug, sr, en, wp in SUBCATEGORIES:
        row = db.one("""select c.wp_category_id, p.slug parent from categories c
                        join categories p on p.id = c.parent_id where c.slug = %s""", [slug])
        assert row == {"wp_category_id": wp, "parent": parent}
    cm = h._cat_map()
    assert cm["poznati"]["slug"] == "poznati-zabava"
    assert cm["stil poznatih"]["slug"] == "poznati"
    assert cm["lifestyle > beograd"]["slug"] == "beograd"


def test_local_city_guide_gets_beograd_not_lifestyle():
    lifestyle = db.val("select id from categories where slug = 'lifestyle'")
    beograd = db.val("select id from categories where slug = 'beograd'")
    section = db.val("select id from categories where slug = 'the-belgrade-edit'")
    assert h.topic_category_id({"headline": "Praznični obilazak Beograda uz toplu čokoladu",
                                "category_id": lifestyle, "section_id": section}) == beograd
    assert h.topic_category_id({"headline": "Doručak pred put", "category_id": lifestyle}) == lifestyle
    assert h.topic_category_id({"headline": "Beogradski modni brend", "category_id": lifestyle}) == lifestyle


def test_manual_category_change_preserves_content_invalidates_approval_and_sends_leaf(owner, monkeypatch):
    aid = make_article("Praznični obilazak Beograda")
    lifestyle = db.val("select id from categories where slug = 'lifestyle'")
    beograd = db.val("select id from categories where slug = 'beograd'")
    section = db.val("select id from categories where slug = 'the-belgrade-edit'")
    def review(aid, *, deterministic_only=False, **kwargs):
        assert deterministic_only
        return {"recommendation": "pass"}
    monkeypatch.setattr(h, "review", review)
    monkeypatch.setattr(h, "run_agent", lambda *args, **kw: pytest.fail("category edit must not call an AI agent"))
    publishing.edit_article(aid, owner, {"category_id": str(lifestyle)})
    old = db.one("select * from article_versions where id = (select current_version_id from articles where id = %s)", [aid])
    assets = db.val("select array_agg(id) from visual_assets where article_id = %s and active", [aid])
    when = datetime.now(timezone.utc) + timedelta(hours=2)
    publishing.approve_article(aid, owner, scheduled_for=when)
    job = db.one("select * from publication_jobs where article_id = %s and state = 'pending'", [aid])
    with pytest.raises(publishing.ApprovalError, match="postojeću kategoriju"):
        publishing.edit_article(aid, owner, {"category_id": str(section)})
    publishing.edit_article(aid, owner, {"category_id": str(beograd)})
    new = db.one("select * from article_versions where id = (select current_version_id from articles where id = %s)", [aid])
    assert old["id"] != new["id"] and old["content_hash"] != new["content_hash"]
    assert old["category_id"] == lifestyle and new["category_id"] == beograd
    assert db.val("select category_id from articles where id = %s", [aid]) == beograd
    for field in ("headline", "body_md", "intro", "sources", "slug"):
        assert new[field] == old[field]
    assert db.val("select array_agg(id) from visual_assets where article_id = %s and active", [aid]) == assets
    assert db.val("select state from publication_jobs where id = %s", [job["id"]]) == "cancelled"
    assert db.val("select count(*) from approvals where article_id = %s and valid", [aid]) == 0
    publishing.approve_article(aid, owner, scheduled_for=when)
    job = db.one("select * from publication_jobs where article_id = %s and state = 'pending'", [aid])
    payload = db.val("select build_publication_payload(j) from publication_jobs j where j.id = %s", [job["id"]])
    assert payload["category"]["wp_category_id"] == 4
    result = wordpress.publish({**job, "mode": "simulated"}, payload)
    assert result.response["would_post"]["categories"] == [4]
