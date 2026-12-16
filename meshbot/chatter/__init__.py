"""MeshChatter -- Mitreder im Kanal, getrennt vom Befehlsbot.

Der MeshBot antwortet nur auf `!`-Befehle und beginnt nie ein Gespraech. Der
Chatter ist das Gegenteil davon und laeuft deshalb als **eigener Prozess**
(`python -m meshbot.chatter`), mit eigenem Not-Aus, eigenen Bremsen und aus per
Vorgabe. Faellt er aus oder benimmt er sich daneben, bleibt der Befehlsbot
davon unberuehrt.

Aufbau:

- `config`   -- Umgebungsvariablen (`CHATTER_*`) und die Persona-Datei (TOML)
- `brain`    -- der eine Aufruf an die Claude-API: soll wer, und wenn ja, was?
- `engine`   -- Verlauf, Ausloeser, Verzoegerung, Bremsen, Versand
- `__main__` -- MQTT, Health, Signale
"""
