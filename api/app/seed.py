"""Idempotent seed of reference data: categories, agents (+ initial instruction versions from agents/instructions),
integrations, settings, sources, zodiac signs, design templates and verified model prices.

Usage: python -m app.seed [--owner-email x --owner-password y --owner-name z]
"""
import argparse

from psycopg.types.json import Jsonb

from . import db
from .agents.schemas import BY_AGENT
from .config import get_settings
from .security import hash_password

CATEGORIES = [
    # slug, sr, en, wp_category_id (cliche.rs category IDs, read from the site 2026-12-15), target share %
    ("moda", "Moda", "Fashion", 5, 18), ("lepota", "Lepota", "Beauty", 10, 16),
    ("lifestyle", "Lifestyle", "Lifestyle", 19, 16), ("horoskop", "Horoskop", "Horoscope", 15, 10),
    ("zabava", "Zabava", "Entertainment", 14, 14), ("mans-world", "Man's World", "Man's World", 26, 10),
    ("zdravlje", "Zdravlje", "Health", 25, 10),
    ("zdrav-zivot", "Zdrav život", "Healthy Living", 22, 0),
    ("majka-i-dete", "Majka i dete", "Mother and Child", 49, 0),
]

# Actual WordPress taxonomy read from cliche.rs/wp-json/wp/v2/categories, 2026-12-30.
# Keep existing category IDs and editorial shares; new leaves start with zero independent quota.
SUBCATEGORIES = [
    # parent slug, leaf slug, name_sr, name_en, WP ID
    ("moda", "trendovi", "Trendovi", "Trends", 6),
    ("moda", "street-style", "Street style", "Street style", 7),
    ("moda", "poznati", "Stil poznatih", "Celebrity style", 8),
    ("lepota", "makeup", "Makeup", "Makeup", 11),
    ("lepota", "kosa", "Kosa", "Hair", 12),
    ("lepota", "koz", "Koža", "Skin", 249),
    ("lifestyle", "beograd", "Beograd", "Belgrade", 4),
    ("lifestyle", "home-style", "Home Style", "Home Style", 20),
    ("lifestyle", "putovanja", "Putovanja", "Travel", 21),
    ("lifestyle", "ljubav-i-seks", "Ljubav & Seks", "Love & Sex", 248),
    ("zabava", "art", "Art", "Art", 17),
    ("zabava", "film-i-tv", "Film i TV", "Film and TV", 16),
    ("zabava", "poznati-zabava", "Poznati", "Celebrities", 18),
    ("zabava", "horoskop", "Horoskop", "Horoscope", 15),
    ("mans-world", "stil", "Stil", "Style", 27),
    ("mans-world", "tech", "Tech", "Tech", 28),
    ("mans-world", "gaming", "Gaming", "Gaming", 29),
    ("zdrav-zivot", "ishrana", "Ishrana", "Nutrition", 23),
    ("zdrav-zivot", "fitness", "Fitness", "Fitness", 24),
    ("zdrav-zivot", "zdravlje", "Zdravlje", "Health", 25),
]
SECTIONS = [
    ("the-cliche-edit", "The Cliché Edit", "The Cliché Edit",
     "Nedeljni izbor mode, proizvoda, destinacija, trendova i uredničkih preporuka."),
    ("the-belgrade-edit", "The Belgrade Edit", "The Belgrade Edit",
     "Premium lokalni vodič: nova mesta, restorani, kulturni događaji, izložbe i urbani život u Beogradu."),
    ("cliche-people", "Cliché People", "Cliché People",
     "Originalni intervjui. Samo na osnovu stvarnih intervjua, odobrenih transkripata ili verifikovanog materijala."),
    ("cliche-select", "Cliché Select", "Cliché Select",
     "Kurirane preporuke proizvoda; kasnije affiliate i partnerstva."),
]

