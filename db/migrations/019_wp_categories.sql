-- Owner's request 2026-12-15 "poveži WordPress sa Studiom": Studio categories mapped to the real cliche.rs categories
-- (read from the site 2026-12-15 through its WordPress REST API). Only rows still unmapped are touched, so a mapping the
-- owner set by hand in Podešavanja stays. "Zdravlje" goes to the site's own "Zdravlje" (25, under "Zdrav život").
update categories c set wp_category_id = m.wp
from (values ('moda', 5), ('lepota', 10), ('lifestyle', 19), ('horoskop', 15), ('zabava', 14),
             ('mans-world', 26), ('zdravlje', 25)) as m(slug, wp)
where c.slug = m.slug and c.kind = 'category' and c.wp_category_id is null;
