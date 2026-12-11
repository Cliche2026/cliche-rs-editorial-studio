-- Human decisions can come at any working stage (the visual is now made in parallel with QC/revision),
-- so rejecting, asking for a revision, editing or regenerating visuals must not hit a missing transition.
-- None of these lead to approved/scheduled/publishing/published: those still require a valid human approval.
insert into pipeline_transitions values
  ('writing','rejected'), ('revision','rejected'), ('visuals','rejected'), ('social_prep','rejected'),
  ('approved','rejected'), ('scheduled','rejected'), ('failed','rejected'),
  ('visuals','revision'), ('social_prep','revision'), ('approved','revision'), ('scheduled','revision'),
  ('visuals','qc_review'), ('social_prep','qc_review'), ('needs_human_decision','qc_review'),
  ('approved','qc_review'), ('scheduled','qc_review'),
  ('needs_human_decision','visuals'), ('revision','visuals'), ('failed','visuals'), ('failed','revision'),
  ('qc_review','writing'), ('social_prep','visuals'),
  ('visuals','needs_human_decision'), ('social_prep','needs_human_decision')
on conflict do nothing;