# key, number, name_sr, name_en, role_sr, provider, model, temperature, max_tokens, budget eur, daily limit, status, commercial, schedule
AGENTS = [
    ("editor_in_chief", 1, "Glavni urednik", "Editor-in-Chief", "Vodi tim, pravi planove i dodeljuje zadatke",
     "openai", "gpt-6.1-terra", 0.5, 6000, 2.5, 6, "disabled", False,
     [{"cron": "15 7 * * *", "task": "daily_plan", "label": "Dnevni plan"},
      {"cron": "0 20 * * *", "task": "daily_review", "label": "Večernji pregled"}]),
    ("trend_intelligence", 2, "Trendovi i tržišni uvid", "Trend & Market Intelligence",
     "Prati izvore i predlaže 15–20 tema dnevno", "openai", "gpt-6.1-terra", 0.7, 8000, 4.0, 4, "enabled", False,
     [{"cron": "0 6 * * *", "task": "scan", "label": "Jutarnje skeniranje"},
      {"cron": "0 12 * * *", "task": "scan_quick", "label": "Podnevna provera"},
      {"cron": "0 17 * * *", "task": "scan_quick", "label": "Popodnevna provera"}]),
    ("content_writer", 3, "Pisac sadržaja", "Content Writer", "Piše tekstove o brendovima i proizvodima",
     "openai", "gpt-6.2-sol", 0.8, 9000, 11.0, 8, "enabled", False, []),
    ("horoscope", 4, "Horoskop specijalista", "Horoscope Specialist", "Dnevni, nedeljni, mesečni i ljubavni horoskop",
     "openai", "gpt-6.2-sol", 0.9, 9000, 2.5, 4, "enabled", False,
     # owner 2026-12-15: the daily horoscope is off (settings production.horoscope_daily, migration 025)
     [{"cron": "0 14 * * 4", "task": "horoscope_weekly", "label": "Nedeljni horoskop"},
      {"cron": "0 14 25 * *", "task": "horoscope_monthly", "label": "Mesečni horoskop"}]),
    ("quality_control", 5, "Kontrola kvaliteta i SEO", "Quality Control & SEO", "Proverava tačnost, jezik i SEO",
     "openai", "gpt-6.1-terra", 0.2, 4000, 4.5, 20, "enabled", False, []),
    ("designer", 6, "Art direktor i dizajner", "Art Director & Designer", "Vizuali za sajt i mreže",
     "openai", "gpt-6-luna", 0.6, 2000, 12.0, 60, "enabled", False, []),
    ("web_publisher", 7, "Objavljivanje na sajt", "WordPress Publishing", "Objavljuje samo odobren sadržaj",
     "none", "none", 0, 0, 0, 50, "enabled", False,
     [{"cron": "*/5 * * * *", "task": "publish_due", "label": "Objava zakazanog"}]),
    ("social_media", 8, "Menadžer društvenih mreža", "Social Media Manager", "Objave za Instagram, Facebook i TikTok",
     "openai", "gpt-6.1-terra", 0.8, 4000, 1.5, 10, "enabled", False, []),
    ("growth_analytics", 9, "Rast i analitika", "Growth & Analytics", "Analiza rezultata i preporuke",
     "openai", "gpt-6-luna", 0.3, 4000, 1.0, 4, "enabled", False,
     [{"cron": "0 3 * * *", "task": "collect", "label": "Prikupljanje analitike"},
      {"cron": "0 20 * * *", "task": "report_daily", "label": "Dnevni izveštaj"},
      {"cron": "0 9 * * 1", "task": "report_weekly", "label": "Nedeljni izveštaj"},
      {"cron": "0 9 1 * *", "task": "report_monthly", "label": "Mesečni izveštaj"}]),
    ("commercial", 10, "Komercijalni agent", "Commercial Agent", "Partnerstva i sponzorisani sadržaj (kasnije)",
     "openai", "gpt-6.1-terra", 0.7, 4000, 0, 0, "disabled", True, []),
    ("affiliate", 11, "Affiliate agent", "Affiliate Agent", "Cliché Select i affiliate linkovi (kasnije)",
     "openai", "gpt-6.1-terra", 0.7, 4000, 0, 0, "disabled", True, []),
]

