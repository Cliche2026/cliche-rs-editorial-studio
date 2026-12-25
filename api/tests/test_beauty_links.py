"""Owner 2026-12-22/25: beauty products are linked to checked shops in Serbia when the brand has no page for Serbia; a
price-comparison site is never a product link; a search citation repeating the page already linked in its paragraph
leaves the visible text (its record stays); headlines do not start with a number by habit. Simulated: no AI call, no
outside page is opened (link checks answer through a stub)."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.agents import handlers as h
from app.agents import runtime
from app.agents.schemas import ARTICLE
from app.main import app
from app.seed import AGENT_UPGRADES
from app.services import products, shops

ROOT = Path(__file__).resolve().parents[2]
WRITER = (ROOT / "agents/instructions/content_writer.md").read_text()
QC = (ROOT / "agents/instructions/quality_control.md").read_text()

VICHY = "https://www.vichy.rs/mineral-89"
BENU = "https://www.benu.rs/vichy-mineral-89-50ml"


# ------------------------------------------------------------------ the list of shops
def test_default_list_is_the_checked_shops_without_comparison_or_unconfirmed_sites():
    hosts = {s["host"]: s["kind"] for s in shops.domestic_shops()}
    assert hosts["lilly.rs"] == "drogerija" and hosts["benu.rs"] == "apoteka" and hosts["jasmin.rs"] == "parfimerija"
    assert "lori.rs" not in hosts                       # price comparison
    assert not {"sephora.rs", "apotekasrbotrade.rs", "apotekaprima.rs"} & set(hosts)   # not confirmed on 2026-12-22


def test_owner_list_replaces_the_default_and_never_holds_a_comparison_site():
    db.set_setting("domestic_shops", [{"host": "https://www.Sephora.rs/", "kind": "parfimerija"},
                                      {"host": "lori.rs", "kind": "drogerija"}, {"host": "x", "kind": "apoteka"},
                                      {"host": "novaprodavnica.rs", "kind": "nepoznato"}])
    assert shops.domestic_shops() == [{"host": "sephora.rs", "kind": "parfimerija"},
                                      {"host": "novaprodavnica.rs", "kind": "beauty_prodavnica"}]
    db.set_setting("domestic_shops", [])
    assert shops.domestic_shops() == shops.DEFAULT_SHOPS


def test_beauty_is_the_category_or_a_beauty_topic():
    assert shops.is_beauty("lepota")
    assert shops.is_beauty("lifestyle", "5 seruma za hidrataciju lica")
    assert shops.is_beauty(None, "Ajlajner u boji bez nove palete")
    assert not shops.is_beauty("lifestyle", "5 porodičnih automobila za zimski put sa decom")


def _write(monkeypatch, out, brief, category="lepota"):
    seen = {}
    a = db.one("select id, active_version_id from agents where key = 'content_writer'")
    run_id = str(db.one("""insert into agent_runs(agent_id, version_id, trigger, status, provider, model)
                           values (%s, %s, 'test', 'succeeded', 'mock', 'mock-1') returning id""",
                        [a["id"], a["active_version_id"]])["id"])

    def fake(key, **kw):
        seen.update(kw)
        return runtime.RunResult(run_id, out, True, 0, "mock", "mock-1")
    monkeypatch.setattr(h, "run_agent", fake)
    cat = db.val("select id from categories where slug = %s", [category])
    tk = db.one("""insert into tasks(agent_key, kind, category_id, brief, priority, assigned_by, due_at, is_test)
                   values ('content_writer', 'article', %s, %s, 1, 'owner', now(), true) returning id""",
                [cat, f'{{"brief": "{brief}"}}'])
    r = h.write_article(str(tk["id"]))
    return seen["task"], db.one("select * from article_versions where article_id = %s", [r["article_id"]])


def _out(body, products_=None):
    return {"headline": "Serumi za zimu", "subtitle": "s", "intro": "Zima traži više vode.", "body_md": body, "tags": ["serumi"],
            "seo_title": "Serumi", "meta_description": "m" * 150, "slug": "serumi", "visual_brief": "v", "social_angle": "a",
            "sources": [], "products": products_ or [{"brand": "Vichy", "name": "Minéral 89", "url": VICHY}]}


def test_beauty_text_gets_the_domestic_shops_and_a_car_text_does_not(monkeypatch):
    task, _ = _write(monkeypatch, _out(f"[Vichy Minéral 89]({VICHY}) je lagan."), "serumi za zimu")
    assert {"host": "benu.rs", "kind": "apoteka"} in task["domestic_shops"]
    task, _ = _write(monkeypatch, _out("Tekst o automobilima."), "porodični automobili", category="lifestyle")
    assert "domestic_shops" not in task


# ------------------------------------------------------------------ comparison site is never the product's link
def test_comparison_site_is_removed_as_a_product_link_and_a_domestic_shop_stays():
    body = "[Vichy Minéral 89](https://www.lori.rs/vichy-mineral-89) i [La Roche-Posay Hyalu B5](" + BENU + ")."
    prods = [{"brand": "Vichy", "name": "Minéral 89", "url": "https://www.lori.rs/vichy-mineral-89"},
             {"brand": "La Roche-Posay", "name": "Hyalu B5", "url": BENU, "link_kind": "prodavnica_srbija"}]
    out, checked, _, notes = products.verify(body, prods, keep=set(), found=set(), media=set(),
                                             checker=lambda u: (True, "200"), comparison=shops.comparison_hosts())
    assert "lori.rs" not in out and "Vichy Minéral 89" in out and f"]({BENU})" in out
    assert checked[0]["status"] == "nedostupan_link" and "poređenje cena" in checked[0]["links"][0]["note"]
    assert checked[1].get("link_ok") is True and any("poređenje" in n for n in notes)


# ------------------------------------------------------------------ repeated link at the end of a paragraph
def test_citation_repeating_the_product_link_leaves_the_text_with_its_parentheses():
    body = (f"[Vichy Minéral 89]({VICHY}) je lagan i brzo se upija ([vichy.rs]({VICHY}?utm_source=openai)).\n\n"
            f"Drugi pasus pominje [vichy.rs]({VICHY}?utm_source=openai) kao izvor.")
    out, removed = products.drop_repeated(body)
    assert out == (f"[Vichy Minéral 89]({VICHY}) je lagan i brzo se upija.\n\n"
                   f"Drugi pasus pominje [vichy.rs]({VICHY}?utm_source=openai) kao izvor.")   # other paragraph: stays
    assert removed == [0]


def test_same_domain_other_page_and_unsafe_addresses_stay():
    body = (f"[Vichy Minéral 89]({VICHY}) prema ([vichy.rs](https://www.vichy.rs/istrazivanje?utm_source=openai)) "
            f"i ([cdn.rs](https://cdn.rs/f?token=abc)) [cdn.rs](https://cdn.rs/f?token=abc).")
    out, removed = products.drop_repeated(body)
    assert out == body and removed == []


def test_written_text_keeps_the_record_of_the_removed_repeat_and_every_other_link(monkeypatch):
    body = (f"[Vichy Minéral 89]({VICHY}?utm_source=openai) je lagan ([vichy.rs]({VICHY}?utm_source=openai)).\n\n"
            "Hidratacija je važna ([lilly.rs](https://www.lilly.rs/nega-lica?utm_source=openai)).")
    _, v = _write(monkeypatch, _out(body), "serumi")
    # owner 2026-12-25: tracking parameters and domains in brackets leave the visible text, their records stay
    assert v["body_md"] == f"[Vichy Minéral 89]({VICHY}) je lagan.\n\nHidratacija je važna."
    cites = v["extra"]["citations"]
    assert [c["domain"] for c in cites] == ["vichy.rs", "lilly.rs"]
    assert cites[0]["removed_repeat"] is True and cites[0]["sentence"] and "removed_repeat" not in cites[1]
    assert cites[1]["removed_display"] is True and cites[1]["url"].startswith("https://www.lilly.rs/nega-lica")


# ------------------------------------------------------------------ instructions, schema, release, settings
def test_owner_rules_are_in_the_instructions_and_the_schema():
    for words in ("Beauty: domaći izvori i linkovi", "distributer_srbija", "site:benu.rs", "nijansu, koncentraciju i zapreminu",
                  "nikad nije link proizvoda", "Ne ponavljaj isti link na kraju pasusa", "ne počinje sistematski brojem",
                  "ne znači da se fotografije sa nje smeju koristiti"):
        assert words in WRITER, words
    for words in ("liniju, nijansu, koncentraciju i zapreminu", "Sajt za poređenje cena nikad nije ispravan link",
                  "Naslov koji bez potrebe počinje brojem je niska napomena"):
        assert words in QC, words
    assert "Redosled prednosti za link u tekstu" in WRITER and "Linkovi proizvoda (vlasnik, 2026-12-18)" in QC   # kept
    kinds = ARTICLE["properties"]["products"]["items"]["properties"]["link_kind"]["enum"]
    assert kinds[:2] == ["zvanicna_srbija", "distributer_srbija"] and "prodavnica_srbija" in kinds
    last = {k: n for k, n in AGENT_UPGRADES}
    assert last["content_writer"].endswith("2026-12-25") and last["quality_control"].endswith("2026-12-25")


def test_owner_edits_the_list_in_settings_and_sees_the_list_in_use(owner):
    from app.security import make_token
    c = TestClient(app)
    hdr = {"Authorization": f"Bearer {make_token(owner)}"}
    assert {"host": "lilly.rs", "kind": "drogerija"} in c.get("/api/settings", headers=hdr).json()["domestic_shops_in_use"]
    r = c.put("/api/settings/domestic_shops", headers=hdr, json={"value": [{"host": "sephora.rs", "kind": "parfimerija"}]})
    assert r.status_code == 200
    assert c.get("/api/settings", headers=hdr).json()["domestic_shops_in_use"] == [{"host": "sephora.rs", "kind": "parfimerija"}]


# ------------------------------------------------------------------ independent review 2026-12-25 (N1–N5)
B = "https://www.benu.rs/vichy"
C = "https://www.drmax.rs/vichy"
CV, CB, CC = f"[vichy.rs]({VICHY})", f"[benu.rs]({B})", f"[drmax.rs]({C})"
LEAD = f"[Vichy Minéral 89]({VICHY}) je lagan "


@pytest.mark.parametrize("group, left", [
    (f"({CV}, {CB})", f"({CB})"),                    # repeated first
    (f"({CB}, {CV})", f"({CB})"),                    # repeated last
    (f"({CB}; {CV})", f"({CB})"),                    # semicolon
    (f"({CB}, {CV}, {CC})", f"({CB}, {CC})"),        # repeated in the middle
    (f"({CV}, {CV})", ""),                           # all repeated: the brackets go too
])
def test_citation_groups_lose_only_the_repeat_with_its_separator(group, left):
    out, removed = products.drop_repeated(LEAD + group + ".")
    assert out == (LEAD + left).rstrip() + "." and removed


def test_citation_that_is_part_of_a_sentence_stays():
    body = f"{LEAD}i prema sajtu {CV} brzo se upija."
    assert products.drop_repeated(body) == (body, [])


def test_positions_match_the_citations_list():
    body = f"{LEAD}({CB}, {CV}) i ({CV})."
    out, removed = products.drop_repeated(body)
    cites = products.citations(body)
    assert out == f"{LEAD}({CB}) i." and removed == [1, 2]
    assert [cites[i]["maybe_redundant"] for i in removed] == [True, True] and not cites[0]["maybe_redundant"]


def test_removed_repeat_is_not_shown_to_dusan_nor_counted_as_maybe_redundant(monkeypatch):
    body = f"{LEAD}({CV}).\n\nDrugi pasus: {LEAD}i ({CB}) pa ({CB}, {CV}) i prema sajtu {CV} jeste."
    _, v = _write(monkeypatch, _out(body), "serumi")
    s = v["extra"]["link_summary"]
    assert s["removed_repeats"] == 3 and s["maybe_redundant"] == 1     # the one in a sentence stays, still a suggestion
    seen = {}
    monkeypatch.setattr(h, "run_agent", lambda key, **kw: seen.update(kw) or (_ for _ in ()).throw(RuntimeError("stop")))
    with pytest.raises(RuntimeError):
        h.review(str(v["article_id"]))
    assert len(seen["task"]["article"]["citations"]) == len(v["extra"]["citations"]) - 3


@pytest.mark.parametrize("text", ["Kremlj i Moskva zimi", "Kremasta pasta sa pečurkama", "Džin tonik za leto",
                                  "Ružičasta moda ove jeseni", "Senke rata u filmu", "Maska za telefon"])
def test_beauty_words_do_not_catch_other_topics(text):
    assert not shops.is_beauty("lifestyle", text)


@pytest.mark.parametrize("text", ["Eyeliner u boji", "Makeup za praznike", "Kako da negu kože prilagodiš zimi",
                                  "Negovati usne zimi", "Balzam za usne", "Dezodorans bez aluminijuma", "Krema za ruke"])
def test_beauty_words_catch_beauty_topics_outside_the_category(text):
    assert shops.is_beauty("lifestyle", text)


def test_host_written_with_a_comma_is_cleaned():
    db.set_setting("domestic_shops", [{"host": "sephora.rs,", "kind": "parfimerija"}])
    assert shops.domestic_shops() == [{"host": "sephora.rs", "kind": "parfimerija"}]


def test_number_title_example_in_the_guide_carries_the_note():
    assert "broj na početku nije obavezan" in WRITER


# ------------------------------------------------------------------ checks before the release (owner 2026-12-25)
def test_comparison_site_listed_as_a_source_of_the_topic_is_still_not_the_product_link():
    lori = "https://www.lori.rs/vichy-mineral-89"
    body = f"[Vichy Minéral 89]({lori}) je lagan ([lori.rs]({lori}))."
    out, checked, _, notes = products.verify(body, [{"brand": "Vichy", "name": "Minéral 89", "url": lori}], keep={lori},
                                             found={lori}, media=set(), checker=lambda u: (True, "200"),
                                             comparison=shops.comparison_hosts())
    assert out == f"Vichy Minéral 89 je lagan ([lori.rs]({lori}))."      # the link goes; the citation is never removed
    assert checked[0]["status"] == "nedostupan_link" and checked[0]["url_removed"] == lori
    assert any("poređenje cena" in n for n in notes)


@pytest.mark.parametrize("value", ["sephora.rs", {"host": "a.rs"}, None, 5, [], [None, "x", {"host": ""}]])
def test_unusable_shop_setting_falls_back_to_the_checked_default(value):
    db.set_setting("domestic_shops", value)
    assert shops.domestic_shops() == shops.DEFAULT_SHOPS


def test_only_real_host_names_enter_the_list():
    db.set_setting("domestic_shops", [{"host": "a b.rs", "kind": "apoteka"}, {"host": "-x.rs"}, {"host": "x..rs"},
                                      {"host": 7}, {"host": "lori.rs"}, {"host": "http://www.dm.rs/x?y", "kind": 7},
                                      {"host": "Evil.rs/../", "kind": "apoteka"}])
    assert shops.domestic_shops() == [{"host": "dm.rs", "kind": "beauty_prodavnica"}, {"host": "evil.rs", "kind": "apoteka"}]
