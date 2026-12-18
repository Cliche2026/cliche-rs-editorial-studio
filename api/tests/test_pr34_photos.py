"""PR 34 (owner 2026-12-18): fair sharing of the photo search's network budget, one cache per run, icons left out
before download, and a stricter product match.

SIMULATED: every brand site is the small local web server of test_product_sources (hosts *.test answer from this
machine); nothing here opens the real internet. The real check stays the owner's free "Testiraj pronalaženje
fotografija" button on the server."""
import threading
import time

from app.services import images, photo_test
from app.services import product_match as pm
from app.services import product_sources as ps
from test_product_sources import SEEN, SITES, html_, web  # noqa: F401 - the shared simulated web


def _v(products, headline="Zimski put", sources=None) -> dict:
    return {"headline": headline, "body_md": "Tekst.", "sources": sources or [], "extra": {"products": products}}


def _run(products, v=None, *, requests=48, workers=2):
    v = v or _v(products)
    b = ps.Budget(requests=requests, max_bytes=120_000_000, seconds=120, per_request=15)
    return b, ps.search_many(products, v, set(), b, photo_test._prepare, workers=workers)


def _names(s: ps.ProductSearch) -> list[str]:
    return [c["image_url"].rsplit("/", 1)[-1] for c in s.finish()[0]]


def _fallback_heavy_site(u, host: str, n_pages: int = 6) -> None:
    """A brand whose product link only leads to a category page full of unnamed photos, and whose sitemap lists
    many partial pages: a product that could eat the whole budget."""
    locs = "".join(f"<url><loc>{u(host, f'/rs/ostalo-{i}/')}</loc></url>" for i in range(n_pages))
    imgs = "".join(f"<img src='/m/kat-{i}.jpg' width='1600'>" for i in range(12))
    SITES[host] = {"/rs/kategorija/": html_(f"<html><head><title>Ponuda</title></head><body>{imgs}</body></html>".encode()),
                   "/robots.txt": (200, "text/plain", f"Sitemap: {u(host, '/sitemap.xml')}\n".encode()),
                   "/sitemap.xml": (200, "application/xml", f"<urlset>{locs}</urlset>".encode())}
    for i in range(n_pages):
        SITES[host][f"/rs/ostalo-{i}/"] = html_(f"<html><head><title>Ostalo {i}</title></head><body>{imgs}</body></html>".encode())


def _simple_site(u, host: str, path: str, title: str, photo: str) -> None:
    SITES[host] = {path: html_(f"<html><head><title>{title}</title><meta property='og:image' content='{photo}'></head>"
                               f"<body><img src='{photo}' alt='{title}'></body></html>".encode())}


# ------------------------------------------------------------------ 1-2. fair rounds
def test_five_products_the_last_one_gets_its_basic_search(web):
    """The first product could use the whole budget on fallbacks; the other four still get their basic search, and
    each of them finds its photo."""
    u = web
    _fallback_heavy_site(u, "teskibrend.test")
    names = ["Alfa", "Beta", "Gama", "Delta"]
    for n in names:
        _simple_site(u, f"{n.lower()}.test", f"/rs/{n.lower()}-one/", f"{n} One", f"/m/{n.lower()}-one.jpg")
    products = [{"brand": "Teskibrend", "name": "Model Zeta", "url": u("teskibrend.test", "/rs/kategorija/"), "link_ok": True}]
    products += [{"brand": n, "name": "One", "url": u(f"{n.lower()}.test", f"/rs/{n.lower()}-one/"), "link_ok": True} for n in names]
    b, searches = _run(products, requests=24)
    assert b.requests <= 24
    for s in searches[1:]:
        rep = s.report()
        assert rep["basic_search"] and rep["relevant"] >= 1, s.product["brand"]
        assert any(n.endswith("-one.jpg") for n in _names(s))
    # the heavy product got its own fair share in round 1, not more
    first = searches[0].rounds[0]
    assert first["round"] == 1 and first["requests"] <= first["share"] <= ps.ROUND1_MAX


