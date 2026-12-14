-- Owner's request 2026-12-14: professional photos, 3–4 per text (featured + 2–3 in the text), the Designer makes them itself
-- when no fitting brand or free photo is found.

-- GPT Image 2.6 (released 2026-11-04): Sunburst for the featured photo (most detail), Flare in the text (about 5x faster).
-- gpt-image-2 is deprecated, shutdown 2027-02-10. Token prices from OpenAI's model pages ($5 text in, $30 image out per 1M).
-- The per-image figures are ESTIMATES used only for the budget reservation (kept high on purpose); the cost actually
-- recorded comes from the tokens OpenAI reports. Owner may correct them in Budžet → Cene modela.
insert into model_prices(provider, model, kind, input_per_m_usd, cached_input_per_m_usd, output_per_m_usd, per_image_usd, tier, verified_at, source_url)
values ('openai', 'gpt-image-2.6-sunburst', 'image', 5, 1.25, 30, null, null, null, 'https://developers.openai.com/api/docs/models/gpt-image-2.6-sunburst'),
       ('openai', 'gpt-image-2.6-sunburst:low', 'image', 5, 1.25, 30, 0.0200, 'cheap', null, 'https://developers.openai.com/api/docs/pricing (procena)'),
       ('openai', 'gpt-image-2.6-sunburst:medium', 'image', 5, 1.25, 30, 0.0800, 'mid', null, 'https://developers.openai.com/api/docs/pricing (procena)'),
       ('openai', 'gpt-image-2.6-sunburst:high', 'image', 5, 1.25, 30, 0.2500, 'strong', null, 'https://developers.openai.com/api/docs/pricing (procena)'),
       ('openai', 'gpt-image-2.6-flare', 'image', 5, 1.25, 30, null, null, null, 'https://developers.openai.com/api/docs/models/gpt-image-2.6-flare'),
       ('openai', 'gpt-image-2.6-flare:low', 'image', 5, 1.25, 30, 0.0200, 'cheap', null, 'https://developers.openai.com/api/docs/pricing (procena)'),
       ('openai', 'gpt-image-2.6-flare:medium', 'image', 5, 1.25, 30, 0.0800, 'mid', null, 'https://developers.openai.com/api/docs/pricing (procena)'),
       ('openai', 'gpt-image-2.6-flare:high', 'image', 5, 1.25, 30, 0.2500, 'strong', null, 'https://developers.openai.com/api/docs/pricing (procena)')
on conflict (provider, model) do nothing;

-- which image model makes which photo (read by handlers._ai_model; any gpt-image-* model with prices in the Budget)
update settings set value = value || '{"ai_model_featured": "gpt-image-2.6-sunburst", "ai_model_inline": "gpt-image-2.6-flare"}'::jsonb
 where key = 'production' and not (value ? 'ai_model_featured');
