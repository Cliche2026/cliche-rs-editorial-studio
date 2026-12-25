"""Owner 2026-12-21: Milica's writing by kind of text and Dušan's control without padding. Simulated only: no AI call,
no network. The pilot below is modelled on the existing article about five serums; that article itself is not touched."""
from pathlib import Path

import pytest
from psycopg.types.json import Jsonb

from app import db
from app.agents import handlers as h
from app.agents import runtime
from app.agents.schemas import ARTICLE
from app.seed import AGENT_UPGRADES, UPGRADES_APPLIED, seed
from app.services import checks

ROOT = Path(__file__).resolve().parents[2]
WRITER = (ROOT / "agents/instructions/content_writer.md").read_text()
QC = (ROOT / "agents/instructions/quality_control.md").read_text()

SERUMS = [("Vichy", "Minéral 89", "https://www.vichy.rs/mineral-89"),
          ("La Roche-Posay", "Hyalu B5", "https://www.laroche-posay.rs/hyalu-b5"),
          ("The Ordinary", "Hyaluronic Acid 2% + B5", "https://theordinary.com/ha-b5"),
          ("Clarins", "Double Serum", "https://www.clarins.com/double-serum?utm_source=openai"),
          ("Garnier", "Hyaluronic Aloe Serum", "https://www.garnier.rs/aloe-serum")]
NOTES = ["Lagana tekstura se brzo upija i dobro ide ispod kreme kada napolju duva košava",
         "Dobar je izbor za osetljivu kožu koja posle grejanja u stanu traži malo mira",
         "Jednostavna formula bez mirisa odgovara onima koji vole minimalnu rutinu",
         "Dvofazna formula objedinjuje dve kozmetičke faze u jednoj bočici za ubrzana jutra",
         "Pristupačna cena i velika bočica čine ga zgodnim za svakodnevno nanošenje u celoj porodici"]
WHO = ["suvoj i dehidriranoj koži", "koži sklonoj crvenilu", "svim tipovima kože", "zreloj koži", "normalnoj i mešovitoj koži"]


def _para(i: int) -> str:
    return (f"{NOTES[i]}. Brend navodi da je namenjen {WHO[i]}, a u opisu ističe hidrataciju tokom celog dana. "
            f"Na stranici proizvoda broj {i + 1} piše i kako se nanosi: nekoliko kapi ujutru i uveče, pre kreme za lice. "
            f"Ako ti je koža zategnuta posle šetnje po hladnoći, ovo je proizvod broj {i + 1} na našoj listi koji vredi probati.")


def _list_body(skip_heading: int | None = None) -> str:
    parts = []
    for i, (brand, name, url) in enumerate(SERUMS):
        head = f"### {brand} {name}, kad koži treba predah" if i != skip_heading else ""
        parts.append(f"{head}\n\n[{brand} {name}]({url}) {_para(i)}")
    return "\n\n".join(parts) + "\n\nNa kraju, najbolji serum je onaj koji ćeš zaista koristiti svako jutro."


def _pilot(fmt="lista_proizvoda", body=None, intro="Zima je sezona kada i koža traži više vode."):
    return {"headline": "5 seruma za hidrataciju lica pre nego što navučeš šal", "subtitle": "s", "intro": intro,
            "body_md": body if body is not None else _list_body(), "tags": ["serumi"], "seo_title": "5 seruma za hidrataciju",
            "meta_description": "m" * 150, "slug": "5-seruma-za-hidrataciju", "visual_brief": "v", "social_angle": "a",
            "sources": [{"url": u, "title": b} for b, _, u in SERUMS], "article_format": fmt,
            "_web": {"searches": 2, "sources": [u for _, _, u in SERUMS] + ["https://www.dior.com/novosti"]},
            "products": [{"brand": b, "name": n, "url": u, "product_type": "serum"} for b, n, u in SERUMS]}


def _write(monkeypatch, out):
    """Milica's answer goes through the real writing step in TEST mode (simulated: no AI call, no link opened)."""
    a = db.one("select id, active_version_id from agents where key = 'content_writer'")
    run_id = str(db.one("""insert into agent_runs(agent_id, version_id, trigger, status, provider, model)
                           values (%s, %s, 'test', 'succeeded', 'mock', 'mock-1') returning id""",
                        [a["id"], a["active_version_id"]])["id"])
    monkeypatch.setattr(h, "run_agent", lambda key, **kw: runtime.RunResult(run_id, out, True, 0, "mock", "mock-1"))
    tk = db.one("""insert into tasks(agent_key, kind, brief, priority, assigned_by, due_at, is_test)
                   values ('content_writer', 'article', '{"brief": "serumi"}', 1, 'owner', now(), true) returning id""")
    r = h.write_article(str(tk["id"]))
    return db.one("select * from article_versions where article_id = %s", [r["article_id"]])


