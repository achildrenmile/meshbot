"""Tests for !strahlung (Austrian SFWS radiation early warning system)."""

from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from meshbot.config import Settings  # noqa: E402
from meshbot.formatting import prepare, utf8_len  # noqa: E402
from meshbot.handlers import strahlung as h_strahlung  # noqa: E402
from meshbot.main import Bot  # noqa: E402
from meshbot.router import parse_command  # noqa: E402

SAMPLE_PAYLOAD = {
    "time": 1797631200,  # 2026-12-18 22:00:00 UTC
    "data": [
        {"nummer": "AT0408", "name": "Villach", "koordinatenX": 388, "koordinatenY": 317, "messwert": 91},
        {"nummer": "AT0314", "name": "Klagenfurt", "koordinatenX": 430, "koordinatenY": 318, "messwert": 83},
        {"nummer": "AT2002", "name": "Wien-Radetzkystrasse", "koordinatenX": 609, "koordinatenY": 104, "messwert": 67},
        {"nummer": "AT1708", "name": "Innsbruck FW", "koordinatenX": 167, "koordinatenY": 232, "messwert": 91},
        {"nummer": "AT1903", "name": "Bregenz", "koordinatenX": 23, "koordinatenY": 195, "messwert": 72},
        {"nummer": "AT1420", "name": "Graz ZAMG", "koordinatenX": 531, "koordinatenY": 257, "messwert": 99},
        {"nummer": "AT1216", "name": "Salzburg WD", "koordinatenX": 316, "koordinatenY": 163, "messwert": 93},
        {"nummer": "AT9999", "name": "Offline-Test", "koordinatenX": 388, "koordinatenY": 317, "messwert": "nv"},
    ],
}


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


@pytest.mark.parametrize("x,y,lat,lon", [
    (388, 317, 46.6103, 13.8558),   # Villach
    (430, 318, 46.6247, 14.3053),   # Klagenfurt
    (609, 104, 48.2108, 16.3886),   # Wien-Radetzkystrasse
    (167, 232, 47.2692, 11.4041),   # Innsbruck FW
    (23, 195, 47.5031, 9.7471),     # Bregenz
    (531, 257, 47.0707, 15.4395),   # Graz ZAMG
    (316, 163, 47.8095, 13.0550),   # Salzburg WD
])
def test_xy_to_latlon_genauigkeit(x, y, lat, lon):
    pla, plo = h_strahlung.xy_to_latlon(x, y)
    assert h_strahlung.distanz_km(pla, plo, lat, lon) < 5.0


@pytest.mark.parametrize("wert,erwartet", [
    (0, "niedrig"),
    (40, "niedrig"),
    (49, "niedrig"),
    (50, "normal"),
    (100, "normal"),
    (200, "normal"),
    (201, "leicht erhöht"),
    (300, "leicht erhöht"),
    (301, "erhöht (SFWS-Alarmpegel)"),
    (999, "erhöht (SFWS-Alarmpegel)"),
    (1000, "stark erhöht (Warnung)"),
    (2999, "stark erhöht (Warnung)"),
    (3000, "sehr stark erhöht (ALARM)"),
    (5000, "sehr stark erhöht (ALARM)"),
])
def test_bewertung_schwellen(wert, erwartet):
    assert h_strahlung.bewertung(wert) == erwartet


def test_parse_stationen_filtert_ungueltige():
    roh = {
        "time": 1797631200,
        "data": [
            {"nummer": "AT0408", "name": "Villach", "koordinatenX": 388, "koordinatenY": 317, "messwert": 91},
            {"nummer": "AT1", "name": "NV", "koordinatenX": 388, "koordinatenY": 317, "messwert": "nv"},
            {"nummer": "AT2", "name": "None", "koordinatenX": 388, "koordinatenY": 317, "messwert": None},
            {"nummer": "AT3", "name": "Neg", "koordinatenX": 388, "koordinatenY": 317, "messwert": -5},
            {"nummer": "AT4", "name": "Text", "koordinatenX": 388, "koordinatenY": 317, "messwert": "abc"},
            {"nummer": "AT5", "name": "Bool", "koordinatenX": 388, "koordinatenY": 317, "messwert": True},
            {"nummer": "AT6", "name": "BadX", "koordinatenX": "x", "koordinatenY": 317, "messwert": 80},
            {"nummer": "AT7", "name": "StrNum", "koordinatenX": 430, "koordinatenY": 318, "messwert": "83.5"},
            "kein dict",
        ],
    }
    parsed = h_strahlung.parse_stationen(roh)
    assert parsed["zeit"] == 1797631200
    assert [s["nummer"] for s in parsed["stationen"]] == ["AT0408", "AT7"]
    assert parsed["stationen"][1]["messwert"] == 83.5