def test_a_product_needing_many_fallbacks_leaves_a_share_for_the_others(web):
    u = web
    _fallback_heavy_site(u, "teskibrend.test", n_pages=10)
    _simple_site(u, "omega.test", "/rs/omega-two/", "Omega Two", "/m/omega-two.jpg")
    products = [{"brand": "Teskibrend", "name": "Model Zeta", "url": u("teskibrend.test", "/rs/kategorija/"), "link_ok": True},
                {"brand": "Omega", "name": "Two", "url": u("omega.test", "/rs/omega-two/"), "link_ok": True}]
    b, (heavy, light) = _run(products, requests=12)
    assert light.report()["relevant"] == 1 and light.report()["requests"] <= 6
    assert heavy.report()["requests"] + light.report()["requests"] == b.requests <= 12
    # every round of every product is reported with its share and why it stopped
    assert all({"round", "requests", "share", "stop"} <= set(r) for r in heavy.rounds)


def test_too_small_a_budget_is_said_not_hidden(web):
    u = web
    for n in ("a1", "a2", "a3", "a4"):
        _simple_site(u, f"{n}.test", "/p/", f"{n.upper()} Serum", f"/m/{n}.jpg")
    products = [{"brand": n.upper(), "name": "Serum", "url": u(f"{n}.test", "/p/"), "link_ok": True} for n in ("a1", "a2", "a3", "a4")]
    b, searches = _run(products, requests=6)
    reached = [s for s in searches if s.report()["basic_search"]]
    assert len(reached) == 2 and b.requests <= 6 and all(s.report()["relevant"] == 1 for s in reached)
    for s in searches:
        if s not in reached:
            _, attempts, _ = s.finish()
            assert any("nije dovoljno za sve proizvode" in (a.get("result") or "") for a in attempts)
            assert s.report()["status"].startswith("nije započeta")


# ------------------------------------------------------------------ 3. parallel
def test_products_are_searched_in_parallel(web, monkeypatch):
    u = web
    for n in ("p1", "p2", "p3", "p4"):
        _simple_site(u, f"{n}.test", "/x/", f"{n.upper()} Krema", f"/m/{n}.jpg")
    real = images._get
    threads, live, peak = set(), [0], [0]
    lock = threading.Lock()

    def slow(*a, **k):
        with lock:
            threads.add(threading.get_ident())
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        time.sleep(0.05)
        try:
            return real(*a, **k)
        finally:
            with lock:
                live[0] -= 1
    monkeypatch.setattr(images, "_get", slow)
    products = [{"brand": n.upper(), "name": "Krema", "url": u(f"{n}.test", "/x/"), "link_ok": True} for n in ("p1", "p2", "p3", "p4")]
    _, searches = _run(products, workers=2)
    assert all(s.report()["relevant"] == 1 for s in searches)
    assert len(threads) >= 2 and peak[0] == 2


# ------------------------------------------------------------------ 5. cache
def test_shared_pages_and_sitemaps_are_read_once(web):
    """Two products of one brand share the category page, robots.txt, the sitemap and one photo: each is requested
    once; the second product reads them from the run's memory."""
    u = web
    SITES["dior.test"] = {
        "/robots.txt": (200, "text/plain", f"Sitemap: {u('dior.test', '/sitemap.xml')}\n".encode()),
        "/sitemap.xml": (200, "application/xml", f"<urlset><url><loc>{u('dior.test', '/rs/sauvage-edp/')}</loc></url>"
                                                  f"<url><loc>{u('dior.test', '/rs/miss-dior-edp/')}</loc></url></urlset>".encode()),
        "/rs/mirisi/": html_(b"<html><head><title>Mirisi</title></head><body><img src='/m/zajednicki-baner.jpg' width='1600'></body></html>"),
        "/rs/sauvage-edp/": html_(b"<html><head><title>Sauvage EDP</title></head><body><img src='/m/sauvage-edp.jpg' alt='Sauvage EDP'></body></html>"),
        "/rs/miss-dior-edp/": html_(b"<html><head><title>Miss Dior EDP</title></head><body><img src='/m/miss-dior-edp.jpg' alt='Miss Dior EDP'></body></html>"),
    }
    products = [{"brand": "Dior", "name": "Sauvage EDP", "url": u("dior.test", "/rs/mirisi/"), "link_ok": True},
                {"brand": "Dior", "name": "Miss Dior EDP", "url": u("dior.test", "/rs/mirisi/"), "link_ok": True}]
    b, (a, c) = _run(products, workers=2)
    for path in ("/robots.txt", "/sitemap.xml", "/rs/mirisi/", "/m/zajednicki-baner.jpg"):
        assert SEEN.count("dior.test" + path) == 1, path
    assert "sauvage-edp.jpg" in _names(a) and "miss-dior-edp.jpg" in _names(c)
    assert b.cache_hits >= 3 and a.report()["cache_hits"] + c.report()["cache_hits"] == b.cache_hits


