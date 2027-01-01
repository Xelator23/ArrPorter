## ArrPorter v1.3.2

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.2/assets/arrporter-banner.png)

### Untertitel werden trotz unterschiedlicher Ordnerschreibweise erkannt

Wenn srrDB beispielsweise `SUBS/film_subs.sfv` meldete, konnte ArrPorter ein vorhandenes Untertitelpaar unter `Subs/` als fehlend einstufen. Radarr und Sonarr erkennen beim [srrDB-Abgleich](https://github.com/Xelator23/ArrPorter/blob/v1.3.2/docs/ANLEITUNG.md#lokale-untertitelprüfung) jetzt auch abweichende Schreibweisen wie `SUBS/` und `subs/`.

- **Im Radarr-Transit** liegen die Dateien unter `Subs/film.idx` und `Subs/film.sub`.
- **Im Filmordner** bleiben lose Untertitel neben MKV und NFO. Bestehende Unterordner aus dem Download bleiben erhalten.
- **Bei der Prüfung** gelten alle verfügbaren CRC32-Werte weiterhin. Nennt srrDB nur das Archiv, prüft ArrPorter das IDX/SUB-Paar lokal. Bei fehlenden Partnerdateien oder mehrdeutigen Ordnern stoppt die Übergabe.

Das Update ändert keine bestehenden Medien und wiederholt fehlgeschlagene Aufträge nicht automatisch.

### Aktualisieren

Unter Unraid wählst du **Docker → Nach Updates suchen → ArrPorter → Update**. Für `config/live` stellt der Container beim Start die neuen Skripte bereit. Prüfe im Containerlog, ob die Hooks bereitstehen. Für eine feste Version verwende `ghcr.io/xelator23/arrporter:1.3.2`. Bestehende Einstellungen und Skriptpfade bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.3.2/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.2/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.2/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
