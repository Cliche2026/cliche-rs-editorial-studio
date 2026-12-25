"""Initial JSON output schemas per agent. They are copied into agent_versions.output_schema at seed time
and are editable/versioned from the dashboard like the instructions."""

S = {"type": "string"}
I = {"type": "integer", "minimum": 0, "maximum": 100}
STR_ARR = {"type": "array", "items": S}

SOURCE = {"type": "object", "properties": {"url": S, "title": S, "publication": S, "published_at": S},
          "required": ["url", "title"]}

TREND = {
    "type": "object",
    "properties": {
        "topics": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "headline": S, "category": S, "section": S, "angle": S, "description": S,
                "sources": {"type": "array", "items": SOURCE},
                "relevance_score": I, "trend_score": I, "seo_score": I, "social_score": I, "local_score": I,
                "originality": S, "originality_score": I,
                "recommended_date": S, "est_cost_eur": {"type": "number"},
                "brands": STR_ARR,   # owner 2026-12-15: the brands the text would present
            },
            "required": ["headline", "category", "angle", "description", "sources", "relevance_score",
                         "trend_score", "seo_score", "social_score", "local_score", "originality",
                         "recommended_date"],
        }},
        "notes": S,
    },
    "required": ["topics"],
}

EIC = {
    "type": "object",
    "properties": {
        "summary": S,
        "selected": {"type": "array", "items": {
            "type": "object",
            "properties": {"topic_id": S, "priority": {"type": "integer", "minimum": 1, "maximum": 5},
                           "kind": S, "brief": S, "target_words": {"type": "integer"},
                           "publish_slot": S, "reason": S},
            "required": ["topic_id", "priority", "brief", "reason"]}},
        "rejected": {"type": "array", "items": {
            "type": "object", "properties": {"topic_id": S, "reason": S}, "required": ["topic_id", "reason"]}},
        "category_balance_note": S,
        "bottlenecks": STR_ARR,
        "instruction_proposals": {"type": "array", "items": {
            "type": "object", "properties": {"agent_key": S, "proposal": S, "rationale": S},
            "required": ["agent_key", "proposal", "rationale"]}},
    },
    "required": ["summary", "selected", "rejected"],
}

ARTICLE = {
    "type": "object",
    "properties": {
        "headline": S, "subtitle": S, "intro": S, "body_md": S, "category": S,
        "tags": STR_ARR, "seo_title": S, "meta_description": S, "slug": S,
        "sources": {"type": "array", "items": SOURCE},
        "internal_links": {"type": "array", "items": {"type": "object",
                           "properties": {"title": S, "url": S}, "required": ["title"]}},
        "visual_brief": S, "social_angle": S, "revision_notes": S,
        # owner 2026-12-25: at least three concrete recommendations; why there are fewer, when there are
        "recommendations_note": S,
        # owner 2026-12-21: the kind of text decides its structure and length (checks.LENGTHS); optional
        "article_format": {"type": "string", "enum": ["vest", "lista_proizvoda", "prica", "vodic", "intervju"]},
        # owner 2026-12-15: brands and products the text presents, each with the page where it can be bought
        "products": {"type": "array", "items": {"type": "object",
                     "properties": {"brand": S, "name": S, "url": S, "price": S, "shop": S,
                                    # owner 2026-12-18: link rules (link order, second shop link, honest "no link")
                                    "product_type": S, "variant": S,
                                    # owner 2026-12-25: a recommendation may also be a place or a service
                                    "kind": {"type": "string", "enum": ["proizvod", "brend", "model", "mesto", "usluga"]},
                                    "link_kind": {"type": "string", "enum": ["zvanicna_srbija", "distributer_srbija", "prodavnica_srbija",
                                                                             "zvanicna_regionalna", "zvanicna_globalna"]},
                                    "shop_url": S,
                                    "link_status": {"type": "string", "enum": ["pronadjen", "nije_pronadjen"]},
                                    "no_link_reason": S},
                     "required": ["brand", "name"]}},
    },
    "required": ["headline", "subtitle", "intro", "body_md", "tags", "seo_title", "meta_description",
                 "slug", "sources", "visual_brief", "social_angle", "products"],
}

SIGN_DAILY = {"type": "object", "properties": {"general": S, "love": S, "career": S, "wellbeing": S, "inspiration": S},
              "required": ["general", "love", "career", "wellbeing", "inspiration"]}
HOROSCOPE = {
    "type": "object",
    "properties": {
        "period": S, "headline": S, "intro": S, "seo_title": S, "meta_description": S, "slug": S,
        "astro_context": S,
        "signs": {"type": "object", "properties": {k: SIGN_DAILY for k in [
            "ovan", "bik", "blizanci", "rak", "lav", "devica", "vaga", "skorpija", "strelac", "jarac", "vodolija", "ribe"]},
            "required": ["ovan", "bik", "blizanci", "rak", "lav", "devica", "vaga", "skorpija", "strelac",
                         "jarac", "vodolija", "ribe"]},
        "social_teaser": S, "disclaimer": S,
    },
    "required": ["period", "headline", "intro", "signs", "disclaimer"],
}

