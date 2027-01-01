# Radarr mit ArrPorter einrichten

Für eine weitere Instanz wie **Radarr 4K** verwende den [eigenen Skriptpfad dieser Instanz](INSTANZEN.md).

**Gemeinsame Docker-Updates** – Wenn du [die Skripte aus dem Container](WEBUI.md#gemeinsame-updates) verwendest, ersetze den Standardpfad in dieser Anleitung durch `/scripts/arrporter/config/live/radarr/radarr-import-chain.sh`. Verwende für Tests den Dienstbenutzer, etwa `docker exec --user 99:100 -e radarr_eventtype=Test Radarr bash /scripts/arrporter/config/live/radarr/radarr-import-chain.sh`. Bearbeite die bestehende Verbindung, damit jeder Import nur einmal läuft.

1. [ArrPorter installieren oder vorhandene Konfigurationen übernehmen](ANLEITUNG.md). In der zentralen `arrporter.conf` stehen `UPPOLLO_URL`, `API_KEY`, `RADARR_URL` und `RADARR_API_KEY`. Den Radarr-Schlüssel findest du unter **Einstellungen → Allgemein → Sicherheit**. Der Dienst muss die eingetragenen Adressen erreichen können.
2. Trage den bisherigen oder gewünschten `RADARR_TRANSIT_BASE` ein und setze für den ersten Durchlauf `RADARR_DRY_RUN=true`. Bearbeite die Release- und Quellenfilter in `radarr/filters.conf`.
3. Öffne **Einstellungen → Verbindungen (Connect) → + → Custom Script**. Verwende bei der dokumentierten Unraid-Installation `/scripts/arrporter/radarr/radarr-import-chain.sh` als Pfad. Bei einer nativen Installation verwende den absoluten Skriptpfad aus Sicht von Radarr.
4. Aktiviere **On Import** und **On Upgrade**. Der Hook übernimmt beim Import die Extras des aktuellen Downloads. Bei einem Upgrade kann er alte NFOs im Filmordner entfernen. Verwende für den ersten Import einen Film, dessen NFOs aus dem aktuellen Download stammen.
5. Entferne `nfo` bzw. `.nfo` aus **Import Extra Files** in Radarr. ArrPorter übernimmt die Original-NFO aus dem aktuellen Download über seinen Extras-Import.
6. Klicke **Test** und speichere die Verbindung. Der Test fragt die upPollo-API ohne Upload ab. Für die Textausgabe kannst du auf Unraid denselben Test im Container starten.

```bash
docker exec -e radarr_eventtype=Test Radarr bash /scripts/arrporter/radarr/radarr-import-chain.sh
```

Bei einer nativen Installation im Projektverzeichnis als Radarr-Dienstbenutzer:

```bash
radarr_eventtype=Test bash radarr/radarr-import-chain.sh
```

**Erster Import.** Importiere ein Release und prüfe das Joblog unter dem konfigurierten Transitpfad in `_logs/`. `DRY RUN OK` bestätigt den Probelauf. Bei `SKIP` steht der Grund im Log. Prüfe, ob der ursprüngliche Videoname, die NFO des aktuellen Downloads und die Untertitel unter `Subs/` zum Film passen. Setze danach `RADARR_DRY_RUN=false`, wenn neue Importe an upPollo übergeben werden sollen. Prüfe den ersten Liveauftrag in upPollo und im Download-Client.

[Gemeinsame Konfiguration, Cleanup und Fehlerdiagnose](ANLEITUNG.md)

Mit `RADARR_AUTO_CLEANUP=true` startet ArrPorter beim Liveimport den integrierten Cleanup. Er prüft standardmäßig alle zehn Minuten die bisherigen Aufträge. Dafür muss `UPPOLLO_LOG_DIR` aus Sicht von Radarr lesbar sein. [Automatischen Cleanup aktivieren](ANLEITUNG.md#5-cleanup-integriert-aktivieren)

## Filmdatei oder Release-Ordner?

Bei genau einer MKV ohne Extras übergibt Radarr die Datei für `snk`, `WeebPinn` und `DRiFTKiNG` direkt. Die Schreibweise der Gruppe spielt keine Rolle. Andere Releases erhalten einen Ordner, mit einer Ausnahme für lose Filme.

### Einzelne Filme im gemeinsamen Downloadordner

Liegt etwa `Film.A.mkv` direkt in `complete/movies/`, prüft ArrPorter nur Dateien daneben. Eine `Film.A.nfo` passt, eine `Film.B.nfo` oder `Film.B/release.nfo` bleibt unberührt. Für Untertitel sind zusätzlich Sprach- und Spurkennzeichen wie `Film.A.de.forced.srt` möglich. Maßgeblich ist der ursprüngliche Videoname vor der Umbenennung durch Radarr.

**Ohne Extras und ohne srrDB-Eintrag** landet die lose MKV oder MP4 direkt im Transit, zum Beispiel als `<Transit>/Film.A.mkv`. Das gilt unabhängig von der Release-Gruppe. Die NFO-Pflicht und alle anderen Filter gelten weiterhin. Bei einem Fehler der srrDB-Abfrage stoppt die Übergabe.

Mit passenden Untertiteln oder einer lokalen bzw. von srrDB nachgeladenen NFO entsteht ein Release-Ordner. Fehlt eine passende NFO, bleiben vorhandene NFOs im Filmordner erhalten und gelangen nicht in den Transit.

Für Blackhole-Downloads kannst du in `arrporter.conf` zusätzlich `RADARR_BLACKHOLE_BASE` auf den gemeinsamen Film-Downloadordner aus Sicht von Radarr setzen. Dann gilt jeder direkte Unterordner dieses Pfads als eigener Release-Ordner. Nutze das nur, wenn dort jeder Unterordner genau einen Download enthält.

### Manueller Import aus dem Blackhole

Ordne einen unbekannten Film beim manuellen Import in Radarr dem richtigen Bibliothekseintrag zu. Lass den ursprünglichen Ordnernamen und die Begleitdateien möglichst unverändert. ArrPorter ermittelt den Namen vor der Prüfung der Release-Gruppe in dieser Reihenfolge.

1. Vollständiger Release-Name aus der Radarr-Meldung.
2. Name des ursprünglichen Release-Ordners oder vollständiger Name der Videodatei. Ein gemeinsamer Downloadordner wie `movies` scheidet aus.
3. Mit konfigurierter Radarr-Verbindung prüft ArrPorter die Filmhistorie, danach bei Bedarf die Warteschlange. Die Download-ID muss übereinstimmen. Einträge anderer Filme oder anderer erkennbarer Clients scheiden aus.
4. Bei `SRRDB_CHECK=true` kann ArrPorter nach einem Titelwort und der Gruppe suchen. Die Suche übermittelt weder einen lokalen Pfad noch die CRC32. ArrPorter prüft Jahr und Gruppe, höchstens acht passende Einträge und die lokale MKV. Genau ein Treffer muss in Bytezahl und CRC32 übereinstimmen. Anschließend folgt die vollständige Prüfung einschließlich NFO und Untertiteln.

Ein nicht auflösbarer Kurzname wie `gruppe-kurz_1080p.mkv` oder mehrere mögliche Zuordnungen stoppen die Übergabe. Bei gewöhnlichen losen Filmen ohne Treffer bleiben die lokalen Prüfungen aktiv. Der Filmtitel der Bibliothek und die Namen im Downloadordner bleiben erhalten.

ArrPorter berücksichtigt auch `gruppe-kurz_1080p_ger.idx`, `_ger.sub` und das zugehörige `_ger_forced`-Paar. In gemeinsamen Ordnern prüft es nur passende Dateien direkt neben dem Video. Bei einem vollständigen, bisher unbestätigten Release-Ordner darf zusätzlich genau ein direkter `Subs/`-Ordner passende Untertitel enthalten. Andere Downloads bleiben außen vor.

**Alter Auftrag noch offen?** Prüfe zuerst das upPollo-Protokoll, den Tracker und die Pfade in qBittorrent. Ein HTTP 200 bestätigt nur die Antwort auf die Übergabe. Lösche den Transit oder die Statusdatei nicht auf Verdacht. Die neue Version sendet alte Aufträge nicht erneut. [Cleanup prüfen](ANLEITUNG.md#5-cleanup-integriert-aktivieren)

## srrDB im Probelauf prüfen

Wenn srrDB nur das Untertitelarchiv oder einzelne Untertitel ohne Prüfsumme meldet, greift die [lokale Untertitelprüfung](ANLEITUNG.md#lokale-untertitelprüfung). Du erkennst sie im Auftragsprotokoll an `srrDB WARNUNG`. Die CRC32-Prüfung für Video und NFO bleibt aktiv.

Im Transit liegen Untertitel einschließlich `.ifo` und `.sup` unter `Subs/`, auch wenn srrDB den Ordner als `SUBS/` oder `subs/` führt. Im Filmordner bleiben lose Untertitel neben der MKV und vorhandene Unterordner erhalten. Im Transit kann ArrPorter auch vollständig abweichende Namen anhand von CRC32, Dateiendung und Unterordner [eindeutig zuordnen](ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe). Im Joblog siehst du die Zuordnung unter `Transitname laut CRC32`.

Bei einer einzelnen NFO mit falschem Namen und abweichendem Inhalt übernimmt ArrPorter die von srrDB geladenen und geprüften Bytes erst im Livebetrieb. Die vorhandene NFO aus dem aktuellen Download behält im Filmordner ihren lokalen Namen. Im Transit erhält sie den srrDB-Namen.

Bei [mehreren lokalen NFOs](ANLEITUNG.md#mehrere-lokale-nfos) und genau einer srrDB-Vorgabe prüft ArrPorter die CRC32 jeder Datei im selben Ordner. Auch eine nummerierte Datei wie `film(1).nfo` kann der passende Treffer sein. ArrPorter behält nur die passende NFO unter dem Originalnamen. Passt keine Datei, lädt ArrPorter das Original und prüft dessen CRC32 vor der Übernahme.

**Im Downloadordner** ersetzt ArrPorter nur bei SABnzbd, NZBGet und Usenet Blackhole eine NFO mit abweichender CRC32. Dafür muss der Radarr-Dienst in das Verzeichnis der NFO schreiben dürfen. ArrPorter prüft, ob die beim Import erfasste Datei noch unverändert vorliegt, und ersetzt sie dann atomar durch das geprüfte srrDB-Original. Eine einzelne NFO behält Pfad und Dateinamen. Fehlt die NFO, legt ArrPorter im Downloadordner keine an. Bei Quell-Torrents und im Probelauf bleibt der Download unverändert.

**Hardlinks bei nachgeladenen NFOs.** Der Filmordner, `_events/<Job>/extras/` und der Transit teilen sich die geprüfte NFO über Hardlinks. Die ersetzte NFO im Downloadordner ist eine eigenständige Datei. Das Entfernen des Transitlinks beim Cleanup lässt die Bibliotheksdatei bestehen.

Bei einem Upgrade ersetzt ArrPorter den Verzeichniseintrag im Filmordner. Der bisherige Auftrag behält seine geprüften Bytes. Eine manuelle Bearbeitung direkt in der verlinkten Datei würde dagegen alle Hardlinks ändern. Ersetze die Datei bei Bedarf durch eine neue Datei. Für lokale NFOs ohne Nachladen bleibt die separate Extras-Sicherung bestehen.

Mit `XREL_CHECK=true` (Standard) siehst du im Joblog zuerst den Vorschlag von xREL. Steht dort `1 MKV-Namenskorrekturen geplant`, kann srrDB die Schreibweise noch ändern. Führt srrDB die MKV im selben Verzeichnis eindeutig kleingeschrieben und stimmt die CRC32, bleibt zum Beispiel `Film.2020-GROUP/film.2020-group.mkv` erhalten. Das Log meldet dann `MKV-Schreibweise hat Vorrang vor xREL`. [xREL-Abgleich und Grenzen](ANLEITUNG.md#xrel-schreibweise-der-mkv)

Lass `RADARR_DRY_RUN=true` gesetzt und importiere einen Film. Der Verbindungstest prüft die upPollo-API. Erst der Filmimport liefert den Release-Namen für die srrDB-Abfrage. Bei einem bekannten Release bestätigt `srrDB OK` im Joblog, dass Videodatei und Extras unter den erwarteten Namen und Pfaden vorliegen und ihre CRC32 übereinstimmt. Bei `CRC32 weicht ab` findest du den Dateinamen sowie den srrDB-Wert und deinen lokalen Wert in derselben Zeile. [Alle Prüfergebnisse und ihre Bedeutung](../README.md#srrdb-prüfung-vor-dem-upload)
