"""Readability of the title, category and logo of a Reels/TikTok video made from the CLICHÉ master (owner 2026-12-25).

Two checks, both with ffmpeg/ffprobe on the server, no AI and no credits:
- the owner's clean clip, before Canva: in each element's zone, the element's colour against the brighter quarter of
  the background (75th percentile), on frames spread over the whole clip plus the frames where the picture changes
  (scene/lighting changes);
- the final Canva export: in each zone the element must stand out from the picture behind it (its brightest pixels
  — the top 0.5 %, so a short category like AUTO still counts — against the zone's median), on the same kind of frames.
Contrast at least 3:1 (WCAG for large text and graphics). Time and server use are bounded: one thread, lower priority,
small frames, a total time budget. Whenever a check cannot run, runs out of time or finds a frame where something
does not read, the video is marked for the owner's mandatory manual review."""
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageStat

MIN_CONTRAST = 3.0
BUDGET_S = 45            # per check (clip, export): decoding stops there and the video goes to manual review
EVEN_FRAMES = 12         # spread over the whole video
SCENE_FRAMES = 8         # extra frames where the picture changes (cuts, light)
SCENE_THRESHOLD = 0.25
SMALL = (270, 480)       # frames are measured small: a quarter of 1080x1920


def _lin(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _lum_rgb(hex_: str) -> float:
    r, g, b = (int(hex_.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _ratio(a: float, b: float) -> float:
    hi, lo = max(a, b), min(a, b)
    return round((hi + 0.05) / (lo + 0.05), 2)


def _pct(im: Image.Image, q: float) -> float:
    hist, total, acc = im.histogram(), im.width * im.height, 0
    for i, n in enumerate(hist):
        acc += n
        if acc >= total * q:
            return _lin(i / 255)
    return 1.0


def _zone(frame: Image.Image, box) -> Image.Image:
    y0, y1, x0, x1 = box
    W, H = frame.size
    return frame.crop((int(W * x0), int(H * y0), int(W * x1), int(H * y1))).convert("L")


def available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _run(cmd: list[str], deadline: float) -> subprocess.CompletedProcess:
    left = deadline - time.monotonic()
    if left <= 1:
        raise TimeoutError
    if shutil.which("nice"):
        cmd = ["nice", "-n", "10", *cmd]
    return subprocess.run(cmd, capture_output=True, timeout=left)


def frames(data: bytes, deadline: float) -> tuple[list[Image.Image], float]:
    """Small frames spread over the whole video, plus those at scene/lighting changes."""
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "v.mp4"
        src.write_bytes(data)
        out = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)], deadline)
        try:
            dur = float(out.stdout.decode().strip() or 0)
        except ValueError:
            dur = 0.0
        if dur <= 0:
            raise ValueError("trajanje snimka nije pročitano")
        fit = f"scale={SMALL[0]}:{SMALL[1]}:force_original_aspect_ratio=increase,crop={SMALL[0]}:{SMALL[1]}"
        _run(["ffmpeg", "-v", "error", "-threads", "1", "-i", str(src), "-an", "-vf",
              f"fps={EVEN_FRAMES}/{dur:.3f},{fit}", "-frames:v", str(EVEN_FRAMES), "-y", str(Path(d) / "e%02d.jpg")], deadline)
        _run(["ffmpeg", "-v", "error", "-threads", "1", "-i", str(src), "-an", "-vf",
              f"select='gt(scene,{SCENE_THRESHOLD})',{fit}", "-vsync", "vfr", "-frames:v", str(SCENE_FRAMES), "-y",
              str(Path(d) / "s%02d.jpg")], deadline)
        ims = []
        for f in sorted(Path(d).glob("*.jpg")):
            with Image.open(f) as im:
                ims.append(im.convert("RGB"))
        return ims, dur


def _verdict(kind: str, per_frame: list[dict], dur: float, started: float) -> dict:
    low = {}
    for fr in per_frame:
        for el, c in fr.items():
            if c < MIN_CONTRAST:
                low[el] = low.get(el, 0) + 1
    worst = {el: min(fr[el] for fr in per_frame) for el in per_frame[0]}
    return {"checked": True, "kind": kind, "frames": len(per_frame), "duration_s": round(dur, 1),
            "worst_contrast": worst, "low": low, "seconds": round(time.monotonic() - started, 1),
            "manual_review": bool(low)}


def _not_checked(kind: str, why: str) -> dict:
    return {"checked": False, "kind": kind, "why": why, "manual_review": True}


def check_clip(data: bytes, master: dict) -> dict:
    """The owner's clean clip: will each element of the master read on it, in every sampled frame?"""
    if not available():
        return _not_checked("snimak", "na serveru nema ffmpeg/ffprobe")
    t0 = time.monotonic()
    try:
        ims, dur = frames(data, t0 + BUDGET_S)
    except (subprocess.TimeoutExpired, TimeoutError):
        return _not_checked("snimak", f"provera je prekinuta posle {BUDGET_S} s")
    except (ValueError, OSError, subprocess.SubprocessError) as e:
        return _not_checked("snimak", str(e)[:120])
    if not ims:
        return _not_checked("snimak", "kadrovi nisu pročitani")
    per = [{el: _ratio(_lum_rgb(color), _pct(_zone(im, box), 0.75)) for el, (box, color) in master["elements"].items()}
           for im in ims]
    return _verdict("snimak", per, dur, t0)


def check_export(data: bytes, master: dict, clip_duration: float | None = None) -> dict:
    """The final MP4 from Canva: does each element stand out from the picture behind it in every sampled frame?"""
    if not available():
        return _not_checked("izvoz", "na serveru nema ffmpeg/ffprobe")
    t0 = time.monotonic()
    try:
        ims, dur = frames(data, t0 + BUDGET_S)
    except (subprocess.TimeoutExpired, TimeoutError):
        return _not_checked("izvoz", f"provera je prekinuta posle {BUDGET_S} s")
    except (ValueError, OSError, subprocess.SubprocessError) as e:
        return _not_checked("izvoz", str(e)[:120])
    if not ims:
        return _not_checked("izvoz", "kadrovi nisu pročitani")
    per = [{el: _ratio(_pct(z := _zone(im, box), 0.995), _pct(z, 0.5)) for el, (box, _c) in master["elements"].items()}
           for im in ims]
    rep = _verdict("izvoz", per, dur, t0)
    if clip_duration and abs(dur - clip_duration) > 1.0:
        rep.update(manual_review=True, duration_mismatch=round(clip_duration, 1))
    return rep


def summary(clip: dict, export: dict) -> str | None:
    """One line for the owner, or None when both checks ran and every element read in every frame."""
    if not (clip.get("manual_review") or export.get("manual_review")):
        return None
    names = {"title": "naslov", "category": "kategorija", "logo": "logo"}
    parts = []
    for r in (clip, export):
        if not r.get("checked"):
            parts.append(f"{r['kind']}: provera nije urađena ({r.get('why', '')})")
        elif r.get("low"):
            parts.append(f"{r['kind']}: slabo se vidi " + ", ".join(f"{names.get(k, k)} u {n} od {r['frames']} kadrova"
                                                                    for k, n in r["low"].items()))
        if r.get("duration_mismatch"):
            parts.append(f"izvoz traje {r['duration_s']} s, a snimak {r['duration_mismatch']} s")
    return "Obavezna ručna kontrola videa: " + "; ".join(parts) + ". Pogledaj ceo video i potvrdi pre odobravanja."
