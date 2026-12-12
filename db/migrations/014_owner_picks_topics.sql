-- Owner rule 2026-12-12: texts are written only for topics the owner picked.
-- One-time clean-up: writer tasks that the Editor-in-Chief agent created itself and that have not started are cancelled,
-- and their topics go back to the owner's list. Texts already written stay for the owner's review.
update topics t set status = 'nominated', decided_by_kind = null, decision_note = 'vraćeno: čeka izbor vlasnika'
  from tasks k
 where k.topic_id = t.id and k.kind = 'article' and k.assigned_by = 'agent' and k.status = 'pending'
   and t.status = 'selected' and t.decided_by_kind = 'agent';
update tasks set status = 'cancelled', last_error = 'otkazano: temu nije izabrao vlasnik'
 where kind = 'article' and assigned_by = 'agent' and status = 'pending';
