"""PR "Linkovi proizvoda" (owner 2026-12-18/19): instruction upgrades that never overwrite the owner's edits and are
recorded with the right note, product link statuses read from the page Studio already opens, citations kept with
their context (never removed), and a link-only problem never starting a paid revision. No network, no paid calls:
pages come from a local server."""
import http.server
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app import db
from app.agents import handlers as h
from app.agents.runtime import RunResult
from app.main import app
from app.seed import AGENT_UPGRADES, UPGRADES_APPLIED, seed
from app.services import checks, products, webget
from app.services.rss import UnsafeUrl

ROOT = Path(__file__).resolve().parents[2]
NOTE = "Linkovi proizvoda — 2026-12-18"


# ------------------------------------------------------------------ instructions
def test_instructions_keep_active_text_and_add_link_rules():
    milica = (ROOT / "agents/instructions/content_writer.md").read_text()
    dusan = (ROOT / "agents/instructions/quality_control.md").read_text()
    assert "## Linkovi proizvoda i izvori (vlasnik, 2026-12-18)" in milica
    assert "Linkuj samo adrese koje si video" not in milica          # replaced by the new section
    assert "# EDITORIAL STYLE GUIDE – CLICHE.RS (vlasnik, 2026-12-16)" in milica and "400–550 reči" in milica
    assert "no_link_reason" in milica and "link_kind" in milica
    assert "Promotivan ton je dozvoljen" not in dusan                 # the contradiction is gone
    assert "Ton ostaje magazinski" in dusan and "plaćena saradnja" in dusan
    assert "11. Linkovi proizvoda" in dusan and "ne utiču na preporuku" in dusan
    assert "Nepotvrđeno nije isto što i pogrešno" in dusan
    assert (ROOT / "agents/instructions/quality_control.md").read_text().count("10. Stil") == 1   # point 10 untouched


# ------------------------------------------------------------------ upgrades
def _agent(key):
    return db.one("select a.id, a.active_version_id, v.* from agents a join agent_versions v on v.id = a.active_version_id "
                  "where a.key = %s", [key])


