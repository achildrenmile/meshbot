"""!schnitzel answers with a fixed tip."""

from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from meshbot.config import Settings  # noqa: E402
from meshbot.main import Bot  # noqa: E402
from meshbot.router import ALIASES  # noqa: E402


def test_schnitzel_antwortet_mit_dem_spieltipp():
    b = Bot.__new__(Bot)
    b.settings = Settings()
    antwort = asyncio.run(b.cmd_schnitzel("", "tester"))
    assert antwort == "Gute Idee - hier ein schmackhaftes Spiel https://schnitzelarcade.pages.dev/"
    assert len(antwort) <= Settings().max_msg_len


def test_schnitzel_ist_ein_alias():
    assert ALIASES["schnitzel"] == "schnitzel"