@pytest.mark.parametrize("kaputt", [[], {}, {"data": "nein"}, {"time": 1}])
def test_parse_stationen_wirft_bei_kaputtem_format(kaputt):
    with pytest.raises(ValueError):
        h_strahlung.parse_stationen(kaputt)


def test_naechste_waehlt_naechste_aktive_station():
    parsed = h_strahlung.parse_stationen(SAMPLE_PAYLOAD)
    treffer = h_strahlung.naechste(parsed["stationen"], 46.61, 13.85)
    assert treffer is not None
    assert treffer["name"] == "Villach"
    assert treffer["_d"] < 2.0

    wien = h_strahlung.naechste(parsed["stationen"], 48.21, 16.39)
    assert wien is not None
    assert wien["name"] == "Wien-Radetzkystrasse"

    assert h_strahlung.naechste([], 46.61, 13.85) is None


def test_render_formate_und_limits():
    s = Settings()
    nah = {"nummer": "AT0408", "name": "Villach", "_d": 0.4, "messwert": 91.0}
    assert h_strahlung.render(nah, 1797631200, tz_offset_h=1) == (
        "Strahlung Villach (<1km): 91 nSv/h - normal, 23:00"
    )
    fern = {"nummer": "AT0314", "name": "Klagenfurt", "_d": 12.6, "messwert": 83.5}
    assert h_strahlung.render(fern, None, stale=True) == (
        "Strahlung Klagenfurt (13km): ~83.5 nSv/h - normal"
    )
    assert h_strahlung.render(None) == "Strahlung: keine Messwerte verfuegbar"

    # Worst-case: longest station name + highest alarm level + stale marker + time
    lang = {
        "nummer": "AT1804",
        "name": "St. Jakob/Defereggen",
        "_d": 125.0,
        "messwert": 12345.0,
    }
    text = h_strahlung.render(lang, 1797631200, stale=True, tz_offset_h=2)
    fertig = prepare(text, s.nutzlimit, s.transliterate, s.nutzlimit_bytes)
    assert len(fertig) <= s.nutzlimit
    assert utf8_len(fertig) <= s.nutzlimit_bytes
    assert "…" not in fertig


def test_fetch_mit_mock_transport():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(SAMPLE_PAYLOAD))

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await h_strahlung.fetch(c, "https://example.test/api/current")

    res = run(go())
    assert res["zeit"] == 1797631200
    assert len(res["stationen"]) == 7  # Offline-Test filtered out

    def err_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    async def go_err():
        async with httpx.AsyncClient(transport=httpx.MockTransport(err_handler)) as c:
            return await h_strahlung.fetch(c, "https://example.test/api/current")

    with pytest.raises(httpx.HTTPStatusError):
        run(go_err())


@pytest.mark.parametrize("text", [
    "!strahlung 46.61 13.85",
    "!odl 46.61 13.85",
    "!sfws 46.61 13.85",
])
def test_parse_command_aliase(text):
    cmd, arg = parse_command(text)
    assert cmd == "strahlung"
    assert arg == "46.61 13.85"


def test_bot_cmd_strahlung_integration():
    aufrufe = 0
    modus = {"ok": True}

    def transport(req: httpx.Request) -> httpx.Response:
        nonlocal aufrufe
        aufrufe += 1
        if modus["ok"]:
            return httpx.Response(200, content=json.dumps(SAMPLE_PAYLOAD))
        return httpx.Response(503)

    b = Bot(Settings(http_retries=0))
    b.http = httpx.AsyncClient(transport=httpx.MockTransport(transport))

    # Missing / invalid coordinates -> usage line
    assert run(b.cmd_strahlung("", "x")) == b.USAGE["strahlung"]
    assert run(b.cmd_strahlung("villach", "x")) == b.USAGE["strahlung"]
    assert aufrufe == 0

    # Valid coordinates in different formats reuse cache (only 1 HTTP call)
    a1 = run(b.cmd_strahlung("46.61 13.85", "x"))
    a2 = run(b.cmd_strahlung("48,21, 16,39", "x"))
    a3 = run(b.cmd_strahlung("geo:47.27,11.40", "x"))
    assert "Villach" in a1 and "91 nSv/h" in a1 and "normal" in a1
    assert "Wien-Radetzkystrasse" in a2 and "67 nSv/h" in a2
    assert "Innsbruck FW" in a3 and "91 nSv/h" in a3
    assert aufrufe == 1

    # Cache expired & source down -> stale fallback marked with "~"
    b.cache_strahlung.clear()
    modus["ok"] = False
    stale = run(b.cmd_strahlung("46.61 13.85", "x"))
    assert "Villach" in stale and "~91 nSv/h" in stale

    # No cache & no stale -> error text
    b.stale.clear()
    assert run(b.cmd_strahlung("46.61 13.85", "x")) == "Strahlung: Quelle nicht erreichbar"
