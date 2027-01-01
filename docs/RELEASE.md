## ArrPorter v1.2.5

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.2.5/assets/arrporter-banner.png)

### Automatisches Skript-Update für bestehende Installationen

- In v1.2.4 konnte die Oberfläche starten, während `config/live` auf der vorherigen Version blieb. Bei der Prüfung der alten Skripte wurde bereits die neue Datei `scripts/subtitle_check.py` erwartet.
- v1.2.5 prüft jede bisherige Version mit ihrer eigenen Dateiliste. Der Container schaltet beide Dienste erst nach erfolgreicher Prüfung auf die neuen Skripte um.
- Falls du die Warnung „Hook-Update übersprungen“ gesehen hast, aktualisiere direkt auf v1.2.5. Lass `config/live` und `config/versions/` unverändert. [Prüfe anschließend die Version in beiden Diensten](https://github.com/Xelator23/ArrPorter/blob/v1.2.5/docs/WEBUI.md#gemeinsame-updates).
- Ein früher abgebrochener Auftrag wird durch das Update nicht automatisch erneut gestartet.

### Aktualisieren

Mit `ghcr.io/xelator23/arrporter:latest` genügt es, das Image zu aktualisieren und den Container neu zu erstellen. Alternativ kannst du die Version mit `ghcr.io/xelator23/arrporter:1.2.5` festlegen. Bestehende Skriptpfade, Einstellungen und Statusdateien bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.2.5/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.5/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.5/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