def _old_version(key, note, created_by=None, instructions="stari tekst"):
    a = db.one("select id, active_version_id from agents where key = %s", [key])
    cur = db.one("select * from agent_versions where id = %s", [a["active_version_id"]])
    n = db.val("select max(version_no) + 1 from agent_versions where agent_id = %s", [a["id"]])
    v = db.one("""insert into agent_versions(agent_id, version_no, instructions, provider, model, temperature, max_output_tokens,
                  output_schema, change_note, created_by) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
               [a["id"], n, instructions, cur["provider"], cur["model"], 0.7, 5000, Jsonb({"type": "object"}), note, created_by])
    db.exec("update agents set active_version_id = %s where id = %s", [v["id"], a["id"]])
    return v["id"]


def _forget(key, *notes):
    """An existing server on which these upgrade entries were never recorded."""
    done = set(db.val("select value from settings where key = %s", [UPGRADES_APPLIED]) or [])
    done -= {f"{key}|{n}" for n in notes}
    db.exec("update settings set value = %s where key = %s", [Jsonb(sorted(done)), UPGRADES_APPLIED])


def test_fresh_install_records_upgrades_without_new_versions():
    seed()
    seed()
    done = set(db.val("select value from settings where key = %s", [UPGRADES_APPLIED]))
    assert f"content_writer|{NOTE}" in done and f"quality_control|{NOTE}" in done
    assert all(f"{k}|{n}" in done for k, n in AGENT_UPGRADES)


LAST = {k: n for k, n in AGENT_UPGRADES}   # the newest entry per agent is the one that makes a version


def test_two_entries_in_one_release_give_one_version_with_the_right_note():
    """Production on 2026-12-19: Milica v4 was made by the "300–400" entry with the style guide's text, so the
    "Editorial Style Guide" entry was never recorded. The next release must make ONE version named after the newest
    entry; the stale one is only recorded, never used as a label."""
    style = "Editorial Style Guide vlasnika: lifestyle native tekstovi, 400–550 reči — 2026-12-16"
    _old_version("content_writer", "Kratki tekstovi: oko 1,5 min čitanja (300–400 reči) — 2026-12-15 (test)")
    _forget("content_writer", style, NOTE, LAST["content_writer"])
    before = db.val("select count(*) from agent_versions v join agents a on a.id = v.agent_id where a.key = 'content_writer'")
    seed()
    seed()
    v = _agent("content_writer")
    assert v["change_note"] == LAST["content_writer"] and "## Linkovi proizvoda i izvori" in v["instructions"]
    assert v["model"] and float(v["temperature"]) == 0.7 and v["max_output_tokens"] == 5000          # model settings kept
    assert "product_type" in v["output_schema"]["properties"]["products"]["items"]["properties"]
    assert db.val("select count(*) from agent_versions v join agents a on a.id = v.agent_id where a.key = 'content_writer'") == before + 1
    assert not db.val("select count(*) from agent_versions where change_note = %s", [style])
    done = set(db.val("select value from settings where key = %s", [UPGRADES_APPLIED]))
    assert f"content_writer|{style}" in done and f"content_writer|{NOTE}" in done


def test_owner_edited_instructions_are_never_overwritten(owner):
    vid = _old_version("quality_control", "Izmena vlasnika (test)", created_by=owner["id"], instructions="moj tekst")
    _forget("quality_control", NOTE, LAST["quality_control"])
    props = db.val("select count(*) from instruction_proposals p join agents a on a.id = p.agent_id where a.key = 'quality_control'")
    seed()
    seed()
    assert str(_agent("quality_control")["active_version_id"]) == str(vid)                 # still her text
    p = db.one("""select p.* from instruction_proposals p join agents a on a.id = p.agent_id where a.key = 'quality_control'
                  order by p.created_at desc limit 1""")
    assert db.val("select count(*) from instruction_proposals p join agents a on a.id = p.agent_id where a.key = 'quality_control'") == props + 1
    assert p["status"] == "pending" and str(p["base_version_id"]) == str(vid) and "11. Linkovi proizvoda" in p["proposed_instructions"]
    assert db.val("select count(*) from notifications where title like '%%: nove instrukcije čekaju pregled'") >= 1


def test_restored_release_version_is_not_an_owner_edit(owner):
    """"Vrati ovu verziju" copies a release version under the owner's name: the text is still the release's, so the
    upgrade may replace it."""
    sys_id = _old_version("quality_control", "Stara verzija iz izdanja (test)", instructions="tekst iz izdanja")
    _old_version("quality_control", "Vraćena verzija (test)", created_by=owner["id"], instructions="tekst iz izdanja")
    assert sys_id
    _forget("quality_control", NOTE, LAST["quality_control"])
    seed()
    v = _agent("quality_control")
    assert v["change_note"] == LAST["quality_control"] and "product_review" in v["output_schema"]["properties"]


# ------------------------------------------------------------------ page analysis
def _facts(title="", name="", brand="", variant="", ids=None):
    return {"title": title, "og_title": "", "ld_name": name, "ld_brand": brand, "ld_variant": variant, "ids": ids or {}}


SERUM = {"brand": "Vichy", "name": "Minéral 89 serum", "product_type": "serum"}


def test_other_product_of_the_line_is_wrong():
    st, note = products.judge_page(SERUM, _facts("Vichy Minéral 89 Eyes – krema za oči"))
    assert st == "pogresan_proizvod", note


def test_different_gtin_beats_matching_name():
    p = {**SERUM, "gtin": "3337875543248"}
    st, note = products.judge_page(p, _facts("Vichy Minéral 89 serum", ids={"gtin13": "3337875543255"}))
    assert st == "pogresan_proizvod" and "GTIN" in note
    st, _ = products.judge_page(p, _facts("Vichy Minéral 89 serum", ids={"gtin13": "3337875543248"}))
    assert st == "potvrdjen"


def test_variant_needs_the_page_to_name_it():
    lip = {"brand": "Dior", "name": "Addict Lip Glow balzam za usne", "variant": "001 Pink"}
    assert products.judge_page(lip, _facts("Dior Addict Lip Glow balzam za usne"))[0] == "nepotvrdjena_varijanta"
    assert products.judge_page(lip, _facts("Dior Addict Lip Glow balzam za usne", variant="001 Pink"))[0] == "potvrdjen"


def test_mpn_clash_is_manual_check_not_wrong():
    p = {**SERUM, "mpn": "M8912"}
    st, note = products.judge_page(p, _facts("Vichy Minéral 89 serum", ids={"mpn": "M8999"}))
    assert st == "nepotvrdjena_varijanta" and "ručna provera" in note


def test_no_data_is_unverified_never_wrong():
    assert products.judge_page(SERUM, _facts())[0] == "nije_provereno"
    assert products.judge_page(SERUM, _facts("Dobrodošli u našu prodavnicu"))[0] == "nije_provereno"


def test_shop_page_is_compared_with_the_official_page_identifiers():
    st, _ = products.judge_page(SERUM, _facts("Vichy Minéral 89 serum 50ml", ids={"gtin13": "3337875543255"}),
                                ref_ids={"gtin13": "3337875543248"})
    assert st == "pogresan_proizvod"


def test_lower_status_wins():
    assert products.lower("potvrdjen", "nepotvrdjena_varijanta") == "nepotvrdjena_varijanta"
    assert products.lower("pogresan_proizvod", "potvrdjen") == "pogresan_proizvod"


# ------------------------------------------------------------------ opening links (local server)
def _ld(name, **ids):
    return ("<script type='application/ld+json'>" + json.dumps({"@type": "Product", "name": name, "brand": "Vichy", **ids})
            + "</script>")


PAGES = {
    "/mineral-89-serum": (200, f"<html><head><title>Vichy Minéral 89 serum | Vichy</title>{_ld('Minéral 89 serum', gtin13='3337875543248')}</head></html>"),
    "/p/mineral-89-serum": (200, f"<html><head><title>Minéral 89 serum 50ml – Apoteka</title>{_ld('Minéral 89 serum', gtin13='3337875543248')}</head></html>"),
    "/p/eyes": (200, "<html><head><title>Vichy Minéral 89 Eyes krema za oči</title></head></html>"),
    "/nema": (404, ""),
    "/zabranjeno": (403, ""),
    "/pada": (503, ""),
    "/stari-proizvod": (301, "/"),
    "/": (200, "<html><head><title>Vichy Srbija</title></head></html>"),
    "/velika": (200, "<html><head><title>Vichy Minéral 89 serum</title></head><body>" + "x" * 900_000 + "</body></html>"),
    "/srednja": (200, "<html><head><title>Vichy Minéral 89 serum</title></head><body>" + "x" * 300_000 + "</body></html>"),
}


class _Handler(http.server.BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self):  # noqa: N802
        _Handler.hits.append(self.path)
        path = self.path.split("?")[0]
        if path == "/kap":       # a page that sends one byte every half second (20 s in all)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", "40")
            self.end_headers()
            try:
                for _ in range(40):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.5)
            except OSError:
                pass
            return
        status, body = (301, "/" + path[3:] + "-cilj") if path.startswith("/r/") else \
            PAGES.get(path, (200, "<html><head><title>Stranica</title></head></html>"))
        self.send_response(status)
        if status == 301:
            self.send_header("Location", body)
            body = ""
        data = body.encode()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def site(monkeypatch):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def pin(url):   # every test name goes to the local server; "privatno.test" stands for a private address
        if "privatno.test" in url:
            raise UnsafeUrl("adresa privatno.test vodi u privatnu mrežu (10.0.0.1)")
        if "nepostoji.test" in url:
            raise UnsafeUrl("adresa nepostoji.test ne postoji: [Errno -2]")
        return "127.0.0.1"
    monkeypatch.setattr(webget, "check_public_url", pin)
    _Handler.hits.clear()
    yield f"http://vichy.test:{srv.server_address[1]}", f"http://apoteka.test:{srv.server_address[1]}"
    srv.shutdown()


def _verify(body, prods, found=()):
    return products.verify(body, prods, keep=set(), found=set(found), media={"vogue.com"})


def test_official_and_shop_link_are_judged_separately_with_one_request_each(site):
    brand, shop = site
    p = {**SERUM, "url": f"{brand}/mineral-89-serum", "shop_url": f"{shop}/p/mineral-89-serum", "shop": "Apoteka",
         "link_kind": "zvanicna_srbija"}
    body = (f"Lagani [Vichy Minéral 89 serum]({brand}/mineral-89-serum) je hit. Može se naći u [Apoteci]({shop}/p/mineral-89-serum). "
            f"Opet [isti]({brand}/mineral-89-serum/).")
    out_body, out, kept, notes = _verify(body, [p])
    assert out_body == body and not notes
    links = out[0]["links"]
    assert [x["role"] for x in links] == ["glavni", "drugi"] and [x["status"] for x in links] == ["potvrdjen", "potvrdjen"]
    assert out[0]["status"] == "potvrdjen" and out[0]["link_ok"] is True
    assert _Handler.hits.count("/mineral-89-serum") == 1 and _Handler.hits.count("/p/mineral-89-serum") == 1


def test_shop_with_other_gtin_or_other_product(site):
    brand, shop = site
    PAGES["/p/drugi-gtin"] = (200, f"<html><head><title>Minéral 89 serum</title>{_ld('Minéral 89 serum', gtin13='3337875543255')}</head></html>")
    p = {**SERUM, "url": f"{brand}/mineral-89-serum", "shop_url": f"{shop}/p/drugi-gtin"}
    _, out, _, _ = _verify(f"[A]({brand}/mineral-89-serum) i [B]({shop}/p/drugi-gtin)", [p])
    assert out[0]["links"][1]["status"] == "pogresan_proizvod" and out[0]["status"] == "pogresan_proizvod"
    p = {**SERUM, "url": f"{shop}/p/eyes"}
    _, out, _, _ = _verify(f"[A]({shop}/p/eyes)", [p])
    assert out[0]["status"] == "pogresan_proizvod" and "url" in out[0]          # wrong product: warning, link stays


def test_shop_link_not_in_text_is_not_opened(site):
    brand, shop = site
    p = {**SERUM, "url": f"{brand}/mineral-89-serum", "shop_url": f"{shop}/p/mineral-89-serum"}
    _, out, _, _ = _verify(f"[A]({brand}/mineral-89-serum)", [p])
    assert "/p/mineral-89-serum" not in _Handler.hits
    assert out[0]["links"][1]["status"] == "nije_provereno" and "nije u tekstu" in out[0]["links"][1]["note"]
    assert out[0]["status"] == "potvrdjen"


def test_error_statuses(site):
    brand, _ = site
    cases = {"/nema": ("nedostupan_link", True), "/zabranjeno": ("nije_provereno", False), "/pada": ("nije_provereno", False),
             "/stari-proizvod": ("nedostupan_link", False)}
    for path, (status, removed) in cases.items():
        url = f"{brand}{path}"
        body, out, _, _ = _verify(f"[Vichy Minéral 89 serum]({url})", [{**SERUM, "url": url}], found=[url])
        rec = out[0]["links"][0]
        assert rec["status"] == status, (path, rec)
        assert (url not in body) is removed, path
    _, out, _, _ = _verify(f"[A]({brand}/stari-proizvod)", [{**SERUM, "url": f"{brand}/stari-proizvod"}])
    assert "naslovnu" in out[0]["links"][0]["note"]
    _, out, _, _ = _verify(f"[A]({brand}/pada)", [{**SERUM, "url": f"{brand}/pada"}], found=[f"{brand}/pada"])
    assert out[0]["links"][0].get("retry") is True
    body, out, _, _ = _verify(f"[A]({brand}/zabranjeno)", [{**SERUM, "url": f"{brand}/zabranjeno"}])   # not found by search
    assert "zabranjeno" not in body and out[0]["links"][0]["removed"]


def test_private_and_missing_hosts_are_refused(site):
    for host in ("http://privatno.test/x", "http://nepostoji.test/x"):
        body, out, _, notes = _verify(f"[A]({host})", [{**SERUM, "url": host}])
        assert body == "A" and out[0]["links"][0]["status"] == "nedostupan_link" and "url_removed" in out[0]


def test_product_pages_read_up_to_768_kb_and_only_twelve(site, monkeypatch):
    brand, _ = site
    body, out, _, _ = _verify(f"[A]({brand}/velika) [B]({brand}/srednja)",
                              [{**SERUM, "url": f"{brand}/velika"}, {**SERUM, "name": "Minéral 89 serum", "url": f"{brand}/srednja"}])
    assert out[0]["links"][0]["status"] == "nije_provereno" and "prevelika" in out[0]["links"][0]["note"]
    assert f"{brand}/velika" in body                                                 # too large is not dead
    assert out[1]["links"][0]["status"] == "potvrdjen"                               # 300 KB page read in full
    limits = []
    real = products.open_link
    monkeypatch.setattr(products, "open_link", lambda url, limit=products.LINK_LIMIT, stats=None, **kw: (limits.append(limit), real(url, limit, stats, **kw))[1])
    prods = [{"brand": "B", "name": f"Proizvod {i}", "url": f"{brand}/x{i}"} for i in range(14)]
    _verify(" ".join(f"[P{i}]({brand}/x{i})" for i in range(14)) + f" [ostalo]({brand}/ostalo)", prods)
    assert limits.count(products.PRODUCT_PAGE_LIMIT) == 12 and limits.count(products.LINK_LIMIT) == 3


def test_never_more_than_thirty_requests(site):
    brand, _ = site
    _verify(" ".join(f"[L{i}]({brand}/l{i})" for i in range(40)), [])
    assert len(_Handler.hits) == products.MAX_CHECKS


# ------------------------------------------------------------------ citations
CITED = (
    "Serum je lagan ([vichy.rs](https://www.vichy.rs/mineral-89?utm_source=openai)). Kupci ga vole "
    "([vichy.rs](https://www.vichy.rs/recenzije?utm_source=openai)).\n\n"
    "[Vichy Minéral 89](https://www.vichy.rs/mineral-89) je u prodaji ([vichy.rs](https://www.vichy.rs/mineral-89?utm_source=openai)). "
    "Prema istraživanju ([studija.org](https://user:tajna@studija.org/r?token=abc123&sig=xyz&strana=2&utm_source=openai)).\n"
)


def test_citations_are_recorded_masked_and_never_removed():
    cites = products.citations(CITED)
    assert [c["paragraph"] for c in cites] == [1, 1, 2, 2]
    assert cites[0]["domain"] == "vichy.rs" and cites[0]["in_parens"] and cites[0]["openai"]
    assert cites[0]["sentence"].startswith("Serum je lagan")
    assert not cites[1]["maybe_redundant"]                         # same domain, another page: not redundant
    assert cites[2]["maybe_redundant"]                             # the same page is linked in the product's name
    assert not cites[3]["maybe_redundant"]
    s = cites[3]["url"]
    assert "tajna" not in s and "user" not in s and "abc123" not in s and "xyz" not in s and "strana=2" in s
    assert "utm_source=openai" in cites[0]["url"]


def test_verify_never_changes_working_links_or_utm(site):
    brand, _ = site
    body = f"Lagan ([vichy.test]({brand}/mineral-89-serum?utm_source=openai)) i [Vichy Minéral 89 serum]({brand}/mineral-89-serum)."
    out_body, _, kept, _ = _verify(body, [{**SERUM, "url": f"{brand}/mineral-89-serum"}])
    assert out_body == body and any("utm_source=openai" in k for k in kept)


# ------------------------------------------------------------------ owner's warning and QC payload
def test_link_check_is_low_and_never_blocking():
    v = {"body_md": "## H\n\n" + "reč " * 450, "sources": [{"url": "https://a.rs/1"}], "headline": "x", "slug": "x-unik-1",
         "extra": {"products": [{"brand": "Vichy", "name": "M89", "status": "pogresan_proizvod"},
                                {"brand": "Dior", "name": "Glow", "status": "bez_linka", "unreported": True},
                                {"brand": "X", "name": "Y", "status": "bez_linka", "unreported": False}]}}
    c = next(x for x in checks.run(v, "article") if x["check"] == "product_links")
    assert not c["ok"] and c["severity"] == "low" and "Pogrešan proizvod" in c["message"] and "X Y" not in c["message"]


# ------------------------------------------------------------------ the revision guard
BODY = "## Serum\n\n" + "Lagana tekstura i prijatan miris za svaki dan. " * 60


def _qc_article(body=BODY, extra=None):
    cat = db.val("select id from categories where slug = 'lepota'") or db.val("select id from categories limit 1")
    a = db.one("insert into articles(kind, title, category_id, state) values ('article', 'Serumi', %s, 'qc_review') returning id", [cat])
    extra = {"products": [{"brand": "Vichy", "name": "Minéral 89", "url": "https://www.vichy.rs/m89", "status": "pogresan_proizvod",
                           "links": [{"role": "glavni", "url": "https://www.vichy.rs/m89", "status": "pogresan_proizvod",
                                      "note": "stranica je o drugom proizvodu", "title": "Vichy Minéral 89 Eyes krema za oči"}]},
                          {"brand": "La Roche-Posay", "name": "Hyalu B5", "status": "bez_linka", "unreported": True}],
             "citations": [{"domain": "vichy.rs", "url": "https://www.vichy.rs/x?utm_source=openai", "sentence": "s", "paragraph": 1,
                            "maybe_redundant": False}]} if extra is None else extra
    db.exec("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description,
               sources, extra) values (%s, 0, 'agent', 'Serumi', %s, %s, 'Serumi za zimu', %s, %s, %s)""",
            [a["id"], body, "serumi-" + str(a["id"])[:8], "m" * 150, Jsonb([{"url": "https://a.rs/1", "title": "A"}]), Jsonb(extra)])
    from tests.test_gate import give_cover
    give_cover(str(a["id"]))   # since PR 41 a text needs a cover photo to be approved
    return str(a["id"])


