-- Owner 2026-12-15 ("većina tekstova treba da bude akcenat na promociji proizvoda brenda i brendova ... stavi linkove na
-- proizvode"): Milica (writer) writes brand and product texts and finds the product pages with OpenAI web search.
-- Each link in a text is opened by the Studio before the text goes on (services/products.py); products and the check
-- result live in article_versions.extra (products, verified_links, link_check), so no new column is needed.

-- web search for the writer: on, at most 5 searches per text (owner can change both in Podešavanja → production)
update settings set value = value || '{"writer_web_search": true, "writer_max_searches": 5}'::jsonb
 where key = 'production' and not (value ? 'writer_web_search');

-- web search costs $10 per 1k searches (OpenAI pricing page, checked 2026-12-15); its content tokens are in usage
update settings set value = value || '{"web_search_usd_per_call": 0.01}'::jsonb
 where key = 'budget' and not (value ? 'web_search_usd_per_call');

-- the writer's monthly limit: 4–5 texts a day with search no longer fit 11 EUR. Only the old default changes: a value the
-- owner set in Agenti stays. The studio's total monthly budget (40 EUR) still stops everything.
update agents set monthly_budget_eur = 20 where key = 'content_writer' and monthly_budget_eur = 11;
update agents set role_sr = 'Piše tekstove o brendovima i proizvodima'
 where key = 'content_writer' and role_sr = 'Piše originalne premium tekstove';
