## ArrPorter v1.3.3

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.3/assets/arrporter-banner.png)

### srrDB-Schreibweise im Transit

Wenn srrDB bei der Release-Abfrage von `German` auf `GERMAN` weiterleitet, konnte ArrPorter bisher mit HTTP 302 abbrechen. Radarr und Sonarr akzeptieren jetzt eine solche Weiterleitung innerhalb der srrDB-API, wenn nur die Groß- und Kleinschreibung abweicht und der Zieleintrag den Namen bestätigt.

Nach dem [srrDB-Abgleich](https://github.com/Xelator23/ArrPorter/blob/v1.3.3/docs/ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe) verwenden Transit, upPollo und Cleanup denselben bestätigten Ordnernamen. Die Dateinamen im Ordner werden separat geprüft. CRC32-Prüfungen und der Schutz vor belegten Zielen bleiben aktiv.

### Staffelpack oder Einzelfolge

Bei Sonarr stehen jetzt Angaben wie **Staffel 3 Pack**, **Staffel 3 Folge 11** und **Staffel 3 Folgen 11–12** direkt unter dem Serientitel. Sie erscheinen auch in den Auftragsdetails und lassen sich durchsuchen. Bei älteren oder übersprungenen Aufträgen nutzt ArrPorter die gespeicherten Meldungen. Ist nur die Staffel bekannt, bleibt es bei der Staffelnummer.

Das Update ändert keine bestehenden Medien und wiederholt fehlgeschlagene Aufträge nicht automatisch.

### Aktualisieren

Unter Unraid wählst du **Docker → Nach Updates suchen → ArrPorter → Update**. Für `config/live` stellt der Container beim Start die neuen Skripte bereit. Prüfe im Containerlog, ob die Hooks bereitstehen. Für eine feste Version verwende `ghcr.io/xelator23/arrporter:1.3.3`. Bestehende Einstellungen und Skriptpfade bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.3.3/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.3/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.3/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