INTEGRATIONS = [
    # key, name, publishing?, secret env names, config
    ("openai", "OpenAI (tekst, slike, embedding)", False, ["OPENAI_API_KEY"], {"base_url": "https://api.openai.com/v1"}),
    ("anthropic", "Anthropic (alternativni model)", False, ["ANTHROPIC_API_KEY"], {}),
    ("wordpress", "WordPress — cliche.rs", True, ["WP_USERNAME", "WP_APP_PASSWORD"],
     {"base_url": "https://cliche.rs", "post_status_on_publish": "publish", "default_author_id": None,
      "yoast_fields_via": "cliche-studio-helper plugin (needs authorisation)"}),
    ("meta", "Meta — Instagram i Facebook", True, ["META_PAGE_TOKEN"],
     {"graph_version": "v24.0", "page_id": None, "ig_user_id": None}),
    # TikTok Content Posting API (photo posts). Unaudited apps may post only privately; "MEDIA_UPLOAD" sends the post to
    # the Cliché account's TikTok inbox, where the owner adds a sound and posts it in the app; "DIRECT_POST" posts at once.
    ("tiktok", "TikTok — objave (Content Posting API)", True,
     ["TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET", "TIKTOK_REFRESH_TOKEN"],
     {"post_mode": "MEDIA_UPLOAD", "privacy_level": "PUBLIC_TO_EVERYONE",
      "auto_add_music": True, "username": None}),
    ("canva", "Canva Connect API", False, ["CANVA_CLIENT_ID", "CANVA_CLIENT_SECRET", "CANVA_REFRESH_TOKEN"],
     {"brand_kit": None, "use_for_formats": ["ig_post", "ig_carousel", "ig_story", "fb_post", "horoscope_ig", "tiktok_photo"]}),
    ("ga4", "Google Analytics 4 (čitanje)", False, ["GOOGLE_SERVICE_ACCOUNT_JSON"], {"property_id": None}),
    ("gsc", "Google Search Console (čitanje)", False, ["GOOGLE_SERVICE_ACCOUNT_JSON"], {"site_url": "sc-domain:cliche.rs"}),
    ("wp_archive", "cliche.rs arhiva (javni REST, čitanje)", False, [], {"base_url": "https://cliche.rs", "per_page": 100}),
    # free photos (licence allows commercial use; photographer credited). Free key: 200 requests/hour, 20,000/month
    # free photos, downloaded to our server (no hotlinking), author credited. 100 requests/min; searches cached 24 h
    ("pixabay", "Pixabay — besplatne fotografije", False, ["PIXABAY_API_KEY"], {"base_url": "https://pixabay.com/api/"}),
    ("pexels", "Pexels — besplatne fotografije", False, ["PEXELS_API_KEY"], {"base_url": "https://api.pexels.com/v1"}),
    # the Instagram bio link page (owner 2026-12-14): each article live on cliche.rs is added at the top. Private App on
    # lnk.bio/manage/developers; keep_last 0 = keep every link (only links the Studio added are ever removed)
    ("linkbio", "Lnk.Bio — link u bio (Instagram)", True, ["LNKBIO_CLIENT_ID", "LNKBIO_CLIENT_SECRET"],
     {"profile_url": None, "keep_last": 0, "with_image": True, "group_id": None}),
    ("telegram", "Telegram obaveštenja", False, ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"], {}),
    ("n8n", "n8n orkestracija", False, ["STUDIO_SERVICE_TOKEN"], {}),
]

SETTINGS = {
    "publishing_paused": False,
    "paused_channels": [],
    "agents_paused": False,
    "qc_max_revisions": 2,
    "production": {"articles_per_day": 4, "topics_per_scan": 18, "ig_posts_per_day": 2, "stories_per_day": 6,
                   "fb_posts_per_day": 2, "tiktok_posts_per_day": 2, "horoscope_daily": False,
                   # owner 2026-12-15: the writer searches the web for real product pages (links, prices)
                   "writer_web_search": True, "writer_max_searches": 8,
                   # owner 2026-12-14: 3–4 photos per text; AI makes what brand and free photos don't cover
                   "ai_model_featured": "gpt-image-2.6-sunburst", "ai_model_inline": "gpt-image-2.6-flare"},
    "budget": {"monthly_limit_eur": 40, "economy_from_eur": 28, "critical_from_eur": 36, "usd_eur": 0.86,
               "fixed_monthly": [{"name": "VPS (n8n + API)", "eur": 7.0}, {"name": "Off-site backup", "eur": 0.5}],
               "batch_where_possible": True},
    "timezone": "Europe/Belgrade",
    "publish_slots": ["08:00", "11:00", "14:00", "18:00", "21:00"],
    "brand": {"ivory": "#FAF7F2", "black": "#111111", "champagne": "#B89B6A", "name": "CLICHÉ"},
}

SOURCES = [
    ("Vogue", "https://www.vogue.com/feed/rss", "en", "international", "moda", 5),
    ("ELLE", "https://www.elle.com/rss/all.xml/", "en", "international", "moda", 4),
    ("Harper's Bazaar", "https://www.harpersbazaar.com/rss/all.xml/", "en", "international", "moda", 4),
    ("GQ", "https://www.gq.com/feed/rss", "en", "international", "mans-world", 4),
    ("Esquire", "https://www.esquire.com/rss/all.xml/", "en", "international", "mans-world", 4),
    ("Allure", "https://www.allure.com/feed/rss", "en", "international", "lepota", 4),
    ("Byrdie", "https://www.byrdie.com/rss", "en", "international", "lepota", 3),
    ("Cosmopolitan", "https://www.cosmopolitan.com/rss/all.xml/", "en", "international", "lifestyle", 3),
    ("Grazia", "https://graziadaily.co.uk/feed/", "en", "international", "moda", 3),
    ("People", "https://people.com/feed/", "en", "international", "zabava", 3),
    ("Condé Nast Traveler", "https://www.cntraveler.com/feed/rss", "en", "international", "lifestyle", 4),
    ("Time Out", "https://www.timeout.com/rss", "en", "international", "lifestyle", 3),
    ("Journal.rs", "https://www.journal.rs/feed/", "sr", "serbia", "lifestyle", 3),
    ("Buro 24/7", "https://www.buro247.rs/feed", "sr", "serbia", "moda", 3),
]

ZODIAC = [
    ("ovan", 1, "Ovan", "Aries", "21. mart – 20. april", "vatra", "kardinalni", "Mars", ["hrabrost", "inicijativa", "energija"]),
    ("bik", 2, "Bik", "Taurus", "21. april – 20. maj", "zemlja", "fiksni", "Venera", ["stabilnost", "čulnost", "istrajnost"]),
    ("blizanci", 3, "Blizanci", "Gemini", "21. maj – 20. jun", "vazduh", "promenljivi", "Merkur", ["radoznalost", "komunikacija", "duh"]),
    ("rak", 4, "Rak", "Cancer", "21. jun – 22. jul", "voda", "kardinalni", "Mesec", ["nežnost", "intuicija", "dom"]),
    ("lav", 5, "Lav", "Leo", "23. jul – 22. avgust", "vatra", "fiksni", "Sunce", ["šarm", "kreativnost", "velikodušnost"]),
    ("devica", 6, "Devica", "Virgo", "23. avgust – 22. septembar", "zemlja", "promenljivi", "Merkur", ["preciznost", "briga", "analiza"]),
    ("vaga", 7, "Vaga", "Libra", "23. septembar – 22. oktobar", "vazduh", "kardinalni", "Venera", ["harmonija", "estetika", "diplomatija"]),
    ("skorpija", 8, "Škorpija", "Scorpio", "23. oktobar – 21. novembar", "voda", "fiksni", "Pluton i Mars", ["strast", "dubina", "transformacija"]),
    ("strelac", 9, "Strelac", "Sagittarius", "22. novembar – 21. decembar", "vatra", "promenljivi", "Jupiter", ["optimizam", "avantura", "sloboda"]),
    ("jarac", 10, "Jarac", "Capricorn", "22. decembar – 20. januar", "zemlja", "kardinalni", "Saturn", ["ambicija", "disciplina", "odgovornost"]),
    ("vodolija", 11, "Vodolija", "Aquarius", "21. januar – 19. februar", "vazduh", "fiksni", "Uran i Saturn", ["originalnost", "nezavisnost", "vizija"]),
    ("ribe", 12, "Ribe", "Pisces", "20. februar – 20. mart", "voda", "promenljivi", "Neptun i Jupiter", ["mašta", "empatija", "umetnost"]),
]

# Template layouts are interpreted by services/renderer.py (programmatic fallback to Canva).
def _layout(kind: str) -> dict:
    base = {"background": "palette", "margin": 0.07, "logo": True}
    if kind == "web_featured":
        return {**base, "image_area": [0, 0, 0.58, 1], "text_area": [0.62, 0.12, 0.96, 0.88],
                "kicker_size": 0.032, "title_size": 0.075, "align": "left"}
    if kind == "fb_post":
        return {**base, "image_area": [0, 0, 1, 0.62], "text_area": [0.08, 0.66, 0.92, 0.95],
                "kicker_size": 0.028, "title_size": 0.06, "align": "left"}
    # Instagram (owner's rules 2026-12-14): every feed image has the Cliché logo at the top and the category at the
    # bottom; a Reel cover has the article title at the bottom; a Story has logo, category, title, cliche.rs and
    # "Link u bio". "safe" keeps text inside what the grid crop and the app's buttons leave visible.
    ig = {"style": "ig", "logo": True}
    if kind in ("ig_post", "sponsored_ig"):
        return {**ig, "bottom": "category", "safe": [0.055, 0.945], "kicker_size": 0.022, "title_size": 0.062,
                "label": "SPONZORISANO" if kind == "sponsored_ig" else None}
    if kind == "ig_carousel":
        return {**ig, "photo": False, "bottom": "category", "safe": [0.055, 0.945], "kicker_size": 0.022,
                "title_size": 0.062, "body_size": 0.032, "align": "left", "page_numbers": True}
    if kind == "tiktok_photo":
        # the owner's "Cliche Tik Tok" design: full-screen photo, logo on top, white capitals, category under the
        # headline; text ends above TikTok's caption area (bottom ~20 %)
        return {"full_bleed": True, "text_area": [0.1, 0.5, 0.88, 0.79], "kicker_size": 0.03, "title_size": 0.034,
                "body_size": 0.024}
    if kind == "horoscope_meme":   # owner 2026-12-14: humorous weekly horoscope, caption above the image (meme style)
        return {**base, "logo": False, "image_area": [0, 0.3, 1, 1], "text_area": [0.08, 0.05, 0.92, 0.28],
                "kicker_size": 0.024, "title_size": 0.042, "align": "center", "valign": "center"}
    if kind == "horoscope_ig":
        return {**ig, "photo": False, "bottom": "category", "safe": [0.055, 0.945], "kicker_size": 0.022,
                "title_size": 0.07, "body_size": 0.032, "zodiac_glyph": True}
    if kind == "ig_story":
        return {**ig, "bottom": "story", "safe": [0.09, 0.85], "logo_size": 0.024, "kicker_size": 0.018,
                "title_size": 0.04, "body_size": 0.021}
    if kind == "ig_reel_cover":
        return {**ig, "bottom": "title", "safe": [0.14, 0.86], "logo_size": 0.024, "title_size": 0.042}
    return base


TEMPLATES = [
    ("web_featured", "Sajt — naslovna slika članka", "web_featured", 1600, 900),
    ("ig_post", "Instagram objava 4:5", "ig_post", 1080, 1350),
    ("ig_carousel", "Instagram karusel slajd 4:5", "ig_carousel", 1080, 1350),
    ("ig_story", "Instagram Story 9:16", "ig_story", 1080, 1920),
    ("ig_reel_cover", "Instagram Reel / kratki video — naslovna 9:16", "ig_reel_cover", 1080, 1920),
    ("fb_post", "Facebook objava", "fb_post", 1200, 630),
    ("horoscope_ig", "Horoskop — Instagram kartica", "horoscope_ig", 1080, 1350),
    ("horoscope_story", "Horoskop — Story", "ig_story", 1080, 1920),
    ("horoscope_meme", "Horoskop — šaljiva kartica (tekst iznad slike)", "horoscope_meme", 1080, 1350),
    ("sponsored_ig", "Sponzorisani sadržaj — Instagram", "sponsored_ig", 1080, 1350),
    ("tiktok_photo", "TikTok foto slajd 9:16", "tiktok_photo", 1080, 1920),
    # owner 2026-12-24: from the CLICHÉ "Reels i TikTok" master (cover from a photo, video from her clean clip)
    ("tiktok_cover", "TikTok naslovna 9:16", "tiktok_photo", 1080, 1920),
    ("reels_video", "Reels video 9:16 (MP4)", "reels_video", 1080, 1920),
    ("tiktok_video", "TikTok video 9:16 (MP4)", "tiktok_video", 1080, 1920),
]

# Canva brand templates made in the owner's Canva account (folder "Cliché Studio šabloni") on 2026-12-11.
# Formats still drawn by the internal renderer until their Canva brand template is made and approved by the owner.
# Templates drawn only by the internal renderer until the owner makes a Canva brand template for them
# (horoscope_meme, 2026-12-14: caption above a photo; fields KICKER, TITLE, IMAGE if made in Canva).
INTERNAL_ONLY_TEMPLATES = {"horoscope_meme"}
CANVA_PENDING = {"tiktok_photo"} | INTERNAL_ONLY_TEMPLATES
# Data fields: KICKER, TITLE, IMAGE on all; BODY also on ig_carousel, ig_story, horoscope_ig, horoscope_story.
# Used only when the Canva integration is live; otherwise the internal renderer draws the same layouts.
# Instagram formats now take their Canva template from IG_TEMPLATE_UPGRADES (new layout of 2026-12-14).
# Owner 2026-12-24: the older brand templates (folder "Cliché Studio šabloni") are no longer used. Social formats are made
# from her CLICHÉ masters (services/canva_masters.py, the only place with their IDs); migration 029 clears old IDs.
CANVA_BRAND_TEMPLATES: dict[str, str] = {}

# Instagram layouts by the owner's rules of 2026-12-14 (logo at the top; category at the bottom of feed images;
# Reel title at the bottom; Story with category, title, cliche.rs and "Link u bio"). Applied once to servers that
# still have the older layout (no "style"), together with the Canva brand template made for the new layout
# (None: the internal renderer draws it until a matching Canva template exists).
IG_TEMPLATE_UPGRADES = {
    # layout upgrade only; the Canva brand templates of 2026-12-14 were replaced by the CLICHÉ masters (2026-12-24)
    "ig_post": None, "sponsored_ig": None, "ig_carousel": None, "horoscope_ig": None,
    "ig_story": None, "horoscope_story": None, "ig_reel_cover": None,
}


def _upgrade_ig_templates(c) -> None:
    for key, canva_id in IG_TEMPLATE_UPGRADES.items():
        row = c.execute("select format, layout from design_templates where key = %s", [key]).fetchone()
        if not row or (row["layout"] or {}).get("style") == "ig":
            continue
        c.execute("""update design_templates set layout = %s, canva_brand_template_id = %s, engine = %s,
                     version = version + 1 where key = %s""",
                  [Jsonb(_layout(key if key in ("horoscope_ig", "sponsored_ig") else row["format"])), canva_id,
                   "canva" if canva_id else "internal", key])


# Prices verified on developers.openai.com/api/docs/pricing on 2026-12-09 (USD per 1M tokens).
PRICES = [
    ("openai", "gpt-6-luna", "text", 0.10, 0.01, 0.50, None, "cheap"),
    ("openai", "gpt-6.1-terra", "text", 1.00, 0.05, 5.00, None, "mid"),
    ("openai", "gpt-6.2-sol", "text", 2.00, 0.10, 10.00, None, "strong"),
    ("openai", "gpt-6.2-astra", "text", 8.00, 0.40, 40.00, None, "premium"),
    ("openai", "gpt-5.4-mini", "text", 0.75, 0.075, 4.50, None, "mid"),
    ("openai", "text-embedding-3-small", "embedding", 0.02, 0, 0, None, None),
    # image tokens: $8 in / $30 out per 1M; ~1,600 output tokens for a medium 1024x1536 image -> ~$0.05 estimate
    ("openai", "gpt-image-2", "image", 5.00, 1.25, 30.00, 0.05, None),
    ("mock", "mock-1", "text", 0, 0, 0, None, "test"),
]


# Instruction/schema changes for agents that already exist on a server. Each runs once (found by its change note):
# a new version with the current instructions file and output schema becomes active, keeping the model settings of
# the active version; the previous version stays in the history for rollback (Agenti → Verzije).
AGENT_UPGRADES = [
    ("designer", "Slike u tekstu (1–3): brend/mesto → Pixabay/Pexels → AI, pregled slika pre izbora — 2026-12-12"),
    ("designer", "Instagram: logo gore, kategorija dole; Reel naslov dole; Story sa linkom — 2026-12-14"),
    ("social_media", "Instagram: logo gore, kategorija dole; Story i opis sa „Link u bio“ — 2026-12-14"),
    ("social_media", "TikTok: foto objava 9:16 (opis, hashtagovi, slajdovi) i ideja za video — 2026-12-14"),
    ("designer", "Profesionalne slike: 3–4 po tekstu, AI rezerva u Cliché stilu (GPT Image 2.6), press stranice brenda — 2026-12-14"),
    ("horoscope", "Šaljivi tematski nedeljni horoskop sa duhovitim vizualima — 2026-12-14"),
    ("content_writer", "Tekstovi o brendovima i proizvodima, linkovi ka proizvodima, pretraga interneta — 2026-12-15"),
    ("trend_intelligence", "Teme: najmanje dve trećine o brendovima i proizvodima — 2026-12-15"),
    ("trend_intelligence", "Sve teme su premium izbor proizvoda i brendova, uklopljeno sa Milicom i Ninom — 2026-12-15"),
    ("trend_intelligence", "Širok raspon tema, promocija brendova kroz svakodnevnicu — 2026-12-15"),
    ("content_writer", "Promocija brendova kroz svakodnevnicu; restorani, kultura, poznate ličnosti kroz brend — 2026-12-15"),
    ("content_writer", "Kratki tekstovi: oko 1,5 min čitanja (300–400 reči) — 2026-12-15"),
    ("quality_control", "Dužina teksta oko 1,5 min čitanja — 2026-12-15"),
    ("trend_intelligence", "Oblasti koje Nikola prati; teme za kratke tekstove — 2026-12-15"),
    ("content_writer", "Editorial Style Guide vlasnika: lifestyle native tekstovi, 400–550 reči — 2026-12-16"),
    ("quality_control", "Provera po vlasnikovom Editorial Style Guide-u — 2026-12-16"),
    ("trend_intelligence", "Naslovi ne uvek sa brojevima — 2026-12-16"),
    ("quality_control", "Provera tekstova o proizvodima — 2026-12-15"),
    ("designer", "Tekstovi o proizvodima: fotografije proizvoda sa stranica brenda — 2026-12-15"),
    ("social_media", "Opis objave imenuje brend i proizvod — 2026-12-15"),
    ("content_writer", "Linkovi proizvoda — 2026-12-18"),
    ("quality_control", "Linkovi proizvoda — 2026-12-18"),
    ("content_writer", "Vrste tekstova, prirodan uvod, bez izmišljenih utisaka — 2026-12-21"),
    ("quality_control", "Ton, dužina po vrsti teksta, bez dopisivanja radi broja reči — 2026-12-21"),
    ("designer", "CLICHÉ master šabloni za mreže, čista naslovna portala preko celog formata — 2026-12-24"),
]
# Only the LAST entry of an agent can create a version (its file is what the repository holds now). Earlier entries
# that were never recorded (two releases deployed at once) are marked applied without a version, so an old note can
# never label newer instructions again. Recorded notes live here, because agent_versions rows are immutable.
AGENT_UPGRADES += [   # owner 2026-12-25 (kept apart from the list above so parallel changes to it merge cleanly)
    ("content_writer", "Beauty: domaće prodavnice i apoteke, bez ponovljenih linkova, naslovi bez sistematskih brojeva — 2026-12-25"),
    ("quality_control", "Beauty: linija, nijansa, koncentracija i zapremina; domaća prodavnica kao link — 2026-12-25"),
]
AGENT_UPGRADES += [   # owner 2026-12-25: permanent upgrade of the agents and one-click revision
    ("content_writer", "Urednički ugao, najmanje tri preporuke, čist vidljiv tekst, kompletna revizija — 2026-12-25"),
    ("quality_control", "Poređenje sa prethodnom verzijom, tri preporuke, sitne napomene bez plaćene dorade — 2026-12-25"),
    ("horoscope", "Revizija popravlja postojeći horoskop, ne piše novi; prvo stvarna fotografija, pa AI — 2026-12-25"),
    ("designer", "Zadržava dobre fotografije, nesigurne nudi vlasnici, besplatne biblioteke i za horoskop — 2026-12-25"),
    ("social_media", "Objave kao nastavak članka, „Osveži društvene mreže“ i provera aktuelnosti — 2026-12-25"),
]
UPGRADES_APPLIED = "agent_upgrades_applied"


def _applied(c) -> set[str]:
    r = c.execute("select value from settings where key = %s", [UPGRADES_APPLIED]).fetchone()
    return set(r["value"] if r and isinstance(r["value"], list) else [])


def _mark_applied(c, key: str, note: str) -> None:
    done = _applied(c) | {f"{key}|{note}"}
    c.execute("""insert into settings(key, value) values (%s, %s)
                 on conflict (key) do update set value = excluded.value, updated_at = now()""",
              [UPGRADES_APPLIED, Jsonb(sorted(done))])


def _owner_edited(c, agent_id, cur: dict) -> bool:
    """True when the active instructions were written by a person (dashboard edit, accepted proposal), not by a
    release. A person's restore of a release version keeps the release text, so that still counts as unedited."""
    if cur["created_by"] is None:
        return False
    return c.execute("""select 1 from agent_versions where agent_id = %s and created_by is null and instructions = %s
                        limit 1""", [agent_id, cur["instructions"]]).fetchone() is None


def _upgrade_agent(c, key: str, note: str, shared: str, latest: bool = True) -> str:
    """Applies one AGENT_UPGRADES entry. Returns what happened: skip, recorded, superseded, version, proposal."""
    a = c.execute("select id, name_sr, active_version_id from agents where key = %s", [key]).fetchone()
    if not a:
        return "skip"
    if f"{key}|{note}" in _applied(c) or \
            c.execute("select 1 from agent_versions where agent_id = %s and change_note = %s", [a["id"], note]).fetchone():
        return "skip"
    if not latest:
        _mark_applied(c, key, note)
        return "superseded"
    cur = c.execute("select * from agent_versions where id = %s", [a["active_version_id"]]).fetchone()
    if cur is None:
        return "skip"
    instr = (get_settings().instructions_dir / f"{key}.md").read_text().strip() + "\n\n" + shared
    if cur["instructions"] == instr and cur["output_schema"] == BY_AGENT[key]:
        _mark_applied(c, key, note)  # fresh install: the active version already is the current one
        return "recorded"
    if _owner_edited(c, a["id"], cur):
        # owner rule 2026-12-19: never overwrite her own edits with the repository text; she decides
        c.execute("""insert into instruction_proposals(agent_id, base_version_id, proposed_instructions, rationale)
                     values (%s,%s,%s,%s)""",
                  [a["id"], cur["id"], instr,
                   f"Nova verzija iz izdanja ({note}). Aktivne instrukcije su ručno menjane, pa nisu zamenjene; "
                   "pregledaj predlog i prihvati ga ili prenesi izmene ručno."])
        c.execute("insert into notifications(level, title, body, link) values ('warning', %s, %s, %s)",
                  [f"{a['name_sr']}: nove instrukcije čekaju pregled",
                   f"Izdanje donosi „{note}“, ali aktivne instrukcije su ručno menjane i nisu prepisane.",
                   f"/agents/{key}"])
        _mark_applied(c, key, note)
        return "proposal"
    n = c.execute("select coalesce(max(version_no), 0) + 1 n from agent_versions where agent_id = %s", [a["id"]]).fetchone()["n"]
    v = c.execute("""insert into agent_versions(agent_id, version_no, instructions, provider, model, temperature,
                     max_output_tokens, output_schema, schedule, data_sources, change_note)
                     values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                  [a["id"], n, instr, cur["provider"], cur["model"], cur["temperature"],
                   max(cur["max_output_tokens"] or 0, 3000), Jsonb(BY_AGENT[key]), Jsonb(cur["schedule"]),
                   Jsonb(cur["data_sources"]), note]).fetchone()
    c.execute("update agents set active_version_id = %s where id = %s", [v["id"], a["id"]])
    _mark_applied(c, key, note)
    return "version"


def seed(owner_email: str | None = None, owner_password: str | None = None, owner_name: str = "Vlasnik") -> dict:
    s = get_settings()
    shared = (s.instructions_dir / "_shared.md").read_text()
    out = {"agents_created": 0}
    with db.tx() as c:
        for i, (slug, sr, en, wp, share) in enumerate(CATEGORIES):
            c.execute("""insert into categories(kind, slug, name_sr, name_en, wp_category_id, target_share, sort)
                         values ('category', %s, %s, %s, %s, %s, %s) on conflict (slug) do nothing""",
                      [slug, sr, en, wp, share, i])
        for i, (parent, slug, sr, en, wp) in enumerate(SUBCATEGORIES):
            c.execute("""insert into categories(kind, slug, name_sr, name_en, wp_category_id, parent_id, sort)
                         select 'category', %s, %s, %s, %s, p.id, %s from categories p where p.slug = %s and p.kind = 'category'
                         on conflict (slug) do update set parent_id = excluded.parent_id,
                           wp_category_id = excluded.wp_category_id
                         where categories.kind = 'category'""",
                      [slug, sr, en, wp, 20 + i, parent])
        for i, (slug, sr, en, desc) in enumerate(SECTIONS):
            c.execute("""insert into categories(kind, slug, name_sr, name_en, description, sort)
                         values ('section', %s, %s, %s, %s, %s) on conflict (slug) do nothing""",
                      [slug, sr, en, desc, 100 + i])
        for (key, num, sr, en, role, prov, model, temp, maxtok, budget, limit, status, comm, sched) in AGENTS:
            row = c.execute("select id from agents where key = %s", [key]).fetchone()
            if row:
                continue
            a = c.execute("""insert into agents(key, number, name_sr, name_en, role_sr, role_en, status, is_commercial,
                             monthly_budget_eur, daily_task_limit) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                          [key, num, sr, en, role, en, status, comm, budget, limit]).fetchone()
            instr = (s.instructions_dir / f"{key}.md").read_text().strip() + "\n\n" + shared
            v = c.execute("""insert into agent_versions(agent_id, version_no, instructions, provider, model, temperature,
                             max_output_tokens, output_schema, schedule, data_sources, change_note)
                             values (%s, 1, %s, %s, %s, %s, %s, %s, %s, %s, 'Početna verzija') returning id""",
                          [a["id"], instr, prov, model, temp, maxtok, Jsonb(BY_AGENT[key]), Jsonb(sched),
                           Jsonb(["all_enabled_sources"] if key == "trend_intelligence" else [])]).fetchone()
            c.execute("update agents set active_version_id = %s where id = %s", [v["id"], a["id"]])
            out["agents_created"] += 1
        last = {key: note for key, note in AGENT_UPGRADES}
        for key, note in AGENT_UPGRADES:
            _upgrade_agent(c, key, note, shared, latest=note == last[key])
        for key, name, pub, secrets, cfg in INTEGRATIONS:
            c.execute("""insert into integrations(key, name, is_publishing, secret_names, config, mode)
                         values (%s,%s,%s,%s,%s,'test') on conflict (key) do nothing""",
                      [key, name, pub, secrets, Jsonb(cfg)])
        for k, v in SETTINGS.items():
            c.execute("insert into settings(key, value) values (%s, %s) on conflict (key) do nothing", [k, Jsonb(v)])
        for name, url, lang, region, cat, trust in SOURCES:
            c.execute("""insert into sources(name, url, language, region, category_hint, trust)
                         values (%s,%s,%s,%s,%s,%s) on conflict (url) do nothing""", [name, url, lang, region, cat, trust])
        for key, o, sr, en, rng, el, mod, ruler, traits in ZODIAC:
            c.execute("""insert into zodiac_signs values (%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict (key) do nothing""",
                      [key, o, sr, en, rng, el, mod, ruler, Jsonb(traits)])
        for key, name, fmt, w, h in TEMPLATES:
            canva_id = IG_TEMPLATE_UPGRADES[key] if key in IG_TEMPLATE_UPGRADES else CANVA_BRAND_TEMPLATES.get(key)
            c.execute("""insert into design_templates(key, name, format, width, height, layout, engine, canva_brand_template_id)
                         values (%s,%s,%s,%s,%s,%s,%s,%s)
                         on conflict (key) do update set
                           canva_brand_template_id = coalesce(design_templates.canva_brand_template_id,
                                                              excluded.canva_brand_template_id),
                           engine = case when design_templates.canva_brand_template_id is null
                                         and excluded.canva_brand_template_id is not null
                                         then 'canva' else design_templates.engine end""",
                      [key, name, fmt, w, h, Jsonb(_layout(key if key in ("horoscope_ig", "sponsored_ig") else fmt)),
                       "canva" if canva_id else "internal", canva_id])
        _upgrade_ig_templates(c)
        for prov, model, kind, i_, ci, o_, per_img, tier in PRICES:
            c.execute("""insert into model_prices(provider, model, kind, input_per_m_usd, cached_input_per_m_usd,
                         output_per_m_usd, per_image_usd, tier, verified_at, source_url)
                         values (%s,%s,%s,%s,%s,%s,%s,%s,'2026-12-09','https://developers.openai.com/api/docs/pricing')
                         on conflict (provider, model) do nothing""", [prov, model, kind, i_, ci, o_, per_img, tier])
        if owner_email and owner_password:
            c.execute("""insert into app_users(email, name, password_hash, role) values (%s,%s,%s,'owner')
                         on conflict (email) do nothing""", [owner_email, owner_name, hash_password(owner_password)])
            out["owner"] = owner_email
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--owner-email")
    p.add_argument("--owner-password")
    p.add_argument("--owner-name", default="Vlasnik")
    a = p.parse_args()
    print(seed(a.owner_email, a.owner_password, a.owner_name))
