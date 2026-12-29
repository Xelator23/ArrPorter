# Sonarr mit ArrPorter einrichten

## Nur Extras in die Bibliothek kopieren

Für alle neuen Sonarr-Importe kannst du die lokale Übernahme von NFOs und Untertiteln einschalten. Radarr behält seine eigenen Einstellungen. Ohne den neuen Eintrag bleibt der bisherige Upload-Modus aktiv.

1. Ergänze oder ändere in `arrporter.conf` die folgenden Werte. Behalte den vorhandenen `SONARR_TRANSIT_BASE` für die Sicherungen und das Joblog. Für Blackhole muss `BLACKHOLE_BASE` auf den gemeinsamen Downloadordner zeigen.

   ```bash
   SONARR_EXTRAS_ONLY=true
   SONARR_DRY_RUN=true
   ```

2. Verwende unter **Einstellungen → Verbindungen → Custom Script** weiterhin `sonarr/sonarr-uppollo.sh` mit **On Grab**, **On File Import**, **On File Upgrade** und **On Import Complete**. Unter Unraid ist der Pfad üblicherweise `/scripts/arrporter/sonarr/sonarr-uppollo.sh`. Vermeide parallele Skripte und entferne die von ArrPorter übernommenen Endungen aus **Import Extra Files**.
3. **Test** bestätigt den lokalen Modus. Er legt keine Dateien an und ruft keine API auf. Importiere anschließend eine Folge. Im Joblog unter `SONARR_TRANSIT_BASE/_logs/` zeigt `DRY RUN OK` Anzahl und Ziel der geplanten Kopien.
4. Für echte Kopien ändere **nur** `SONARR_DRY_RUN=false` und lasse `SONARR_EXTRAS_ONLY=true` aktiv. Nach **On Import Complete** meldet `EXTRAS OK` die Anzahl kopierter und bereits identischer Dateien.

ArrPorter übernimmt brauchbare `.nfo` sowie `.ifo`, `.srt`, `.vtt`, `.idx`, `.sub`, `.ass`, `.ssa` und `.sup` aus dem Download. Originalnamen und Unterordner bleiben erhalten. So landet etwa `Subs/Folge.de.idx` neben der zugehörigen `.sub` unter `Season 01/Subs/`. Ein Download mit einer einzelnen Videodatei in einem gemeinsamen Ordner liefert nur Extras mit demselben Dateistamm. SFV, Archive und Samples bleiben außen vor.

Die Einzelmeldungen sichern Extras unter `_events/<Job>/library-extras/`, solange die Quelle noch vorhanden ist. Der Zielordner ergibt sich aus den tatsächlich importierten Episoden. Bei mehreren Zielordnern oder gleichnamigen Dateien mit anderem Inhalt bricht der Import vor dem Kopieren ab. Die Quelle und vorhandene Bibliotheksdateien bleiben erhalten.

Der Hook benötigt in diesem Modus keine API-Schlüssel und keine `filters.conf`. Es gibt keine Abfrage von xREL, srrDB, qBittorrent oder upPollo, keine nachgeladene NFO, keinen Video-Transit und keinen Upload. Er startet keinen Cleanup. Ein bereits laufender Cleanup für frühere Aufträge lässt sich separat mit `SONARR_AUTO_CLEANUP=false` beenden.

Zur Rückkehr zum Upload-Modus zuerst `SONARR_DRY_RUN=true` setzen, dann `SONARR_EXTRAS_ONLY=false` und die Verbindung erneut testen.

## Mit upPollo einrichten

1. [ArrPorter installieren oder vorhandene Konfigurationen übernehmen](ANLEITUNG.md). In der zentralen `arrporter.conf` stehen `UPPOLLO_URL`, `API_KEY`, `SONARR_URL` und `SONARR_API_KEY`. Den Sonarr-Schlüssel findest du unter **Einstellungen → Allgemein → Sicherheit**. Der Dienst muss die eingetragenen Adressen erreichen können.
2. Trage den bisherigen oder gewünschten `SONARR_TRANSIT_BASE` ein und setze für den ersten Durchlauf `SONARR_DRY_RUN=true`. Bearbeite die Release- und Quellenfilter in `sonarr/filters.conf`.
3. Öffne **Einstellungen → Verbindungen (Connect) → + → Custom Script**. Verwende bei der dokumentierten Unraid-Installation `/scripts/arrporter/sonarr/sonarr-uppollo.sh` als Pfad. Bei einer nativen Installation verwende den absoluten Skriptpfad aus Sicht von Sonarr.
4. Aktiviere **On Grab**, **On File Import**, **On File Upgrade** und **On Import Complete**. Der Grab und die Einzelmeldungen liefern die Zuordnung der Folgen. Bei einem Staffelpack löst erst der abgeschlossene Import die gemeinsame Übergabe aus.
5. Entferne `nfo` bzw. `.nfo` aus **Import Extra Files** in Sonarr. ArrPorter sichert die Original-NFO mit den Extras des aktuellen Downloads für die Übergabe an upPollo.
6. Klicke **Test** und speichere die Verbindung. Der Test fragt die upPollo-API ohne Upload ab. Für die Textausgabe kannst du auf Unraid denselben Test im Container starten.