SIGN_KEYS = ["ovan", "bik", "blizanci", "rak", "lav", "devica", "vaga", "skorpija", "strelac", "jarac", "vodolija", "ribe"]
SIGN_ENUM = {"type": "string", "enum": SIGN_KEYS}
SIGN_WEEKLY = {"type": "object", "properties": {"general": S, "theme_take": S, "punchline": S},
               "required": ["general", "theme_take", "punchline"]}
# Owner 2026-12-14: the weekly horoscope is humorous and built around a theme that is current on cliche.rs
# ("ova tri znaka čeka novo upoznavanje", "kom znaku odgovara koji stil"), with humorous AI visuals.
# Used by produce_horoscope('weekly') as schema_override; daily and monthly keep HOROSCOPE.
HOROSCOPE_WEEKLY = {
    "type": "object",
    "properties": {
        "period": S, "headline": S, "intro": S, "seo_title": S, "meta_description": S, "slug": S, "astro_context": S,
        "theme": {"type": "object", "properties": {
            "title": S,
            # spotlight: 3–4 signs in focus ("ova tri znaka…"); all_signs: the theme for every sign ("stil za svaki znak")
            "format": {"type": "string", "enum": ["spotlight", "all_signs"]},
            "site_topic": S,      # the current cliche.rs topic it plays on (from site_topics), or the season
            "related_url": S},    # a cliche.rs URL from site_topics, if the theme plays on one text
            "required": ["title", "format", "site_topic"]},
        "spotlight": {"type": "array", "maxItems": 4, "items": {"type": "object", "properties": {
            "sign": SIGN_ENUM, "title": S, "text": S}, "required": ["sign", "title", "text"]}},
        "signs": {"type": "object", "properties": {k: SIGN_WEEKLY for k in SIGN_KEYS}, "required": SIGN_KEYS},
        # humour on the visuals: the agent picks one style per week and rotates them
        "visual_style": {"type": "string", "enum": ["zivotinje", "ilustracija", "ljudi"]},
        "visuals": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "object", "properties": {
            "slot": {"type": "string", "enum": ["cover", "sign"]}, "sign": SIGN_ENUM,
            "image_prompt": S,   # English scene for the AI image; never text, logos or real people
            "stock_query": S,    # English query for the free photo libraries (Pixabay/Pexels), tried before AI
            "caption": S,        # Serbian one-liner printed on the card above the image (meme style)
            "alt_text": S}, "required": ["slot", "image_prompt", "caption", "alt_text"]}},
        "social_teaser": S, "disclaimer": S,
    },
    "required": ["period", "headline", "intro", "theme", "signs", "visual_style", "visuals", "disclaimer"],
}



def horoscope_revision(schema: dict) -> dict:
    """Owner 2026-12-25: a revised horoscope names the parts it changed; the Studio keeps every other part word for word."""
    parts = {"type": "array", "items": {"type": "string", "enum": SIGN_KEYS + ["headline", "intro", "theme", "spotlight"]}}
    return {**schema, "properties": {**schema["properties"], "changed_parts": parts, "revision_notes": S},
            "required": schema["required"] + ["changed_parts"]}


# product link statuses, best first (Dušan and Studio); unverified is never the same as wrong
LINK_STATUSES = ("potvrdjen", "nepotvrdjena_varijanta", "nije_provereno", "bez_linka", "nedostupan_link",
                 "pogresan_proizvod")

QC = {
    "type": "object",
    "properties": {
        "scores": {"type": "object", "properties": {
            "accuracy": I, "language": I, "tone": I, "structure": I, "seo": I, "originality": I}},
        "issues": {"type": "array", "items": {"type": "object", "properties": {
            "severity": {"type": "string", "enum": ["low", "medium", "high"]},
            "type": S, "location": S, "problem": S, "suggestion": S},
            "required": ["severity", "type", "problem"]}},
        "risk_level": {"type": "string", "enum": ["low", "medium", "high"]},
        "recommendation": {"type": "string", "enum": ["pass", "revise", "reject"]},
        "summary": S,
        "seo_suggestions": {"type": "object", "properties": {"seo_title": S, "meta_description": S, "slug": S}},
        # owner 2026-12-25: is the new version really better than previous_version (only when it was sent)
        "revision_review": {"type": "object", "properties": {
            "verdict": {"type": "string", "enum": ["bolje", "isto", "losije"]}, "note": S}, "required": ["verdict", "note"]},
        # owner 2026-12-18: one status per product link; link problems live here and never change the recommendation
        "product_review": {"type": "array", "items": {"type": "object", "properties": {
            "product": S, "link": S, "status": {"type": "string", "enum": list(LINK_STATUSES)}, "note": S},
            "required": ["product", "status"]}},
    },
    "required": ["scores", "issues", "risk_level", "recommendation", "summary"],
}

# how an AI photo is made (services/images.STYLE_LOOK); the palette sets its light and colours
VISUAL_STYLE = {"type": "string", "enum": ["editorial_photo", "still_life", "illustration", "graphic"]}

