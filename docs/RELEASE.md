## ArrPorter v1.0.0

Alle vier Linux-Pakete enthalten die Importskripte, den automatischen Cleanup und die Sonarr-Staffelprüfung. Wähle **ein** Archiv und prüfe es mit `SHA256SUMS`.

- **scripts** für den [reinen Skriptbetrieb](https://github.com/Xelator23/ArrPorter/blob/v1.0.0/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und lokalem Image. Nach der Konfiguration im Projektordner `bash deploy/unraid/install.sh` ausführen.
- **compose** für einen lokalen Docker-Build mit `compose.yaml` und einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

In der [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.0.0/docs/WEBUI.md) kannst du Aufträge ansehen, Filter ändern, einen Release-Namen prüfen und offene Staffeln freigeben. **HTTP ohne Anmeldung auf Port 8781** erlaubt jedem mit Zugriff, Einstellungen zu ändern und Übergaben auszulösen. Verwende die UI ausschließlich lokal oder im vertrauenswürdigen Heimnetz.

Bei einem Update aus dem Testbranch die bisherige Webansicht getrennt halten. Für den Docker-Betrieb sichert die Vorbereitung vorhandene Konfigurationen und richtet relative Links zu `config/` ein. Die bisherigen Skriptpfade bleiben erhalten. Warte dafür laufende Importe ab und nutze die UID und GID der Arr-Dienste.
