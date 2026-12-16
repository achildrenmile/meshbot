"""Verlauf, Ausloeser, Verzoegerung, Bremsen, Versand.

Ablauf einer Reaktion:

1. `eingang` legt jede Kanalnachricht in den Verlauf. Ist sie ein Ausloeser
   (Mensch, kein Befehl, nicht ignoriert) und gewinnt sie den Wurf -- oder
   nennt sie eine Figur beim Namen --, wird ein Anlass vorgemerkt.
2. `_reaktionen` wartet, bis der Kanal `ruhe_s` lang still ist. Wer in drei
   Nachrichten schreibt, bekommt eine Antwort, nicht drei.
3. `entscheide_und_sende` prueft Bremsen, fragt das Modell, wartet eine
   zufaellige Tippzeit und sendet -- es sei denn, inzwischen hat ein Mensch
   weitergeschrieben. Dann ist die Antwort ueberholt und wird verworfen; die
   neue Nachricht hat laengst ihren eigenen Anlass.
4. Mit `kette_chance` darf danach eine *andere* Figur nachlegen, hoechstens
   `kette_max` Bot-Nachrichten ohne Mensch dazwischen. Ohne diese Grenze
   unterhalten sich zwei Figuren bis zum Tageslimit miteinander.

Daneben schreibt `_spontan` in zufaelligen Abstaenden von selbst, aber nur in
den aktiven Stunden und nur in einen ruhigen Kanal.
"""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Callable

import structlog

from ..config import Settings
from ..formatting import clamp, transliterate, utf8_len
from ..handlers.frag import bereinigen
from ..ratelimit import Deduplicator, TokenBucket
from ..router import parse_payload
from .brain import Brain
from .config import ChatterSettings, Identitaet, Personas

log = structlog.get_logger(__name__)


@dataclass
class Beitrag:
    zeit: float
    absender: str
    text: str
    eigen: str | None = None              # Name der Figur, wenn von uns


@dataclass
class Anlass:
    modus: str                            # antwort | folge | spontan
    figur: Identitaet | None = None       # angesprochen / vorgegeben / zuletzt gesprochen


