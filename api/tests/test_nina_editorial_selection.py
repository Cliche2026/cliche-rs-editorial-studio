"""Regression tests for the owner's editorial review of cars, beauty and venues."""
from types import SimpleNamespace
from app.agents import handlers as h
from app.services import product_match as pm, product_sources as ps, photo_review


def test_car_numeric_metadata_is_not_a_makeup_shade():
    ident = pm.Identity({"brand": "Mercedes-Benz", "name": "GLC", "variant": "X254, 220 d 4MATIC"})
    assert ident.is_car
    assert pm.variant_check(ident, "Mercedes-Benz GLC 806")["status"] == "nije potvrđena"
    assert pm.judge(ident, "Mercedes-Benz GLE")["level"] == "pogresno"
    eye = pm.Identity({"brand": "Essence", "name": "Longlasting eye pencil", "shade": "09"})
    assert pm.variant_check(eye, "Longlasting eye pencil 11")["status"] == "druga"


def test_car_model_requires_official_source_and_no_contradiction(monkeypatch):
    product = {"brand": "Volvo", "name": "XC90"}
    candidate = {"id": "p11", "kind": "image", "preview": b"x", "host": "volvocars.com",
                 "photo_product": product, "match": {"level": "delimicno", "hits": ["xc90"], "reason": "model"}}
    assert h._verified_car_model(candidate)
    assert not h._verified_car_model({**candidate, "host": "news.example.com"})
    assert not h._verified_car_model({**candidate, "match": {"level": "pogresno", "hits": ["xc90"]}})
    slots = [{"slot": "featured", "source": "brand", "product_text": True, "where": "naslovna", "want": "zimovanje"},
             {"slot": "1", "source": "product", "where": "Volvo", "want": "XC90", "product": product}]
    monkeypatch.setattr(h, "run_agent", lambda *a, **kw: SimpleNamespace(output={"picks": [
        {"slot": "1", "candidate_id": "p11", "identity": "model_tacan"},
        {"slot": "featured", "candidate_id": "p11", "identity": "model_tacan"}]}))
    picks = h._pick(slots, {"p11": candidate}, {"featured": ["p11"], "1": ["p11"]}, {"headline": "H", "category": "Auto"},
                    trigger="test", user_id=None, execution_id=None, problems=[])
    assert picks == {"1": "p11", "featured": "p11"}
    assert "nisu potvrđeni" in h._photo_label(candidate, "Volvo XC90", "")[0]


def test_editorial_eyeliner_not_a_product_roundup():
    v = {"headline": "Ajlajner u boji: mali detalj koji menja večernju šminku",
         "extra": {"products": [{"name": "Longlasting eye pencil", "brand": "Essence"}]}}
    assert photo_review.editorial_beauty(v)
    assert not h._is_product_text(v)
    assert h._is_product_text({**v, "headline": "Essence ajlajner u boji"})
    assert h._is_product_text({**v, "headline": "Najbolje olovke za oči"})


def test_official_venue_sources():
    assert ps.is_brand_host("cinestarcinemas.rs", "CineStar")
    assert ps.is_brand_host("kcb.org.rs", "Kulturni centar Beograda")
    assert not ps.is_brand_host("cinestarcinemas.rs.example.org", "CineStar")
    pages = ps.candidate_pages({"brand": "CineStar", "name": "Ada Mall"}, {})
    assert pages[0][0] == "https://cinestarcinemas.rs/info-o-bioskopu"
