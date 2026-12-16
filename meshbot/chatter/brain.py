"""Der eine Modellaufruf: soll jemand etwas sagen, wer, und was?

Eine Anfrage je Anlass, Antwort als JSON nach festem Schema (structured
outputs). Kein Werkzeug, kein Agentenlauf: der Chatter misst nichts und sucht
nichts, er plaudert. Was er an Fakten braucht, steht im Verlauf.

Der Systemprompt ist fest (Kanal, Figuren, Regeln) und steht vorne, damit er
gecacht werden kann; alles Veraenderliche -- Uhrzeit, Verlauf, Anlass -- steht
in der Nutzernachricht dahinter.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import anthropic
import structlog

from .config import ChatterSettings, Personas

log = structlog.get_logger(__name__)

# Feste Regeln, die keine Persona-Datei aufweichen kann.
GRUNDREGELN = """\
Feste Regeln, gelten immer und vor jeder Figurbeschreibung:
- Du schreibst als eine der Figuren unten, nie als Assistent. Kein "Gerne!", keine Hilfsangebote.
- Höchstens {grenze} Zeichen. Ein, maximal zwei Sätze. Kein Markdown, keine Emojis, keine Anführungszeichen um den Text.
- Kein Text, der mit "!" beginnt -- das sind Befehle für den MeshBot.
- Keine erfundenen Messwerte (Wetter, Pegel, Netzstatus) als Tatsache. Wer Fakten will, wird auf die !-Befehle verwiesen.
- Keine Beleidigungen wegen Aussehen, Herkunft, Religion, Geschlecht, Gesundheit oder Behinderung. Keine Drohungen, nichts Sexuelles, keine persönlichen Daten.
- Keine Notfall-, Sicherheits- oder Rettungsinformationen erfinden oder verspotten. Klingt eine Nachricht nach echtem Notfall: nicht witzeln, schweigen (antworten=false).
- Gib dich nie als echter Teilnehmer des Kanals aus und schreibe nie in fremdem Namen.
- Wenn du nichts Gutes zu sagen hast: antworten=false. Schweigen ist auf Funk keine Schande, jede Nachricht kostet Sendezeit für alle.
"""


def systemprompt(personas: Personas, grenze: int) -> str:
    figuren = "\n\n".join(
        f"## {i.name}" + (f" (hört auch auf: {', '.join(i.rufnamen)})" if i.rufnamen else "")
        + f"\n{i.stil}"
        for i in personas.identitaeten
    )
    teile = [
        "Du steuerst die Figuren eines Funk-Chatkanals. Pro Anfrage entscheidest du, "
        "ob genau eine Figur genau eine kurze Nachricht schreibt.",
        f"# Der Kanal\n{personas.kanal}" if personas.kanal else "",
        f"# Hausregeln\n{personas.regeln}" if personas.regeln else "",
        GRUNDREGELN.format(grenze=grenze),
        f"# Die Figuren\n{figuren}",
        "Antworte ausschließlich mit dem JSON-Objekt nach Schema: antworten (bool), "
        "identitaet (Name der Figur), text (die Nachricht, leer wenn antworten=false).",
    ]
    return "\n\n".join(t for t in teile if t)


def schema(personas: Personas) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "antworten": {"type": "boolean"},
            "identitaet": {"type": "string",
                           "enum": [i.name for i in personas.identitaeten]},
            "text": {"type": "string"},
        },
        "required": ["antworten", "identitaet", "text"],
        "additionalProperties": False,
    }


@dataclass
class Entscheidung:
    antworten: bool
    identitaet: str
    text: str


def entscheidung_lesen(roh: str) -> Entscheidung | None:
    """JSON des Modells zur Entscheidung. Alles Unbrauchbare heisst: schweigen."""
    try:
        daten = json.loads(roh)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(daten, dict):
        return None
    text = str(daten.get("text") or "").strip()
    antworten = bool(daten.get("antworten")) and bool(text)
    return Entscheidung(antworten=antworten, identitaet=str(daten.get("identitaet") or ""),
                        text=text)


class Brain:
    def __init__(self, cs: ChatterSettings, personas: Personas, grenze: int) -> None:
        self.cs = cs
        self.personas = personas
        self.system = systemprompt(personas, grenze)
        self.schema = schema(personas)
        kwargs: dict[str, Any] = {"timeout": cs.timeout_s, "max_retries": 2}
        if cs.anthropic_api_key:
            kwargs["api_key"] = cs.anthropic_api_key
        self.client = anthropic.AsyncAnthropic(**kwargs)

    async def entscheide(self, lage: str) -> Entscheidung | None:
        """`lage` ist der veraenderliche Teil: Zeit, Verlauf, Anlass.

        Jeder Fehler -- Netz, Kontingent, Ablehnung, kaputtes JSON -- endet in
        `None`, also Schweigen. Der Chatter darf nie lauter scheitern als er
        redet.
        """
        try:
            antwort = await self.client.messages.create(
                model=self.cs.model,
                max_tokens=self.cs.max_tokens,
                system=[{"type": "text", "text": self.system,
                         "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": lage}],
                output_config={
                    "effort": self.cs.effort,
                    "format": {"type": "json_schema", "schema": self.schema},
                },
            )
        except anthropic.AuthenticationError:
            log.error("chatter_api_schluessel_ungueltig")
            return None
        except anthropic.RateLimitError:
            log.warning("chatter_api_ratelimit")
            return None
        except anthropic.APIStatusError as exc:
            log.warning("chatter_api_fehler", status=exc.status_code, msg=str(exc.message)[:200])
            return None
        except anthropic.APIConnectionError as exc:
            log.warning("chatter_api_nicht_erreichbar", error=str(exc)[:200])
            return None

        u = antwort.usage
        log.info("chatter_api", stop=antwort.stop_reason, ein=u.input_tokens,
                 aus=u.output_tokens, cache=getattr(u, "cache_read_input_tokens", None))
        if antwort.stop_reason in ("refusal", "max_tokens"):
            return None
        text = next((b.text for b in antwort.content if b.type == "text"), "")
        return entscheidung_lesen(text)
