"""File storage for visual assets. Local disk by default (served with signed URLs);
an S3/Supabase Storage backend can replace this module without touching callers."""
import hashlib
from pathlib import Path

from ..config import get_settings


def root() -> Path:
    p = get_settings().storage_dir
    p.mkdir(parents=True, exist_ok=True)
    return p


def save(rel_path: str, data: bytes) -> tuple[str, str]:
    path = root() / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return rel_path, hashlib.sha256(data).hexdigest()


def read(rel_path: str) -> bytes:
    return (root() / rel_path).read_bytes()


def resolve(rel_path: str) -> Path | None:
    p = (root() / rel_path).resolve()
    if root().resolve() not in p.parents or not p.is_file():
        return None
    return p