def _failed(v, kind="article"):
    return {c["check"]: c for c in checks.run(v, kind) if not c["ok"]}


# ------------------------------------------------------------------ instructions: owner's rules kept, new ones added
def test_owner_guide_and_link_rules_are_kept():
    for kept in ("# EDITORIAL STYLE GUIDE – CLICHE.RS (vlasnik, 2026-12-16)", "Najvažnije pravilo: piši tako da čitalac",
                 "## 8. Primer željenog stila", "## ZAVRŠNO PRAVILO", "## Linkovi proizvoda i izvori (vlasnik, 2026-12-18)",
                 "Redosled prednosti za link u tekstu", "Prodavnicu ne predstavljaj kao ovlašćenog prodavca",
                 "Ne navodi izvore kao domene ili adrese u zagradama", "Brend treba da bude deo priče"):
        assert kept in WRITER, kept
    for kept in ("11. Linkovi proizvoda (vlasnik, 2026-12-18)", "Nepotvrđeno nije isto što i pogrešno",
                 "Problemi sa linkovima proizvoda idu samo u product_review", "2. Izmišljeni citati ili intervjui"):
        assert kept in QC, kept


def test_new_writing_rules_are_in_the_instructions():
    for new in ("## Vrste tekstova (vlasnik, 2026-12-21)", "Ne mora svaki tekst da počinje scenom",
                "svaki proizvod sa svojim ### podnaslovom", "ne ubacuj brend ili proizvod na silu",
                "Ne izmišljaj lične utiske", "prema opisu brenda", "ponavljanje istih konstrukcija",
                "ne dopisuj ga samo radi broja reči", "ne ponavljaj je radi SEO-a", "article_format"):
        assert new in WRITER, new
    assert "Počni od situacije sa kojom publika može da se poistoveti." not in WRITER       # no longer a must
    assert "iskustvo korišćenja" not in WRITER                                             # invited invented experience
    for new in ("ne traži dopisivanje samo radi broja reči", "Ne traži ponavljanje ključne fraze",
                "ne traži da se brend ubaci", "zdravstvena tvrdnja", "12. Izmišljeno i nepotvrđeno"):
        assert new in QC, new
    assert ARTICLE["properties"]["article_format"]["enum"] == ["vest", "lista_proizvoda", "prica", "vodic", "intervju"]
    assert "article_format" not in ARTICLE["required"]                                     # optional: old answers still valid


def test_release_makes_one_new_version_and_never_overwrites_owner_edits(owner):
    notes = {(k, n[-10:]) for k, n in AGENT_UPGRADES}   # the 2026-12-21 entries stay (a later release adds its own after)
    assert ("content_writer", "2026-12-21") in notes and ("quality_control", "2026-12-21") in notes
    a = db.one("select id, active_version_id from agents where key = 'content_writer'")
    cur = db.one("select * from agent_versions where id = %s", [a["active_version_id"]])
    # the owner's own text is active: the release must leave it and propose instead
    ver = db.one("""insert into agent_versions(agent_id, version_no, instructions, provider, model, output_schema, change_note,
                    created_by) values (%s, (select max(version_no) + 1 from agent_versions where agent_id = %s), %s, %s, %s, %s,
                    'moja izmena', %s) returning id""",
                 [a["id"], a["id"], cur["instructions"] + "\nMoje pravilo.", cur["provider"], cur["model"],
                  Jsonb(cur["output_schema"]), owner["id"]])
    db.exec("update agents set active_version_id = %s where id = %s", [ver["id"], a["id"]])
    applied = db.val("select value from settings where key = %s", [UPGRADES_APPLIED]) or []
    db.exec("update settings set value = %s where key = %s",
            [Jsonb([x for x in applied if not x.startswith("content_writer:") or "2026-12-21" not in x]), UPGRADES_APPLIED])
    seed()
    assert db.val("select active_version_id from agents where id = %s", [a["id"]]) == ver["id"]          # kept
    assert "Moje pravilo." in db.val("select instructions from agent_versions where id = %s", [ver["id"]])


# ------------------------------------------------------------------ pilot: a list of five serums (simulated)
def test_pilot_list_of_products_passes_and_keeps_every_product_link(monkeypatch):
    v = _write(monkeypatch, _pilot())
    assert v["extra"]["article_format"] == "lista_proizvoda"
    for brand, name, url in SERUMS:                       # every product link stays, without tracking parameters (2026-12-25)
        assert f"[{brand} {name}]({url.split('?utm_')[0]})" in v["body_md"]
        assert f"### {brand} {name}" in v["body_md"]
    failed = _failed(v)
    assert "length" not in failed and "list_subheadings" not in failed
    assert not [c for c in failed.values() if c["severity"] in ("medium", "high")]


