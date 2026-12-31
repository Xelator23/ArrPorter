## ArrPorter v1.2.2

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.2.2/assets/arrporter-banner.png)

### Automatische Aktualisierung der Übersicht

- Die [Übersicht](https://github.com/Xelator23/ArrPorter/blob/v1.2.2/docs/WEBUI.md#automatische-aktualisierung) prüft alle drei Sekunden, ob sich etwas geändert hat. Neue Aufträge aus Radarr und Sonarr, Fehler und Cleanup-Ergebnisse erscheinen automatisch.
- Die Transitsumme wird zusammen mit **Letzte Aufträge** aktualisiert. Der gewählte Quellenfilter bleibt erhalten.
- Bei einem Verbindungsfehler bleibt der letzte Stand sichtbar. In ausgeblendeten Tabs pausiert die Prüfung. Beim Zurückkehren lädt die Übersicht den aktuellen Stand.
- Lade die Browserseite nach dem Update einmal neu. Weitere Einstellungen sind nicht erforderlich.

### Aktualisieren

Mit `ghcr.io/xelator23/arrporter:latest` genügt es, das Image zu aktualisieren und den Container neu zu erstellen. Alternativ kannst du die Version mit `ghcr.io/xelator23/arrporter:1.2.2` festlegen. Bestehende Skriptpfade, Einstellungen und Statusdateien bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.2.2/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.2/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.2/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
