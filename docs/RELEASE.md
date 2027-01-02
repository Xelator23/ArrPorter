## ArrPorter v1.3.6

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.6/assets/arrporter-banner.png)

### Verbindungsstatus in der Seitenleiste

Unter **Dienste** siehst du die eingerichteten Radarr- und Sonarr-Instanzen sowie upPollo und qBittorrent mit ihren Originalsymbolen. Einträge ohne vollständige Verbindungsdaten bleiben ausgeblendet. Ein Klick öffnet die jeweiligen Einstellungen.

Der UI-Server prüft die APIs beim Start und alle fünf Minuten. Grün bestätigt eine erfolgreiche Antwort. Rot meldet einen Verbindungsfehler. Orange bedeutet, dass eine Prüfung läuft oder der Zugriff verweigert wurde. Grau kennzeichnet deaktivierte Dienste oder fehlende aktuelle Ergebnisse.

Die Prüfungen lösen keine Uploads aus. Bei abgewiesenen qBittorrent-Zugangsdaten pausieren automatische Anmeldeversuche. [Verbindungsstatus und manuelle Tests](https://github.com/Xelator23/ArrPorter/blob/v1.3.6/docs/WEBUI.md#dienste-in-der-seitenleiste)

Die reine Skriptinstallation bleibt unabhängig von der Weboberfläche und führt keine regelmäßigen Verbindungstests aus.

### Aktualisieren

Unter Unraid wählst du **Docker → Nach Updates suchen → ArrPorter → Update**. Für `config/live` stellt der Container beim Start die neuen Skripte bereit. Prüfe im Containerlog, ob die Hooks bereitstehen. Für eine feste Version verwende `ghcr.io/xelator23/arrporter:1.3.6`. Bestehende Einstellungen und Skriptpfade bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.3.6/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.6/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.6/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