def _run_qc(monkeypatch, aid, out):
    ag = db.one("select id, active_version_id from agents where key = 'quality_control'")
    run_id = str(db.one("""insert into agent_runs(agent_id, version_id, trigger, status, provider, model)
                           values (%s, %s, 'test', 'succeeded', 'openai', 'gpt-6.1-terra') returning id""",
                        [ag["id"], ag["active_version_id"]])["id"])
    seen = {}

    def fake(key, **kw):
        seen.update(kw)
        return RunResult(run_id, {"scores": {}, "risk_level": "low", "summary": "s", **out}, False, 0.01, "openai", "m")
    monkeypatch.setattr(h, "run_agent", fake)
    r = h.review(aid)
    tasks = db.val("select count(*) from tasks where article_id = %s and kind = 'revision'", [aid])
    return r, tasks, seen


LINK_ISSUE = {"severity": "medium", "type": "link", "location": "Vichy Minéral 89",
              "problem": "Link vodi na drugi proizvod, ne na Minéral 89."}
REVIEW = [{"product": "Vichy Minéral 89", "link": "https://www.vichy.rs/m89", "status": "pogresan_proizvod", "note": "Eyes"}]


def test_dusan_gets_products_and_citations(monkeypatch):
    aid = _qc_article()
    _, _, seen = _run_qc(monkeypatch, aid, {"recommendation": "pass", "issues": []})
    art = seen["task"]["article"]
    assert art["product_checks"][0]["status"] == "pogresan_proizvod" and art["product_checks"][0]["links"]
    assert art["citations"][0]["domain"] == "vichy.rs"


def test_link_only_revise_does_not_start_a_paid_revision(monkeypatch):
    aid = _qc_article()
    r, tasks, _ = _run_qc(monkeypatch, aid, {"recommendation": "revise", "issues": [LINK_ISSUE], "product_review": REVIEW})
    assert r["recommendation"] == "revise" and r["next"] == "visuals" and tasks == 0      # Dušan's word stays
    assert db.val("""select q.recommendation from quality_reviews q join article_versions v on v.id = q.article_version_id
                     where v.article_id = %s""", [aid]) == "revise"
    meta = db.val("select meta from articles where id = %s", [aid])
    assert "preporuka ostaje" in meta["qc_link_note"] and "odluka je tvoja" in meta["qc_link_note"]
    item = meta["product_review"]["items"][0]
    assert item["studio"] == "pogresan_proizvod" and item["dusan"] == "pogresan_proizvod" and item["shown"] == "pogresan_proizvod"


