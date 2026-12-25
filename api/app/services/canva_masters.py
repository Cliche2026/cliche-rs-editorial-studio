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
            "text_zone": (0.49, 0.66),
            # the master's title box (left 120, width 840 px) reaches 0.889 of the width, under TikTok's buttons: the
            # title is broken into lines short enough (at most 0.76 of the width, centred) to stay inside 0.12–0.88
            "text_x": (0.111, 0.889), "title_px": 80, "wrap_title": True,
            # where each element of the master sits (y0, y1, x0, x1 as parts of the frame) and its colour, for the
            # readability check of videos; the logo zone is generous, so a small shift in the master is still covered
            "elements": {"title": ((0.49, 0.62, 0.12, 0.88), "#FFFFFF"), "category": ((0.60, 0.67, 0.20, 0.80), "#FFFFFF"),
                         "logo": ((0.07, 0.15, 0.36, 0.64), "#C7B299")}}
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
SAFE_VERTICAL = {"top": 0.13, "bottom": 0.30, "left": 0.12, "right": 0.12}   # TikTok caption + buttons cover the most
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
    if not (top >= SAFE_VERTICAL["top"] and bottom <= 1 - SAFE_VERTICAL["bottom"]):
        return False
    left, right = m.get("text_x", (0.0, 1.0))
    inside_x = left >= SAFE_VERTICAL["left"] and right <= 1 - SAFE_VERTICAL["right"]
    return inside_x or bool(m.get("wrap_title"))   # a wider box is kept inside by breaking the title (wrap_title)


def title_chars(m: dict) -> int:
    """Most characters per title line so a centred line stays inside the apps' side safe zones."""
    safe_w = (1 - SAFE_VERTICAL["left"] - SAFE_VERTICAL["right"]) * m["size"][0]
    return max(10, int(safe_w / (0.52 * m["title_px"])))   # Playfair Display bold: ~0.52 em per character


def wrap_title(text: str, n: int) -> str:
    lines, cur = [], ""
    for w in text.split():
        if cur and len(cur) + 1 + len(w) > n:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return "\n".join(lines)


def fields(key: str, content: dict) -> dict:
    """Text values for a master from Nina's content; never sends a field the master does not have."""
    m = MASTERS[key]
    cat = (content.get("category") or content.get("kicker") or "").strip()
    vals = {"TITLE": content.get("title", ""), "KICKER": cat.upper(),
            "BODY_TITLE": content.get("body_title", ""), "BODY": content.get("body", ""), "TITLE2": content.get("title2", "")}
    out = {k: (str(vals[k]) if k == "TITLE" else _clip(vals[k], 300 if k == "BODY" else 120))
           for k in m["texts"] if vals.get(k)}
    if m.get("wrap_title") and out.get("TITLE"):
        out["TITLE"] = wrap_title(out["TITLE"], title_chars(m))
    return out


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


def reserve(key: str, design_id: str, *, run_id: str | None = None) -> bool:
    """Atomically checks today's limit and records one attempt (control of PR 41, round 2): a transaction-wide
    advisory lock serialises all reservations, so parallel requests can never go over the limit. False (and one
    notice a day) once the limit is reached."""
    from . import budget
    limit = limits()["daily_autofills"]   # read before the transaction: no second pool connection while holding the lock
    with db.tx() as c:
        c.execute("select pg_advisory_xact_lock(hashtext('canva_daily_quota'))")
        used = c.execute("""select count(*) n from cost_events where provider = 'canva' and kind = 'tool'
                            and created_at >= date_trunc('day', now())""").fetchone()["n"]
        ok = used < limit
        if ok:
            budget.record_cost(run_id=run_id, agent_key="designer", provider="canva", model=f"master:{design_id}", kind="tool",
                               units={"autofill": 1, "template": key}, est=0, cost=0, is_test=False, note=f"{key}: pokušaj",
                               conn=c)
    if not ok:
        allowed()   # sends the once-a-day notice
    return ok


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
