-- 2026-12-16: from 08:31 every AI call failed with "openai 429: You have no credits remaining" and the tasks (among them
-- the owner's two revision requests) were marked failed after two attempts. From now on an empty account makes work wait
-- instead (runtime.NoCredits); the tasks that already failed for that reason go back to the queue, so they run by
-- themselves once the account has credits again. Articles waiting for those revisions are still in state 'revision'.
update tasks
   set status = 'pending', attempts = 0, last_error = 'čekalo dopunu OpenAI kredita'
 where status = 'failed'
   and last_error ilike '%no credits remaining%';
