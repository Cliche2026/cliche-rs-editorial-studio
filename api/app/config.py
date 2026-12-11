"""Runtime configuration. Every value comes from environment variables; secrets never live in the database."""
import os
from functools import lru_cache
from pathlib import Path


class Settings:
    def __init__(self) -> None:
        env = os.environ.get
        self.env = env("STUDIO_ENV", "development")
        self.database_url = env("DATABASE_URL", "postgresql://postgres@/studio?host=/tmp/pg")
        self.jwt_secret = env("STUDIO_JWT_SECRET", "dev-only-change-me")
        self.service_token = env("STUDIO_SERVICE_TOKEN", "dev-service-token")
        self.media_secret = env("STUDIO_MEDIA_SECRET", self.jwt_secret + "-media")
        self.storage_dir = Path(env("STUDIO_STORAGE_DIR", str(Path(__file__).resolve().parents[2] / "storage")))
        self.public_base_url = env("STUDIO_PUBLIC_URL", "http://localhost:8000")
        self.web_dist = Path(env("STUDIO_WEB_DIST", str(Path(__file__).resolve().parents[2] / "web" / "dist")))
        self.instructions_dir = Path(__file__).resolve().parents[2] / "agents" / "instructions"
        self.fonts_dir = Path(env("STUDIO_FONTS_DIR", str(Path(__file__).resolve().parents[2] / "brand" / "fonts")))
        self.n8n_base_url = env("N8N_BASE_URL", "")
        self.n8n_webhook_secret = env("N8N_WEBHOOK_SECRET", "")
        self.timezone = env("STUDIO_TZ", "Europe/Belgrade")
        self.access_token_hours = int(env("STUDIO_TOKEN_HOURS", "12"))
        self.require_owner_2fa = env("STUDIO_REQUIRE_OWNER_2FA", "true").lower() == "true"
        self.http_timeout = float(env("STUDIO_HTTP_TIMEOUT", "60"))
        # hosts integration URLs (base_url) may point to; set on the server only (.env), never from the dashboard
        self.allowed_hosts = {h.strip().lower() for h in env(
            "STUDIO_ALLOWED_HOSTS", "cliche.rs,www.cliche.rs,api.openai.com").split(",") if h.strip()}

    def secret(self, name: str) -> str | None:
        """Integration secrets are read only from the environment, by name."""
        v = os.environ.get(name)
        return v or None

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
