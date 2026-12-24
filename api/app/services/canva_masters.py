"""Cliché master templates in Canva (owner 2026-12-24) — the ONE place their IDs live.

The owner approved her own CLICHÉ templates (Feed, Carousel, Story, Reels/TikTok cover and video), rebuilt as editable
Canva designs in the folder "CLICHÉ — Social Media Templates". Each master is a normal Canva design whose photo and
texts are tagged as autofill data fields. Nina never edits a master: the Canva Connect API "create_from_design"
autofill job makes a NEW design from it for every post (checked on canva.dev 2026-12-24: create_from_design, the
design dataset API and video values in image fields are generally available since 2026-08-25), and that copy is
exported as PNG pages or MP4.

Changing a template later: put the new Canva design ID in Settings (key `canva_masters`, e.g.
{"ig_post": "DAH…"}). Only design IDs are taken from there; field names, sizes and safe zones stay here, so Nina's
logic never changes with a template swap.
"""
import re

from .. import db

FOLDER_NAME = "CLICHÉ — Social Media Templates"
FOLDER_ID = "FAHerYIk7hk"

# owner's palette (2026-12-24): burgundy, champagne, ivory; typography stays the one in her Canva templates
PALETTE = {"bordo": "#4A292D", "champagne": "#C7B299", "ivory": "#FAF7F2"}

FEED = {"design_id": "DAHerL2_MB0", "name": "CLICHÉ MASTER — Instagram Feed", "size": (1080, 1350),
        "images": ("IMAGE",), "texts": ("TITLE", "KICKER"), "export": "png", "pages": 1,
        # text block (title + category) as a share of the height; the photo should be calm there
        "text_zone": (0.72, 0.93)}
STORY = {"design_id": "DAHerPmFms8", "name": "CLICHÉ MASTER — Instagram Story", "size": (1080, 1920),
         "images": ("IMAGE",), "texts": ("TITLE", "KICKER"), "export": "png", "pages": 1,
         "text_zone": (0.70, 0.87)}
# One 9:16 master serves Reels and TikTok, cover (photo -> PNG) and video (clip -> MP4): the title and category sit
# between 50% and 66% of the height, clear of the apps' top bar, right-hand buttons and bottom caption/controls.
VERTICAL = {"design_id": "DAHerYVsXJs", "name": "CLICHÉ MASTER — Reels i TikTok (naslovna i video)", "size": (1080, 1920),
            "images": ("IMAGE",), "texts": ("TITLE", "KICKER"), "export": "png", "pages": 1,
            "text_zone": (0.49, 0.66)}
CAROUSEL = {"design_id": "DAHerL0t0N0", "name": "CLICHÉ MASTER — Instagram Carousel", "size": (1080, 1350),
            # page 1: photo + title + category; page 2: burgundy with heading and text; page 3: second photo + text
            "images": ("IMAGE", "IMAGE2"), "texts": ("TITLE", "KICKER", "BODY_TITLE", "BODY", "TITLE2"),
            "export": "png", "pages": 3, "text_zone": (0.66, 0.93)}

MASTERS: dict[str, dict] = {
    # horoscope cards stay on the Studio's text cards: twelve signs need more text than these masters hold
    "ig_post": FEED,
    "sponsored_ig": FEED,
    "ig_story": STORY,
    "ig_reel_cover": VERTICAL,
    "tiktok_cover": VERTICAL,
    "reels_video": {**VERTICAL, "export": "mp4", "video": True},
    "tiktok_video": {**VERTICAL, "export": "mp4", "video": True},
    "ig_carousel": CAROUSEL,
}

# Safe zones of the apps (share of a 1080x1920 frame) used to check that text never sits under their controls.
SAFE_VERTICAL = {"top": 0.13, "bottom": 0.30, "right": 0.12}   # TikTok caption + buttons cover the most
_DESIGN_ID = re.compile(r"^D[A-Za-z0-9_-]{10}$")


def overrides() -> dict:
    raw = db.setting("canva_masters", {}) or {}
    return {k: v for k, v in raw.items() if k in MASTERS and isinstance(v, str) and _DESIGN_ID.match(v)} \
        if isinstance(raw, dict) else {}


def master_for(key: str) -> dict | None:
    m = MASTERS.get(key)
    if not m:
        return None
    o = overrides().get(key)
    return {**m, "key": key, "design_id": o or m["design_id"]}


def text_in_safe_zone(m: dict) -> bool:
    """For Reels/TikTok (video and cover): the master's text block must sit outside the apps' controls."""
    if m.get("key") not in ("reels_video", "tiktok_video", "ig_reel_cover", "tiktok_cover"):
        return True
    top, bottom = m["text_zone"]
    return top >= SAFE_VERTICAL["top"] and bottom <= 1 - SAFE_VERTICAL["bottom"]


def fields(key: str, content: dict) -> dict:
    """Text values for a master from Nina's content; never sends a field the master does not have."""
    m = MASTERS[key]
    cat = (content.get("category") or content.get("kicker") or "").strip()
    vals = {"TITLE": content.get("title", ""), "KICKER": cat.upper(),
            "BODY_TITLE": content.get("body_title", ""), "BODY": content.get("body", ""), "TITLE2": content.get("title2", "")}
    return {k: _clip(vals[k], 300 if k == "BODY" else 120) for k in m["texts"] if vals.get(k)}


def _clip(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n - 1].rsplit(" ", 1)[0] + "…"


# ---------------------------------------------------------------- usage and limits (owner 2026-12-24, point 4)
DEFAULT_LIMITS = {"daily_autofills": 80}


def limits() -> dict:
    raw = db.setting("canva_limits", {}) or {}
    out = dict(DEFAULT_LIMITS)
    if isinstance(raw, dict) and isinstance(raw.get("daily_autofills"), int) and 0 <= raw["daily_autofills"] <= 1000:
        out["daily_autofills"] = raw["daily_autofills"]
    return out


def used_today() -> int:
    return db.val("""select count(*) from cost_events where provider = 'canva' and kind = 'tool'
                     and created_at >= date_trunc('day', now())""") or 0


def allowed() -> bool:
    """False once today's Canva autofills reach the owner's limit (Podešavanja → canva_limits): the Studio then draws
    the same master layout itself, and she is told once a day."""
    if used_today() < limits()["daily_autofills"]:
        return True
    from ..adapters import notify
    if not db.val("""select 1 from notifications where title = 'Dnevni limit za Canvu je dostignut'
                     and created_at >= date_trunc('day', now()) limit 1"""):
        notify.send("Dnevni limit za Canvu je dostignut", f"Do kraja dana vizuale crta Studio (limit "
                    f"{limits()['daily_autofills']} popunjavanja dnevno, Podešavanja → canva_limits).", "warning", "/visuals")
    return False


def record_use(key: str, design_id: str, new_design: str = "", pages: int = 0, *, run_id: str | None = None) -> None:
    """One row per Canva autofill + export ATTEMPT, written before the call (a failed one counts towards the limit too):
    the Budget page shows how many were made (Canva Pro: no per-call price)."""
    from . import budget
    budget.record_cost(run_id=run_id, agent_key="designer", provider="canva", model=f"master:{design_id}", kind="tool",
                       units={"autofill": 1, "template": key}, est=0, cost=0, is_test=False, note=f"{key}: pokušaj")
