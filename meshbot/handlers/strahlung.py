"""!strahlung — gamma dose rate from the Austrian radiation early warning system.

Source: https://mb.strahlenschutz.gv.at/api/current (SFWS / BMLUK / UBA).
Returns ~111 measuring stations across all nine Austrian federal states with
hourly Ortsdosisleistung (ODL) values in nSv/h (or `"nv"` / `None` if offline).

The API reports pixel coordinates (`koordinatenX`, `koordinatenY`) on the
690x355 Austria map instead of WGS84. A 2nd-order polynomial fit calibrated on
46 reference stations across Austria converts them back to `(lat, lon)` with a
median error below 1 km (~1 pixel).

Threshold levels follow the official scale of mb.strahlenschutz.gv.at and the
Austrian SFWS definitions (natural background ~70-200 nSv/h, official alarm
threshold 300 nSv/h):

    < 50 nSv/h       -> niedrig
    50..200 nSv/h    -> normal
    201..300 nSv/h   -> leicht erhöht
    301..999 nSv/h   -> erhöht (SFWS-Alarmpegel)
    1000..2999 nSv/h -> stark erhöht (Warnung)
    >= 3000 nSv/h    -> sehr stark erhöht (ALARM)
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .sota import distanz_km

# 46-point 2nd-order polynomial fit: pixel (x, y) on 690x355 map -> WGS84 (lat, lon)
Q_LAT = (
    49.005001136032,
    0.000427998323,
    -0.007821032287,
    -6.38226e-07,
    7.6211e-08,
    6.6107e-08,
)
Q_LON = (
    9.371499592841,
    0.011668331518,
    0.000537279127,
    -1.06952e-07,
    -1.731026e-06,
    9.7851e-08,
)


def xy_to_latlon(x: float, y: float) -> tuple[float, float]:
    """Convert SFWS map pixel coordinates to approximate WGS84 (lat, lon)."""
    v = (1.0, x, y, x * x, x * y, y * y)
    lat = sum(c * u for c, u in zip(Q_LAT, v))
    lon = sum(c * u for c, u in zip(Q_LON, v))
    return lat, lon


def bewertung(wert: float) -> str:
    """Map gamma dose rate (nSv/h) to Austrian SFWS classification."""
    if wert < 50:
        return "niedrig"
    if wert <= 200:
        return "normal"
    if wert <= 300:
        return "leicht erhöht"
    if wert < 1000:
        return "erhöht (SFWS-Alarmpegel)"
    if wert < 3000:
        return "stark erhöht (Warnung)"
    return "sehr stark erhöht (ALARM)"


def _als_zahl(wert: Any) -> float | None:
    if isinstance(wert, bool) or wert is None:
        return None
    if isinstance(wert, (int, float)):
        f = float(wert)
    elif isinstance(wert, str):
        try:
            f = float(wert.strip().replace(",", "."))
        except ValueError:
            return None
    else:
        return None
    return f if math.isfinite(f) else None


def parse_stationen(roh: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize the JSON payload from mb.strahlenschutz.gv.at/api/current."""
    if not isinstance(roh, dict) or not isinstance(roh.get("data"), list):
        raise ValueError("unerwartetes SFWS-Datenformat")

    zeit_roh = roh.get("time")
    if isinstance(zeit_roh, (int, float)) and not isinstance(zeit_roh, bool) and math.isfinite(zeit_roh):
        zeit: int | None = int(zeit_roh)
    else:
        zeit = None

    stationen: list[dict[str, Any]] = []
    for eintrag in roh["data"]:
        if not isinstance(eintrag, dict):
            continue
        x = _als_zahl(eintrag.get("koordinatenX"))
        y = _als_zahl(eintrag.get("koordinatenY"))
        mw = _als_zahl(eintrag.get("messwert"))
        if x is None or y is None or mw is None or mw < 0:
            continue
        lat, lon = xy_to_latlon(x, y)
        stationen.append({
            "nummer": str(eintrag.get("nummer") or ""),
            "name": str(eintrag.get("name") or "?").strip(),
            "lat": lat,
            "lon": lon,
            "messwert": mw,
        })

    return {"zeit": zeit, "stationen": stationen}


async def fetch(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    resp = await client.get(url)
    resp.raise_for_status()
    return parse_stationen(resp.json())


def naechste(stationen: list[dict[str, Any]], lat: float, lon: float) -> dict[str, Any] | None:
    """Nearest active station, enriched with distance in km under `_d`."""
    if not stationen:
        return None
    beste = min(stationen, key=lambda s: distanz_km(lat, lon, s["lat"], s["lon"]))
    return {**beste, "_d": distanz_km(lat, lon, beste["lat"], beste["lon"])}


def render(
    station: dict[str, Any] | None,
    zeit: int | None = None,
    stale: bool = False,
    tz_offset_h: int = 2,
) -> str:
    if station is None:
        return "Strahlung: keine Messwerte verfuegbar"
    dist = station["_d"]
    dist_txt = "<1km" if dist < 1.0 else f"{dist:.0f}km"
    wert = station["messwert"]
    wert_txt = f"{wert:.0f}" if wert == int(wert) else f"{wert:.1f}"
    marker = "~" if stale else ""
    stufe = bewertung(wert)
    zeit_teil = ""
    if zeit is not None:
        lokal = datetime.fromtimestamp(zeit, tz=timezone.utc) + timedelta(hours=tz_offset_h)
        zeit_teil = f", {lokal:%H:%M}"
    return f"Strahlung {station['name']} ({dist_txt}): {marker}{wert_txt} nSv/h - {stufe}{zeit_teil}"