@pytest.mark.parametrize("other", [
    {"severity": "medium", "type": "tacnost", "location": "uvod", "problem": "Netačan podatak o sastavu seruma."},
    {"severity": "high", "type": "zdravlje", "location": "pasus 2", "problem": "Tvrdnja da serum leči ekcem."},
    {"severity": "medium", "type": "link", "location": "uvod", "problem": "Tvrdnja o 40% popusta nije potkrepljena."},
])
def test_other_serious_problems_still_revise(monkeypatch, other):
    aid = _qc_article()
    r, tasks, _ = _run_qc(monkeypatch, aid, {"recommendation": "revise", "issues": [LINK_ISSUE, other], "product_review": REVIEW})
    assert r["recommendation"] == "revise" and r["next"] == "revision" and tasks == 1
    note = (db.val("select meta from articles where id = %s", [aid]) or {}).get("qc_link_note", "")
    assert "nije pokrenuta" not in note             # never softened; at most the reason why it was kept


def test_reject_with_link_stays_reject(monkeypatch):
    aid = _qc_article()
    r, tasks, _ = _run_qc(monkeypatch, aid, {"recommendation": "reject", "issues": [LINK_ISSUE], "product_review": REVIEW})
    assert r["recommendation"] == "reject" and tasks == 0
    assert "ne preporučuje" in db.val("select meta->>'qc_warning' from articles where id = %s", [aid])


def test_high_automatic_check_still_blocks(monkeypatch):
    aid = _qc_article(body=BODY + " Ћирилица.")
    r, tasks, _ = _run_qc(monkeypatch, aid, {"recommendation": "revise", "issues": [LINK_ISSUE], "product_review": REVIEW})
    assert r["recommendation"] == "revise" and tasks == 1


def test_dusan_confirmed_never_hides_studio_doubt():
    items = h.link_review([{"brand": "Dior", "name": "Glow", "status": "nepotvrdjena_varijanta"}],
                          [{"product": "Dior Glow", "status": "potvrdjen", "note": "isto"}])
    assert items[0]["shown"] == "nepotvrdjena_varijanta"


