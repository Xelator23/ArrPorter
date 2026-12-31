## ArrPorter v1.2.3

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.2.3/assets/arrporter-banner.png)

### Filmtitel und Fehlergründe in der Auftragsliste

- Neue Radarr-Importe zeigen Titel und Jahr auch dann, wenn die Filterprüfung die Übergabe früh stoppt.
- Bei einem ausgeschlossenen Quelltracker steht **Übersprungen** in der Liste. Die Sperre bleibt aktiv. ArrPorter startet keinen erneuten Upload.
- Die [Auftragsdetails](https://github.com/Xelator23/ArrPorter/blob/v1.2.3/docs/WEBUI.md#filmtitel-und-fehlergründe) erklären den Grund. Bei xREL- oder srrDB-Fehlern bleibt die Ursache auch nach einer allgemeinen Abbruchmeldung sichtbar.
- Bei älteren Abbrüchen kann die Oberfläche den Filmtitel aus den letzten 200 Radarr-Ereignissen ergänzen, wenn die Auftrags-ID eindeutig passt. Lade die Browserseite nach dem Update einmal neu.

### Aktualisieren

Mit `ghcr.io/xelator23/arrporter:latest` genügt es, das Image zu aktualisieren und den Container neu zu erstellen. Alternativ kannst du die Version mit `ghcr.io/xelator23/arrporter:1.2.3` festlegen. Bestehende Skriptpfade, Einstellungen und Statusdateien bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.2.3/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.3/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.3/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
