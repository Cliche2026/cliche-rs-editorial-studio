import os
import secrets
import tempfile

import psycopg
import pytest

ADMIN_URL = os.environ.get("TEST_ADMIN_URL", "postgresql://postgres@/postgres?host=/tmp/pg")
# Review 18.12. (second round, point 1): every run makes its OWN new database with a unique name and a secret token in
# a marker table. No existing database is ever dropped: the name can't exist before (creating it fails if it does),
# and at the end only the database that carries this run's token is removed.
# (kept in this process's environment: a test module that imports this file a second time must see the same run)
RUN_TOKEN = os.environ.setdefault("STUDIO_PYTEST_TOKEN", secrets.token_hex(16))
TEST_DB = os.environ.setdefault("STUDIO_PYTEST_DB", f"studio_test_{os.getpid()}_{secrets.token_hex(4)}")
os.environ["DATABASE_URL"] = f"postgresql://postgres@/{TEST_DB}?host=/tmp/pg"
os.environ["STUDIO_STORAGE_DIR"] = tempfile.mkdtemp(prefix="studio-test-")
os.environ["STUDIO_REQUIRE_OWNER_2FA"] = "false"


def isolation_problem(conn) -> str:
    """Why this connection is NOT this run's own test database ("" when it is): its name, and the marker table with
    this run's secret token. A database someone else made can't carry the token."""
    name = conn.execute("select current_database()").fetchone()[0]
    if name != TEST_DB:
        return f"baza '{name}' nije baza ovog test runa"
    if not conn.execute("select to_regclass('public.pytest_isolated_marker') is not null").fetchone()[0]:
        return f"baza '{name}' nema oznaku test runa"
    token = conn.execute("select token from pytest_isolated_marker limit 1").fetchone()
    if not token or token[0] != RUN_TOKEN:
        return f"baza '{name}' nije napravljena u ovom test runu"
    return ""


def create_run_db(admin_url: str, name: str) -> None:
    """Create a NEW database; raises if one with that name exists (it is never dropped or reused)."""
    if "host=/tmp/" not in admin_url:
        raise RuntimeError("testna baza se pravi samo na lokalnom socketu (/tmp)")
    with psycopg.connect(admin_url, autocommit=True) as c:
        if c.execute("select 1 from pg_database where datname = %s", [name]).fetchone():
            raise RuntimeError(f"baza {name} već postoji: ne briše se i ne koristi")
        c.execute(f'create database "{name}"')
    with psycopg.connect(admin_url.replace("/postgres?", f"/{name}?"), autocommit=True) as c:
        c.execute("create table pytest_isolated_marker(token text not null, created_at timestamptz default now())")
        c.execute("insert into pytest_isolated_marker(token) values (%s)", [RUN_TOKEN])


def drop_run_db(admin_url: str, name: str) -> bool:
    """Drop the run's database at the end, only after its token is verified."""
    try:
        with psycopg.connect(admin_url.replace("/postgres?", f"/{name}?"), autocommit=True) as c:
            if isolation_problem(c):
                return False
    except psycopg.Error:
        return False
    with psycopg.connect(admin_url, autocommit=True) as c:
        c.execute(f'drop database "{name}" with (force)')
    return True


def assert_isolated_test_db() -> None:
    """Nothing is emptied or deleted unless the connection really is this run's own database. Stops the whole run
    otherwise — before any TRUNCATE."""
    from app.config import get_settings
    with psycopg.connect(get_settings().database_url) as c:   # the very address the app's pool uses
        why = isolation_problem(c)
    if why:
        pytest.exit(f"Testovi zaustavljeni: {why}. Ništa nije obrisano.", returncode=3)


@pytest.fixture(scope="session", autouse=True)
def database():
    try:
        create_run_db(ADMIN_URL, TEST_DB)
    except Exception as e:  # noqa: BLE001
        pytest.exit(f"Testovi zaustavljeni: {e}. Ništa nije obrisano.", returncode=3)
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
    drop_run_db(ADMIN_URL, TEST_DB)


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
    assert_isolated_test_db()
    db.exec("truncate brand_media, brand_media_searches, brand_library_runs, source_checks, brand_product_pages, brand_sources, brands")
    yield
