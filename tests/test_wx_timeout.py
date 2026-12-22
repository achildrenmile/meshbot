"""!wx: slow GeoSphere must not read as 'unreachable'; failures get logged."""

from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from meshbot.config import Settings  # noqa: E402
from meshbot.handlers import wx as h_wx  # noqa: E402


class _Resp:
    def raise_for_status(self):
        pass

    def json(self):
        return {"features": [{"properties": {"parameters": {"TL": {"data": [1.4]}}}}]}


class _Client:
    def __init__(self):
        self.kwargs = None

    async def get(self, url, **kwargs):
        self.kwargs = kwargs
        return _Resp()


def test_fetch_nutzt_eigenes_wx_timeout():
    s = Settings()
    c = _Client()
    werte = asyncio.run(h_wx.fetch(c, s, "11218"))
    assert c.kwargs["timeout"] == s.wx_timeout_s
    assert s.wx_timeout_s > s.http_timeout_s
    assert werte["TL"] == 1.4