```bash
docker exec -e sonarr_eventtype=Test Sonarr bash /scripts/arrporter/sonarr/sonarr-uppollo.sh
```

Bei einer nativen Installation im Projektverzeichnis als Sonarr-Dienstbenutzer:

```bash
sonarr_eventtype=Test bash sonarr/sonarr-uppollo.sh
```

**Erster Import.** Importiere ein Release und prüfe das Joblog unter dem konfigurierten Transitpfad in `_logs/`. `DRY RUN OK` bestätigt den Probelauf. Bei `SKIP` steht der Grund im Log. Prüfe bei einer Einzelfolge die Anzahl der Videos und bei einem Staffelpack die Vollständigkeit aller erwarteten Folgen. Auch ein Pack mit nur einer NFO ist möglich. Setze danach `SONARR_DRY_RUN=false`, wenn neue Importe an upPollo übergeben werden sollen. Prüfe den ersten Liveauftrag in upPollo und im Download-Client.

[Gemeinsame Konfiguration, Cleanup und Fehlerdiagnose](ANLEITUNG.md)

Mit `SONARR_AUTO_CLEANUP=true` startet ArrPorter beim Liveimport den integrierten Cleanup. Er prüft standardmäßig alle zehn Minuten die bisherigen Aufträge. Dafür muss `UPPOLLO_LOG_DIR` aus Sicht von Sonarr lesbar sein. [Automatischen Cleanup aktivieren](ANLEITUNG.md#5-cleanup-integriert-aktivieren)

### Einzeldatei oder Release-Ordner?

Genau eine MKV ohne Extras geht für `snk`, `WeebPinn`, `DRiFTKiNG`, `ToonsHub` und `Pudding-sama` direkt in den Transit. Die Groß- und Kleinschreibung der Gruppe spielt keine Rolle. Bei anderen Gruppen, mehreren Videos oder Extras verwendet ArrPorter einen Release-Ordner. Die Ausnahme für lose Filme im gemeinsamen Downloadordner gilt nur für Radarr.

### srrDB im Probelauf prüfen

Im Upload-Modus kann Sonarr die Transitnamen von Videos und Extras per [CRC32-Abgleich](ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe) korrigieren. Jede Datei muss sich im selben Unterordner mit gleicher Endung eindeutig zuordnen lassen. Das gilt auch für `.ifo` und `.sup`. Im reinen Extras-Modus bleiben die lokalen Namen erhalten.

Mit `XREL_CHECK=true` (Standard) schlägt ArrPorter für eine passende MKV die Schreibweise des xREL-Release-Namens vor. Bei einem Konflikt hat der eindeutige MKV-Name aus der srrDB-Dateiliste am selben relativen Pfad nach erfolgreichem CRC32-Abgleich Vorrang. Aus einem Staffelpack-Namen werden keine neuen Namen für einzelne Folgen abgeleitet. [xREL-Abgleich und Grenzen](ANLEITUNG.md#xrel-schreibweise-der-mkv)

Lass `SONARR_DRY_RUN=true` gesetzt und importiere eine Folge oder ein Staffelpack. Die srrDB-Abfrage läuft bei **On Import Complete**. Für ein Pack prüft ArrPorter die geplanten Folgen und Extras gemeinsam anhand des Release-Eintrags. Führt srrDB etwa eine NFO für das gesamte Pack auf, wird genau diese an ihrem ursprünglichen Pfad erwartet. Im Joblog bestätigt `srrDB OK` die Namen, Pfade und CRC32-Prüfsummen. [Alle Prüfergebnisse und ihre Bedeutung](../README.md#srrdb-prüfung-vor-dem-upload)
