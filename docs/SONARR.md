# Sonarr mit ArrPorter einrichten

Für eine weitere Instanz wie **Sonarr Anime** verwende den [eigenen Skriptpfad dieser Instanz](INSTANZEN.md).

**Gemeinsame Docker-Updates** – Wenn du [die Skripte aus dem Container](WEBUI.md#gemeinsame-updates) verwendest, ersetze den Standardpfad in dieser Anleitung durch `/scripts/arrporter/config/live/sonarr/sonarr-uppollo.sh`. Verwende für Tests den Dienstbenutzer, etwa `docker exec --user 99:100 -e sonarr_eventtype=Test Sonarr bash /scripts/arrporter/config/live/sonarr/sonarr-uppollo.sh`. Bearbeite die bestehende Verbindung und behalte die Auslöser bei.

Sonarr ruft für alle Modi `sonarr/sonarr-uppollo.sh` auf. Die [optionale Weboberfläche](WEBUI.md) zeigt echte Aufträge und erlaubt dir, Testmodus, Extras, Filter und Cleanup im Browser einzustellen. Für die reine Skriptinstallation genügt die Konfiguration in den Dateien.

## Extras im Staffelordner

ArrPorter verlinkt bei neuen Sonarr-Importen NFOs, Untertitel und IFO-Dateien im Ordner der importierten Folgen. Mit `SONARR_EXTRAS_ONLY` wählst du in `arrporter.conf`, ob du das Release zusätzlich an upPollo übergeben möchtest. Die Einstellungen für Radarr bleiben unabhängig davon.

| `SONARR_EXTRAS_ONLY` | `SONARR_DRY_RUN` | Ergebnis |
|---|---|---|
| `false` (Standard) | `false` | Geprüfte Extras im Staffelordner und im Transit verlinken und das Release an upPollo übergeben. |
| `true` | `false` | Nur lokale Extras im Staffelordner verlinken. Keine API-Aufrufe und kein Upload. |
| Beide Modi | `true` | Den Import prüfen. ArrPorter darf Extras unter `_events/` sichern, legt aber keine Links im Staffelordner oder im Release-Transit an und startet keinen Upload. |

Für beide Modi müssen Download, `SONARR_TRANSIT_BASE` und Medienbibliothek auf demselben Dateisystem liegen. Sonarr muss Hardlinks anlegen und in den Staffelordner sowie ins Auftragsverzeichnis schreiben dürfen. Scheitert ein Hardlink, bricht ArrPorter ab, ohne auf Kopien auszuweichen.

Bei Staffelpaketen verlinkt ArrPorter die NFOs aus den Folgenordnern direkt neben den Videos. So wird aus `Serie.S01/Serie.S01E01/folge01.nfo` im Medienordner `Season 01/folge01.nfo`. Auch bei [ignorierten Staffeln](PACK-RECOVERY.md#nfos-bei-ignorierten-staffeln) kannst du die Hardlinks nachholen. Gleichnamige NFOs aus mehreren Folgenordnern führen zu einem Konflikt.

Untertitel behalten ihre Unterordner. Liegt im Download etwa `Subs/Folge.de.idx` neben `Subs/Folge.de.sub`, erscheinen beide unter `Season 01/Subs/`, wenn Sonarr die Folge in `Season 01/` abgelegt hat. Die Ordnerstruktur im Transit bleibt von der NFO-Ablage in der Bibliothek unabhängig. Im Transit können die Namen nach dem [srrDB-Abgleich](#srrdb-im-probelauf-prüfen) abweichen. Eine nachgeladene NFO verlinkt ArrPorter aus der geprüften srrDB-Sicherung. Eine einzelne Download-NFO bleibt unverändert.

Bei [mehreren lokalen NFOs](ANLEITUNG.md#mehrere-lokale-nfos) und genau einer srrDB-Vorgabe landet im Staffelordner und im Transit je ein Hardlink unter dem Originalnamen. ArrPorter prüft die CRC32 aller Kandidaten im selben Ordner und lädt das Original nur, wenn keine passt. Nur beim aktuellen Import aus einem eindeutig erkannten Release-Ordner von SABnzbd, NZBGet oder Usenet Blackhole behält Sonarr auch dort allein die geprüfte NFO. Bei Quell-Torrents, Replay, Wiederherstellung und im Probelauf bleibt die Quelle unverändert.

Bei **On Import Complete** ermittelt ArrPorter das Ziel anhand der importierten Episoden. Eine bereits vorhandene, inhaltsgleiche Datei bleibt bestehen. Bei mehreren möglichen Zielordnern für die Extras oder einer gleichnamigen Datei mit anderem Inhalt stoppt ArrPorter vor dem Verlinken. Im Upload-Modus gelangen Extras erst nach erfolgreichen Vorprüfungen in die Bibliothek. Blockiert ein Filter das Release, bleibt der Staffelordner ohne neue Extras.

**Hardlinks teilen sich den Dateiinhalt.** Das Entfernen eines Links beim Cleanup lässt die anderen Pfade bestehen. Änderst du dagegen den Inhalt direkt, betrifft die Änderung alle verlinkten Pfade, auch eine noch vorhandene Download-Datei. Wenn du nur die Bibliotheksdatei ändern willst, ersetze sie durch eine neue Datei.

Um einen neuen Hardlink unter Linux vor dem Cleanup zu prüfen, ersetze beide Beispielpfade durch die tatsächlichen Pfade. Stimmen Gerätenummer (`%d`) und Inode (`%i`) überein, verweisen beide Namen auf dieselbe Datei.

```bash
stat -c '%d %i %n' -- '/data/Serie/Season 01/Subs/Folge.de.sub' '/data/Transit/Release/Subs/Folge.de.sub'
```

## Nur Extras ohne Upload

1. Ergänze oder ändere in `arrporter.conf` die folgenden Werte. Behalte den vorhandenen `SONARR_TRANSIT_BASE` für die Sicherungen und das Joblog. Für Blackhole muss `BLACKHOLE_BASE` auf den gemeinsamen Downloadordner zeigen.

   ```bash
   SONARR_EXTRAS_ONLY=true
   SONARR_DRY_RUN=true
   ```

2. Verwende unter **Einstellungen → Verbindungen → Custom Script** den [Sonarr-Skriptpfad deiner Installation](ANLEITUNG.md#4-arr-verbindungen-und-erster-import) mit **On Grab**, **On File Import**, **On File Upgrade** und **On Import Complete**. Vermeide parallele Skripte und entferne die von ArrPorter übernommenen Endungen aus **Import Extra Files**.
3. **Test** bestätigt den lokalen Modus. Er legt keine Dateien an und ruft keine API auf. Importiere anschließend eine Folge. Im Joblog unter `SONARR_TRANSIT_BASE/_logs/` zeigt `DRY RUN OK` Anzahl und Ziel der geplanten Hardlinks.
4. Für den Livebetrieb setze `SONARR_DRY_RUN=false` und lasse `SONARR_EXTRAS_ONLY=true` aktiv. Nach **On Import Complete** meldet `EXTRAS OK`, wie viele Extras neu verlinkt wurden oder bereits identisch vorhanden waren.

ArrPorter sichert bei den Einzelmeldungen brauchbare `.nfo` sowie `.ifo`, `.srt`, `.vtt`, `.idx`, `.sub`, `.ass`, `.ssa` und `.sup` per Hardlink unter `_events/<Job>/library-extras/`. Ein Download mit einer einzelnen Videodatei in einem gemeinsamen Ordner liefert nur Extras mit demselben Dateistamm. SFV, Archive und Samples bleiben außen vor.

Der Hook benötigt in diesem Modus keine API-Schlüssel und keine `filters.conf`. Es gibt keine Abfrage von xREL, srrDB, qBittorrent oder upPollo, keine nachgeladene NFO, keinen Video-Transit und keinen Upload. Er startet keinen Cleanup. Ein bereits laufender Cleanup für frühere Aufträge lässt sich separat mit `SONARR_AUTO_CLEANUP=false` beenden.

Zur Rückkehr zum Upload-Modus zuerst `SONARR_DRY_RUN=true` setzen, dann `SONARR_EXTRAS_ONLY=false` und die Verbindung erneut testen.

## Mit upPollo einrichten

Bleibt ein Staffelpack bei „Warte auf On Import Complete“ stehen, kannst du den [fehlenden Abschluss prüfen und nachholen](PACK-RECOVERY.md). Mit `SONARR_PACK_RECOVERY=manual` wartet ArrPorter dabei auf deine Freigabe über die Kommandozeile oder die [Weboberfläche](PACK-RECOVERY.md#optionale-weboberfläche).

1. [ArrPorter installieren oder vorhandene Konfigurationen übernehmen](ANLEITUNG.md). In der zentralen `arrporter.conf` stehen `UPPOLLO_URL`, `API_KEY`, `SONARR_URL` und `SONARR_API_KEY`. Den Sonarr-Schlüssel findest du unter **Einstellungen → Allgemein → Sicherheit**. Der Dienst muss die eingetragenen Adressen erreichen können.
2. Trage den bisherigen oder gewünschten `SONARR_TRANSIT_BASE` ein. Aktiviere den Upload-Modus mit `SONARR_EXTRAS_ONLY=false` und setze für den ersten Durchlauf `SONARR_DRY_RUN=true`. Bearbeite die Release- und Quellenfilter in `sonarr/filters.conf`.
3. Öffne **Einstellungen → Verbindungen (Connect) → Custom Script**. Bearbeite die vorhandene Verbindung oder lege einmalig eine neue an. Wähle den [Skriptpfad deiner Installation](ANLEITUNG.md#4-arr-verbindungen-und-erster-import) aus Sicht von Sonarr.
4. Aktiviere **On Grab**, **On File Import**, **On File Upgrade** und **On Import Complete**. Der Grab und die Einzelmeldungen liefern die Zuordnung der Folgen. Bei einem Staffelpack löst erst der abgeschlossene Import die gemeinsame Übergabe aus.
5. Entferne die von ArrPorter übernommenen Endungen einschließlich `nfo` bzw. `.nfo` aus **Import Extra Files** in Sonarr. Verwende kein zweites Extras-Skript. ArrPorter sichert die Extras des aktuellen Downloads unter `_events/<Job>/extras/` und verlinkt die geprüften Dateien im Livebetrieb im Staffelordner und im Transit.
6. Klicke **Test** und speichere die Verbindung. Der Test fragt die upPollo-API ohne Upload ab. Für die Textausgabe im Unraid-Terminal wähle den Befehl für deine Installation. Ersetze `99:100` durch die UID und GID von Sonarr.

**Eigenständige Skripte**

```bash
docker exec --user 99:100 -e sonarr_eventtype=Test Sonarr bash /scripts/arrporter/sonarr/sonarr-uppollo.sh
```

**Gemeinsame Docker-Updates**

```bash
docker exec --user 99:100 -e sonarr_eventtype=Test Sonarr bash /scripts/arrporter/config/live/sonarr/sonarr-uppollo.sh
```

Unter Linux ohne Docker führst du den Test im Projektordner als Sonarr-Dienstbenutzer aus.

```bash
sonarr_eventtype=Test bash sonarr/sonarr-uppollo.sh
```

**Erster Import.** Importiere ein Release und prüfe das Joblog unter dem konfigurierten Transitpfad in `_logs/`. `DRY RUN OK` bestätigt den Probelauf. Bei `SKIP` steht der Grund im Log. Prüfe bei einer Einzelfolge die Anzahl der Videos und bei einem Staffelpack die Vollständigkeit aller erwarteten Folgen. Auch ein Pack mit nur einer NFO ist möglich. Setze danach `SONARR_DRY_RUN=false`, wenn neue Importe an upPollo übergeben werden sollen. Prüfe den ersten Liveauftrag in upPollo und im Download-Client.

[Gemeinsame Konfiguration, Cleanup und Fehlerdiagnose](ANLEITUNG.md)

Mit `SONARR_AUTO_CLEANUP=true` startet ArrPorter beim Liveimport den integrierten Cleanup. Er prüft standardmäßig alle zehn Minuten die bisherigen Aufträge. Dafür muss `UPPOLLO_LOG_DIR` aus Sicht von Sonarr lesbar sein. [Automatischen Cleanup aktivieren](ANLEITUNG.md#5-cleanup-integriert-aktivieren)

### Einzeldatei oder Release-Ordner?

Genau eine MKV ohne Extras geht für `snk`, `WeebPinn`, `DRiFTKiNG`, `ToonsHub` und `Pudding-sama` direkt in den Transit. Die Groß- und Kleinschreibung der Gruppe spielt keine Rolle. Bei anderen Gruppen, mehreren Videos oder Extras verwendet ArrPorter einen Release-Ordner. Die Ausnahme für lose Filme im gemeinsamen Downloadordner gilt nur für Radarr.

### srrDB im Probelauf prüfen

Die [lokale Untertitelprüfung](ANLEITUNG.md#lokale-untertitelprüfung) verwendet bei fehlenden Untertitel-Prüfsummen die gesicherten Extras des Imports. IDX und SUB müssen im selben geplanten Ordner liegen. Der Modus `SONARR_EXTRAS_ONLY=true` bleibt ohne srrDB-Abfrage.

Im Upload-Modus kann Sonarr die Transitnamen von Videos und Extras per [CRC32-Abgleich](ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe) korrigieren. Jede Datei muss sich im selben Unterordner mit gleicher Endung eindeutig zuordnen lassen. Das gilt auch für `.ifo` und `.sup`. Im reinen Extras-Modus bleiben die lokalen Namen erhalten.

Mit `XREL_CHECK=true` (Standard) schlägt ArrPorter für eine passende MKV die Schreibweise des xREL-Release-Namens vor. Bei einem Konflikt hat der eindeutige MKV-Name aus der srrDB-Dateiliste am selben relativen Pfad nach erfolgreichem CRC32-Abgleich Vorrang. Aus einem Staffelpack-Namen werden keine neuen Namen für einzelne Folgen abgeleitet. [xREL-Abgleich und Grenzen](ANLEITUNG.md#xrel-schreibweise-der-mkv)

Lass `SONARR_DRY_RUN=true` gesetzt und importiere eine Folge oder ein Staffelpack. Die srrDB-Abfrage läuft bei **On Import Complete**. Für ein Pack prüft ArrPorter die geplanten Folgen und Extras gemeinsam anhand des Release-Eintrags. Führt srrDB etwa eine NFO für das gesamte Pack auf, wird genau diese an ihrem ursprünglichen Pfad erwartet. Im Joblog bestätigt `srrDB OK` die Namen, Pfade und CRC32-Prüfsummen. [Alle Prüfergebnisse und ihre Bedeutung](../README.md#srrdb-prüfung-vor-dem-upload)
