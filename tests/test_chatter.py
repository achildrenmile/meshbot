"""MeshChatter: wann er redet, wann er schweigt, und dass er nie zu lang wird.

Ohne Netz und ohne API-Schluessel: das Modell ist ein Stellvertreter, der
eine vorgegebene Entscheidung liefert und mitschreibt, was er gefragt wurde.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from meshbot.chatter import brain as b  # noqa: E402
from meshbot.chatter.config import ChatterSettings, Identitaet, Personas, lade_personas  # noqa: E402
from meshbot.chatter.engine import Anlass, Chatter  # noqa: E402
from meshbot.config import DATA_DIR, Settings  # noqa: E402
from meshbot.formatting import utf8_len  # noqa: E402

# Mittag Ortszeit, damit die aktiven Stunden greifen.
MITTAG = 1_765_000_000.0 - (1_765_000_000 % 86400) + 11 * 3600


def run(coro):
    return asyncio.run(coro)


class Uhr:
    def __init__(self, t: float = MITTAG) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class Modell:
    """Stellvertreter fuer Brain."""

    def __init__(self, antworten=True, figur="Grantler", text="Jo eh. Na servas.") -> None:
        self.e = b.Entscheidung(antworten, figur, text)
        self.lagen: list[str] = []

    async def entscheide(self, lage: str):
        self.lagen.append(lage)
        return self.e


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, payload_format="json", json_path_text="payload.text",
                    json_path_sender="payload.sender", json_path_channel="payload.channel_idx")


@pytest.fixture
def cs() -> ChatterSettings:
    return ChatterSettings(_env_file=None, enabled=True, verzoegerung_min_s=0,
                           verzoegerung_max_s=0, ruhe_s=0, antwort_chance=1.0,
                           kette_chance=0.0, zeitzone="UTC", aktiv_von=8, aktiv_bis=22)


@pytest.fixture
def personas() -> Personas:
    return Personas(kanal="Testkanal", regeln="", identitaeten=[
        Identitaet(name="Grantler", stil="grantig", rufnamen=["opa"]),
        Identitaet(name="Bastlerin", stil="begeistert"),
    ])


def bauen(settings, cs, personas, modell=None, uhr=None):
    raus: list[tuple[str, str]] = []
    c = Chatter(settings, cs, personas, modell or Modell(), lambda t, p: raus.append((t, p)),
                rng=random.Random(1), uhr=uhr or Uhr())
    return c, raus


def kanal(text: str, sender: str = "") -> bytes:
    return json.dumps({"payload": {"text": text, "sender": sender, "channel_idx": 3}}).encode()


# --- Persona-Datei ------------------------------------------------------------


def test_mitgelieferte_personas_laden():
    p = lade_personas(DATA_DIR / "chatter.toml")
    assert len(p.identitaeten) >= 2
    assert all(i.stil for i in p.identitaeten)


def test_persona_ohne_stil_wird_abgelehnt(tmp_path: Path):
    f = tmp_path / "p.toml"
    f.write_text('[[identitaet]]\nname = "X"\n')
    with pytest.raises(ValueError):
        lade_personas(f)


def test_doppelte_namen_werden_abgelehnt(tmp_path: Path):
    f = tmp_path / "p.toml"
    f.write_text('[[identitaet]]\nname="A"\nstil="x"\n[[identitaet]]\nname="a"\nstil="y"\n')
    with pytest.raises(ValueError):
        lade_personas(f)


# --- Ausloeser ------------------------------------------------------------------


def test_menschliche_nachricht_loest_aus(settings, cs, personas):
    c, _ = bauen(settings, cs, personas)
    c.eingang(kanal("OE8ABC: wieder kein Empfang am Dobratsch"))
    assert c._anlass is not None and c._anlass.modus == "antwort"
    assert c.verlauf[-1].absender == "OE8ABC"


def test_befehle_und_bot_loesen_nicht_aus_bleiben_aber_im_verlauf(settings, cs, personas):
    c, _ = bauen(settings, cs, personas)
    c.eingang(kanal("OE8ABC: !wx villach"))
    c.eingang(kanal("MeshBot: Villach 3 Grad"))
    assert c._anlass is None
    assert len(c.verlauf) == 2


def test_eigener_node_loest_nicht_aus(settings, cs, personas):
    c, _ = bauen(settings, cs, personas)
    c.eingang(kanal(f"{settings.node_name}: MeshBot OK"))
    assert c._anlass is None


def test_ohne_glueck_kein_anlass(settings, cs, personas):
    c, _ = bauen(settings, cs.model_copy(update={"antwort_chance": 0.0}), personas)
    c.eingang(kanal("OE8ABC: hallo"))
    assert c._anlass is None


def test_namensnennung_schlaegt_den_wurf(settings, cs, personas):
    c, _ = bauen(settings, cs.model_copy(update={"antwort_chance": 0.0}), personas)
    c.eingang(kanal("OE8ABC: was meint der Opa dazu?"))
    assert c._anlass.figur.name == "Grantler"


def test_name_als_wortteil_zaehlt_nicht(settings, cs, personas):
    c, _ = bauen(settings, cs, personas)
    assert c.angesprochen("Opapa war da") is None
    assert c.angesprochen("@grantler na?").name == "Grantler"


def test_duplikat_ueber_zwei_repeater_zaehlt_einmal(settings, cs, personas):
    c, _ = bauen(settings, cs, personas)
    c.eingang(kanal("OE8ABC: servus"))
    c.eingang(kanal("OE8ABC: servus"))
    assert len(c.verlauf) == 1


def test_figur_auf_eigenem_node_loest_nicht_aus(settings, cs, personas):
    c, _ = bauen(settings, cs, personas)
    c.eingang(kanal("Bastlerin: noch ein Repeater!"))
    assert c._anlass is None


# --- Entscheiden und senden -----------------------------------------------------


def test_sendet_mit_praefix_ueber_das_gate(settings, cs, personas):
    c, raus = bauen(settings, cs, personas)
    c.eingang(kanal("OE8ABC: hallo"))
    text = run(c.entscheide_und_sende(c._anlass))
    assert text == "Grantler(KI): Jo eh. Na servas."
    topic, payload = raus[0]
    assert topic == settings.topic_tx
    assert json.loads(payload) == {"channel": settings.tx_channel, "message": text}
    assert c.verlauf[-1].eigen == "Grantler"


def test_schweigen_heisst_nichts_senden(settings, cs, personas):
    c, raus = bauen(settings, cs, personas, Modell(antworten=False, text=""))
    assert run(c.entscheide_und_sende(Anlass("antwort"))) is None
    assert raus == []


def test_pause_und_nachtruhe(settings, cs, personas):
    c, raus = bauen(settings, cs, personas)
    c.enabled = False
    assert run(c.entscheide_und_sende(Anlass("antwort"))) is None
    nacht = Uhr(MITTAG + 12 * 3600)                     # 23 Uhr UTC
    c2, _ = bauen(settings, cs, personas, uhr=nacht)
    assert run(c2.entscheide_und_sende(Anlass("antwort"))) is None
    assert raus == []


def test_nie_zu_lang_auch_mit_umlauten(settings, cs, personas):
    lang = "Ölkännchen über Übermorgen äöü " * 20
    c, _ = bauen(settings, cs, personas, Modell(text=lang))
    text = run(c.entscheide_und_sende(Anlass("antwort")))
    assert len(text) <= settings.nutzlimit
    assert utf8_len(text) <= settings.nutzlimit_bytes


def test_befehl_und_praefix_aus_dem_modell_werden_entfernt(settings, cs, personas):
    c, _ = bauen(settings, cs, personas, Modell(text="Grantler(KI): !wx ist eh kaputt"))
    text = run(c.entscheide_und_sende(Anlass("antwort")))
    assert text == "Grantler(KI): wx ist eh kaputt"


def test_anfuehrungszeichen_brechen_das_json_nicht(settings, cs, personas):
    c, raus = bauen(settings, cs, personas, Modell(text='Das "Funkerl" halt\\'))
    run(c.entscheide_und_sende(Anlass("antwort")))
    json.loads(raus[0][1])


def test_unbekannte_figur_wird_verworfen(settings, cs, personas):
    c, raus = bauen(settings, cs, personas, Modell(figur="Hacker"))
    assert run(c.entscheide_und_sende(Anlass("antwort"))) is None
    assert raus == []


def test_ueberholt_wenn_inzwischen_ein_mensch_schreibt(settings, cs, personas):
    class Langsam(Modell):
        async def entscheide(self, lage):
            c.eingang(kanal("OE8XYZ: ich war schneller"))
            return self.e

    c, raus = bauen(settings, cs, personas, Langsam())
    assert run(c.entscheide_und_sende(Anlass("antwort"))) is None
    assert raus == []


def test_stundenlimit(settings, cs, personas):
    c, raus = bauen(settings, cs.model_copy(update={"stundenlimit": 2,
                                                    "identitaet_pause_s": 0}), personas)
    for _ in range(5):
        run(c.entscheide_und_sende(Anlass("antwort")))
    assert len(raus) == 2


def test_api_tageslimit_spart_den_aufruf(settings, cs, personas):
    m = Modell()
    c, _ = bauen(settings, cs.model_copy(update={"api_tageslimit": 1,
                                                "identitaet_pause_s": 0}), personas, m)
    run(c.entscheide_und_sende(Anlass("antwort")))
    run(c.entscheide_und_sende(Anlass("antwort")))
    assert len(m.lagen) == 1


def test_figur_pause_gilt_ausser_beim_namen(settings, cs, personas):
    c, raus = bauen(settings, cs, personas)
    run(c.entscheide_und_sende(Anlass("antwort")))
    # Grantler hat Pause; ohne Anrede darf nur die Bastlerin -- das Modell
    # waehlt aber den Grantler, also Stille.
    assert run(c.entscheide_und_sende(Anlass("antwort"))) is None
    # Beim Namen gerufen antwortet er trotzdem.
    assert run(c.entscheide_und_sende(Anlass("antwort", personas.identitaeten[0])))
    assert len(raus) == 2


# --- Ketten zwischen Figuren --------------------------------------------------------


def test_folge_kommt_von_der_anderen_figur_und_endet(settings, cs, personas):
    m = Modell(figur="Bastlerin", text="Opa Kurzwelle, noch ein Repeater!")
    c, raus = bauen(settings, cs.model_copy(update={"kette_chance": 1.0, "kette_max": 2}),
                    personas, m)
    erst = run(c.entscheide_und_sende(Anlass("antwort")))
    assert erst and c._anlass.modus == "folge" and c._anlass.figur.name == "Bastlerin"
    # Die Folge darf die Bastlerin nicht nochmal sprechen lassen.
    assert run(c.entscheide_und_sende(c._anlass)) is None
    m.e = b.Entscheidung(True, "Grantler", "Jo eh.")
    assert run(c.entscheide_und_sende(Anlass("folge", personas.identitaeten[1])))
    # kette_max erreicht: Schluss, bis wieder ein Mensch schreibt.
    assert run(c.entscheide_und_sende(Anlass("folge", personas.identitaeten[0]))) is None
    c.eingang(kanal("OE8ABC: und?"))
    assert c.kette == 0


# --- Spontan --------------------------------------------------------------------


def test_spontan_nur_in_ruhigem_kanal(settings, cs, personas):
    uhr = Uhr()
    m = Modell()
    c, raus = bauen(settings, cs, personas, m, uhr)
    c.eingang(kanal("OE8ABC: servus"))
    assert run(c.spontan_jetzt()) is None
    uhr.t += cs.spontan_stille_s + 1
    assert run(c.spontan_jetzt())
    assert "von sich aus" in m.lagen[-1]


def test_spontan_respektiert_figur_ohne_spontan(settings, cs, personas):
    personas.identitaeten[0].spontan = False
    c, _ = bauen(settings, cs, personas)
    for _ in range(10):
        assert c.waehle_spontan().name == "Bastlerin"


def test_admin_pause(settings, cs, personas):
    c, _ = bauen(settings, cs, personas)
    c.admin(b"pause")
    assert not c.enabled
    c.admin(b"resume")
    assert c.enabled


# --- Prompt und Schema ------------------------------------------------------------


def test_lage_enthaelt_verlauf_und_auftrag(settings, cs, personas):
    c, _ = bauen(settings, cs, personas)
    c.eingang(kanal("OE8ABC: Antenne ist umgefallen"))
    lage = c.lage(c._anlass, personas.identitaeten)
    assert "OE8ABC: Antenne ist umgefallen" in lage
    assert "Auftrag:" in lage


def test_systemprompt_ist_fest(personas):
    """Kein Zeitstempel im Systemprompt -- sonst greift der Cache nie."""
    a = b.systemprompt(personas, 90)
    assert a == b.systemprompt(personas, 90)
    assert "Grantler" in a and "90 Zeichen" in a


def test_schema_beschraenkt_auf_bekannte_figuren(personas):
    s = b.schema(personas)
    assert s["properties"]["identitaet"]["enum"] == ["Grantler", "Bastlerin"]
    assert s["additionalProperties"] is False


@pytest.mark.parametrize("roh", ["", "kein json", "[]", '{"antworten": true, "text": ""}'])
def test_kaputte_entscheidung_heisst_schweigen(roh):
    e = b.entscheidung_lesen(roh)
    assert e is None or not e.antworten


def test_env_example_startet(tmp_path: Path):
    """Leere Werte wie `CHATTER_TX_CHANNEL=` duerfen den Start nicht verhindern."""
    root = Path(__file__).resolve().parent.parent
    cs = ChatterSettings(_env_file=root / ".env.example")
    assert cs.tx_channel is None and not cs.enabled
    fig = lade_personas(cs.persona_file).identitaeten[0]
    assert fig.praefix_fuer(cs.praefix_format) == f"{fig.name}(KI): "
