-- Owner request 2026-12-14: TikTok as a social channel. Teodora (social) writes the TikTok post, Nina (designer)
-- makes the 9:16 photo slides, the post goes through the same approval gate and schedule as Instagram/Facebook.
-- Publishing goes through its own integration ('tiktok', TikTok Content Posting API), in test mode until the owner
-- connects TikTok and switches it to live.
-- The new enum value cannot be used in this same transaction, so the function compares as text.
alter type publish_channel add value if not exists 'tiktok';

create or replace function channel_integration(p publish_channel) returns text language sql immutable as $$
  select case when p = 'website' then 'wordpress' when p::text = 'tiktok' then 'tiktok' else 'meta' end
$$;