DESIGN = {
    "type": "object",
    "properties": {
        "overlay_title": S, "kicker": S, "alt_text": S, "mood": S,
        "palette": {"type": "string", "enum": ["ivory", "noir", "champagne", "blush", "sage"]},
        "image_prompt": S, "use_ai_image": {"type": "boolean"},
        "carousel_slides": {"type": "array", "items": {"type": "object",
                            "properties": {"title": S, "text": S}, "required": ["title"]}},
        "story_frames": {"type": "array", "items": {"type": "object",
                         "properties": {"title": S, "text": S}, "required": ["title"]}},
        # photo inside the featured card. Owner's order: brand (official pages of the brand/place), stock (Pixabay/Pexels), ai.
        # image_prompt here (or the top-level one) is always written: it is the AI fallback when nothing fitting is found
        "featured_photo": {"type": "object", "properties": {
            "source": {"type": "string", "enum": ["brand", "stock", "ai", "none"]}, "stock_query": S,
            "image_prompt": S, "visual_style": VISUAL_STYLE}, "required": ["source"]},
        # official pages of the brand / place the text is about (home, press/newsroom, lookbook); never media sites.
        # Press, lookbook and campaign pages linked from them on the same site are read too.
        "brand_pages": {"type": "array", "items": S, "maxItems": 4},
        # owner 2026-12-14: 2–3 photos in the text (3–4 with the featured one); each closes the section whose heading it names.
        # No minItems: the same schema serves horoscopes, which have no photos in the text; design() adds missing ones.
        "body_images": {"type": "array", "maxItems": 3, "items": {"type": "object", "properties": {
            "after_heading": S,
            "source": {"type": "string", "enum": ["brand", "stock", "instagram", "ai"]},
            "stock_query": S, "image_prompt": S, "visual_style": VISUAL_STYLE, "alt_text": S, "caption": S},
            "required": ["after_heading", "source", "alt_text"]}},
    },
    "required": ["overlay_title", "kicker", "alt_text", "palette", "use_ai_image", "body_images"],
}

SOCIAL = {
    "type": "object",
    "properties": {
        "instagram_feed": {"type": "object", "properties": {"caption": S, "hashtags": STR_ARR}, "required": ["caption", "hashtags"]},
        "instagram_carousel": {"type": "object", "properties": {
            "caption": S, "hashtags": STR_ARR,
            "slides": {"type": "array", "items": {"type": "object", "properties": {"title": S, "text": S}, "required": ["title"]}}},
            "required": ["caption", "slides"]},
        "instagram_story": {"type": "object", "properties": {
            # no link sticker: the Instagram API cannot add one to a Story (review 3)
            "frames": {"type": "array", "items": {"type": "object", "properties": {"title": S, "text": S}, "required": ["title"]}}},
            "required": ["frames"]},
        "facebook": {"type": "object", "properties": {"text": S}, "required": ["text"]},
        # TikTok photo post: 3–6 vertical 9:16 slides + description; video_concept is only an idea (never posted)
        "tiktok": {"type": "object", "properties": {
            "title": S, "caption": S, "hashtags": STR_ARR,
            "slides": {"type": "array", "items": {"type": "object", "properties": {"title": S, "text": S}, "required": ["title"]}},
            "video_concept": S},
            "required": ["caption", "hashtags", "slides"]},
        "reel_concept": S,
        # only for „Osveži društvene mreže“ (owner 2026-12-25): is the published text still worth posting
        "topicality": {"type": "object", "properties": {"status": {"type": "string", "enum": ["aktuelno", "proveriti", "zastarelo"]},
                                                        "reason": S}, "required": ["status", "reason"]},
    },
    "required": ["instagram_feed", "instagram_story", "facebook"],
}

GROWTH = {
    "type": "object",
    "properties": {
        "summary": S,
        "highlights": {"type": "array", "items": {"type": "object", "properties": {"label": S, "value": S, "comment": S}, "required": ["label"]}},
        "recommendations": {"type": "array", "items": {"type": "object", "properties": {
            "for_agent": S, "action": S, "reason": S, "priority": {"type": "integer"}}, "required": ["action", "reason"]}},
        "data_gaps": STR_ARR,
    },
    "required": ["summary", "highlights", "recommendations"],
}

COMMERCIAL = {"type": "object", "properties": {"proposals": {"type": "array", "items": {"type": "object"}}}, "required": ["proposals"]}
AFFILIATE = {"type": "object", "properties": {"products": {"type": "array", "items": {"type": "object"}}}, "required": ["products"]}
PUBLISHER = {"type": "object", "properties": {}, "required": []}

BY_AGENT = {
    "editor_in_chief": EIC, "trend_intelligence": TREND, "content_writer": ARTICLE, "horoscope": HOROSCOPE,
    "quality_control": QC, "designer": DESIGN, "web_publisher": PUBLISHER, "social_media": SOCIAL,
    "growth_analytics": GROWTH, "commercial": COMMERCIAL, "affiliate": AFFILIATE,
}
