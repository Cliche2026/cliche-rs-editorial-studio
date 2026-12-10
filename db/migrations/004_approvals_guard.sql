-- approvals: only invalidation (valid true -> false) and rescheduling are permitted after insert
create or replace function approvals_guard() returns trigger language plpgsql as $$
declare r user_role; editors_ok boolean;
begin
  if tg_op = 'INSERT' then
    select role into r from app_users where id = new.approver_id and active;
    select coalesce((value)::boolean, false) into editors_ok from settings where key = 'editors_can_approve';
    if r is null or not (r = 'owner' or (r = 'editor' and coalesce(editors_ok, false))) then
      raise exception 'user % is not allowed to make approval decisions', new.approver_id using errcode = 'P0001';
    end if;
    if new.content_type = 'article' then
      if new.content_hash <> article_publish_hash(new.article_version_id) then
        raise exception 'approval hash does not match article version content' using errcode = 'P0001';
      end if;
    else
      if new.content_hash <> social_post_hash(new.social_post_id) then
        raise exception 'approval hash does not match social post content' using errcode = 'P0001';
      end if;
    end if;
    if new.decision <> 'approved' then new.valid := false; end if;
    return new;
  end if;
  if tg_op = 'UPDATE' then
    if new.content_hash = old.content_hash and new.decision = old.decision and new.approver_id = old.approver_id
       and new.channel = old.channel and new.content_type = old.content_type
       and new.article_version_id is not distinct from old.article_version_id
       and new.social_post_id is not distinct from old.social_post_id
       and new.social_version_no is not distinct from old.social_version_no
       and new.comment = old.comment and new.created_at = old.created_at
       and (new.valid = old.valid or (old.valid and not new.valid)) then
      return new;
    end if;
    raise exception 'approvals are immutable' using errcode = 'P0001';
  end if;
  raise exception 'approvals cannot be deleted' using errcode = 'P0001';
end $$;
