# MeshChatter — reference

The MeshChatter is a second service in this repository. A cast of configured figures
reads a MeshCore channel and joins the conversation. Sometimes a figure also posts
without being asked. Claude (by default `claude-haiku-5-5`) decides whether a figure
says something, which figure, and what.

It is **not** part of the command bot. The bot answers `!` commands with measured data
and never starts a conversation (`constitution.md`, rule 4). The chatter does the
opposite on purpose. That is why it runs as its own process, with its own switch, its
own emergency stop and stricter limits. It is **off by default**.

- Code: `meshbot/chatter/`
- Figures: `data/chatter.toml`
- Tests: `tests/test_chatter.py`
- Introduced in: 1.11.0

---

## Contents

1. [Architecture](#architecture)
2. [How a reaction happens](#how-a-reaction-happens)
3. [Posting unprompted](#posting-unprompted)
4. [Figures talking to each other](#figures-talking-to-each-other)
5. [The model call](#the-model-call)
6. [Safety rules](#safety-rules)
7. [Message format and length](#message-format-and-length)
8. [Identities and devices (gate, own node, USB, WiFi)](#identities-and-devices)
9. [Persona file reference](#persona-file-reference)
10. [Configuration reference](#configuration-reference)
11. [Setup and deployment](#setup-and-deployment)
12. [Operation: emergency stop, logs, health](#operation)
13. [Cost](#cost)
14. [Troubleshooting](#troubleshooting)
15. [Tests](#tests)

---

## Architecture

```
 MeshCore node ──► meshinfra bridge ──► MQTT  meshinfra/message/channel/<n>
                                              │
                         ┌────────────────────┴───────────────────┐
                         ▼                                        ▼
                   meshbot (commands)                     meshchatter (figures)
                         │                                        │  Claude API
                         ▼                                        ▼  (Haiku)
                 meshinfra/tx/chan  ◄──────────────────  meshinfra/tx/chan
                         │
                         ▼
                rate-limit gate ──► node ──► mesh
```

| Module | Job |
|---|---|
| `chatter/config.py` | `ChatterSettings` (environment, prefix `CHATTER_`), persona file loader (TOML) |
| `chatter/brain.py` | System prompt, JSON schema, the one Claude call, parsing the decision |
| `chatter/engine.py` | History, triggers, wait for quiet, delays, limits, sending, the loops |
| `chatter/__main__.py` | Wiring: MQTT, health endpoint, signals |

It reuses the bot's parts on purpose:

- `Settings` for broker, payload format, TX template and character/byte limits
- `MqttClient` with its own client ID (`meshchatter`) and admin topic
- `parse_payload` (same bridge format)
- `clamp` and `frag.bereinigen` (same length rules, same clean-up of model output)
- `TokenBucket` and `Deduplicator` from `ratelimit.py`
- `health.serve_health` on port 8080 inside its own container

---

## How a reaction happens

1. **Receive.** Every channel message is parsed. Mesh duplicates (the same packet via
   several repeaters within `DEDUP_WINDOW_S`) count once. Echoes of our own messages
   are recognised and skipped.
2. **Remember.** The message goes into the history. The history holds
   `CHATTER_HISTORIE` messages, and the model only sees ones younger than
   `CHATTER_HISTORIE_MAX_ALTER_S`.
3. **Check whether it can trigger.** A message cannot trigger a reaction if:
   - the sender is listed in `CHATTER_IGNORIEREN` (default `MeshBot`),
   - the sender is the bot's own node (`NODE_NAME`),
   - it is a `!` command (`CHATTER_BEFEHLE_IGNORIEREN=true`),
   - it comes from a figure (sender equals a figure's name, or the text starts with a
     figure's prefix).

   Messages that cannot trigger **still go into the history**, so a figure can comment
   on a weather answer from the bot.
4. **Decide whether to consider it.**
   - The message names a figure (its name, a nickname from `rufnamen`, or `@name`, as a
     whole word): it always triggers, and that figure is meant.
   - Otherwise it triggers with probability `CHATTER_ANTWORT_CHANCE`.
5. **Wait for quiet.** Nothing is decided until the channel has been quiet for
   `CHATTER_RUHE_S`. Someone writing in three short messages gets one reaction, not
   three.
6. **Check the limits** (see [Configuration](#configuration-reference)):
   - active hours,
   - hourly and daily message limits,
   - daily API-call limit,
   - minimum gap per figure.

   If any of them says no, nothing happens and no model call is made.
7. **Ask the model.** One call, see [The model call](#the-model-call).
8. **Delay.** A random wait between `CHATTER_VERZOEGERUNG_MIN_S` and `_MAX_S`, so the
   reply doesn't arrive faster than anyone could type on a handheld.
9. **Is it stale?** If a person wrote in the channel during steps 7–8, the reply is
   **dropped** (`chatter_ueberholt`). The new message has already queued its own
   decision.
10. **Send** through the gate (see [Message format](#message-format-and-length)).

Silence is the normal case. The model is told explicitly that
`antworten=false` is a good answer, and every error along the way ends in silence:
network, API, refusal, broken JSON, unknown figure.

---

## Posting unprompted

A separate loop sleeps a random time between `CHATTER_SPONTAN_MIN_S` and
`CHATTER_SPONTAN_MAX_S`, then tries a post. It only posts if all of these hold:

- `CHATTER_SPONTAN=true`
- the local time is between `CHATTER_AKTIV_VON` and `CHATTER_AKTIV_BIS`
  (`CHATTER_ZEITZONE`)
- the last human message is older than `CHATTER_SPONTAN_STILLE_S`, so it doesn't cut
  into a running conversation
- at least one figure with `spontan = true` is outside its minimum gap

The figure is chosen at random, weighted by `gewicht`. There is no typing delay here.
The model can still decline.

To test, `mosquitto_pub -t meshinfra/chatter/admin -m spontan` posts immediately. It
skips the quiet and active-hours checks, but the limits still apply.

---

## Figures talking to each other

After every message it sends, the chatter rolls `CHATTER_KETTE_CHANCE`. On a hit it
queues a **follow-up** in which a *different* figure may react. That figure is never
the one that just spoke.

`CHATTER_KETTE_MAX` caps how many chatter messages can follow each other without a
human message in between (default 2). Any human message resets the counter and drops a
queued follow-up. Without this cap, two figures would talk to each other until the
daily limit ran out.

---

## The model call

- **Model:** `CHATTER_MODEL`, default `claude-haiku-5-5`, the cheapest current Claude
  model. Two sentences of channel banter don't need more.
- **Effort:** `CHATTER_EFFORT`, default `low`. Thinking stays at the model's default
  (adaptive). Low effort keeps it short.
- **Output:** structured outputs (`output_config.format` with a JSON schema):

  ```json
  {"antworten": true, "identitaet": "Grantler", "text": "Jo eh. Na servas."}
  ```

  `identitaet` is an `enum` of the configured names, so the model cannot invent a
  figure.
- **Prompt layout:**
  - The **system prompt** never changes while the service runs: channel description,
    house rules, fixed rules, figures. It carries `cache_control`, but the prompt cache
    only kicks in above a model-specific minimum length. With a few figures it is
    usually below that, which costs nothing.
  - The **user message** holds everything that changes: local time, history with "x
    minutes ago", and the task. The task is one of:
    - *reply* (a new message),
    - *named* (a figure was addressed),
    - *follow-up* (a different figure may add something),
    - *unprompted* (this figure should start something).
- **Errors:**
  - Wrong key (`AuthenticationError`), rate limit, other API errors and connection
    problems are logged. The chatter then stays silent.
  - The SDK retries up to twice, with `CHATTER_TIMEOUT_S` per attempt.
  - `stop_reason` `refusal` or `max_tokens` also means silence.
- **Key:** `ANTHROPIC_API_KEY` (also read as `CHATTER_ANTHROPIC_API_KEY`). If it is
  empty, the SDK looks for credentials itself.

---

## Safety rules

The **fixed rules** live in `brain.py` (`GRUNDREGELN`). The persona file **cannot**
override them:

- Write as the figure, never as an assistant.
- At most the stated character count, one or two sentences, no Markdown or emoji.
- Never start with `!`. Those are commands for the bot.
- No made-up measurements (weather, levels, network status) presented as fact.
- No insults about appearance, origin, religion, gender, health or disability. No
  threats, nothing sexual, no personal data.
- No jokes about emergencies or safety information. If a message sounds like a real
  emergency, the figure stays silent.
- Never pose as a real participant of the channel.
- If there's nothing good to say, stay silent.

The code enforces some of this regardless of what the model returns:

- a leading `!` is removed, so a figure can never trigger the bot,
- the figure's own prefix is removed if the model writes it into the text,
- Markdown, control characters, backslashes and emoji are scrubbed,
- the hard character and byte limit is applied,
- the figure's name is checked against the configured list,
- `"` is replaced with `'` so the JSON template can't break.

The **house rules** (`[allgemein] regeln` in the TOML file) add to the fixed rules. Use
them to set the tone for your channel.

**Teasing within limits.** A teasing style is fine: grumpy, mocking, a bit annoying.
Aim it at topics (antennas, weather, the bot, the figure itself), not at people. The
`(KI)` marker exists for the same reason: whoever gets teased should know it's a model.

---

## Message format and length

A sent message looks like this (the node adds its own name in front):

```
AT-VL-Nötsch-ObsBot: Grantler(KI): Jo eh. Wieder so ein Spielzeugfunkerl.
└── added by the node ┘└ prefix ─────┘└ text ─────────────────────────────┘
```

- **Prefix:** `CHATTER_PRAEFIX_FORMAT` (default `{name}(KI):`). It always gets exactly
  one space after it, because `.env` drops trailing spaces. A figure can override it
  with `praefix` in the TOML file; `praefix = ""` means no prefix.
- **Length:** the same budget as the bot's answers:
  `MAX_MSG_LEN − SENDER_RESERVE` characters and `MAX_TEXT_BYTES − len(NODE_NAME + ": ")`
  bytes, minus the figure's prefix. The model is told a slightly lower number (models
  count characters badly). `clamp` then cuts hard at a word boundary with `…`, never
  inside a multibyte character.
- **Umlauts:** stay as they are unless `TRANSLITERATE=true` (same as the bot).
- **Topic and channel:**
  - topic: the figure's `topic_tx`, otherwise `TOPIC_TX`,
  - channel: the figure's `tx_channel`, otherwise `CHATTER_TX_CHANNEL`, otherwise
    `TX_CHANNEL`,
  - the payload comes from `TX_TEMPLATE`.

---

## Identities and devices

A MeshCore channel message carries the **sending node's name**. There are no
per-message sender names. There are three ways to give figures an identity.

### a) Shared gate (default)

All figures send through the existing node via `meshinfra/tx/chan`. The node's name
stays in front, and the figure's name is in the text (`Grantler(KI): …`).

- Pro: no extra hardware. The gate's rate limit applies, as constitution rule 7
  requires.
- Con: on the radio, every figure appears under the same node name.

### b) Own node per figure, via the meshinfra bridge (recommended for real identities)

Each figure gets its own companion device (for example a Heltec V3) whose node name is
the figure's name. The meshinfra bridge manages that device and offers it its own TX
topic, ideally behind a gate of its own. In `data/chatter.toml`:

```toml
[[identitaet]]
name = "Grantler"
stil = "..."
topic_tx = "meshinfra/tx/chan/grantler"   # whatever the bridge provides
tx_channel = 3                             # channel slot on THAT device
praefix = ""                               # node name is already "Grantler"
```

The chatter needs no code change for this. The work is on the meshinfra side: the
bridge has to support a second device and topic.

Loop protection is built in. When figures sit on different nodes, they hear each
other. A message whose sender equals a figure's name, or that matches something we
recently sent, never triggers a reaction.

### c) Connecting a device directly via USB or WiFi (not implemented)

MeshCore companion firmware comes in three variants. The Python library `meshcore`
(meshcore_py, which the meshinfra bridge is built on) can talk to all three:

| Connection | Firmware variant | Connection in meshcore_py |
|---|---|---|
| USB serial | Companion USB | serial port, e.g. `/dev/ttyUSB0`, 115200 baud |
| WiFi | Companion WiFi | TCP, usually port 5000 |
| Bluetooth LE | Companion BLE | BLE address |

A device runs only one variant at a time. Check the exact library calls against the
installed `meshcore` version before building on them.

**Why the chatter doesn't do this:**

- **Never connect to the existing node directly.** A companion tolerates only two TCP
  clients, which is exactly why the bot goes through MQTT. One more client can push
  the meshinfra bridge off.
- **A direct connection skips the gate.** Constitution rule 7 says delivery must go
  through the existing rate-limit gate. With a direct connection, the chatter's own
  limits would be the only protection. That needs a written exception in
  `constitution.md` first.

If it is ever built, it would be a new transport in `chatter/engine.py` (instead of
`publish`) on the chatter's **own** device. For Docker:

- USB needs the device passed into the container:

  ```yaml
  devices: ["/dev/ttyUSB0:/dev/ttyUSB0"]
  group_add: ["dialout"]
  ```

- WiFi only needs the device to be reachable on the network.

Option b) achieves the same identities without bypassing the gate.

---

## Persona file reference

The default is `data/chatter.toml`. The path is set by `CHATTER_PERSONA_FILE`. The file
is read **once at startup**, so a change needs a restart (`docker restart meshchatter`).
Because `data/` is baked into the image and deployed by `./deploy.sh`, edit it in the
repository.

```toml
[allgemein]
kanal = """Who reads along, where, which language, what else runs in the channel."""
regeln = """House rules on top of the fixed rules."""

[[identitaet]]
name = "Grantler"            # required, unique (case-insensitive)
stil = """How they write."""  # required: as concrete as possible
rufnamen = ["opa"]           # other names that count as being addressed
spontan = true               # may post unprompted (default true)
gewicht = 1.0                # relative frequency for unprompted posts
topic_tx = ""                # own TX topic (own device), empty = shared gate
tx_channel = 3               # channel slot on that device
praefix = "Opa(KI):"         # overrides CHATTER_PRAEFIX_FORMAT; "" = none
```

The service refuses to start if:

- there is no `[[identitaet]]`,
- an identity has no `name` or no `stil`,
- two names are the same.

**Writing a good `stil`:** specific beats general.

- *Bad:* "is funny".
- *Good:* "Grumpy Carinthian pensioner. Calls LoRa 'the toy radio', thinks every
  antenna is too short. Short dry sentences, likes to say 'Jo eh.'"

Give each figure a few habits and a relationship to the others ("calls him 'Grandpa
Shortwave'"). That makes conversations between them work.

---

## Configuration reference

All values are environment variables, normally in `.env`. Template: `.env.example`.

### Switches and model

| Variable | Default | Meaning |
|---|---|---|
| `COMPOSE_PROFILES` | – | must contain `chatter`, otherwise Compose won't start the container |
| `CHATTER_ENABLED` | `false` | sending on or off at startup. While off, the chatter still listens and keeps the history. `resume` on the admin topic switches it on at runtime |
| `ANTHROPIC_API_KEY` | – | Claude API key. Only in `.env`, never in the repository |
| `CHATTER_MODEL` | `claude-haiku-5-5` | model ID |
| `CHATTER_EFFORT` | `low` | `low`/`medium`/`high` – thinking depth and cost |
| `CHATTER_MAX_TOKENS` | `2000` | upper bound per call, including thinking |
| `CHATTER_TIMEOUT_S` | `30` | timeout per API attempt |

### Channel and MQTT

| Variable | Default | Meaning |
|---|---|---|
| `CHATTER_TOPIC_RX` | = `TOPIC_RX` | channel to read |
| `CHATTER_TX_CHANNEL` | = `TX_CHANNEL` | channel slot for sending |
| `CHATTER_TOPIC_ADMIN` | `meshinfra/chatter/admin` | emergency stop and test trigger |
| `CHATTER_MQTT_CLIENT_ID` | `meshchatter` | must differ from the bot's |
| `CHATTER_PERSONA_FILE` | `data/chatter.toml` | figures |

Broker, payload format, `TOPIC_TX`, `TX_TEMPLATE`, `MAX_MSG_LEN`, `SENDER_RESERVE`,
`MAX_TEXT_BYTES`, `NODE_NAME`, `TRANSLITERATE` and `DEDUP_WINDOW_S` come from the bot's
settings.

### Reacting

| Variable | Default | Meaning |
|---|---|---|
| `CHATTER_HISTORIE` | `30` | messages in the history |
| `CHATTER_HISTORIE_MAX_ALTER_S` | `7200` | older ones are not shown to the model |
| `CHATTER_ANTWORT_CHANCE` | `0.35` | probability of considering a message. Naming a figure always counts |
| `CHATTER_RUHE_S` | `20` | quiet time before a decision |
| `CHATTER_VERZOEGERUNG_MIN_S` / `_MAX_S` | `20` / `120` | random "typing" delay |
| `CHATTER_KETTE_CHANCE` | `0.4` | chance that another figure follows up |
| `CHATTER_KETTE_MAX` | `2` | max chatter messages without a human in between |
| `CHATTER_IGNORIEREN` | `MeshBot` | senders that never trigger (comma-separated). They stay in the history |
| `CHATTER_BEFEHLE_IGNORIEREN` | `true` | `!` commands never trigger |

### Posting unprompted

| Variable | Default | Meaning |
|---|---|---|
| `CHATTER_SPONTAN` | `true` | unprompted posts on or off |
| `CHATTER_SPONTAN_MIN_S` / `_MAX_S` | `10800` / `28800` | random gap (3–8 h) |
| `CHATTER_SPONTAN_STILLE_S` | `900` | channel must be quiet this long |
| `CHATTER_AKTIV_VON` / `_BIS` | `8` / `22` | active hours, local time. Also applies to reactions. Ranges past midnight (`22`/`2`) work |
| `CHATTER_ZEITZONE` | `Europe/Vienna` | falls back to the bot's `TZ_OFFSET_H` if the time-zone database is missing |

### Limits (on top of the gate)

| Variable | Default | Meaning |
|---|---|---|
| `CHATTER_STUNDENLIMIT` | `4` | messages sent per hour |
| `CHATTER_TAGESLIMIT` | `30` | messages sent per day |
| `CHATTER_API_TAGESLIMIT` | `200` | model calls per day. This is the hard cost limit |
| `CHATTER_IDENTITAET_PAUSE_S` | `300` | minimum gap per figure. A named figure answers anyway |
| `CHATTER_PRAEFIX_FORMAT` | `{name}(KI):` | marker before every text |

All limits are token buckets like the bot's. They refill gradually instead of all at
once at midnight. They are **in memory**, so a restart resets them.

---

## Setup and deployment

1. **Get an API key** in the Claude Console. Put it **only** in `.env` on the bot host.
   Never commit it and never paste it into a chat or ticket.
2. **`.env`:**

   ```bash
   COMPOSE_PROFILES=chatter
   CHATTER_ENABLED=true
   ANTHROPIC_API_KEY=sk-ant-api03-...
   ```

3. **Adjust the figures** in `data/chatter.toml`.
4. **Deploy:** `./deploy.sh`. It runs the tests, syncs `meshbot/`, `data/` and the
   Compose file, and rebuilds. The image is shared, and the `meshchatter` service runs
   `python -m meshbot.chatter`.
5. **Check:**

   ```bash
   docker logs -f meshchatter          # expect "chatter_gestartet", then "mqtt_verbunden"
   mosquitto_pub -h <broker> -t meshinfra/chatter/admin -m spontan
   ```

A cautious start: begin with `CHATTER_ENABLED=false`. The service then listens and
keeps the history. Turn sending on with `resume`, and back off with `pause`.

**Running locally without Docker:**

```bash
uv venv -p 3.12 .venv && uv pip install -p .venv/bin/python -r requirements.txt pytest
CHATTER_ENABLED=true HEALTH_PORT=18080 .venv/bin/python -m meshbot.chatter
```

The pinned pydantic version does not build on Python 3.14, so use 3.12 like the
Docker image.

---

## Operation

### Emergency stop

```bash
mosquitto_pub -h <broker> -t meshinfra/chatter/admin -m pause    # stops sending immediately
mosquitto_pub -h <broker> -t meshinfra/chatter/admin -m resume
docker stop meshchatter                                          # the hard way
```

`pause` affects only the chatter. The command bot keeps running, and the bot's
`meshinfra/bot/admin` does not affect the chatter.

### Logs (JSON, one line per event)

| Event | Meaning |
|---|---|
| `chatter_gestartet` | started: topic, model, figures, active hours |
| `chatter_anlass` | a message triggered (sender, figure addressed if any) |
| `chatter_api` | model call: `stop`, tokens `ein`/`aus`/`cache` |
| `chatter_schweigt` | the model chose silence |
| `chatter_ueberholt` | reply dropped because a person wrote in the meantime |
| `chatter_limit` / `chatter_api_tageslimit` | a limit blocked it |
| `chatter_falsche_figur` | the model named a figure that isn't allowed |
| `chatter_gesendet` | sent: figure, reason, text, length |
| `chatter_api_*` | API problems (key, rate limit, network) |
| `chatter_pausiert` / `chatter_fortgesetzt` | admin switch |

### Health

`/healthz` on port 8080 inside the container. It uses the same rules as the bot: 503
once MQTT has been unreachable for longer than `HEALTH_MQTT_GRACE_S`. A dead Claude API
does **not** make the container unhealthy, because restarting wouldn't fix it.

---

## Cost

Claude Haiku 5.5 costs $0.10 per million input tokens and $0.50 per million output
tokens (as of December 2026). One call is about 1,500–3,000 input tokens (system
prompt and history) and a few hundred output tokens. That is roughly
**$0.0003–0.0005 per call**.

`CHATTER_API_TAGESLIMIT=200` caps the worst case at around **$0.10 per day**, about
$3 per month. Normal use is much lower. Every `chatter_api` log line contains the
token counts, so the logs show actual usage.

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Container doesn't start | `COMPOSE_PROFILES=chatter` missing from `.env` |
| `chatter_gestartet` but no `mqtt_verbunden` | broker unreachable, or the ACL is missing for user/client `meshchatter` |
| Starts, but nothing ever happens | `CHATTER_ENABLED=false`, or outside the active hours, or `CHATTER_ANTWORT_CHANCE` too low. `-m spontan` tests the path |
| `chatter_anlass` appears, but no `chatter_api` | a limit is blocking it (`chatter_limit`) or the figures are on their minimum gap |
| `chatter_api_schluessel_ungueltig` | wrong or revoked key |
| Frequent `chatter_ueberholt` | busy channel; lower `CHATTER_VERZOEGERUNG_MAX_S` |
| Text appears without a space after the name | old version: update to 1.11.0, which always adds the space |
| Figures reply to each other too much | lower `CHATTER_KETTE_CHANCE`, or set `CHATTER_KETTE_MAX=1` |
| Error at startup when a variable is empty | numeric variables accept empty only where documented (`CHATTER_TX_CHANNEL`). Delete the line instead |

---

## Tests

```bash
.venv/bin/python -m pytest tests/test_chatter.py -q
```

The tests need no network and no API key. The model is replaced by a stand-in that
returns a fixed decision and records what it was asked. They cover:

- **Persona file:** the shipped file loads; missing `stil` and duplicate names are
  rejected.
- **Triggers:**
  - commands, the bot and its own node don't trigger,
  - mesh duplicates count once,
  - naming a figure beats the dice roll,
  - whole-word matching only,
  - figures on their own node don't trigger.
- **Sending:**
  - prefix and JSON payload,
  - silence when the model declines, when paused and at night,
  - **never too long** (including umlauts in bytes),
  - `!` and the figure's own prefix are removed,
  - `"` and `\` can't break the JSON,
  - unknown figure is dropped,
  - stale reply when a person writes in the meantime.
- **Limits:** hourly limit, API daily limit (no call made), minimum gap per figure
  versus being named.
- **Chains:** the follow-up comes from the other figure and ends at `CHATTER_KETTE_MAX`.
  A human resets it.
- **Unprompted:** only into a quiet channel; respects `spontan = false`.
- **Prompt:** the system prompt is constant (needed for caching); the schema only
  allows configured names; broken JSON means silence.
- **`.env.example` starts:** empty values break nothing, and the prefix space is right.