# ------------------------------------------------------------------ the free re-check
def test_recheck_is_free_and_keeps_the_text(site, owner, monkeypatch):
    brand, _ = site
    body = f"[Vichy Minéral 89 serum]({brand}/mineral-89-serum) i [nestao]({brand}/nema)."
    aid = _qc_article(body=body, extra={"products": [{**SERUM, "url": f"{brand}/mineral-89-serum"}]})
    before = db.one("select body_md, content_hash from article_versions where article_id = %s", [aid])
    calls = db.val("select count(*) from agent_runs")
    from app.security import hash_password
    db.exec("""insert into app_users(email, name, password_hash, role) values ('owner-links@test.rs', 'V', %s, 'owner')
               on conflict (email) do nothing""", [hash_password("Lozinka-123")])
    c = TestClient(app)
    tok = c.post("/api/auth/login", json={"email": "owner-links@test.rs", "password": "Lozinka-123"}).json()["token"]
    r = c.post(f"/api/articles/{aid}/link-check", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["products"][0]["status"] == "potvrdjen" and "Link ne prolazi proveru" in res["notes"][0]
    after = db.one("select body_md, content_hash from article_versions where article_id = %s", [aid])
    assert after == before and db.val("select count(*) from agent_runs") == calls          # no AI call, text unchanged
    assert db.val("select meta->'link_recheck'->>'version_id' from articles where id = %s", [aid])


# ================================================================== owner's review of c71f285 (2026-12-19)
def _rows(status="pogresan_proizvod"):
    return [{"product": "Vichy Minéral 89", "role": "glavni", "url": "https://www.vichy.rs/m89", "studio": status,
             "dusan": status, "shown": status}]


@pytest.mark.parametrize("issue", [
    {"severity": "high", "type": "link", "location": "Vichy Minéral 89", "problem": "Tekst tvrdi da serum leči akne; link je ok."},
    {"severity": "medium", "type": "link", "location": "Vichy Minéral 89", "problem": "Sastav seruma je netačno naveden na linku."},
    {"severity": "medium", "type": "link", "location": "Vichy Minéral 89", "problem": "Proizvod je opisan kao dostupan u Srbiji."},
    {"severity": "medium", "type": "link", "location": "Vichy Minéral 89", "problem": "Opis proizvoda je preteran."},
])
def test_mislabelled_claim_with_product_name_keeps_the_recommendation(issue):
    decision, doubts = h.link_issue_decision([issue], _rows())
    assert decision == "keep" and doubts


def test_link_issue_about_a_confirmed_link_is_doubtful():
    issue = {"severity": "medium", "type": "link", "location": "Vichy Minéral 89", "problem": "Link vodi na pogrešnu stranicu."}
    assert h.link_issue_decision([issue], _rows("potvrdjen"))[0] == "keep"
    assert h.link_issue_decision([issue], _rows())[0] == "hold"
    unavailable = {**issue, "problem": "Link je nedostupan (404)."}
    assert h.link_issue_decision([unavailable], _rows("nedostupan_link"))[0] == "hold"   # "nedostupan" is no claim


def test_mislabelled_health_claim_goes_to_revision_with_reason(monkeypatch):
    aid = _qc_article()
    bad = {"severity": "high", "type": "link", "location": "Vichy Minéral 89", "problem": "Serum leči ekcem, piše uz link."}
    r, tasks, _ = _run_qc(monkeypatch, aid, {"recommendation": "revise", "issues": [bad], "product_review": REVIEW})
    assert r["recommendation"] == "revise" and tasks == 1
    assert "zadržana" in db.val("select meta->>'qc_link_note' from articles where id = %s", [aid])


def test_product_page_that_is_also_a_source_is_checked_once_and_kept(site):
    brand, _ = site
    url = f"{brand}/mineral-89-serum"
    body, out, _, _ = products.verify(f"[Vichy Minéral 89 serum]({url})", [{**SERUM, "url": url}], keep={url}, found=set(),
                                      media=set())
    rec = out[0]["links"][0]
    assert rec["status"] == "potvrdjen" and rec["source"] and url in body
    assert _Handler.hits.count("/mineral-89-serum") == 1
    gone = f"{brand}/nema"
    body, out, _, notes = products.verify(f"[Vichy Minéral 89 serum]({gone})", [{**SERUM, "url": gone}], keep={gone},
                                          found=set(), media=set())
    rec = out[0]["links"][0]
    assert gone in body and not notes and rec["status"] == "nedostupan_link" and "izvor teksta" in rec["note"]
    assert out[0]["link_ok"] is True and not rec["removed"]


def test_dusan_rating_is_tied_to_each_link():
    prod = {"brand": "Vichy", "name": "Minéral 89", "status": "pogresan_proizvod",
            "links": [{"role": "glavni", "url": "https://www.vichy.rs/m89", "status": "nije_provereno"},
                      {"role": "drugi", "url": "https://apoteka.rs/p/m89", "status": "pogresan_proizvod"}]}
    rows = h.link_review([prod], [
        {"product": "Vichy Minéral 89", "link": "https://www.vichy.rs/m89", "status": "potvrdjen", "note": "isto"},
        {"product": "Vichy Minéral 89", "link": "https://apoteka.rs/p/m89?utm_source=openai", "status": "potvrdjen"}])
    off, shop = rows[0], rows[1]
    assert (off["role"], off["dusan"], off["shown"]) == ("glavni", "potvrdjen", "nije_provereno")    # never confirmed unseen
    assert (shop["role"], shop["dusan"], shop["shown"]) == ("drugi", "potvrdjen", "pogresan_proizvod")
    # incomplete answer: no address for a product with two links, a rating without status, an unknown product
    rows = h.link_review([prod], [{"product": "Vichy Minéral 89", "status": "potvrdjen"}, {"product": "Vichy Minéral 89"},
                                  {"product": "Nepoznat proizvod", "status": "potvrdjen", "link": "https://x.rs/a"}])
    assert [r["dusan"] for r in rows[:2]] == ["", ""] and [r["shown"] for r in rows[:2]] == ["nije_provereno", "pogresan_proizvod"]
    extra = [r for r in rows if r.get("unmatched")]
    assert len(extra) == 2 and all(r["shown"] == "nije_provereno" for r in extra)
    one = {"brand": "Dior", "name": "Glow", "status": "potvrdjen", "links": [{"role": "glavni", "url": "https://dior.com/g", "status": "potvrdjen"}]}
    assert h.link_review([one], [{"product": "Dior Glow", "status": "nepotvrdjena_varijanta"}])[0]["shown"] == "nepotvrdjena_varijanta"


@pytest.mark.parametrize("path,kind", [("/nema", "gone"), ("/zabranjeno", "blocked"), ("/pada", "temporary")])
def test_citation_is_never_removed_whatever_the_page_answers(site, path, kind):
    brand, _ = site
    body = f"Serum je lagan ([vichy.test]({brand}{path}?utm_source=openai)). Kraj."
    report: dict = {}
    out, _, _, notes = products.verify(body, [], keep=set(), found=set(), media=set(), report=report)
    assert out == body and "ostaje u tekstu" in notes[0]
    c = products.citations(out, report["links"])[0]
    assert c["check"]["kind"] == kind and c["check"]["warning"] and c["sentence"].startswith("Serum je lagan")


def test_unsafe_citation_is_not_opened_and_stays(site):
    body = "Prema izvoru ([privatno.test](http://privatno.test/r?token=abc)). Kraj."
    report: dict = {}
    out, _, _, notes = products.verify(body, [], keep=set(), found=set(), media={"privatno.test"}, report=report)
    assert out == body and not _Handler.hits
    out, _, _, notes = products.verify(body, [], keep=set(), found=set(), media=set(), report=report)
    c = products.citations(out, report["links"])[0]
    assert out == body and c["check"]["kind"] == "unsafe" and "abc" not in c["url"] and not _Handler.hits


def test_network_counts_addresses_redirects_and_fallback(site, monkeypatch):
    brand, _ = site
    report: dict = {}
    products.verify(" ".join(f"[L{i}]({brand}/r/a{i})" for i in range(35)), [], keep=set(), found=set(), media=set(),
                    report=report)
    assert report["network"]["opened"] == products.MAX_CHECKS == 30
    assert report["network"]["redirects"] == 30 and len(_Handler.hits) == 60        # 30 addresses, 60 real requests
    _Handler.hits.clear()
    real = webget._curl_once

    def reached_then_failed(*a, **k):       # curl reaches the server and then fails: webget retries once with httpx
        real(*a, **k)
        raise RuntimeError("curl prekinut")
    monkeypatch.setattr(webget, "_curl_once", reached_then_failed)
    report = {}
    products.verify(" ".join(f"[L{i}]({brand}/f{i})" for i in range(3)), [], keep=set(), found=set(), media=set(), report=report)
    if webget.curl_requests is not None:
        assert report["network"]["opened"] == 3 and len(_Handler.hits) == 6


def test_recheck_refreshes_meta_only_and_keeps_dusans_earlier_rating(site, monkeypatch):
    brand, _ = site
    body = f"[Vichy Minéral 89 serum]({brand}/mineral-89-serum) ([vichy.test]({brand}/nema))."
    aid = _qc_article(body=body, extra={"products": [{**SERUM, "url": f"{brand}/mineral-89-serum", "status": "nije_provereno",
                                                       "links": [{"role": "glavni", "url": f"{brand}/mineral-89-serum",
                                                                  "status": "nije_provereno"}]}]})
    _run_qc(monkeypatch, aid, {"recommendation": "pass", "issues": [],
                               "product_review": [{"product": "Vichy Minéral 89 serum", "link": f"{brand}/mineral-89-serum",
                                                   "status": "potvrdjen", "note": "ok"}]})
    before = db.one("select a.meta->'product_review' pr, v.body_md, v.id from articles a join article_versions v on v.id = a.current_version_id where a.id = %s", [aid])
    from app.security import hash_password
    db.exec("""insert into app_users(email, name, password_hash, role) values ('owner-links@test.rs', 'V', %s, 'owner')
               on conflict (email) do nothing""", [hash_password("Lozinka-123")])
    c = TestClient(app)
    tok = c.post("/api/auth/login", json={"email": "owner-links@test.rs", "password": "Lozinka-123"}).json()["token"]
    res = c.post(f"/api/articles/{aid}/link-check", headers={"Authorization": f"Bearer {tok}"}).json()
    after = db.one("select a.meta->'product_review' pr, v.body_md, v.id from articles a join article_versions v on v.id = a.current_version_id where a.id = %s", [aid])
    assert after == before                                  # same version, same text, Dušan's rating untouched
    assert res["checked_at"] > before["pr"]["reviewed_at"] and res["citations"][0]["check"]["kind"] == "gone"
    assert db.val("select count(*) from audit_logs where action = 'article.link_check' and entity_id = %s", [aid]) == 1


# ================================================================== owner's second review of 476cf96 (2026-12-19)
def _rows2():
    return [{"product": "Vichy Minéral 89", "role": "glavni", "url": "https://www.vichy.rs/m89", "studio": "pogresan_proizvod",
             "dusan": "pogresan_proizvod", "shown": "pogresan_proizvod", "title": "Vichy Minéral 89 Eyes krema za oči"}]


@pytest.mark.parametrize("text", [
    "Link za Vichy Minéral 89 vodi na stranicu koja kaže da serum izaziva osip",
    "Link za Vichy Minéral 89 vodi na stranicu, a tekst obećava vidljive rezultate za sedam dana",
    "Link za Vichy Minéral 89 vodi na stranicu; serum nije pogodan za trudnice",
    "Link za Vichy Minéral 89: proizvod je u tekstu opisan kao najbolji na svetu",
])
def test_claim_in_other_words_keeps_the_recommendation(text):
    decision, doubts = h.link_issue_decision([{"severity": "medium", "type": "link", "location": "Vichy Minéral 89",
                                               "problem": text}], _rows2())
    assert decision == "keep" and "nije samo tehnički" in doubts[0] or "tvrdnju" in doubts[0]


@pytest.mark.parametrize("text", [
    "Link za Vichy Minéral 89 vodi na pogrešan proizvod.",
    "Link za Vichy Minéral 89 je nedostupan (404), zameni ga zvaničnom stranicom.",
    "Link za Vichy Minéral 89 vodi na drugu nijansu proizvoda.",
    "Link https://www.vichy.rs/m89 preusmerava na naslovnu stranu.",
])
def test_purely_technical_link_problem_is_a_warning(text):
    assert h.link_issue_decision([{"severity": "medium", "type": "link", "location": "Vichy Minéral 89", "problem": text}],
                                 _rows2())[0] == "hold"


def test_osip_example_starts_the_revision(monkeypatch):
    aid = _qc_article()
    bad = {"severity": "medium", "type": "link", "location": "Vichy Minéral 89",
           "problem": "Link za Vichy Minéral 89 vodi na stranicu koja kaže da serum izaziva osip"}
    r, tasks, _ = _run_qc(monkeypatch, aid, {"recommendation": "revise", "issues": [bad], "product_review": REVIEW})
    assert r["recommendation"] == "revise" and tasks == 1
    assert "osip" in db.val("select meta->>'qc_link_note' from articles where id = %s", [aid])


@pytest.mark.parametrize("path,kind,warn", [("/mineral-89-serum", "ok", False), ("/nema", "gone", True),
                                            ("/zabranjeno", "blocked", True), ("/pada", "temporary", True)])
def test_citation_that_is_a_source_is_really_checked(site, path, kind, warn):
    brand, _ = site
    url = f"{brand}{path}?utm_source=openai"
    body = f"Serum je lagan ([vichy.test]({url})). Kraj."
    report: dict = {}
    out, _, _, notes = products.verify(body, [], keep={url}, found=set(), media=set(), report=report)
    c = products.citations(out, report["links"])[0]
    assert out == body and c["check"]["kind"] == kind and c["check"]["warning"] is warn
    assert c["sentence"].startswith("Serum je lagan") and c["paragraph"] == 1
    assert bool(notes) is warn


def test_citation_never_opened_is_not_shown_as_checked(site):
    body = "Serum ([vogue.com](https://www.vogue.com/a)) i ([cliche.rs](https://cliche.rs/x))."
    report: dict = {}
    out, _, _, _ = products.verify(body, [], keep=set(), found=set(), media={"vogue.com"}, report=report)
    cites = products.citations(out, report["links"])
    assert out == body and [c["check"]["kind"] for c in cites] == ["not_checked", "not_checked"]
    assert all(c["check"]["note"] == "nije provereno" for c in cites)
    assert products.citations(body)[0]["check"]["kind"] == "not_checked"


def test_unsafe_visible_links_are_found_never_removed():
    body = ("Prema ([izvor.rs](https://user:tajna@izvor.rs/a)) i ([cdn.rs](https://cdn.rs/f?token=abc&x=1)), "
            "pa ([10.0.0.5](http://10.0.0.5/admin)), ([intranet](http://wiki.internal/p)), ([shop.rs](https://shop.rs/p?key=leto)) "
            "i [Dior](https://www.dior.com/x).")
    found = products.unsafe_links(body)
    assert [(f["text"], f["level"]) for f in found] == [("izvor.rs", "opasno"), ("cdn.rs", "opasno"), ("10.0.0.5", "opasno"),
                                                        ("intranet", "opasno"), ("shop.rs", "provera")]
    assert all("tajna" not in f["url"] and "abc" not in f["url"] and "leto" not in f["url"] for f in found)
    priv = {products.norm("https://dns-privatno.rs/x"): {"kind": "unsafe", "code": "adresa x vodi u privatnu mrežu (10.0.0.1)"}}
    other = {products.norm("https://dns-privatno.rs/x"): {"kind": "unsafe", "code": "nedozvoljena adresa"}}
    assert products.unsafe_links("[dns-privatno.rs](https://dns-privatno.rs/x)", checked=priv)[0]["level"] == "opasno"
    assert products.unsafe_links("[dns-privatno.rs](https://dns-privatno.rs/x)", checked=other)[0]["level"] == "provera"


@pytest.mark.parametrize("url", ["https://a.rs/x?password=abc123", "https://a.rs/x?refresh_token=abc123",
                                 "https://a.rs/x?client_secret=abc123", "https://a.rs/x#access_token=abc123"])
def test_secrets_are_dangerous_and_never_stored(url):
    f = products.unsafe_links(f"[a.rs]({url})")[0]
    assert f["level"] == "opasno" and "abc123" not in f["url"] and "abc123" not in products.mask(url)


def test_empty_secret_name_only_needs_a_look():
    assert products.unsafe_links("[a.rs](https://a.rs/x?token=)")[0]["level"] == "provera"


def _awaiting(body):
    aid = _qc_article(body=BODY + "\n\n" + body)
    db.exec("update articles set state = 'awaiting_approval' where id = %s", [aid])
    return aid


def test_dangerous_link_is_never_approved_even_when_ticked(owner):
    from app.services import publishing
    aid = _awaiting("Prema ([cdn.rs](https://cdn.rs/f?token=abc)).")
    for ok in (False, True):
        with pytest.raises(publishing.ApprovalError, match="ne sme na portal"):
            publishing.approve_article(aid, owner, confirm_link_review=ok)
    assert db.val("select state::text from articles where id = %s", [aid]) == "awaiting_approval"
    assert "token=abc" in db.val("select body_md from article_versions where article_id = %s", [aid])   # never changed


def test_link_that_may_hold_a_secret_needs_her_look(owner):
    from app.services import publishing
    aid = _awaiting("Prema ([shop.rs](https://shop.rs/p?session=jesen)).")
    with pytest.raises(publishing.ApprovalError, match="potvrdi"):
        publishing.approve_article(aid, owner)
    publishing.approve_article(aid, owner, confirm_link_review=True)
    assert db.val("select state::text from articles where id = %s", [aid]) == "approved"
    det = db.val("select details from audit_logs where action = 'article.approved' and entity_id = %s", [aid])
    assert det["confirmed_link_review"][0]["text"] == "shop.rs" and "jesen" not in str(det)
    clean = _qc_article()
    db.exec("update articles set state = 'awaiting_approval' where id = %s", [clean])
    publishing.approve_article(clean, owner)                                     # nothing to confirm: as before
    assert db.val("select state::text from articles where id = %s", [clean]) == "approved"


def test_removing_the_secret_keeps_the_original_in_history(owner):
    from app.services import publishing
    aid = _awaiting("Prema ([cdn.rs](https://cdn.rs/f?token=abc)).")
    old = db.val("select body_md from article_versions where article_id = %s", [aid])
    publishing.edit_article(aid, owner, {"body_md": old.replace("?token=abc", "")}, "Uklonjen tajni deo linka")
    bodies = [r["body_md"] for r in db.all("select body_md from article_versions where article_id = %s order by version_no", [aid])]
    assert len(bodies) == 2 and "token=abc" in bodies[0] and "token" not in bodies[1]
    db.exec("update articles set state = 'awaiting_approval' where id = %s and state <> 'awaiting_approval'", [aid])
    publishing.approve_article(aid, owner)
    assert db.val("select state::text from articles where id = %s", [aid]) == "approved"
    assert "abc" not in products.mask_dangerous(bodies[0]) and "cdn.rs/f" in products.mask_dangerous(bodies[0])


def test_approve_all_never_approves_a_dangerous_link(owner, monkeypatch):
    from app.services import newsroom
    aid = _awaiting("Prema ([cdn.rs](https://cdn.rs/f?token=abc)).")
    monkeypatch.setattr(newsroom, "presentation", lambda mid: {"plan": [{"id": aid}]})
    res = newsroom.approve_all("m", [{"id": aid, "kind": "article", "when": "2030-01-01T10:00:00+01:00"}], owner)
    assert res["approved"] == 0 and "ne sme na portal" in res["errors"][0]["error"]
    assert db.val("select state::text from articles where id = %s", [aid]) == "awaiting_approval"


def _old_approval(aid, owner):
    """An approval given before this rule existed (written directly, as the database allows)."""
    vid = db.val("select current_version_id from articles where id = %s", [aid])
    h_ = db.val("select article_publish_hash(%s)", [vid])
    db.exec("""insert into approvals(content_type, article_id, article_version_id, channel, content_hash, decision, approver_id)
               values ('article', %s, %s, 'website', %s, 'approved', %s)""", [aid, vid, h_, owner["id"]])
    db.exec("update articles set state = 'approved' where id = %s", [aid])


def test_scheduled_publication_stops_on_a_dangerous_link(owner):
    from datetime import datetime, timedelta, timezone
    from app.services import publishing
    aid = _awaiting("Prema ([cdn.rs](https://cdn.rs/f?token=abc)).")
    _old_approval(aid, owner)
    job = publishing.schedule_article(aid, owner, datetime.now(timezone.utc) + timedelta(minutes=5))["job_id"]
    db.exec("update publication_jobs set scheduled_for = now() - interval '1 minute' where id = %s", [job])
    res = publishing.process_job(job)
    assert res["reason"] == "unsafe_link" and "abc" not in res["error"]
    assert db.val("select state::text from publication_jobs where id = %s", [job]) == "failed"
    assert not db.val("select count(*) from publications where content_key = %s", [aid])


def test_edit_after_approval_needs_a_new_approval_and_keeps_history(owner):
    """Existing flow, checked (round 3, point 2): a new version invalidates the approval, cancels the scheduled job and
    sends the text back for approval; the publish gate also compares version and hash."""
    from datetime import datetime, timedelta, timezone
    from app.services import publishing
    aid = _awaiting("Kraj.")
    out = publishing.approve_article(aid, owner, scheduled_for=datetime.now(timezone.utc) + timedelta(hours=2))
    job = out["job"]["job_id"]
    assert db.val("select state::text from articles where id = %s", [aid]) == "scheduled"
    old = db.val("select body_md from article_versions where article_id = %s", [aid])
    publishing.edit_article(aid, owner, {"body_md": old + " Dodato posle odobrenja."})
    assert db.val("select state::text from articles where id = %s", [aid]) in ("awaiting_approval", "needs_human_decision")
    assert db.val("select state::text from publication_jobs where id = %s", [job]) == "cancelled"
    assert not db.val("select bool_or(valid) from approvals where article_id = %s", [aid])
    assert db.val("select count(*) from article_versions where article_id = %s", [aid]) == 2
    with pytest.raises(Exception, match="final"):          # a cancelled job can never be brought back by hand
        db.exec("update publication_jobs set state = 'pending' where id = %s", [job])
    with pytest.raises(publishing.ApprovalError, match="Nema važećeg odobrenja"):
        publishing.schedule_article(aid, owner, datetime.now(timezone.utc) + timedelta(hours=3))


def test_unsafe_link_is_a_low_check_only():
    v = {"body_md": "## H\n\n" + "reč " * 450 + " ([cdn.rs](https://cdn.rs/f?token=abc))", "sources": [{"url": "https://a.rs/1"}],
         "headline": "x", "slug": "x-unik-2", "extra": {}}
    c = next(x for x in checks.run(v, "article") if x["check"] == "unsafe_links")
    assert not c["ok"] and c["severity"] == "low" and "abc" not in c["message"]


# --- review 2026-12-19, round 2, point 4: one time budget for all link checks of a text (no limit raised)

def test_time_budget_stops_new_addresses_and_keeps_citations(site, monkeypatch):
    brand, _ = site
    monkeypatch.setattr(products, "TIME_BUDGET_S", 0)
    report: dict = {}
    body = f"[Vichy Minéral 89 serum]({brand}/mineral-89-serum) ([vichy.test]({brand}/clanak))"
    out, prods, _, _ = products.verify(body, [{**SERUM, "url": f"{brand}/mineral-89-serum"}], keep=set(),
                                       found={f"{brand}/mineral-89-serum"}, media=set(), report=report)
    assert not _Handler.hits and report["network"]["opened"] == 0 and report["network"]["out_of_time"] == 2
    link = prods[0]["links"][0]
    assert link["status"] == "nije_provereno" and "isteklo vreme" in link["note"]
    assert "([vichy.test](" in out and f"[Vichy Minéral 89 serum]({brand}/mineral-89-serum)" in out   # found by search: kept
    c = products.citations(out, report["links"])[0]
    assert c["check"]["kind"] == "limit"


def test_time_budget_stops_between_redirects(site):
    brand, _ = site
    r = products.open_link(f"{brand}/r/x", deadline=1.0)       # long past: the first answer is read, no redirect followed
    assert r["kind"] == "limit" and r["alive"] is None and _Handler.hits == ["/r/x"]


def test_network_report_has_elapsed_seconds(site):
    brand, _ = site
    report: dict = {}
    products.verify(f"[a]({brand}/mineral-89-serum)", [], keep=set(), found=set(), media=set(), report=report)
    assert report["network"]["seconds"] >= 0 and report["network"]["out_of_time"] == 0


def test_slow_page_is_stopped_at_the_deadline_without_a_second_client(site):
    brand, _ = site
    t0 = time.monotonic()
    r = products.open_link(f"{brand}/kap", deadline=time.monotonic() + 1.5)
    took = time.monotonic() - t0
    assert r["kind"] == "temporary" and r["alive"] is None and took < 5
    if webget.curl_requests is not None:
        assert _Handler.hits == ["/kap"]          # after the deadline httpx is not tried



# ================================================================== owner's third review of 345b607 (2026-12-19)
@pytest.mark.parametrize("title,url,text", [
    # the outside page's title holds the disputed words: they are not proof of a technical problem
    ("Vichy Minéral 89 izaziva osip kod osetljive kože", "https://www.vichy.rs/m89",
     "Link za Vichy Minéral 89 vodi na stranicu: izaziva osip kod osetljive kože"),
    # words that only the page title explains ("Eyes krema za oči"): in doubt, Dušan's recommendation stays
    ("Vichy Minéral 89 Eyes krema za oči", "https://www.vichy.rs/m89", "Link vodi na Minéral 89 Eyes krema za oči."),
    # the address path is outside text too
    ("", "https://www.vichy.rs/serum-izaziva-osip", "Link za Vichy Minéral 89 vodi na serum izaziva osip"),
])
def test_outside_page_text_is_never_proof_of_a_technical_problem(title, url, text):
    rows = [{**_rows2()[0], "title": title, "url": url}]
    decision, doubts = h.link_issue_decision([{"severity": "medium", "type": "link", "location": "Vichy Minéral 89",
                                               "problem": text}], rows)
    assert decision == "keep" and doubts


def test_disputed_page_title_keeps_dusans_revise_in_the_full_flow(monkeypatch):
    aid = _qc_article()
    bad = {"severity": "medium", "type": "link", "location": "Vichy Minéral 89",
           "problem": "Link vodi na Minéral 89 Eyes krema za oči."}
    r, tasks, _ = _run_qc(monkeypatch, aid, {"recommendation": "revise", "issues": [bad], "product_review": REVIEW})
    assert r["recommendation"] == "revise" and tasks == 1



# ================================================================== owner's fourth review of 7a24fbc (2026-12-19)
def test_dusans_words_alone_never_hold_the_revision():
    """Studio did not find the link wrong itself (not checked / confirmed): however technical Dušan's words are, the
    revision is not held."""
    issue = {"severity": "medium", "type": "link", "location": "Vichy Minéral 89", "problem": "Link vodi na pogrešan proizvod."}
    for studio in ("nije_provereno", "potvrdjen", "nepotvrdjena_varijanta", "bez_linka"):
        rows = [{**_rows()[0], "studio": studio, "dusan": "pogresan_proizvod", "shown": "pogresan_proizvod"}]
        decision, doubts = h.link_issue_decision([issue], rows)
        assert decision == "keep" and "Studio sam utvrdio" in doubts[0]


@pytest.mark.parametrize("issues", [
    # mixed: one link issue Studio confirms, one about another product Studio found fine
    [{"severity": "medium", "type": "link", "location": "Vichy Minéral 89", "problem": "Link vodi na pogrešan proizvod."},
     {"severity": "medium", "type": "link", "location": "Hyalu B5", "problem": "Link vodi na pogrešan proizvod."}],
    # mixed: a link issue and a serious style issue
    [{"severity": "medium", "type": "link", "location": "Vichy Minéral 89", "problem": "Link vodi na pogrešan proizvod."},
     {"severity": "medium", "type": "stil", "location": "uvod", "problem": "Uvod je predug."}],
    # mislabelled the other way: a link problem typed as a health issue still goes the normal way
    [{"severity": "high", "type": "zdravlje", "location": "Vichy Minéral 89", "problem": "Link vodi na pogrešan proizvod."}],
    # mislabelled: a claim typed as a link
    [{"severity": "medium", "type": "link", "location": "Vichy Minéral 89", "problem": "Link: serum smanjuje bore za 50%."}],
])
def test_mixed_and_mislabelled_issues_keep_the_paid_revision(monkeypatch, issues):
    aid = _qc_article()
    r, tasks, _ = _run_qc(monkeypatch, aid, {"recommendation": "revise", "issues": issues, "product_review": REVIEW})
    assert r["recommendation"] == "revise" and r["next"] == "revision" and tasks == 1


def test_low_issues_do_not_change_the_hold(monkeypatch):
    aid = _qc_article()
    low = {"severity": "low", "type": "stil", "location": "pasus 3", "problem": "Ponovljena reč."}
    r, tasks, _ = _run_qc(monkeypatch, aid, {"recommendation": "revise", "issues": [LINK_ISSUE, low], "product_review": REVIEW})
    assert r["recommendation"] == "revise" and r["next"] == "visuals" and tasks == 0


@pytest.mark.parametrize("url,level", [
    ("https://a.rs/x?to%6Ben=abc123", "opasno"),                       # encoded name
    ("https://a.rs/x?to%256Ben=abc123", "opasno"),                     # encoded twice
    ("https://a.rs/x?Access-Token=abc123", "opasno"),                  # other spelling
    ("https://a.rs/x?a=1&amp;token=abc123", "opasno"),                 # HTML &amp;
    ("https://a.rs/reset/abc123def456/novo", "opasno"),                # value after a secret word in the path
    ("https://a.rs/p;jsessionid=abc123/x", "opasno"),                  # session in the path
    ("https://a.rs/hmac=abc123/a.jpg", "opasno"),                      # key=value in the path
    ("https://a.rs/v/eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123xyz", "opasno"),   # JWT
    ("https://cdn.shopify.com/s/files/1/0533/products/a3f9c2d1e8b74f6a9c0d.jpg", "provera"),   # long random: a look
    ("https://www.notino.rs/vichy/mineral-89-serum/p-15901386/", ""),   # ordinary product pages stay clean
    ("https://www.amazon.de/dp/B08XYZ1234", ""),
])
def test_secrets_in_path_and_encoded_names(url, level):
    assert products.url_findings(url)[0] == level
    if level == "opasno":
        assert "abc123" not in products.mask(url) and "abc123" not in products.redact(f"vidi {url} kraj")


def test_bare_and_html_addresses_and_every_published_field(owner):
    from app.services import publishing
    assert products.unsafe_links('Pogledaj https://a.rs/x?token=abc123 i <a href="http://10.0.0.5/x">ovde</a>.')[0]["level"] == "opasno"
    aid = _awaiting("Kraj.")
    vid = db.val("select current_version_id from articles where id = %s", [aid])
    v = db.one("select * from article_versions where id = %s", [vid])
    db.exec("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description,
               sources, extra) values (%s, 0, 'agent', %s, %s, %s, %s, %s, %s, %s)""",
            [aid, v["headline"], v["body_md"], v["slug"], v["seo_title"], "Više na https://a.rs/x?password=abc123 " + "m" * 100,
             Jsonb(v["sources"]), Jsonb(v["extra"])])
    db.exec("update articles set state = 'awaiting_approval' where id = %s and state <> 'awaiting_approval'", [aid])
    with pytest.raises(publishing.ApprovalError, match="ne sme na portal"):
        publishing.approve_article(aid, owner, confirm_link_review=True)


def test_dangerous_photo_credit_blocks_approval(owner):
    from app.services import publishing
    aid = _awaiting("Kraj.")
    db.exec("""insert into visual_assets(article_id, format, storage_path, origin, content_hash, credit, source_page_url, third_party,
               width, height) values (%s, 'web_inline', 'x.jpg', 'source_image', 'h-cr', 'Foto: X', 'https://x.rs/a?token=abc123',
               true, 1600, 1600)""", [aid])
    db.exec("update articles set state = 'awaiting_approval' where id = %s and state <> 'awaiting_approval'", [aid])
    with pytest.raises(publishing.ApprovalError, match="ne sme na portal"):
        publishing.approve_article(aid, owner, confirm_link_review=True)


def test_social_post_with_dangerous_link_is_never_approved(owner):
    from app.services import publishing
    aid = _qc_article()
    sp = db.one("""insert into social_posts(article_id, channel, caption, state) values (%s, 'facebook',
                   'Link: https://a.rs/x?token=abc123', 'awaiting_approval') returning id""", [aid])["id"]
    with pytest.raises(publishing.ApprovalError, match="tajnim podatkom"):
        publishing.approve_social(str(sp), owner)


def _login(email, role):
    from app.security import hash_password
    db.exec("""insert into app_users(email, name, password_hash, role) values (%s, 'T', %s, %s) on conflict (email) do nothing""",
            [email, hash_password("Lozinka-123"), role])
    c = TestClient(app)
    tok = c.post("/api/auth/login", json={"email": email, "password": "Lozinka-123"}).json()["token"]
    return c, {"Authorization": f"Bearer {tok}"}


def test_no_answer_shows_the_secret_to_any_role_and_the_original_is_kept(owner):
    from app.services import publishing
    aid = _awaiting("Prema ([cdn.rs](https://cdn.rs/f?token=abc123)) i https://a.rs/reset/abc123def456/x.")
    with pytest.raises(publishing.ApprovalError):
        publishing.approve_article(aid, owner)
    vid = db.val("select current_version_id from articles where id = %s", [aid])
    for email, role in (("owner-r4@test.rs", "owner"), ("editor@test.rs", "editor"), ("admin@test.rs", "admin")):
        c, hdr = _login(email, role)
        for path in (f"/api/articles/{aid}", f"/api/articles/{aid}/versions/{vid}", "/api/audit", "/api/notifications"):
            r = c.get(path, headers=hdr)
            assert r.status_code in (200, 403), (path, r.status_code)
            assert "abc123" not in r.text, (role, path)
        assert "cdn.rs/f?token=" in c.get(f"/api/articles/{aid}", headers=hdr).text    # still visible where it is, masked
    assert "token=abc123" in db.val("select body_md from article_versions where id = %s", [vid])   # original untouched


# ================================================================== owner's fifth review of 977f04d (2026-12-19)
@pytest.mark.parametrize("url", [
    "https://a.rs/token/abc", "https://a.rs/reset/x", "https://a.rs/session/AB", "https://a.rs/Token/q/dalje",
    "https://a.rs/api-key/q1", "https://a.rs/%74oken/abc", "https://a.rs/to%6Ben/abc", "https://a.rs/se%2573sion/ab",
    "https://a.rs/x%2Ftoken%2Fabc", "https://a.rs/x%252Ftoken%252Fabc",
])
def test_any_value_after_a_path_marker_is_dangerous_and_masked(url):
    """Short, without a digit, encoded or behind an encoded slash: never only "to look at", never shown."""
    level, reasons = products.url_findings(url)
    assert level == "opasno" and "tajni podatak u putanji adrese" in reasons
    secret = {"abc", "x", "AB", "q", "q1", "ab"}
    shown = products.mask(url)
    assert not any(f"/{v}" in shown.split("://", 1)[1][4:] for v in secret if v != "x"), shown
    assert "abc" not in shown and "%2F" not in shown.upper()


def test_addresses_in_json_keys_are_masked_and_checked():
    data = {"https://a.rs/token/abc": {"https://cdn.rs/f?token=abc": "https://a.rs/session/abc"}, "ok": "https://www.vichy.rs/x"}
    out = products.redact(data)
    assert "abc" not in json.dumps(out) and out["ok"] == "https://www.vichy.rs/x"
    found = products.dangerous_in({"slides": [data]})
    assert len(found) == 3 and all("abc" not in json.dumps(f) for f in found)


def test_api_answer_masks_addresses_in_keys_for_every_role(owner):
    aid = _qc_article()
    db.exec("update articles set meta = meta || %s where id = %s",
            [Jsonb({"link_recheck": {"links": {"https://a.rs/token/tajnaQZ7": {"kind": "ok"}}}}), aid])
    for email, role in (("owner-r5@test.rs", "owner"), ("editor@test.rs", "editor"), ("admin@test.rs", "admin")):
        c, hdr = _login(email, role)
        r = c.get(f"/api/articles/{aid}", headers=hdr)
        # a secret that cannot occur by chance in the answer (a random id may contain "abc")
        assert r.status_code == 200 and "tajnaQZ7" not in r.text and "a.rs/token/" in r.text, role
    assert "token/tajnaQZ7" in json.dumps(db.val("select meta from articles where id = %s", [aid]))   # stored as it was


def test_social_post_with_an_address_as_key_is_never_approved_nor_published(owner):
    from datetime import datetime, timedelta, timezone
    from app.services import publishing
    slides = [{"https://a.rs/reset/x": "Tekst slajda"}]
    sp = str(db.one("""insert into social_posts(channel, caption, slides, state) values ('facebook', 'Tekst', %s,
                       'awaiting_approval') returning id""", [Jsonb(slides)])["id"])
    with pytest.raises(publishing.ApprovalError, match="tajnim podatkom"):
        publishing.approve_social(sp, owner)
    # an approval given before this rule (written directly, as the database allows): the publication still stops
    s = db.one("select * from social_posts where id = %s", [sp])
    db.exec("""insert into approvals(content_type, social_post_id, social_version_no, channel, content_hash, decision, approver_id)
               values ('social_post', %s, %s, 'facebook', social_post_hash(%s), 'approved', %s)""",
            [sp, s["version_no"], sp, owner["id"]])
    db.exec("update social_posts set state = 'approved' where id = %s", [sp])
    job = publishing.schedule_social(sp, owner, datetime.now(timezone.utc) + timedelta(minutes=5))["job_id"]
    db.exec("update publication_jobs set scheduled_for = now() - interval '1 minute' where id = %s", [job])
    res = publishing.process_job(job)
    assert res["reason"] == "unsafe_link" and "/reset/x" not in res["error"]
    assert db.val("select state::text from publication_jobs where id = %s", [job]) == "failed"
    assert "/reset/x" not in (db.val("select last_error from publication_jobs where id = %s", [job]) or "")