def test_list_product_without_its_subheading_is_a_low_warning(monkeypatch):
    v = _write(monkeypatch, _pilot(body=_list_body(skip_heading=2)))
    c = _failed(v)["list_subheadings"]
    assert c["severity"] == "low" and "Hyaluronic Acid 2% + B5" in c["message"]
    assert not checks.blocking(checks.run(v, "article"))


# ------------------------------------------------------------------ short news: short is fine, never padded
NEWS = ("Dior je predstavio novu kolekciju ruževa inspirisanu pariskim zimskim večerima. Kolekcija stiže u odabrane "
        "parfimerije u Beogradu od februara, a brend navodi da se nijanse kreću od toplih bež tonova do duboke bordo. "
        "Pakovanje je ovog puta od recikliranog metala i može da se dopuni, što je novina za ovu liniju. "
        "Kampanju je snimio francuski fotograf u ateljeu kuće na aveniji Montaigne, uz muziku iz sedamdesetih. "
        "Uz ruževe stižu i dve olovke za usne u istim tonovima, kao i mala torbica za putovanja. "
        "Brend najavljuje i ograničeno izdanje sa zlatnim detaljima koje će biti dostupno samo tokom praznika. "
        "Cene za Srbiju još nisu objavljene, a prodavci kažu da očekuju prve komade krajem januara. "
        "Za ljubitelje klasike tu je i obnovljena crvena nijansa, koja se vraća posle nekoliko godina pauze.")


def test_short_news_is_complete_at_its_length(monkeypatch):
    out = {**_pilot("vest", body=NEWS, intro="Dior najavljuje zimsku kolekciju ruževa."), "products": [], "sources": [
        {"url": "https://www.dior.com/novosti", "title": "Dior"}]}
    v = _write(monkeypatch, out)
    words = len((v["intro"] + " " + v["body_md"]).split())
    assert 120 <= words <= 400
    assert "length" not in _failed(v)


def test_length_outside_the_frame_is_only_information():
    v = {"headline": "x", "intro": "Kratko.", "body_md": "## H\n\n" + NEWS, "slug": "x-kratko", "seo_title": "x",
         "meta_description": "m" * 150, "sources": [{"url": "https://a.rs/1"}], "extra": {}}
    c = _failed(v)["length"]                                  # a story-sized frame, a news-sized text
    assert c["severity"] == "low" and "ne razlog za dopisivanje" in c["message"]
    assert not checks.blocking(checks.run(v, "article"))


def test_intro_is_counted_with_the_body():
    intro = "reč " * 200
    v = {"intro": intro, "body_md": "## H\n\n" + "reč " * 200, "extra": {"article_format": "prica"}, "sources": []}
    assert next(c for c in checks.run(v) if c["check"] == "length")["ok"]      # 400 together, 200 body alone


@pytest.mark.parametrize("n,lo,hi", [(3, 260, 700), (5, 380, 1000), (8, 560, 1450)])
def test_list_length_grows_with_the_number_of_products(n, lo, hi):
    v = {"extra": {"article_format": "lista_proizvoda", "products": [{"name": f"P{i}"} for i in range(n)]}}
    assert checks.length_range(v)[:2] == (lo, hi)


# ------------------------------------------------------------------ natural intro, no forced brand
def test_natural_intro_without_a_scene_raises_nothing(monkeypatch):
    out = _pilot(intro="Hijaluronska kiselina je i ove zime najtraženiji sastojak u kozmetičkim radnjama.")
    v = _write(monkeypatch, out)
    failed = _failed(v)
    assert "generic_ai_language" not in failed and "repetition" not in failed


def test_dusan_sees_the_kind_of_text(monkeypatch):
    v = _write(monkeypatch, _pilot())
    seen = {}
    ag = db.one("select id, active_version_id from agents where key = 'quality_control'")
    run_id = str(db.one("""insert into agent_runs(agent_id, version_id, trigger, status, provider, model)
                           values (%s, %s, 'test', 'succeeded', 'mock', 'mock-1') returning id""",
                        [ag["id"], ag["active_version_id"]])["id"])

    def fake(key, **kw):
        seen.update(kw)
        return runtime.RunResult(run_id, {"recommendation": "pass", "issues": [], "scores": {}, "risk_level": "low",
                                          "summary": "s"}, True, 0, "mock", "mock-1")
    monkeypatch.setattr(h, "run_agent", fake)
    h.review(str(v["article_id"]))
    assert seen["task"]["article"]["article_format"] == "lista_proizvoda"


