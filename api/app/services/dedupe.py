"""Duplicate detection against the cliche.rs archive, recent topics and Studio articles (trigram similarity)."""
from .. import db


def check(headline: str, exclude_topic: str | None = None) -> dict:
    h = headline.replace("[TEST] ", "")
    r = db.one("""
      select kind, title, ref, sim from (
        select 'archive' kind, title, coalesce(url, slug) ref, similarity(title, %(h)s) sim from wp_archive
        union all
        select 'topic', headline, id::text, similarity(replace(headline,'[TEST] ',''), %(h)s) from topics
         where created_at > now() - interval '60 days' and (%(ex)s::uuid is null or id <> %(ex)s::uuid) and status <> 'rejected'
        union all
        select 'article', title, id::text, similarity(replace(title,'[TEST] ',''), %(h)s) from articles
         where created_at > now() - interval '180 days'
      ) x order by sim desc limit 1""", {"h": h, "ex": exclude_topic})
    if not r:
        return {"score": 0.0, "match": None}
    return {"score": round(float(r["sim"]), 3), "match": {"kind": r["kind"], "title": r["title"], "ref": r["ref"]}}
