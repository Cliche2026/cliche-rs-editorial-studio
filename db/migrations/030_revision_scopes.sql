-- Owner 2026-12-25: "Traži izmene" is one click for a complete editorial revision, or only the text, the photos or the
-- social posts. "Samo društvene mreže" goes straight to social preparation; a revision she stops before it starts
-- returns to her decision with the text as it was.
insert into pipeline_transitions values
  ('awaiting_approval','social_prep'), ('needs_human_decision','social_prep'), ('revision','awaiting_approval')
on conflict do nothing;
