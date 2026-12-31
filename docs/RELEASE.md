## ArrPorter v1.1.0

### Eigene Quellen und mehrere Blackholes

Unter **Quellen** kannst du Namen ändern, erkannte Clients hinzufügen, Einträge entfernen und die Standardliste wiederherstellen. Der Clientname unterscheidet etwa JDownloader und FTP, auch wenn beide als Usenet Blackhole importieren. Auftragssuche und Filter übernehmen die Zuordnungen. Der GitHub-Link neben der Version führt direkt zum Repository.

Die [Anleitung mit Beispiel](https://github.com/Xelator23/ArrPorter/blob/v1.1.0/docs/WEBUI.md#quellen-verwalten) erklärt die Zuordnung und den Umgang mit älteren Logs ohne Clientnamen. Bestehende Aufträge und Dateien bleiben erhalten.

### Installation und Update

Alle vier Linux-Pakete enthalten die Importskripte, den automatischen Cleanup und die Sonarr-Staffelprüfung. Wähle **ein** Archiv und prüfe es mit `SHA256SUMS`.

- **scripts** für den [reinen Skriptbetrieb](https://github.com/Xelator23/ArrPorter/blob/v1.1.0/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und lokalem Image. Nach der Konfiguration im Projektordner `bash deploy/unraid/install.sh` ausführen.
- **compose** für einen lokalen Docker-Build mit `compose.yaml` und einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

In der [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.1.0/docs/WEBUI.md) kannst du Aufträge ansehen, Filter ändern, einen Release-Namen prüfen und offene Staffeln freigeben. **HTTP ohne Anmeldung auf Port 8781** erlaubt jedem mit Zugriff, Einstellungen zu ändern und Übergaben auszulösen. Verwende die UI ausschließlich lokal oder im vertrauenswürdigen Heimnetz.

Bei einem Update von v1.0.0 bleiben die Skriptpfade unverändert. Warte laufende Importe ab und aktualisiere den Projektordner. Führe unter Unraid `bash deploy/unraid/install.sh` erneut aus. Wähle im bestehenden Container unter **Edit → Repository** das lokal gebaute Image `arrporter-ui:1.1.0` und bestätige mit **Apply**. Bei Compose verwende `docker compose up -d --build`. Bei uv starte den Webprozess neu.
