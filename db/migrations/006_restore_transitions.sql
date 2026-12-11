-- reset-content (c4b1ec7) wrongly emptied pipeline_transitions, a rules table; restore it (idempotent).
insert into pipeline_transitions values
  ('planned','writing'), ('planned','failed'), ('planned','rejected'),
  ('writing','qc_review'), ('writing','failed'), ('writing','needs_human_decision'),
  ('qc_review','revision'), ('qc_review','visuals'), ('qc_review','awaiting_approval'),
  ('qc_review','rejected'), ('qc_review','needs_human_decision'), ('qc_review','failed'),
  ('revision','writing'), ('revision','qc_review'), ('revision','failed'), ('revision','needs_human_decision'),
  ('visuals','social_prep'), ('visuals','awaiting_approval'), ('visuals','failed'),
  ('social_prep','awaiting_approval'), ('social_prep','failed'),
  ('awaiting_approval','approved'), ('awaiting_approval','revision'), ('awaiting_approval','rejected'),
  ('awaiting_approval','qc_review'), ('awaiting_approval','visuals'),
  ('approved','scheduled'), ('approved','publishing'), ('approved','awaiting_approval'),
  ('scheduled','publishing'), ('scheduled','awaiting_approval'), ('scheduled','approved'),
  ('publishing','published'), ('publishing','failed'), ('publishing','scheduled'),
  ('rejected','planned'),
  ('failed','planned'), ('failed','writing'), ('failed','qc_review'), ('failed','awaiting_approval'),
  ('failed','scheduled'),
  ('needs_human_decision','revision'), ('needs_human_decision','awaiting_approval'),
  ('needs_human_decision','rejected'), ('needs_human_decision','writing')
on conflict do nothing;