# ------------------------------------------------------------------ revision of an existing text (owner 2026-12-21)
def _revise(monkeypatch, article_id, out, simulated=True, answers=None):
    """A revision task for an existing article ("Traži izmene"); Milica's answer is given, links answer as in answers."""
    a = db.one("select id, active_version_id from agents where key = 'content_writer'")
    run_id = str(db.one("""insert into agent_runs(agent_id, version_id, trigger, status, provider, model)
                           values (%s, %s, 'test', 'succeeded', 'mock', 'mock-1') returning id""",
                        [a["id"], a["active_version_id"]])["id"])
    monkeypatch.setattr(h, "run_agent", lambda key, **kw: runtime.RunResult(run_id, out, simulated, 0, "mock", "mock-1"))
    real = h.products.verify
    monkeypatch.setattr(h.products, "verify", lambda *a, **kw: real(
        *a, **kw, checker=lambda u: next((r for k, r in (answers or {}).items() if k in u), (True, "200"))))
    db.exec("update articles set state = 'revision' where id = %s", [article_id])
    tk = db.one("""insert into tasks(agent_key, kind, brief, priority, article_id, assigned_by, due_at, is_test)
                   values ('content_writer', 'revision', '{"brief": "Revizija po zahtevu vlasnika: prepiši po vodiču"}', 1,
                           %s, 'owner', now(), true) returning id""", [article_id])
    h.write_article(str(tk["id"]))
    return db.one("""select v.* from articles a join article_versions v on v.id = a.current_version_id
                     where a.id = %s""", [article_id])


def test_revision_keeps_the_article_its_history_and_earlier_sources(monkeypatch):
    first = _write(monkeypatch, _pilot())
    again = {**_pilot(), "_web": {"searches": 1, "sources": []}}     # the new search does not find the pages again
    v = _revise(monkeypatch, first["article_id"], again)
    assert v["article_id"] == first["article_id"] and v["id"] != first["id"]
    assert db.val("select count(*) from article_versions where article_id = %s", [first["article_id"]]) == 2
    assert {s["url"] for s in v["sources"]} == {u for _, _, u in SERUMS}
    assert [p["name"] for p in v["extra"]["products"]] == [n for _, n, _ in SERUMS]


def test_revision_keeps_a_checked_product_link_the_site_now_refuses_and_drops_a_gone_one(monkeypatch):
    first = _write(monkeypatch, _pilot())
    again = {**_pilot(), "_web": {"searches": 1, "sources": []}}
    v = _revise(monkeypatch, first["article_id"], again, simulated=False,
                answers={"vichy.rs": (None, "403"), "garnier.rs": (False, "404")})
    assert "[Vichy Minéral 89](https://www.vichy.rs/mineral-89)" in v["body_md"]
    assert "garnier.rs" not in v["body_md"] and "Garnier Hyaluronic Aloe Serum" in v["body_md"]
    assert "[Clarins Double Serum](https://www.clarins.com/double-serum)" in v["body_md"]   # tracking parameter gone (2026-12-25)


def test_new_text_still_drops_a_refused_link_nobody_found(monkeypatch):
    out = {**_pilot(), "_web": {"searches": 1, "sources": []}, "sources": []}
    a = db.one("select id, active_version_id from agents where key = 'content_writer'")
    run_id = str(db.one("""insert into agent_runs(agent_id, version_id, trigger, status, provider, model)
                           values (%s, %s, 'test', 'succeeded', 'mock', 'mock-1') returning id""",
                        [a["id"], a["active_version_id"]])["id"])
    monkeypatch.setattr(h, "run_agent", lambda key, **kw: runtime.RunResult(run_id, out, False, 0, "mock", "mock-1"))
    real = h.products.verify
    monkeypatch.setattr(h.products, "verify", lambda *a, **kw: real(
        *a, **kw, checker=lambda u: (None, "403") if "vichy.rs" in u else (True, "200")))
    tk = db.one("""insert into tasks(agent_key, kind, brief, priority, assigned_by, due_at, is_test)
                   values ('content_writer', 'article', '{"brief": "serumi"}', 1, 'owner', now(), true) returning id""")
    r = h.write_article(str(tk["id"]))
    v = db.one("select * from article_versions where article_id = %s", [r["article_id"]])
    assert "](https://www.vichy.rs/mineral-89)" not in v["body_md"]


def test_revision_and_control_rules_from_the_owner():
    assert "izvore i linkove izvora iz prethodne verzije koji nisu bili sporni" in WRITER
    assert "Naslov menjaj kada to traži primedba" in WRITER
    assert "klikbejt naslove" in WRITER and "isti obrazac uvoda" in WRITER
    assert "nikad ne potvrđuj činjenicu koju nisi mogao da proveriš" in QC
    assert "Izjava proizvođača nije dokaz" in QC and "model, generaciju i varijantu" in QC
