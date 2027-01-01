## ArrPorter v1.2.4

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.2.4/assets/arrporter-banner.png)

### Untertitel prüfen, wenn srrDB nur das Archiv kennt

- Radarr und Sonarr prüfen Untertitel [lokal](https://github.com/Xelator23/ArrPorter/blob/v1.2.4/docs/ANLEITUNG.md#lokale-untertitelprüfung), wenn srrDB nur das Archiv aufführt oder die Prüfsumme für eine Spur fehlt. Bei VobSub muss jeder IDX-Verweis auf ein passendes SUB-Paket zeigen.
- Bei Erfolg geht die Prüfung mit einer Warnung weiter. Fehlende Untertitel, defekte Paare und abweichende Untertitel-CRC32 stoppen die Übergabe.
- Die CRC32-Prüfung für Video und NFO bleibt unverändert. Die Oberfläche zeigt die Warnung im Protokoll an. Es ist keine neue Konfiguration erforderlich.
- Ein früher abgebrochener Auftrag wird durch das Update nicht automatisch erneut gestartet.

### Aktualisieren

Mit `ghcr.io/xelator23/arrporter:latest` genügt es, das Image zu aktualisieren und den Container neu zu erstellen. Alternativ kannst du die Version mit `ghcr.io/xelator23/arrporter:1.2.4` festlegen. Bestehende Skriptpfade, Einstellungen und Statusdateien bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.2.4/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.4/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.4/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
