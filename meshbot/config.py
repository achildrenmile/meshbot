"""Configuration. Everything via environment variables, nothing compiled in.

MQTT topics and the message format are configurable on purpose: the bridge into
the mesh dictates the format, not this service.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Broker ---
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_user: str = ""
    mqtt_pass: str = ""
    mqtt_tls: bool = False
    mqtt_client_id: str = "meshbot"

    # --- Topics. Defaults match the meshinfra stack. ---
    topic_rx: str = "meshinfra/message/channel/3"
    topic_tx: str = "meshinfra/tx/chan"
    topic_admin: str = "meshinfra/bot/admin"
    # The gate publishes its quota state retained, so subscribing delivers the
    # last value immediately, without asking.
    topic_quota: str = "meshinfra/gate/quota"

    # --- Payload format ---
    payload_format: str = "json"          # json | text
    json_path_text: str = "text"
    json_path_sender: str = "sender"
    json_path_channel: str = "channel_idx"
    tx_template: str = '{{"channel": {channel}, "message": "{text}"}}'
    tx_channel: int = 3

    # --- Direktnachrichten ---
    # Eine Kanalantwort flutet: jeder der 35 Kaerntner Repeater sendet sie einmal
    # aus. Eine Direktnachricht ueber einen bekannten Pfad belastet nur die
    # Repeater dieser Kette. Der Bot antwortet auf dem Weg, auf dem gefragt wurde
    # -- der Kanal bleibt, weil dort alle mitlesen und eine Antwort auf
    # "!wx villach" fuenf Leuten gleichzeitig nuetzt.
    #
    # Beginnen kann der Bot eine DM nicht: eine Kanalnachricht traegt keine
    # Absenderkennung, nur einen Namen im Text. Adressieren laesst sich nur, wer
    # selbst zuerst direkt geschrieben hat.
    dm_enabled: bool = False
    topic_rx_direct: str = "meshinfra/message/direct/+"
    topic_tx_direct: str = "meshinfra/tx/direct"
    tx_template_direct: str = '{{"destination": "{ziel}", "message": "{text}"}}'
    # 6 Bytes als 12 Hex-Zeichen, genau das Format, das send_msg als Ziel will.
    json_path_direkt: str = "payload.pubkey_prefix"

    # --- Operation ---
    bot_enabled: bool = True
    bot_name: str = "MeshBot"
    channel_filter: str = ""              # empty = no filter
    max_msg_len: int = 140
    hard_msg_len: int = 150
    # The node prefixes the message with its own name ("AT-VI-KFHQ: "). Those
    # characters count towards the firmware limit, but the bot never sees them.
    # Without a reserve the node rejects the finished message (error_code 2) and
    # the answer vanishes without a trace. Sender names on the network run to 21
    # characters.
    sender_reserve: int = 24
    # MeshCore firmware, MAX_TEXT_LEN: the channel text -- "<node name>: <text>" --
    # may be 160 **bytes** (checked against upstream MeshCore main; the node
    # firmware actually flashed is not verified from here). `sendGroupMessage`
    # builds the prefix itself and cuts the rest byte-wise, so a long answer
    # does not fail, it loses its end. That is exactly the "punchline missing"
    # case.
    max_text_bytes: int = 160
    node_name: str = "AT-VL-Nötsch-ObsBot"
    # Umlauts may go on the air. The displays on the network handle them, and
    # "Nötsch" is the name of the place -- "Noetsch" was a stopgap from the time
    # when that was not settled.
    #
    # What it costs: in UTF-8 an umlaut is two bytes, an ASCII character one.
    # The usable limit counts characters, the air counts bytes -- an answer with
    # three umlauts is three bytes longer than the character count suggests. At
    # the measured threshold (up to 59 characters 92 % arrive, from 60 only
    # 47 %) that is worth knowing, but no reason to mangle place names.
    #
    # SOTA association codes are untouched by this: "OE" is a code, not a
    # mistreated "Ö", and is never translated back.
    transliterate: bool = False
    default_location: str = "villach"
    sota_default_assoc: str = "OE/KT"

    # --- Airtime brakes ---
    # Operation showed that 6 answers per 10 minutes is too tight: querying
    # three places in a row runs into silence. Doubled, no more than that — the
    # meshinfra gate's hourly limit stays the hard ceiling above it.
    global_limit: int = 12                # answers
    global_window_s: int = 600            # per 10 minutes
    sender_limit: int = 4                 # commands
    sender_window_s: int = 300            # per 5 minutes
    dedup_window_s: int = 60

    # --- Outside world ---
    http_timeout_s: float = 5.0
    http_retries: int = 1
    # GeoSphere TAWES regularly needs 6-10 s; the 5 s default turned that into
    # "Quelle nicht erreichbar" although the source was merely slow.
    wx_timeout_s: float = 15.0
    cache_ttl_wx_s: int = 600
    cache_ttl_warn_s: int = 300
    cache_ttl_sota_s: int = 86400
    cache_ttl_relais_s: int = 86400
    cache_ttl_spot_s: int = 120
    cache_ttl_lawine_s: int = 3600
    cache_ttl_strahlung_s: int = 900
    cache_ttl_forecast_s: int = 1800
    cache_ttl_netz_s: int = 600
    cache_ttl_dx_s: int = 900
    cache_ttl_tle_s: int = 21600           # TLEs age slowly, 6h is enough
    cache_ttl_gelaende_s: int = 604800     # mountains do not move
    cache_ttl_geo_s: int = 604800          # neither do places
    cache_ttl_az_s: int = 2592000          # SOTLAS zone polygons, 30 days

    geosphere_tawes_url: str = (
        "https://dataset.api.hub.geosphere.at/v1/station/current/tawes-v1-10min"
    )
    warn_url: str = "https://warnungen.zamg.at/wsapp/api/getWarningsForCoords"
    sota_url: str = "https://api2.sota.org.uk/api/summits"
    sota_spots_url: str = "https://api2.sota.org.uk/api/spots"
    lawine_region: str = "AT-02"
    strahlung_url: str = "https://mb.strahlenschutz.gv.at/api/current"
    forecast_url: str = "https://dataset.api.hub.geosphere.at/v1/timeseries/forecast/nwp-v1-1h-2500m"
    map_url: str = "https://map.carinthiamesh.com"
    topo_url: str = "https://api.opentopodata.org/v1/eudem25m"
    # Summit weather: model values for mountains where no station stands and
    # where GeoSphere ends anyway -- that is, outside Austria.
    berg_url: str = "https://api.open-meteo.com/v1/forecast"
    # Place lookup for everything outside the 34 Carinthian stations. Same
    # source as the summit weather, so an outage takes out one and not two.
    geocode_url: str = "https://geocoding-api.open-meteo.com/v1/search"
    hamqsl_url: str = "https://www.hamqsl.com/solarxml.php"
    tle_url: str = "https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=TLE"

    # Profile resolution for !sicht. 85 points fit into one request of the free
    # elevation API (limit 100) and give roughly 235 m of step size over 20 km
    # -- fine enough not to miss a ridge.
    sicht_punkte: int = 85
    sicht_mast_m: float = 3.0
    tz_offset_h: int = 2
    meldungen_datei: Path = Field(default=Path("/data/meldungen.jsonl"))
    topic_meldung: str = "meshinfra/bot/meldung"

    # --- !frag: language model, via the LiteLLM gateway ---
    # Off by default. The first deployment must be able to change nothing, so
    # that a failure afterwards can only come from the switch being flipped.
    frag_enabled: bool = False
    # Since the ai-gateway block (docs/llm-gateway.md in dcsetup): no more
    # direct, unauthenticated Ollama access. This is now an OpenAI-compatible
    # `/v1/chat/completions` endpoint behind LiteLLM, reached by its short
    # in-cluster Service name (litellm.ai-gateway) -- never the full
    # `.svc.cluster.local` form, see the DNS pitfall documented in
    # docs/internal-dns.md: with ndots:5 in this cluster, the full form gets
    # silently resolved against the wrong (external) domain instead of the
    # cluster-internal one.
    ollama_url: str = "http://litellm.ai-gateway:4000/v1/chat/completions"
    # Virtual key scoped to exactly one alias (chat-small) on the gateway --
    # this process has no business reaching any other model.
    litellm_api_key: str = ""
    # Measured on rag-node-01 against the production system prompt, five
    # questions each: gemma3:4b kept to the character budget five times out of
    # five at ~4 s per answer, and deflected both fact questions to the
    # measured commands instead of inventing a number. gemma2:2b managed three
    # of five, llama3.2:3b one of three, llama3.1:8b ran at half the speed and
    # still invented, and gpt-oss:20b is killed by the OOM killer there.
    #
    # qwen3:4b is unusable and worth naming: it ignores `think: false` and
    # writes its reasoning into the answer as plain prose ("Okay, I need to
    # answer the question..."), 320+ characters every time. There are no
    # <think> tags, so DENKBLOCK in the handler cannot strip it either.
    # Independently re-confirmed 2026-09-27 against the gateway with a fresh
    # 8-question comparison run and a purpose-built `/no_think` Modelfile --
    # neither changed the outcome (docs/llm-gateway.md in dcsetup).
    #
    # "chat-small" is the gateway alias for gemma3:4b, not the raw Ollama
    # model name -- the gateway resolves aliases, not model names.
    frag_model: str = "chat-small"
    # Its own timeout: http_timeout_s (5s) is sized for web APIs, and CPU
    # inference of eighty tokens takes longer than that.
    frag_timeout_s: float = 20.0
    # Cost ceiling in both senses -- length of the answer and seconds of CPU.
    frag_num_predict: int = 80
    frag_frage_max: int = 160
    # Brakes of its own, on top of the ones every command passes. An AI answer
    # costs a multiple of a weather lookup, so it gets a stricter allowance.
    frag_tageslimit: int = 100
    frag_sender_limit: int = 2
    frag_sender_window_s: int = 900
    cache_ttl_frag_s: int = 3600
    # How often to ask the inference host whether it is alive. Without this a
    # dead Ollama is invisible: !frag simply stays silent, and silence looks
    # exactly like "nobody asked". Five minutes is often enough to notice and
    # rare enough to cost nothing -- the probe loads no model.
    frag_probe_s: float = 300.0
    # Marks the answer as coming from a model rather than from a measurement.
    # Four characters off the budget, deliberately spent.
    frag_praefix: str = "KI:"
    # Werkzeuge: das Modell ruft die Messbefehle des Bots selbst auf
    # (handlers/frag_tools.py). Aus, solange das Modell dahinter keine Werkzeuge
    # kann; das lokale Fallback-Modell ignoriert sie und antwortet wie bisher.
    frag_werkzeuge: bool = False
    wissen_file: Path = Field(default=DATA_DIR / "wissen.json")
    # SearXNG fuer das !frag-Werkzeug `suche`; leer = aus.
    search_url: str = ""

    # --- Wikipedia als Rueckfall, wenn das Modell passt ---
    # Greift nur, wenn die Modellantwort selbst "weiss ich nicht" sagt. Der
    # Artikeltext wird **nicht** zusammengefasst, sondern nach dem ersten Satz
    # abgeschnitten: eine Zusammenfassung durch dasselbe 4B-Modell braechte das
    # Raten zurueck, nur mit einer Quelle daneben, die es glaubwuerdig aussehen
    # laesst.
    frag_wikipedia: bool = True
    wikipedia_such_url: str = "https://de.wikipedia.org/w/api.php"
    wikipedia_auszug_url: str = "https://de.wikipedia.org/api/rest_v1/page/summary/{titel}"
    wikipedia_timeout_s: float = 8.0
    # Eigenes Praefix, weil es eine andere Quelle ist. "KI:" waere hier gelogen:
    # das hat niemand geraten, das steht so in einem Artikel.
    frag_wp_praefix: str = "WP:"

    health_port: int = 8080
    # How long the MQTT connection may be gone before the health check reports
    # unhealthy. A reconnect takes seconds; two minutes distinguishes that from
    # a broker that is actually down. Docker adds its own margin on top
    # (interval 60s, retries 3).
    health_mqtt_grace_s: float = 120.0
    log_level: str = "INFO"

    stations_file: Path = Field(default=DATA_DIR / "stations_ktn.json")
    relais_file: Path = Field(default=DATA_DIR / "relais_oe.json")
    summits_file: Path = Field(default=DATA_DIR / "sota_summits.json")
    events_file: Path = Field(default=DATA_DIR / "events.json")


    @property
    def nutzlimit(self) -> int:
        """Characters left to the bot for its own text."""
        return self.max_msg_len - self.sender_reserve

    @property
    def nutzlimit_bytes(self) -> int:
        """Bytes left to the bot's own text after the node's "<name>: " prefix."""
        return self.max_text_bytes - len(f"{self.node_name}: ".encode("utf-8"))


def load_settings() -> Settings:
    return Settings()
