"""Deterministic planetary positions (astronomy-engine, MIT). Used by the Horoscope agent so that any
astrological event it mentions is real. Cached per day in ephemeris_snapshots."""
from datetime import date, datetime, timedelta, timezone

import astronomy

from .. import db

SIGNS_SR = ["Ovan", "Bik", "Blizanci", "Rak", "Lav", "Devica", "Vaga", "Škorpija", "Strelac", "Jarac", "Vodolija", "Ribe"]
BODIES = [("sun", "Sunce", astronomy.Body.Sun), ("moon", "Mesec", astronomy.Body.Moon),
          ("mercury", "Merkur", astronomy.Body.Mercury), ("venus", "Venera", astronomy.Body.Venus),
          ("mars", "Mars", astronomy.Body.Mars), ("jupiter", "Jupiter", astronomy.Body.Jupiter),
          ("saturn", "Saturn", astronomy.Body.Saturn), ("uranus", "Uran", astronomy.Body.Uranus),
          ("neptune", "Neptun", astronomy.Body.Neptune), ("pluto", "Pluton", astronomy.Body.Pluto)]
QUARTERS = ["mlad mesec", "prva četvrt", "pun mesec", "poslednja četvrt"]


def _t(dt: datetime) -> astronomy.Time:
    return astronomy.Time.Make(dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second)


def _lon(body, t: astronomy.Time) -> float:
    if body == astronomy.Body.Sun:
        return astronomy.SunPosition(t).elon
    if body == astronomy.Body.Moon:
        return astronomy.EclipticGeoMoon(t).lon
    return astronomy.Ecliptic(astronomy.GeoVector(body, t, True)).elon


def compute(day: date) -> dict:
    noon = datetime(day.year, day.month, day.day, 11, 0, tzinfo=timezone.utc)   # ~12:00 Belgrade
    t, t_prev = _t(noon), _t(noon - timedelta(days=1))
    bodies = {}
    for key, name, body in BODIES:
        lon = _lon(body, t) % 360
        prev = _lon(body, t_prev) % 360
        delta = ((lon - prev + 540) % 360) - 180
        idx = int(lon // 30)
        bodies[key] = {"name_sr": name, "longitude": round(lon, 2), "sign_sr": SIGNS_SR[idx],
                       "degree": round(lon % 30, 1), "retrograde": key not in ("sun", "moon") and delta < 0}
    phase = astronomy.MoonPhase(t)
    q = astronomy.SearchMoonQuarter(t)
    upcoming = []
    for _ in range(4):
        upcoming.append({"event": QUARTERS[q.quarter], "date": q.time.Utc().date().isoformat()})
        q = astronomy.NextMoonQuarter(q)
    # sign ingresses of the Sun within the next 31 days
    sun_ingress = None
    cur = int(bodies["sun"]["longitude"] // 30)
    for d in range(1, 32):
        nt = _t(noon + timedelta(days=d))
        if int((_lon(astronomy.Body.Sun, nt) % 360) // 30) != cur:
            sun_ingress = {"date": (noon + timedelta(days=d)).date().isoformat(), "sign_sr": SIGNS_SR[(cur + 1) % 12]}
            break
    return {"date": day.isoformat(), "bodies": bodies, "moon": bodies["moon"],
            "moon_phase_angle": round(phase, 1), "upcoming_moon_phases": upcoming,
            "retrograde": [b["name_sr"] for b in bodies.values() if b["retrograde"]],
            "sun_ingress": sun_ingress, "source": "astronomy-engine (geocentrično, tropski zodijak)"}


def for_day(day: date) -> dict:
    r = db.one("select data from ephemeris_snapshots where day = %s", [day])
    if r:
        return r["data"]
    data = compute(day)
    db.exec("insert into ephemeris_snapshots(day, data) values (%s,%s) on conflict (day) do nothing", [day, data])
    return data
