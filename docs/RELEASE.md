## ArrPorter v1.3.1

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.1/assets/arrporter-banner.png)

### Die passende NFO per CRC32 finden

Wenn srrDB für ein Release genau eine NFO mit CRC32 vorgibt, prüfen Radarr und Sonarr [alle NFOs des Imports im selben Ordner](https://github.com/Xelator23/ArrPorter/blob/v1.3.1/docs/ANLEITUNG.md#mehrere-lokale-nfos). Auch eine nummerierte Datei wie `film(1).nfo` kann die richtige sein.

- **Eine lokale Datei passt.** ArrPorter übernimmt sie unter dem Originalnamen. Ein zusätzlicher NFO-Download entfällt.
- **Keine passt.** ArrPorter lädt das Original von srrDB und prüft die CRC32 vor der Übernahme. Scheitert diese Prüfung, bleiben die lokalen NFOs erhalten.
- **Mehrere Dateien passen.** Bei identischem Inhalt genügt eine. Bei widersprüchlichen Inhalten mit gleicher CRC32 stoppt die Übergabe.

Im Livebetrieb teilen sich Bibliothek und Transit die geprüfte NFO über Hardlinks. Bei eindeutig zugeordneten Downloads von SABnzbd, NZBGet und Usenet Blackhole kann ArrPorter auch im Downloadordner die übrigen NFOs dieses Imports entfernen. Quell-Torrents bleiben unverändert. Das Update startet keine alten Aufträge neu und durchsucht keine vorhandenen Filmordner.

Die **Auftragsdetails** zeigen genauer, welche Datei fehlt oder welche Prüfsumme abweicht. Auch bei älteren Aufträgen kann die Oberfläche die Ursache aus vorhandenen Protokollen anzeigen. Private Pfade und Zugangsdaten bleiben ausgeblendet.

### Aktualisieren

Unter Unraid wählst du **Docker → Nach Updates suchen → ArrPorter → Update**. Für `config/live` stellt der Container beim Start die neuen Skripte bereit. Prüfe im Containerlog, ob die Hooks bereitstehen. Für eine feste Version verwende `ghcr.io/xelator23/arrporter:1.3.1`. Bestehende Einstellungen und Skriptpfade bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.3.1/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.1/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.1/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