def test_redirects_and_refusals_are_remembered_for_the_run(web):
    u = web
    SITES["ysl.test"] = {"/staro/": (301, "text/html", u("ysl.test", "/novo/").encode()),
                         "/novo/": html_(b"<html><head><title>Libre EDP</title></head><body><img src='/m/libre-edp.jpg' alt='Libre EDP'></body></html>"),
                         "/zabranjeno/": (403, "text/html", b"Forbidden")}
    b = ps.Budget(requests=20, max_bytes=10_000_000, seconds=30, per_request=5)
    b.get(u("ysl.test", "/staro/"), "text/html", 100_000)
    b.get(u("ysl.test", "/novo/"), "text/html", 100_000)          # the redirect's target: from memory
    for _ in range(2):
        try:
            b.get(u("ysl.test", "/zabranjeno/"), "text/html", 100_000)
        except images.ImageRejected as e:
            assert "403" in str(e)
    assert SEEN.count("ysl.test/novo/") == 1 and SEEN.count("ysl.test/zabranjeno/") == 1 and b.cache_hits == 2


# ------------------------------------------------------------------ 4. icons before download
def test_social_icons_and_navigation_are_not_downloaded(web):
    u = web
    SITES["larocheposay.test"] = {"/hyalu-b5/": html_(b"""<html><head><title>Hyalu B5 Serum</title></head><body>
        <header class="site-header"><nav><a href="/x"><img src="/m/nav-cicaplast-200x113.jpg" alt="Cicaplast"></a></nav></header>
        <main><img src="/m/hyalu-b5-serum.jpg" alt="Hyalu B5 Serum">
          <a href="https://youtube.com/lrp"><img src="/m/youtube.png" width="71" height="71"></a>
          <a href="https://instagram.com/lrp"><img src="/m/instagram_71x71.png"></a>
          <img src="/m/share-facebook.png"><img src="https://www.facebook.com/tr?id=1&amp;ev=PageView" width="1" height="1">
        </main><footer><img src="/m/footer-pecat.jpg"></footer>
        <style>.ico{background:url(/m/sprite-ikone.png) no-repeat;background-position:-20px 0}</style></body></html>""")}
    products = [{"brand": "La Roche-Posay", "name": "Hyalu B5 Serum", "url": u("larocheposay.test", "/hyalu-b5/"), "link_ok": True}]
    _, (s,) = _run(products)
    assert _names(s) == ["hyalu-b5-serum.jpg"]
    got = [x for x in SEEN if x.startswith("larocheposay.test/m/")]
    assert got == ["larocheposay.test/m/hyalu-b5-serum.jpg"]
    reasons = " | ".join(r["reason"] for r in s.finish()[2])
    assert "ikonica društvene mreže" in reasons and "navigacija, zaglavlje ili podnožje" in reasons
    assert "praćenje posete" in reasons and "sprite" in reasons
    assert s.report()["avoided"] >= 5


def test_mercedes_catalogue_of_small_navigation_thumbnails(web):
    """A dealer page lists every model as a 200x113 thumbnail: none is downloaded (other models, small, no larger
    version), the GLC photo of the content is."""
    u = web
    thumbs = "".join(f"<li class='model'><a href='/rs/{m}/'><img src='https://images.netdirector.test/w_200,h_113/{m}.jpg' "
                     f"alt='Mercedes-Benz {m.upper()}'></a></li>" for m in ("gla", "gle", "cla", "eqs"))
    SITES["mercedes-benz.test"] = {"/rs/glc/": html_(f"""<html><head><title>Mercedes-Benz GLC</title></head><body>
        <ul class="megamenu">{thumbs}</ul><main><img src="/m/glc-front.jpg" alt="Mercedes-Benz GLC SUV"></main></body></html>""".encode())}
    SITES["images.netdirector.test"] = {}
    products = [{"brand": "Mercedes-Benz", "name": "GLC", "url": u("mercedes-benz.test", "/rs/glc/"), "link_ok": True}]
    _, (s,) = _run(products)
    assert _names(s) == ["glc-front.jpg"]
    assert not any("netdirector" in x for x in SEEN)
    reasons = [r["reason"] for r in s.finish()[2]]
    assert any("drugi model (GLE umesto GLC)" in r for r in reasons) and any("drugi model (GLA umesto GLC)" in r for r in reasons)


