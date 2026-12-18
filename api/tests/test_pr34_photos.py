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
            assert s.report()["status_code"] == "nije_zapoceta"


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


# ------------------------------------------------------------------ PR 34 review (owner 2026-12-18 12:04)
def _jpg(w, h, seed=7) -> bytes:
    import io
    from PIL import Image
    img = Image.new("RGB", (64, 36), (seed * 3 % 256, 90, 140))
    px = img.load()
    for x in range(64):
        for y in range(36):
            if (x // 8 + y // 6 + seed) % 3 == 0:
                px[x, y] = (230, (x * 4 + seed) % 256, 40)
    b = io.BytesIO()
    img.resize((w, h)).save(b, "JPEG", quality=90)
    return b.getvalue()


def test_a_page_only_candidate_is_potential_and_does_not_end_the_search(web):
    """A photo whose only tie to the product is the page's title is a POTENTIAL candidate: kept for the visual check,
    not counted as relevant, and the search goes on to a photo that names the product itself."""
    u = web
    SITES["bmw.test"] = {
        "/rs/x5/": html_(b"<html><head><title>BMW X5</title></head><body><img src='/m/hero.jpg' width='1600'></body></html>"),
        "/robots.txt": (200, "text/plain", f"Sitemap: {u('bmw.test', '/sm.xml')}\n".encode()),
        "/sm.xml": (200, "application/xml", f"<urlset><url><loc>{u('bmw.test', '/rs/x5-galerija/')}</loc></url></urlset>".encode()),
        "/rs/x5-galerija/": html_(b"<html><head><title>Galerija</title></head><body><img src='/m/g.jpg' alt='BMW X5 spreda'></body></html>"),
    }
    products = [{"brand": "BMW", "name": "X5", "url": u("bmw.test", "/rs/x5/"), "link_ok": True}]
    _, (s,) = _run(products, workers=1)
    found = s.finish()[0]
    kinds = {c["image_url"].rsplit("/", 1)[1]: s.relevance(c) for c in found}
    assert kinds == {"hero.jpg": "potencijalni", "g.jpg": "relevantan"}
    r = s.report()
    assert (r["relevant"], r["potential"], r["technical"]) == (1, 1, 0)
    assert s.rounds[0]["new_usable"] == 2    # round 1 did not stop at the page-only photo


def test_five_weak_photos_never_end_the_search(web, monkeypatch):
    """With the candidate list full of photos the text does not tie to the product, the search goes on; a relevant
    photo then takes the place of the weakest one."""
    monkeypatch.setattr(ps, "MAX_USABLE", 1)
    u = web
    SITES["omega.test"] = {
        "/rs/ponuda/": html_(b"<html><head><title>Ponuda</title></head><body><img src='/m/a.jpg' width='1600'>"
                             b"<img src='/m/b.jpg' width='1600'></body></html>"),
        "/robots.txt": (200, "text/plain", f"Sitemap: {u('omega.test', '/sm.xml')}\n".encode()),
        "/sm.xml": (200, "application/xml", f"<urlset><url><loc>{u('omega.test', '/rs/seamaster-300/')}</loc></url></urlset>".encode()),
        "/rs/seamaster-300/": html_(b"<html><head><title>Seamaster 300</title></head><body>"
                                    b"<img src='/m/sm.jpg' alt='Omega Seamaster 300 sat'></body></html>"),
    }
    products = [{"brand": "Omega", "name": "Seamaster 300", "url": u("omega.test", "/rs/ponuda/"), "link_ok": True}]
    _, (s,) = _run(products, workers=1)
    found, _, rejected = s.finish()
    assert [c["image_url"].rsplit("/", 1)[1] for c in found] == ["sm.jpg"]
    assert any("zamenjena fotografijom koja sama imenuje proizvod" in r["reason"] for r in rejected)
    assert s.report()["status_code"] == "zavrsena_relevantni"


def _service_photo_site(u, host: str, small: int) -> None:
    """A brand page whose photo is served by an image service at `small` px, with a larger size on request."""
    q_small, q_big = f"?sw={small}&sh={small}", "?sw=1600&sh=1600"
    SITES[host] = {
        "/p/": html_(f"<html><head><title>{host} Serum</title></head><body>"
                     f"<img src='/dw/image/v2/serum.jpg{q_small}' alt='{host.split('.')[0].upper()} Serum'></body></html>".encode()),
        "/dw/image/v2/serum.jpg" + q_small: (200, "image/jpeg", _jpg(small, small)),
        "/dw/image/v2/serum.jpg" + q_big: (200, "image/jpeg", _jpg(1600, 1600)),
    }


def test_larger_versions_wait_for_round_three_unless_under_the_standard(web):
    u = web
    _service_photo_site(u, "aa.test", 1000)     # usable: its larger version waits for round 3
    _service_photo_site(u, "bb.test", 600)      # under 800 px: the larger version is looked for at once
    products = [{"brand": "AA", "name": "Serum", "url": u("aa.test", "/p/"), "link_ok": True},
                {"brand": "BB", "name": "Serum", "url": u("bb.test", "/p/"), "link_ok": True}]
    _, (a, b) = _run(products, workers=1)
    big_a = SEEN.index("aa.test/dw/image/v2/serum.jpg?sw=1600&sh=1600")
    small_b = SEEN.index("bb.test/dw/image/v2/serum.jpg?sw=600&sh=600")
    big_b = SEEN.index("bb.test/dw/image/v2/serum.jpg?sw=1600&sh=1600")
    assert small_b < big_b < big_a           # B's photo was enlarged in round 1; A's optional one only in round 3
    (ca,), (cb,) = a.finish()[0], b.finish()[0]
    assert (ca["width"], cb["width"]) == (1600, 1600) and "veća verzija iste fotografije" in ca["larger_found"]
    assert a.rounds[0]["new_usable"] == 1 and any(r["round"] == 3 for r in a.rounds)


def test_one_usable_photo_and_an_interrupted_search_is_reported_as_interrupted(web):
    """One relevant photo, then the run's limit stops the search of the others: "prekinuta", read before finish()
    clears the waiting pages, and the pages left are listed with the limit."""
    u = web
    SITES["dd.test"] = {
        "/p/": html_(b"<html><head><title>DD Serum</title></head><body><img src='/m/dd.jpg' alt='DD Serum'></body></html>"),
        "/robots.txt": (200, "text/plain", f"Sitemap: {u('dd.test', '/sm.xml')}\n".encode()),
        "/sm.xml": (200, "application/xml", "".join(f"<url><loc>{u('dd.test', f'/serum-{i}/')}</loc></url>" for i in range(3)).join(
            ["<urlset>", "</urlset>"]).encode()),
    }
    products = [{"brand": "DD", "name": "Serum", "url": u("dd.test", "/p/"), "link_ok": True}]
    b, (s,) = _run(products, requests=4, workers=1)
    before = s.report()["status_code"]
    _, attempts, _ = s.finish()
    after = s.report()
    assert before == after["status_code"] == "prekinuta" and after["relevant"] == 1 and b.requests == 4
    assert any("ograničenje od 4 zahteva" in (x.get("result") or "") for x in attempts if x.get("ok") is False)


def test_fallback_pages_not_needed_are_not_reported_as_a_missing_budget(web):
    u = web
    SITES["ee.test"] = {
        "/p/": html_(b"<html><head><title>EE Hydra Serum</title></head><body><img src='/m/ee-1.jpg' alt='EE Hydra Serum'>"
                     b"<img src='/m/ee-2.jpg' alt='EE Hydra Serum bocica'></body></html>"),
        "/hydra-serum-drugo/": html_(b"<html><head><title>EE Hydra Serum</title></head><body></body></html>"),
    }
    products = [{"brand": "EE", "name": "Hydra Serum", "url": u("ee.test", "/p/"), "link_ok": True}]
    v = _v(products)
    v["body_md"] = f"Tekst o [EE Hydra Serum]({u('ee.test', '/hydra-serum-drugo/')})."
    _, (s,) = _run(products, v=v, workers=1)
    _, attempts, _ = s.finish()
    assert s.report()["status_code"] == "zavrsena_relevantni"
    other = [x for x in attempts if x["url"].endswith("/hydra-serum-drugo/")]
    assert other and other[0]["ok"] is None and "nije bilo potrebno" in other[0]["result"]
    assert "ee.test/hydra-serum-drugo/" not in SEEN


def test_waiting_for_another_products_request_respects_the_round_time(monkeypatch):
    real = images._get

    def slow(url, *a, **k):
        if "spor" in url:
            time.sleep(1.5)
            return b"<html></html>", "text/html", url
        return real(url, *a, **k)
    monkeypatch.setattr(images, "_get", slow)
    b = ps.Budget(requests=20, max_bytes=10_000_000, seconds=30, per_request=5)
    b._robots["https://spor.test"] = (None, "", "")
    first = threading.Thread(target=lambda: b.get("https://spor.test/a", "text/html", 1000))
    first.start()
    time.sleep(0.1)
    lease = ps.Lease(requests=5, max_bytes=1_000_000, seconds=0.3, label="test")
    t = time.monotonic()
    try:
        b.get("https://spor.test/a", "text/html", 1000, lease=lease)
        waited_out = False
    except images.ImageRejected as e:
        waited_out = str(e).startswith(ps.LEASE_STOP) and "čekao isti zahtev" in str(e)
    assert waited_out and time.monotonic() - t < 1.0
    first.join()


# ------------------------------------------------------------------ commercial names made of marketing words
def _lv(brand, name, text, **k):
    return pm.judge(pm.Identity({"brand": brand, "name": name, **k}), text)["level"]


def test_commercial_names_of_marketing_words():
    # Estée Lauder Double Wear: the whole name names it, one of its words does not
    assert _lv("Estée Lauder", "Double Wear", "Estée Lauder Double Wear") == "tacno"
    assert _lv("Estée Lauder", "Double Wear", "Double") == "nepoznato" and _lv("Estée Lauder", "Double Wear", "Long wear") == "nepoznato"
    # Advanced Night Repair: whole = full; a part = the line, not the product
    assert _lv("Estée Lauder", "Advanced Night Repair", "Advanced Night Repair") == "tacno"
    assert _lv("Estée Lauder", "Advanced Night Repair", "Night Repair") == "delimicno"
    assert _lv("Estée Lauder", "Advanced Night Repair", "Advanced") == "nepoznato"
    assert _lv("Estée Lauder", "Advanced Night Repair", "Advanced Night Repair Eye") == "pogresno"
    # Clarins Double Serum is not Double Wear
    assert _lv("Clarins", "Double Serum", "Clarins Double Serum") == "tacno"
    assert _lv("Clarins", "Double Serum", "Double Wear") == "nepoznato"
    assert _lv("Clarins", "Double Serum", "Double Wear foundation") == "pogresno"
    # L'Oréal Telescopic Lift
    assert _lv("L'Oréal Paris", "Telescopic Lift", "Telescopic Lift mascara") == "tacno"
    assert _lv("L'Oréal Paris", "Telescopic Lift", "Telescopic") == "delimicno"
    assert _lv("L'Oréal Paris", "Telescopic Lift", "Lift") == "nepoznato"


def test_model_versions_galaxy_and_iphone():
    s = "Samsung"
    assert _lv(s, "Galaxy S25", "Samsung Galaxy S25") == "tacno"
    assert _lv(s, "Galaxy S25", "Galaxy S25 Ultra") == "pogresno" and _lv(s, "Galaxy S25", "Galaxy S25+") == "pogresno"
    assert _lv(s, "Galaxy S25+", "Galaxy S25+") == "tacno" and _lv(s, "Galaxy S25+", "Galaxy S25 Plus") == "tacno"
    assert _lv(s, "Galaxy S25+", "Galaxy S25") == "delimicno"
    assert _lv(s, "Galaxy S25 Ultra", "Galaxy S25 Ultra Titanium Black") == "tacno"
    assert _lv(s, "Galaxy S25 Ultra", "Galaxy S25") == "delimicno" and _lv(s, "Galaxy S25 Ultra", "Galaxy S24 Ultra") == "pogresno"
    a = "Apple"
    assert _lv(a, "iPhone 17 Pro", "iPhone 17 Pro") == "tacno" and _lv(a, "iPhone 17 Pro", "iPhone 17 Pro Max") == "pogresno"
    assert _lv(a, "iPhone 17 Pro Max", "iPhone 17 Pro Max") == "tacno" and _lv(a, "iPhone 17 Pro Max", "iPhone 17 Pro") == "delimicno"
    assert _lv(a, "iPhone Pro", "iPhone Pro") == "tacno" and _lv(a, "iPhone Pro Max", "iPhone Pro Max") == "tacno"
    assert _lv(a, "iPhone Pro", "iPhone Pro Max") == "pogresno" and _lv(a, "iPhone 17 Pro", "iPhone 16 Pro") == "pogresno"
    # a version word after another product's name is not a version of this model
    assert _lv("Lancôme", "Teint Idole", "Teint Idole Ultra Wear") != "pogresno"


def test_serbian_and_english_names():
    assert _lv("L'Oréal Paris", "Telescopic maskara", "Telescopic Mascara") == "tacno"
    assert _lv("Lancôme", "Hydra Zen noćna krema", "Hydra Zen Night Cream") == "tacno"
    assert _lv("Lancôme", "Hydra Zen noćna krema", "Hydra Zen Day Cream") == "pogresno"
    assert _lv("Lancôme", "Hydra Zen Night Cream", "Hydra Zen noćna krema") == "tacno"
    assert _lv("Nivea", "Krema za ruke", "Nivea hand cream") in ("tacno", "delimicno")
    assert _lv("Nivea", "Krema za ruke", "Nivea body lotion") == "pogresno"
    assert _lv("La Roche-Posay", "Hyalu B5 serum", "Hyalu B5 сеrum".replace("с", "s").replace("е", "e")) == "tacno"
    assert _lv("Vichy", "Minéral 89 serum", "Минерал 89 серум") == "tacno"   # Serbian Cyrillic


# ------------------------------------------------------------------ owner 2026-12-18 12:21: car packages, round 3
def test_car_equipment_packages():
    """The text names the model in general: a photo of a package of it (EX30 Ultra, EX30 Core) is a partial match
    with the package written down. The text names a package: another package is not a replacement. Another model
    stays wrong, and the packages rule is only for cars (S25 Ultra, iPhone Pro Max stay other products)."""
    ex30 = pm.Identity({"brand": "Volvo", "name": "EX30"})
    for pkg in ("Ultra", "Core"):
        r = pm.judge(ex30, f"Volvo EX30 {pkg} spreda")
        assert r["level"] == "delimicno" and r["trim"] == pkg.lower() and f"paket opreme {pkg.upper()}" in r["reason"]
    assert pm.judge(ex30, "Volvo EX30 spreda")["level"] == "tacno"
    core = pm.Identity({"brand": "Volvo", "name": "EX30 Core"})
    r = pm.judge(core, "Volvo EX30 Ultra")
    assert r["level"] == "pogresno" and "drugi paket opreme" in r["reason"]
    assert pm.judge(core, "Volvo EX30 Core")["level"] == "tacno"
    xc90 = pm.Identity({"brand": "Volvo", "name": "XC90"})
    assert pm.judge(xc90, "Volvo XC60")["level"] == "pogresno"
    assert pm.judge(xc90, "Volvo XC60 Ultra")["level"] == "pogresno"
    # a car known from the article, not from the brand list
    auto = pm.Identity({"brand": "Zeekr", "name": "X1", "context_type": "automobil"})
    assert pm.judge(auto, "Zeekr X1 Ultra")["level"] == "delimicno"
    # not a car: Ultra / Pro Max / Plus remain other products
    assert pm.judge(pm.Identity({"brand": "Samsung", "name": "Galaxy S25"}), "Samsung Galaxy S25 Ultra")["level"] == "pogresno"
    assert pm.judge(pm.Identity({"brand": "Apple", "name": "iPhone 17 Pro"}), "Apple iPhone 17 Pro Max")["level"] == "pogresno"
    assert pm.judge(pm.Identity({"brand": "Samsung", "name": "Galaxy S25"}), "Samsung Galaxy S25 Plus")["level"] == "pogresno"
    # the article's headline says the products are cars
    s = ps.ProductSearch({"brand": "Zeekr", "name": "X1"}, _v([], headline="5 porodičnih automobila za zimu"), set(), None)
    assert s.ident.is_car and pm.judge(s.ident, "Zeekr X1 Ultra")["level"] == "delimicno"


def test_round_three_runs_when_a_larger_version_is_the_only_work_left(web, monkeypatch):
    """After round 1 the product has one relevant usable photo (1000 px) and nothing else to search (no pages, no
    sitemap): its larger version, the only work left, is still checked in round 3 and fills the featured format."""
    monkeypatch.setattr(ps, "brand_sites", lambda product, v: [])
    u = web
    _service_photo_site(u, "aa.test", 1000)
    products = [{"brand": "AA", "name": "Serum", "url": u("aa.test", "/p/"), "link_ok": True}]
    _, (s,) = _run(products, workers=1)
    assert not s.has_work() and [r["round"] for r in s.rounds] == [1, 3]
    (c,) = s.finish()[0]
    assert (c["width"], c["height"]) == (1600, 1600) and c["formats"]["featured"]["ok"]
    assert "aa.test/dw/image/v2/serum.jpg?sw=1600&sh=1600" in SEEN
    assert s.report()["status_code"] == "zavrsena_relevantni"


def test_round_three_enlarges_on_a_full_list(web, monkeypatch):
    """The candidate list is already full (MAX_USABLE) after round 1 and the brand's sitemap is still unread: the
    larger version waiting is still checked in round 3. A photo that already fills the featured format is never
    downloaded again for a larger version."""
    monkeypatch.setattr(ps, "MAX_USABLE", 1)
    u = web
    _service_photo_site(u, "aa.test", 1000)
    SITES["aa.test"]["/robots.txt"] = (200, "text/plain", f"Sitemap: {u('aa.test', '/sm.xml')}\n".encode())
    SITES["aa.test"]["/sm.xml"] = (200, "application/xml", b"<urlset></urlset>")
    products = [{"brand": "AA", "name": "Serum", "url": u("aa.test", "/p/"), "link_ok": True}]
    _, (s,) = _run(products, workers=1)
    assert len(s.usable) == 1 and [r["round"] for r in s.rounds] == [1, 3]
    (c,) = s.finish()[0]
    assert (c["width"], c["height"]) == (1600, 1600) and "veća verzija iste fotografije" in c["larger_found"]
    assert not ps.ProductSearch._wants_larger({"_alts": ["x"], "width": 2000, "height": 1200})
    assert ps.ProductSearch._wants_larger({"_alts": ["x"], "width": 2400, "height": 800})     # can't fill 1600×900 yet
