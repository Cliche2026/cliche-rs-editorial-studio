"""Shared editorial knowledge base: versioned documents, chunking, retrieval per agent and category.
Retrieval uses Postgres full-text + trigram ranking (free). Embeddings (pgvector) are filled when an
embedding provider is live and are then blended into the ranking."""
import re

from .. import db


def chunk_text(body: str, max_chars: int = 1200) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        if len(cur) + len(p) + 2 > max_chars and cur:
            chunks.append(cur)
            cur = ""
        while len(p) > max_chars:
            chunks.append(p[:max_chars])
            p = p[max_chars:]
        cur = (cur + "\n\n" + p).strip()
    if cur:
        chunks.append(cur)
    return chunks


def create_document(title: str, body: str, kind: str = "guideline", category_id: str | None = None,
                    agent_keys: list[str] | None = None, source_url: str | None = None, user_id: str | None = None) -> dict:
    with db.tx() as c:
        d = c.execute("""insert into kb_documents(title, kind, category_id, agent_keys, created_by)
                         values (%s,%s,%s,%s,%s) returning *""",
                      [title, kind, category_id, agent_keys or [], user_id]).fetchone()
        _add_version(c, d["id"], body, source_url, "Prva verzija", user_id)
        return d


def add_version(doc_id: str, body: str, change_note: str = "", source_url: str | None = None, user_id: str | None = None) -> dict:
    with db.tx() as c:
        return _add_version(c, doc_id, body, source_url, change_note, user_id)


def _add_version(c, doc_id, body, source_url, note, user_id) -> dict:
    n = c.execute("select coalesce(max(version_no),0)+1 n from kb_versions where doc_id = %s", [doc_id]).fetchone()["n"]
    v = c.execute("""insert into kb_versions(doc_id, version_no, body, source_url, change_note, created_by)
                     values (%s,%s,%s,%s,%s,%s) returning *""", [doc_id, n, body, source_url, note, user_id]).fetchone()
    c.execute("delete from kb_chunks where doc_id = %s", [doc_id])
    for i, t in enumerate(chunk_text(body)):
        c.execute("insert into kb_chunks(doc_id, version_id, ord, text) values (%s,%s,%s,%s)", [doc_id, v["id"], i, t])
    c.execute("update kb_documents set current_version_id = %s where id = %s", [v["id"], doc_id])
    return v


def restore_version(doc_id: str, version_id: str, user_id: str | None = None) -> dict:
    old = db.one("select * from kb_versions where id = %s and doc_id = %s", [version_id, doc_id])
    return add_version(doc_id, old["body"], f"Vraćena verzija {old['version_no']}", old["source_url"], user_id)


def retrieve(agent_key: str, query: str, category_id: str | None = None, limit: int = 6) -> list[dict]:
    q = (query or "").strip()
    return db.all("""
        select c.id::text, c.text, d.title, d.kind,
               (case when %(q)s = '' then 0 else ts_rank(c.tsv, plainto_tsquery('simple', %(q)s)) end
                + case when %(q)s = '' then 0 else similarity(c.text, %(q)s) end
                + case d.kind when 'style_guide' then 0.5 when 'brand' then 0.4 when 'policy' then 0.35 else 0 end
                + case when d.category_id is not null and d.category_id = %(cat)s then 0.3 else 0 end) as score
          from kb_chunks c join kb_documents d on d.id = c.doc_id and d.current_version_id = c.version_id
         where d.active
           and (cardinality(d.agent_keys) = 0 or %(agent)s = any(d.agent_keys))
           and (d.category_id is null or d.category_id = %(cat)s or d.category_id = (select parent_id from categories where id = %(cat)s))
         order by score desc, c.ord
         limit %(lim)s""", {"q": q, "cat": category_id, "agent": agent_key, "lim": limit})
