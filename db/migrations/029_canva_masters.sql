-- Owner 2026-12-24: social visuals come from her CLICHÉ masters in Canva (folder "CLICHÉ — Social Media Templates";
-- IDs only in api/app/services/canva_masters.py). The older brand templates are no longer used: their IDs are cleared
-- and every template is drawn from the masters (or by the Studio itself when Canva is not live).
update design_templates set canva_brand_template_id = null, engine = 'internal', version = version + 1
 where canva_brand_template_id is not null or engine = 'canva';

-- What a visual was made from (template, master, texts, photo hashes): the same input reuses the visual already made
-- instead of making (and paying for) it again. render_report keeps the crop, gradient and Canva design for the review.
alter table visual_assets add column if not exists input_hash text;
alter table visual_assets add column if not exists render_report jsonb;
create index if not exists visual_assets_input_hash on visual_assets(article_id, input_hash) where input_hash is not null;