def zeitzone(name: str, ersatz_h: int) -> tzinfo:
    """Ortszeit fuer die aktiven Stunden. Fehlt im Image die Zeitzonen-
    datenbank, gilt der feste Versatz des Bots -- lieber eine Stunde daneben
    als gar nicht starten."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone(timedelta(hours=ersatz_h))


class Chatter:
    def __init__(self, settings: Settings, cs: ChatterSettings, personas: Personas,
                 brain: Brain | None, publish: Callable[[str, str], None],
                 rng: random.Random | None = None,
                 uhr: Callable[[], float] = time.time) -> None:
        self.settings = settings
        self.cs = cs
        self.personas = personas
        self.brain = brain
        self.publish = publish
        self.rng = rng or random.Random()
        self.uhr = uhr
        self.tz = zeitzone(cs.zeitzone, settings.tz_offset_h)

        self.enabled = cs.enabled
        self.mqtt: Any = None                     # nur fuer /healthz
        self.started = uhr()
        self.served = 0
        self.verlauf: deque[Beitrag] = deque(maxlen=max(1, cs.historie))
        self.dedup = Deduplicator(settings.dedup_window_s)
        self.stunde = TokenBucket(cs.stundenlimit, 3600)
        self.tag = TokenBucket(cs.tageslimit, 86400)
        self.api = TokenBucket(cs.api_tageslimit, 86400)
        self.zuletzt: dict[str, float] = {}       # Figur -> letzter Versand
        self.kette = 0                            # eigene Nachrichten seit dem letzten Menschen
        self.menschen = 0                         # Zaehler, erkennt "ueberholt"
        self.letzte_nachricht = 0.0
        self._anlass: Anlass | None = None
        self._neu = asyncio.Event()
        self._sperre = asyncio.Lock()
        self._eigene: deque[str] = deque(maxlen=20)   # zuletzt gesendete Volltexte

        self._namen: list[tuple[re.Pattern[str], Identitaet]] = []
        for fig in personas.identitaeten:
            for n in [fig.name, *fig.rufnamen]:
                self._namen.append((re.compile(rf"(?<![\w]){re.escape(n)}(?![\w])", re.I), fig))
        self._praefixe = [p for p in (f.praefix_fuer(cs.praefix_format).strip()
                                      for f in personas.identitaeten) if p]

    # --- Fuer /healthz (health.zustand erwartet bot.router.*) -------------

    @property
    def router(self) -> "Chatter":
        return self

    def uptime(self) -> str:
        s = int(self.uhr() - self.started)
        return f"{s // 86400}d{s % 86400 // 3600}h" if s >= 86400 else f"{s // 3600}h{s % 3600 // 60}m"

    # --- Hilfen ------------------------------------------------------------

    def praefix(self, fig: Identitaet) -> str:
        return fig.praefix_fuer(self.cs.praefix_format)

    def grenzen(self, fig: Identitaet) -> tuple[int, int]:
        """Zeichen und Bytes, die der Figur nach ihrem Praefix bleiben."""
        p = self.praefix(fig)
        return (self.settings.nutzlimit - len(p),
                self.settings.nutzlimit_bytes - utf8_len(p))

    def modellgrenze(self) -> int:
        """Die Zeichenzahl, die dem Modell genannt wird: die engste Figur zaehlt,
        mit etwas Luft -- Modelle zaehlen Zeichen schlecht, `clamp` schneidet
        hart."""
        return max(40, min(self.grenzen(f)[0] for f in self.personas.identitaeten) - 10)

    def aktiv(self) -> bool:
        stunde = datetime.fromtimestamp(self.uhr(), self.tz).hour
        von, bis = self.cs.aktiv_von, self.cs.aktiv_bis
        return von <= stunde < bis if von <= bis else (stunde >= von or stunde < bis)

    def angesprochen(self, text: str) -> Identitaet | None:
        for muster, fig in self._namen:
            if muster.search(text):
                return fig
        return None

    def bereit(self, fig: Identitaet) -> bool:
        return self.uhr() - self.zuletzt.get(fig.name, -1e12) >= self.cs.identitaet_pause_s

    def _ist_eigen(self, absender: str, text: str) -> str | None:
        """Unsere eigene Nachricht, als Echo zurueck? Bei eigenem Node je Figur
        hoeren sich die Figuren gegenseitig -- das darf kein Ausloeser sein."""
        voll = " ".join(text.split())
        for gesendet in self._eigene:
            if voll == gesendet or gesendet.endswith(voll) or voll.endswith(gesendet):
                return next((f.name for f in self.personas.identitaeten
                             if gesendet.startswith(self.praefix(f).strip()) or
                             f.name.lower() == absender.lower()), "?")
        return None

    def _ist_ausloeser(self, absender: str, text: str) -> bool:
        if absender.strip().lower() in self.cs.ignorierte:
            return False
        if absender.strip().lower() == self.settings.node_name.lower():
            return False
        if self.cs.befehle_ignorieren and text.lstrip().startswith("!"):
            return False
        # Andere Chatter-Instanz oder eine Figur auf eigenem Node.
        if self.personas.finde(absender) is not None:
            return False
        if any(text.startswith(p) for p in self._praefixe):
            return False
        return True

    # --- Eingang -----------------------------------------------------------

    def eingang(self, raw: bytes | str) -> None:
        e = parse_payload(raw, self.settings)
        if e is None or not e.text or e.direkt:
            return
        if self.dedup.is_duplicate(e.sender, e.text):
            return
        if self._ist_eigen(e.sender, e.text):
            return                        # steht schon im Verlauf, seit wir es gesendet haben

        jetzt = self.uhr()
        self.verlauf.append(Beitrag(jetzt, e.sender, e.text))
        if not self._ist_ausloeser(e.sender, e.text):
            return

        self.menschen += 1
        self.kette = 0
        self.letzte_nachricht = jetzt
        fig = self.angesprochen(e.text)
        if fig is not None:
            self._anlass = Anlass("antwort", fig)
        elif self._anlass is None or self._anlass.modus == "folge":
            if self.rng.random() >= self.cs.antwort_chance:
                # Ein Mensch hat gesprochen: eine vorgemerkte Folge ist hinfaellig.
                self._anlass = None
                return
            self._anlass = Anlass("antwort")
        log.info("chatter_anlass", von=e.sender, angesprochen=fig.name if fig else None)
        self._neu.set()

    # --- Lagebericht fuer das Modell ---------------------------------------

    def lage(self, anlass: Anlass, erlaubt: list[Identitaet]) -> str:
        jetzt = self.uhr()
        ort = datetime.fromtimestamp(jetzt, self.tz)
        zeilen = []
        for b in self.verlauf:
            if jetzt - b.zeit > self.cs.historie_max_alter_s:
                continue
            minuten = int((jetzt - b.zeit) // 60)
            wer = f"{b.eigen} (Figur)" if b.eigen else b.absender
            zeilen.append(f"[vor {minuten} min] {wer}: {b.text}")
        verlauf = "\n".join(zeilen) or "(noch nichts)"
        namen = ", ".join(f.name for f in erlaubt)

        if anlass.modus == "spontan":
            auftrag = (f"Im Kanal ist es ruhig. {anlass.figur.name} soll von sich aus einen "
                       "kurzen Beitrag bringen: eine Beobachtung, Stichelei oder Frage in die "
                       "Runde. Nicht auf Erledigtes im Verlauf antworten. "
                       f"identitaet muss {anlass.figur.name} sein.")
        elif anlass.modus == "folge":
            auftrag = (f"Eben hat die Figur {anlass.figur.name} geschrieben. Darf eine andere "
                       "Figur darauf eingehen? Nur wenn es wirklich treffend oder witzig ist, "
                       f"sonst antworten=false. Erlaubt: {namen}.")
        elif anlass.figur is not None:
            auftrag = (f"Die letzte Nachricht spricht {anlass.figur.name} an. "
                       f"{anlass.figur.name} antwortet, ausser die festen Regeln sprechen dagegen.")
        else:
            auftrag = ("Neue Nachricht im Kanal. Soll eine Figur reagieren? Nur wenn es etwas "
                       f"hergibt -- im Zweifel antworten=false. Erlaubt: {namen}.")
        return (f"Jetzt: {ort:%a %d.%m. %H:%M} Ortszeit.\n\n"
                f"Verlauf, aelteste zuerst:\n{verlauf}\n\n"
                f"Auftrag: {auftrag}")

    # --- Entscheiden und senden --------------------------------------------

    def _erlaubte(self, anlass: Anlass) -> list[Identitaet]:
        if anlass.modus == "spontan":
            return [anlass.figur] if anlass.figur and self.bereit(anlass.figur) else []
        alle = [f for f in self.personas.identitaeten if self.bereit(f)]
        if anlass.modus == "folge":
            return [f for f in alle if anlass.figur is None or f.name != anlass.figur.name]
        if anlass.figur is not None:
            # Angesprochen: die gerufene Figur, auch wenn ihre Pause noch laeuft --
            # wer gerufen wird und schweigt, wirkt kaputt. Die Mengenbremsen gelten.
            return [anlass.figur]
        return alle

    async def entscheide_und_sende(self, anlass: Anlass) -> str | None:
        async with self._sperre:
            return await self._entscheide_und_sende(anlass)

    async def _entscheide_und_sende(self, anlass: Anlass) -> str | None:
        if not self.enabled or self.brain is None or not self.aktiv():
            return None
        if anlass.modus == "folge" and self.kette >= self.cs.kette_max:
            return None
        erlaubt = self._erlaubte(anlass)
        if not erlaubt:
            return None
        if self.stunde.verfuegbar() < 1 or self.tag.verfuegbar() < 1:
            log.info("chatter_limit", modus=anlass.modus)
            return None
        if not self.api.allow():
            log.warning("chatter_api_tageslimit")
            return None

        stand = self.menschen
        entscheidung = await self.brain.entscheide(self.lage(anlass, erlaubt))
        if entscheidung is None or not entscheidung.antworten:
            log.info("chatter_schweigt", modus=anlass.modus)
            return None
        # Spontan ist die Figur vorgegeben -- was das Modell dort eintraegt, zaehlt nicht.
        fig = (anlass.figur if anlass.modus == "spontan"
               else next((f for f in erlaubt if f.name == entscheidung.identitaet), None))
        if fig is None:
            log.info("chatter_falsche_figur", figur=entscheidung.identitaet)
            return None

        if anlass.modus != "spontan":
            await asyncio.sleep(self.rng.uniform(self.cs.verzoegerung_min_s,
                                                 self.cs.verzoegerung_max_s))
        if self.menschen != stand:
            log.info("chatter_ueberholt", figur=fig.name)
            return None
        if not self.enabled or not self.stunde.allow() or not self.tag.allow():
            return None

        try:
            text = bereinigen(entscheidung.text)
        except ValueError:
            return None
        # Hat das Modell den eigenen Praefix doch selbst geschrieben: weg damit.
        # Erst danach das "!", sonst bliebe "Name: !wx" ein Befehl.
        for p in (self.praefix(fig).strip(), f"{fig.name}:"):
            if p and text.lower().startswith(p.lower()):
                text = text[len(p):].strip()
        text = text.lstrip("!").strip()
        if not text:
            return None
        if self.settings.transliterate:
            text = transliterate(text)
        zeichen, bytes_ = self.grenzen(fig)
        voll = self.praefix(fig) + clamp(text, zeichen, bytes_)

        topic = fig.topic_tx or self.settings.topic_tx
        kanal = (fig.tx_channel if fig.tx_channel is not None
                 else self.cs.tx_channel if self.cs.tx_channel is not None
                 else self.settings.tx_channel)
        self.publish(topic, self.settings.tx_template.format(channel=kanal,
                                                             text=voll.replace('"', "'")))
        log.info("chatter_gesendet", figur=fig.name, modus=anlass.modus, text=voll,
                 laenge=len(voll))

        jetzt = self.uhr()
        self.verlauf.append(Beitrag(jetzt, fig.name, voll, eigen=fig.name))
        self._eigene.append(" ".join(voll.split()))
        self.zuletzt[fig.name] = jetzt
        self.kette += 1
        self.served += 1

        if (len(self.personas.identitaeten) > 1 and self.kette < self.cs.kette_max
                and self.rng.random() < self.cs.kette_chance):
            self._anlass = Anlass("folge", fig)
            self.letzte_nachricht = jetzt
            self._neu.set()
        return voll

    # --- Schleifen ---------------------------------------------------------

    async def _reaktionen(self) -> None:
        while True:
            await self._neu.wait()
            while (rest := self.letzte_nachricht + self.cs.ruhe_s - self.uhr()) > 0:
                await asyncio.sleep(rest)
            self._neu.clear()
            anlass, self._anlass = self._anlass, None
            if anlass is not None:
                try:
                    await self.entscheide_und_sende(anlass)
                except Exception:
                    log.exception("chatter_fehler")

    def waehle_spontan(self) -> Identitaet | None:
        kandidaten = [f for f in self.personas.identitaeten if f.spontan and self.bereit(f)]
        if not kandidaten:
            return None
        return self.rng.choices(kandidaten, weights=[max(f.gewicht, 0.0) for f in kandidaten])[0]

    async def spontan_jetzt(self, erzwingen: bool = False) -> str | None:
        if not erzwingen:
            if not self.cs.spontan or not self.aktiv():
                return None
            if self.uhr() - self.letzte_nachricht < self.cs.spontan_stille_s:
                return None
        fig = self.waehle_spontan()
        if fig is None:
            return None
        return await self.entscheide_und_sende(Anlass("spontan", fig))

    async def _spontan(self) -> None:
        while True:
            await asyncio.sleep(self.rng.uniform(self.cs.spontan_min_s, self.cs.spontan_max_s))
            try:
                await self.spontan_jetzt()
            except Exception:
                log.exception("chatter_fehler")

    # --- Steuerung ---------------------------------------------------------

    def admin(self, raw: bytes) -> None:
        """`pause` / `resume` wie beim Bot; `spontan` stoesst sofort einen
        Beitrag an (zum Ausprobieren -- Bremsen gelten trotzdem)."""
        befehl = raw.decode("utf-8", errors="replace").strip().lower()
        if befehl in ("pause", "stop", "off"):
            self.enabled = False
            log.warning("chatter_pausiert")
        elif befehl in ("resume", "start", "on"):
            self.enabled = True
            log.warning("chatter_fortgesetzt")
        elif befehl == "spontan":
            # Nur ein Flag: asyncio.Event ist nicht threadsicher.
            self._spontan_angestossen = True

    _spontan_angestossen = False

    async def _admin_wache(self) -> None:
        """Admin kommt im paho-Thread an; der Anstoss laeuft hier im Loop."""
        while True:
            await asyncio.sleep(1)
            if self._spontan_angestossen:
                self._spontan_angestossen = False
                try:
                    await self.spontan_jetzt(erzwingen=True)
                except Exception:
                    log.exception("chatter_fehler")
