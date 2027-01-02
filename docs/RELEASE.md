## ArrPorter v1.3.7

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.7/assets/arrporter-banner.png)

### Sonarr-Staffeln nach manuellem Import

Beim ersten Import einer Folge über Usenet Blackhole erkennt ArrPorter passende Staffel- und Folgenordner auch dann, wenn der Eintrag in der Sonarr-Warteschlange fehlt. So kann es den ganzen Staffelordner rechtzeitig auf NFOs und Untertitel prüfen.

Bei älteren Aufträgen mit fehlender Hauptordnersicherung öffnest du **Aufträge → Staffel → Folgenordner prüfen**. Bestätige nur, wenn außerhalb der Folgenordner keine weiteren NFOs oder Untertitel lagen. ArrPorter prüft die einzelnen Sicherungen, die Sonarr-Historie und die aktuelle Staffel.

Erst nach erfolgreichem Test kannst du die Staffel separat an upPollo übergeben. Die Automatik verwendet diese Ausnahme nie. [Anleitung für Weboberfläche und Skripte](https://github.com/Xelator23/ArrPorter/blob/v1.3.7/docs/PACK-RECOVERY.md#gesicherte-folgenordner-verwenden)

### Aktualisieren

Unter Unraid wählst du **Docker → Nach Updates suchen → ArrPorter → Update**. Für `config/live` stellt der Container beim Start die neuen Skripte bereit. Prüfe im Containerlog, ob die Hooks bereitstehen. Für eine feste Version verwende `ghcr.io/xelator23/arrporter:1.3.7`. Bestehende Einstellungen und Skriptpfade bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.3.7/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.7/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.7/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
