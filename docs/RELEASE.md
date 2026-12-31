## ArrPorter v1.2.0

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.2.0/assets/arrporter-banner.png)

### Ein Container-Update für die Oberfläche und beide Importskripte

Unraid und Docker Compose können das stabile Linux-Image für AMD64 mit `ghcr.io/xelator23/arrporter:latest` laden. Alternativ steht die feste Version `ghcr.io/xelator23/arrporter:1.2.0` bereit. Beim Start stellt der Container die geprüfte Skriptversion unter `config/live` bereit. Die bisherigen Skriptpfade bleiben nutzbar und werden weiterhin separat aktualisiert.

**Umstieg von einem lokalen Image** – Sichere `config/` und warte laufende Importe ab. In Unraid unter **Docker → ArrPorter → Edit** das Repository umstellen, nur `--pull=never` entfernen und **Apply** wählen. Anschließend die beiden Versionen prüfen und bei den bestehenden Verbindungen die neuen Pfade eintragen. [Schritt für Schritt für Unraid und Compose](https://github.com/Xelator23/ArrPorter/blob/v1.2.0/docs/WEBUI.md#aktualisieren).

### Protokoll zum Auftrag

Unter **Aufträge** findest du neben der ID **Protokoll anzeigen**. Das Fenster zeigt bis zu 200 Zeilen, blendet private Details aus und kann aktualisiert werden. Das Kopiersymbol übernimmt die ID. [Beispiel mit Testdaten](https://github.com/Xelator23/ArrPorter/blob/v1.2.0/docs/WEBUI.md#auftragsprotokoll).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.0/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.2.0/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