def test_small_photo_that_names_the_product_is_still_a_lead():
    """A small photo of THIS product is not an icon: it stays a lead (downloaded, shown with limited resolution)."""
    ident = pm.Identity({"brand": "Clarins", "name": "Hydra-Essentiel Bi-Phase Serum"})
    page = {"images": [{"url": "https://clarins.test/m/hydra-essentiel-bi-phase-serum-400x400.jpg", "how": "img",
                        "alt": "Hydra-Essentiel Bi-Phase Serum", "dw": 400, "dh": 400, "larger": []},
                       {"url": "https://clarins.test/m/random-400x400.jpg", "how": "img", "alt": "", "dw": 400, "dh": 400, "larger": []}],
            "title": "Clarins", "kind": "category"}
    ranked, skipped = ps.rank_page(page, "https://clarins.test/serumi/", ident, set(), set(), product_page=False)
    assert [c["image_url"].rsplit("/", 1)[1] for c in ranked] == ["hydra-essentiel-bi-phase-serum-400x400.jpg"]
    assert "mala sličica (400×400) bez veće verzije" in skipped[0]["reason"]


# ------------------------------------------------------------------ 6. relevance
def test_complex_is_not_complexion_and_one_generic_word_is_not_a_match():
    anr = pm.Identity({"brand": "Estée Lauder", "name": "Advanced Night Repair Synchronized Multi-Recovery Complex 30 ml"})
    assert pm.judge(anr, "Double Wear Stay-in-Place complexion makeup")["level"] == "nepoznato"
    assert pm.judge(anr, "Futurist Hydra Rescue", file_text="complexion-collection-banner")["level"] == "nepoznato"
    assert pm.judge(anr, "Re-Nutriv complex")["level"] == "nepoznato"     # one weak word alone
    line = pm.judge(anr, "Advanced Night Repair serum")
    assert line["level"] == "delimicno" and "synchronized" in line["reason"]   # the line, not the exact product
    # "Night" inside the commercial name is not a night cream
    assert "nocna" not in anr.modifiers and "night" in anr.weak
    assert pm.judge(anr, "Advanced Night Repair Synchronized Multi-Recovery Complex 30 ml")["level"] == "tacno"
    # a real night cream named so stays a night cream
    assert "nocna" in pm.Identity({"brand": "Lancôme", "name": "Rénergie Night Cream"}).modifiers
    # a word inside another word is not a match; written apart or joined it is
    vichy = pm.Identity({"brand": "Vichy", "name": "Minéral 89"})
    assert pm.judge(vichy, "Eau Thermale Mineralizing water")["level"] == "nepoznato"
    clar = pm.Identity({"brand": "Clarins", "name": "Hydra-Essentiel Bi-Phase Serum"})
    assert pm.judge(clar, "hydraessentiel bi phase serum")["level"] == "tacno"


def test_serum_against_a_powder_of_the_same_brand():
    """The article says its products are serums: a photo that names a powder or a foundation is another product."""
    v = _v([], headline="5 seruma za hidrataciju lica pre nego što navučeš šal")
    assert ps.headline_types(v) == "serum"
    anr = pm.Identity({"brand": "Estée Lauder", "name": "Advanced Night Repair Multi-Recovery Complex", "context_type": "serum"})
    for text in ("Double Wear puder", "Double Wear foundation", "Advanced Night Repair compact powder"):
        assert pm.judge(anr, text)["level"] == "pogresno", text
    # the type from the article is never required for a full match (the name decides)
    assert pm.judge(anr, "Advanced Night Repair Multi-Recovery Complex")["level"] == "tacno"
    # a product whose own name gives its type keeps it
    assert pm.Identity({"brand": "X", "name": "Hydra Serum", "context_type": "krema"}).context_types == set()


