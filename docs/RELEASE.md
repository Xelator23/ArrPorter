## ArrPorter v1.2.1

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.2.1/assets/arrporter-banner.png)

### Transit und Quellen

- **Im Transit** zeigt nur die vorhandenen Dateien der geladenen Aufträge. Ein mehrfach verwendeter Pfad zählt einmal. Alte Übergabemeldungen bleiben im Verlauf und lösen keinen erneuten Upload aus.
- **Kein Transit** zeigt fehlende Dateien an. **Nicht prüfbar** weist auf unklare Pfade, fehlende Leserechte oder ein erreichtes Prüflimit hin. Die [Statusübersicht](https://github.com/Xelator23/ArrPorter/blob/v1.2.1/docs/WEBUI.md#transitbestand) erklärt die Unterschiede.
- Unter **Quellen** siehst du die nicht zugeordneten Aufträge je Dienst. Für ältere Aufträge ohne Namen kannst du direkt eine Regel zum erkannten Client-Typ anlegen.
- Das P2-Logo erscheint ohne dunkle Fläche in der [Seitenleiste](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.2.1/assets/dashboard.png).

### Aktualisieren

Mit `ghcr.io/xelator23/arrporter:latest` genügt es, das Image zu aktualisieren und den Container neu zu erstellen. Alternativ kannst du die Version mit `ghcr.io/xelator23/arrporter:1.2.1` festlegen. Bestehende Skriptpfade, Einstellungen und Statusdateien bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.2.1/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.1/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.1/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
