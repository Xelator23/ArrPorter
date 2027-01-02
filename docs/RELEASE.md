## ArrPorter v1.3.5

![P2 Datenfluss](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.5/assets/arrporter-banner.png)

### Sonarr verlinkt NFOs direkt neben den Folgen

Enthält eine Staffel pro Folge einen Ordner mit MKV und NFO, verlinkt ArrPorter die NFOs direkt im Medienordner der Folgen. Das gilt auch für den Modus „Nur Extras“. Im Transit bleiben die Folgenordner erhalten.

### Ignorierte Staffeln

- **Ignorieren** verlinkt passende gesicherte NFOs als Hardlinks. Der Auftrag bleibt auch bei verspäteter Abschlussmeldung für die Übergabe gesperrt.
- Für ältere ignorierte Aufträge wählst du **NFOs verlinken** oder verwendest `--recovery nfos` mit der Auftrags-ID. Im Testmodus zeigt **NFOs prüfen** die geplante Anzahl. [Anleitung und Voraussetzungen](https://github.com/Xelator23/ArrPorter/blob/v1.3.5/docs/PACK-RECOVERY.md#nfos-bei-ignorierten-staffeln)
- Mit **Wieder aufnehmen → Testlauf** prüfst du eine spätere Übergabe. ArrPorter wartet auf deine Freigabe. Namenskonflikte im Medienordner werden im Auftragsprotokoll angezeigt.

Das Update selbst startet keine erneute Übergabe und verschiebt keine vorhandenen NFOs.

### Aktualisieren

Unter Unraid wählst du **Docker → Nach Updates suchen → ArrPorter → Update**. Für `config/live` stellt der Container beim Start die neuen Skripte bereit. Prüfe im Containerlog, ob die Hooks bereitstehen. Für eine feste Version verwende `ghcr.io/xelator23/arrporter:1.3.5`. Bestehende Einstellungen und Skriptpfade bleiben erhalten. [Anleitung für Unraid, Compose und uv](https://github.com/Xelator23/ArrPorter/blob/v1.3.5/docs/WEBUI.md#aktualisieren).

### Linux-Pakete

Wähle ein Archiv und prüfe es mit `SHA256SUMS`. Jedes enthält die eigenständig nutzbaren Skripte und den Cleanup.

- **scripts** für [Radarr und Sonarr ohne Oberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.5/docs/ANLEITUNG.md).
- **unraid** für die Docker-Vorlage mit P2-Icon und optionalem lokalem Build.
- **compose** für Docker Compose mit einer Vorlage für die Umgebungsvariablen.
- **uv** für den nativen Start unter Linux mit optionaler systemd-Vorlage.

Die [Weboberfläche](https://github.com/Xelator23/ArrPorter/blob/v1.3.5/docs/WEBUI.md) verwendet HTTP ohne Anmeldung auf Port 8781. Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende sie ausschließlich lokal oder im vertrauenswürdigen Heimnetz.
