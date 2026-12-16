"""Einstieg: `python -m meshbot.chatter`."""

from __future__ import annotations

import asyncio
import signal

import structlog

from ..config import load_settings
from ..health import serve_health
from ..mqtt_client import MqttClient
from .brain import Brain
from .config import ChatterSettings, lade_personas
from .engine import Chatter

log = structlog.get_logger(__name__)


async def run() -> None:
    basis = load_settings()
    cs = ChatterSettings()
    personas = lade_personas(cs.persona_file)
    # Dieselbe Bruecke wie der Bot, aber eigene Client-ID, eigenes Admin-Topic
    # und keine Direktnachrichten: der Chatter redet nur im Kanal.
    settings = basis.model_copy(update={
        "topic_rx": cs.topic_rx or basis.topic_rx,
        "topic_admin": cs.topic_admin,
        "mqtt_client_id": cs.mqtt_client_id,
        "dm_enabled": False,
    })

    chatter: Chatter | None = None

    async def bei_nachricht(raw: bytes) -> None:
        if chatter is not None:
            chatter.eingang(raw)

    def bei_admin(raw: bytes) -> None:
        if chatter is not None:
            chatter.admin(raw)

    mqtt = MqttClient(settings, on_message=bei_nachricht, on_admin=bei_admin)
    chatter = Chatter(settings, cs, personas, None, mqtt.publish)
    chatter.brain = Brain(cs, personas, chatter.modellgrenze())
    chatter.mqtt = mqtt                    # fuer /healthz

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    mqtt.start(loop)
    aufgaben = [
        asyncio.create_task(serve_health(settings, chatter)),
        asyncio.create_task(chatter._reaktionen()),
        asyncio.create_task(chatter._spontan()),
        asyncio.create_task(chatter._admin_wache()),
    ]
    log.info("chatter_gestartet", rx=settings.topic_rx, modell=cs.model,
             enabled=chatter.enabled, figuren=[f.name for f in personas.identitaeten],
             aktiv=f"{cs.aktiv_von}-{cs.aktiv_bis}")
    await stop.wait()
    log.info("chatter_beendet")
    for a in aufgaben:
        a.cancel()
    mqtt.stop()


def main() -> None:
    structlog.configure(processors=[
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer(),
    ])
    asyncio.run(run())


if __name__ == "__main__":
    main()
