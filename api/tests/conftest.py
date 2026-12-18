import os
import tempfile

import psycopg
import pytest

ADMIN_URL = os.environ.get("TEST_ADMIN_URL", "postgresql://postgres@/postgres?host=/tmp/pg")
TEST_DB = "studio_test"
os.environ["DATABASE_URL"] = f"postgresql://postgres@/{TEST_DB}?host=/tmp/pg"
os.environ["STUDIO_STORAGE_DIR"] = tempfile.mkdtemp(prefix="studio-test-")
os.environ["STUDIO_REQUIRE_OWNER_2FA"] = "false"


@pytest.fixture(scope="session", autouse=True)
def database():
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        c.execute(f"drop database if exists {TEST_DB} with (force)")
        c.execute(f"create database {TEST_DB}")
    from app import db
    from app.migrate import migrate
    from app.seed import seed
    db.reset_pool()
    migrate(os.environ["DATABASE_URL"])
    seed("owner@test.rs", "Lozinka-123", "Vlasnik")
    # the Editor-in-Chief is switched off on the server (owner 14.12., migration 017); her plan code is still tested
    db.exec("update agents set status = 'enabled' where key = 'editor_in_chief'")
    from app.security import hash_password
    db.exec("insert into app_users(email, name, password_hash, role) values ('admin@test.rs','Admin',%s,'admin')", [hash_password("Lozinka-123")])
    db.exec("insert into app_users(email, name, password_hash, role) values ('editor@test.rs','Urednik',%s,'editor')", [hash_password("Lozinka-123")])
    yield
    db.reset_pool()


@pytest.fixture
def owner():
    from app import db
    return db.one("select * from app_users where email = 'owner@test.rs'")


@pytest.fixture
def admin():
    from app import db
    return db.one("select * from app_users where email = 'admin@test.rs'")


@pytest.fixture(autouse=True)
def no_network_feeds(monkeypatch):
    """Tests never fetch real RSS feeds (they made the suite depend on the network)."""
    from app.services import rss

    def offline(url, max_redirects=5):
        raise rss.UnsafeUrl("testovi ne preuzimaju prave izvore")
    monkeypatch.setattr(rss, "_http_get", offline)


@pytest.fixture(autouse=True)
def empty_brand_library():
    """PR 35: production searches write to the brand library (pauses, pages that worked); every test starts without
    what another test's simulated sites taught it."""
    from app import db
    db.exec("truncate source_checks, brand_product_pages, brand_sources, brands")
    yield
