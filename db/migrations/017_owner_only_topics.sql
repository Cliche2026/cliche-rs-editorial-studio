-- Owner decisions 2026-12-14:
-- 1. The Editor-in-Chief agent (Vesna) is switched off: no daily plan / recommendations, no evening review.
--    Switched off, not deleted, so her history stays and she can be switched on again in AI agenti.
-- 2. Only the owner picks topics and approves. Editors can no longer approve (the setting is gone) and automatic
--    topic selection can no longer be switched on.
-- 3. If no suitable photo is found the Designer makes one herself (AI); the daily AI image cap no longer applies.
update agents set status = 'disabled' where key = 'editor_in_chief';
delete from settings where key = 'editors_can_approve';
update settings set value = value - 'auto_select_topics' - 'ai_images_per_day' where key = 'production';
-- writer tasks nobody started that the owner did not give are cancelled; their topics wait for the owner
update tasks k set status = 'cancelled', last_error = 'otkazano: temu nije izabrao vlasnik'
 where k.kind = 'article' and k.status = 'pending' and k.article_id is null
   and (k.assigned_by <> 'owner'
        or exists (select 1 from topics t join app_users u on u.id = t.decided_by
                    where t.id = k.topic_id and u.role <> 'owner'));
