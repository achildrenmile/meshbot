"""Einstellungen des Chatters.

Zwei Quellen, mit Absicht getrennt:

- **Umgebung** (`CHATTER_*` in `.env`): Schalter, Modell, Zeiten, Grenzen,
  Schluessel. Alles, was man im Betrieb dreht.
- **Persona-Datei** (TOML, `CHATTER_PERSONA_FILE`): wer redet und wie. Stilvorgaben
  sind mehrzeiliger Text, der in einer Umgebungsvariable nicht lesbar waere.
  TOML statt YAML, weil Python es ohne weitere Abhaengigkeit liest.

Broker, Nutzlastformat und Zeichengrenzen kommen aus den bestehenden `Settings`
des Bots -- dieselbe Bruecke, dasselbe Gate, dieselbe Firmware.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from ..config import DATA_DIR


class ChatterSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8",
                                      env_prefix="CHATTER_", extra="ignore")

    # Aus per Vorgabe -- wie !frag: das erste Ausrollen darf nichts veraendern.
    enabled: bool = False

    # --- Claude ---
    # Ohne CHATTER_-Praefix, damit der uebliche Name gilt. Leer = das SDK sucht
    # selbst (ANTHROPIC_API_KEY in der Prozessumgebung, `ant auth login`).
    anthropic_api_key: str = Field(default="", validation_alias=AliasChoices(
        "ANTHROPIC_API_KEY", "CHATTER_ANTHROPIC_API_KEY"))
    # Das guenstigste aktuelle Modell. Fuer zwei Saetze Kanalgeplauder reicht es.
    model: str = "claude-haiku-5-5"
    # Wenig Nachdenken: es geht um Witz, nicht um Beweise -- und um Kosten.
    effort: str = "low"
    max_tokens: int = 2000
    timeout_s: float = 30.0

    # --- Kanal ---
    # Leer = wie der Bot (TOPIC_RX / TX_CHANNEL).
    topic_rx: str = ""
    tx_channel: int | None = None
    topic_admin: str = "meshinfra/chatter/admin"
    mqtt_client_id: str = "meshchatter"
    persona_file: Path = Field(default=DATA_DIR / "chatter.toml")

    # --- Verlauf ---
    historie: int = 30                    # Nachrichten, die das Modell sieht
    historie_max_alter_s: int = 7200      # aeltere fallen raus

    # --- Wann reagieren ---
    # Wahrscheinlichkeit, dass eine Nachricht ueberhaupt dem Modell vorgelegt
    # wird. Wer eine Identitaet beim Namen nennt, kommt immer durch.
    antwort_chance: float = 0.35
    # So lange muss es im Kanal ruhig sein, bevor entschieden wird. Drei
    # Nachrichten in Folge loesen eine Entscheidung aus, nicht drei.
    ruhe_s: float = 20.0
    # Zufaellige Wartezeit zwischen Entscheidung und Senden -- niemand tippt in
    # zwei Sekunden eine Antwort auf dem Handfunkgeraet.
    verzoegerung_min_s: float = 20.0
    verzoegerung_max_s: float = 120.0
    # Identitaeten untereinander: wie oft eine zweite auf die erste antwortet,
    # und wie viele Bot-Nachrichten hoechstens ohne Mensch dazwischen.
    kette_chance: float = 0.4
    kette_max: int = 2
    # Absender, auf die nie reagiert wird (kommagetrennt, z. B. der MeshBot).
    # Sie bleiben im Verlauf -- ueber Bot-Antworten laesst sich gut laestern.
    ignorieren: str = "MeshBot"
    # `!`-Befehle gehoeren dem Bot. Kein Ausloeser, aber im Verlauf.
    befehle_ignorieren: bool = True

    # --- Von selbst schreiben ---
    spontan: bool = True
    spontan_min_s: float = 3 * 3600
    spontan_max_s: float = 8 * 3600
    # Kein spontaner Beitrag mitten in ein laufendes Gespraech.
    spontan_stille_s: float = 900
    aktiv_von: int = 8                    # Ortszeit, volle Stunde
    aktiv_bis: int = 22
    zeitzone: str = "Europe/Vienna"

    # --- Bremsen (zusaetzlich zum Gate) ---
    stundenlimit: int = 4                 # gesendete Nachrichten je Stunde
    tageslimit: int = 30                  # gesendete Nachrichten je Tag
    api_tageslimit: int = 200             # Modellaufrufe je Tag (Kosten)
    identitaet_pause_s: float = 300       # Mindestabstand je Identitaet

    # Kennzeichnung: steht vor jedem Text. {name} = Name der Identitaet.
    # "(KI)" ist dieselbe Ehrlichkeit wie das "KI:" von !frag -- wer es streicht,
    # laesst Menschen mit einem Modell streiten, ohne dass sie es wissen.
    praefix_format: str = "{name}(KI): "

    @field_validator("tx_channel", mode="before")
    @classmethod
    def _leer_ist_nichts(cls, v):
        # `CHATTER_TX_CHANNEL=` in .env heisst "wie der Bot", nicht "kaputt".
        return None if isinstance(v, str) and not v.strip() else v

    @property
    def ignorierte(self) -> set[str]:
        return {n.strip().lower() for n in self.ignorieren.split(",") if n.strip()}


@dataclass
class Identitaet:
    name: str
    stil: str
    # Leer = gemeinsames Gate. Eine Identitaet mit eigenem Node bekommt hier
    # dessen TX-Topic; dann steht ihr Name schon als Node-Name vor dem Text,
    # und `praefix` kann leer bleiben.
    topic_tx: str = ""
    tx_channel: int | None = None
    praefix: str | None = None            # None = aus praefix_format
    spontan: bool = True
    gewicht: float = 1.0
    # Weitere Namen, auf die sie hoert ("Grantler", "Opa").
    rufnamen: list[str] = field(default_factory=list)

    def praefix_fuer(self, fmt: str) -> str:
        """Mit genau einem Leerzeichen dahinter: `.env` schluckt ein
        abschliessendes Leerzeichen, und "Grantler(KI):Text" liest sich schlecht."""
        p = self.praefix if self.praefix is not None else fmt.format(name=self.name)
        p = p.strip()
        return f"{p} " if p else ""


@dataclass
class Personas:
    kanal: str
    regeln: str
    identitaeten: list[Identitaet]

    def finde(self, name: str) -> Identitaet | None:
        return next((i for i in self.identitaeten if i.name.lower() == name.lower()), None)


def lade_personas(pfad: Path) -> Personas:
    with open(pfad, "rb") as fh:
        daten = tomllib.load(fh)
    allg = daten.get("allgemein", {})
    ids = []
    for roh in daten.get("identitaet", []):
        if not roh.get("name") or not roh.get("stil"):
            raise ValueError(f"{pfad}: jede [[identitaet]] braucht name und stil")
        ids.append(Identitaet(
            name=str(roh["name"]).strip(),
            stil=str(roh["stil"]).strip(),
            topic_tx=str(roh.get("topic_tx", "")),
            tx_channel=roh.get("tx_channel"),
            praefix=roh.get("praefix"),
            spontan=bool(roh.get("spontan", True)),
            gewicht=float(roh.get("gewicht", 1.0)),
            rufnamen=[str(r) for r in roh.get("rufnamen", [])],
        ))
    if not ids:
        raise ValueError(f"{pfad}: keine [[identitaet]] definiert")
    namen = [i.name.lower() for i in ids]
    if len(set(namen)) != len(namen):
        raise ValueError(f"{pfad}: Identitaeten-Namen muessen eindeutig sein")
    return Personas(kanal=str(allg.get("kanal", "")).strip(),
                    regeln=str(allg.get("regeln", "")).strip(),
                    identitaeten=ids)