def test_product_photo_ranks_above_a_generic_css_banner():
    ident = pm.Identity({"brand": "Clarins", "name": "Hydra-Essentiel Bi-Phase Serum"})
    page = {"images": [
        {"url": "https://clarins.test/m/hydra-range-banner-2400x800.jpg", "how": "CSS pozadina", "alt": "Hydra-Essentiel",
         "dw": 2400, "dh": 800, "larger": []},
        {"url": "https://clarins.test/m/hydra-essentiel-bi-phase-serum.jpg", "how": "img", "alt": "Hydra-Essentiel Bi-Phase Serum",
         "card": "Clarins Hydra-Essentiel Bi-Phase Serum 50 ml", "dw": 0, "dh": 0, "larger": []},
        {"url": "https://clarins.test/m/kampanja.jpg", "how": "CSS grafika (stilovi stranice)", "alt": "", "dw": 0, "dh": 0, "larger": []}],
        "title": "Hydra-Essentiel Bi-Phase Serum", "kind": "product"}
    ranked, skipped = ps.rank_page(page, "https://clarins.test/hydra-essentiel-bi-phase-serum/", ident, set(), set(), product_page=True)
    order = [c["image_url"].rsplit("/", 1)[1] for c in ranked]
    assert order[0] == "hydra-essentiel-bi-phase-serum.jpg" and ranked[0]["score"] - ranked[1]["score"] >= 40
    assert "kampanja.jpg" not in order and any("grafika iz stilova stranice" in s["reason"] for s in skipped)


def test_xc90_nordic_without_core_is_not_a_full_match():
    ident = pm.Identity({"brand": "Volvo", "name": "XC90 Nordic Core"})
    m = pm.judge(ident, "Volvo XC90 Nordic", file_text="xc90-nordic-front")
    assert m["level"] == "delimicno" and "nije potvrđeno: core" in m["reason"]
    assert pm.judge(ident, "XC90 Nordic Core")["level"] == "tacno"
    # the model code inside a longer code is not the model: Q7 is not Q70, X3 is not X30
    q7 = pm.Identity({"brand": "Audi", "name": "Q7"})
    assert pm.judge(q7, "", file_text="audiq70-front")["level"] != "tacno"
    assert pm.judge(q7, "", file_text="audi-q7-front")["level"] == "tacno"
    assert pm.judge(pm.Identity({"brand": "Volvo", "name": "XC90"}), "", file_text="volvoxc90-front")["level"] == "tacno"


def test_two_named_words_outrank_one():
    ident = pm.Identity({"brand": "Lancôme", "name": "Génifique Ultimate Recovery Serum"})
    full, line = pm.judge(ident, "Génifique Ultimate Recovery Serum"), pm.judge(ident, "Advanced Génifique serum")
    assert full["level"] == "tacno" and line["level"] == "delimicno" and full["strength"] > line["strength"]


def test_a_share_too_small_for_one_file_never_loops(web):
    """A page larger than a product's share of the bytes: the page waits for a later round (never asked again and
    again in a loop); the run ends within its limits and says why."""
    u = web
    big = "<p>" + "x" * 4000 + "</p>"
    for n in ("k1", "k2"):
        SITES[f"{n}.test"] = {"/p/": html_(f"<html><head><title>{n.upper()} Serum</title></head><body>{big}"
                                           f"<img src='/m/{n}.jpg' alt='{n.upper()} Serum'></body></html>".encode())}
    products = [{"brand": n.upper(), "name": "Serum", "url": u(f"{n}.test", "/p/"), "link_ok": True} for n in ("k1", "k2")]
    b = ps.Budget(requests=40, max_bytes=6_000, seconds=30, per_request=5)
    t = time.monotonic()
    searches = ps.search_many(products, _v(products), set(), b, photo_test._prepare, workers=2)
    assert time.monotonic() - t < 10 and b.requests <= 40
    for s in searches:
        _, attempts, _ = s.finish()
        assert s.report()["status"] != "završena" or not s.usable
        assert sum(1 for x in SEEN if x == f"{s.product['brand'].lower()}.test/p/") <= 2
