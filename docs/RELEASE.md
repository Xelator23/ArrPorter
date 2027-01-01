## ArrPorter v1.3.0

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.0/assets/arrporter-banner.png)

### Mehrere Instanzen, Einrichtung im Browser und Bibliothekscover

- Über **Einstellungen → Instanzen** kannst du zum Beispiel Radarr 4K und Sonarr Anime hinzufügen. Jede Instanz erhält eigene Filter, einen Transitordner und einen kopierbaren Skriptpfad. [Einrichtung mit und ohne UI](https://github.com/Xelator23/ArrPorter/blob/v1.3.0/docs/INSTANZEN.md).
- Du kannst Adressen, Zugangsdaten und Pfade im Browser eintragen. Prüfe jede Verbindung vor dem ersten Import. Beim Wechsel der Serveradresse musst du hinterlegte Zugangsdaten erneut eingeben.
- Die Übersicht zeigt Bibliothekstitel und lokale Cover. Unter **Einstellungen → Allgemein** wählst du die Titelsprache.
- xREL und srrDB bleiben standardmäßig aktiv. Nur bei ausgeschaltetem srrDB-Abgleich entfallen die externe CRC32-Prüfung und das Nachladen von NFOs.

### Aktualisieren

Mit `ghcr.io/xelator23/arrporter:latest` genügt es, das Image zu aktualisieren und den Container neu zu erstellen. Alternativ kannst du die Version mit `ghcr.io/xelator23/arrporter:1.3.0` festlegen. Bestehende Skriptpfade, Einstellungen und Statusdateien bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.3.0/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.0/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.0/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
