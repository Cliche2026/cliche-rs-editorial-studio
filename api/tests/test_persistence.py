"""Nothing the owner connected or configured may be lost on update, restart or reset-content."""
import re
from pathlib import Path

import yaml

from app import db, reset_content, seed
from app.adapters import base

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = yaml.safe_load((ROOT / "deploy/docker-compose.yml").read_text())
SCRIPT = (ROOT / "deploy/studio.sh").read_text()


def _api_volume_targets() -> list[str]:
    return [v.split(":")[1] for v in COMPOSE["services"]["api"]["volumes"] if v.split(":")[0] in COMPOSE["volumes"]]


def test_rotating_tokens_live_on_a_named_volume(monkeypatch, tmp_path):
    # where write_rotating_secret writes inside the image (STUDIO_STORAGE_DIR=/data/storage)
    monkeypatch.setattr(base.get_settings(), "storage_dir", Path("/data/storage"))
    target = str(Path(base.get_settings().storage_dir).parent / "secrets")
    assert target in _api_volume_targets(), "OAuth refresh tokens would be lost on every rebuild"
    assert "/data/storage" in _api_volume_targets()


def test_every_rotating_secret_name_is_written_through_the_helper():
    src = "\n".join(p.read_text() for p in (ROOT / "api/app").rglob("*.py"))
    written = set(re.findall(r'write_rotating_secret\("([A-Z_]+)"', src))
    assert {"CANVA_REFRESH_TOKEN", "GOOGLE_OAUTH_REFRESH_TOKEN"} <= written
    # no other place writes token files directly
    assert src.count("os.replace(tmp, d / name)") == 1 and "p.write_text(value)" not in src


def test_keys_live_in_env_file_that_updates_never_touch():
    gi = (ROOT / ".gitignore").read_text().split()
    assert ".env" in gi                                 # git reset --hard keeps ignored files
    assert 'git reset -q --hard "$ref"' in SCRIPT          # updates install a released tag (review 2, finding 10)
    assert not re.search(r"down\s+-v|volume\s+rm|system\s+prune|rm\s+-f?\s*\S*\.env", SCRIPT)
    assert '[ -n "$(getenv $k)" ] || setenv' in SCRIPT    # install never regenerates existing secrets
    for name in ("OPENAI_API_KEY", "CANVA_CLIENT_ID", "CANVA_CLIENT_SECRET", "GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET",
                 "WP_USERNAME", "WP_APP_PASSWORD", "META_PAGE_TOKEN"):
        assert name in SCRIPT, f"{name} cannot be entered with studio.sh secret"


def test_data_volumes_for_db_n8n_and_certificates():
    vols = {s: [v.split(":")[0] for v in COMPOSE["services"][s].get("volumes", [])] for s in COMPOSE["services"]}
    assert "db" in vols["db"] and "n8n" in vols["n8n"] and "caddy" in vols["caddy"]


def test_restart_reseed_and_reset_keep_integration_settings():
    db.exec("update integrations set mode = 'live', config = config || '{\"property_id\": \"524504482\"}' where key = 'ga4'")
    db.exec("update integrations set mode = 'live' where key = 'canva'")
    before = db.all("select key, mode::text, config from integrations order by key")
    seed.seed()                      # runs on every container start
    reset_content.reset()            # owner's content reset
    assert db.all("select key, mode::text, config from integrations order by key") == before
    db.exec("update integrations set mode = 'test' where key in ('ga4', 'canva')")
