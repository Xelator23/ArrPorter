# ArrPorter – Änderungsverlauf

[Zur Projektübersicht](README.md) · [Bestehende Installation aktualisieren](docs/ANLEITUNG.md#7-updates-und-bestehende-installationen) · [Alle Commits](https://github.com/Xelator23/ArrPorter/commits/main/)

## v1.3.7

- Sonarr erkennt beim ersten Liveimport über Usenet Blackhole eindeutig zueinander passende Staffel- und Folgenordner auch ohne eindeutigen Eintrag in der Warteschlange. So kann ArrPorter die Extras des ganzen Packs frühzeitig sichern.
- Bei älteren Aufträgen ohne Abschlussmeldung und ohne Hauptordnersicherung gibt es eine [manuelle Prüfung der Folgenordner](docs/PACK-RECOVERY.md#gesicherte-folgenordner-verwenden). Die Oberfläche zeigt beim betreffenden Auftrag **Pack prüfen**. Auch mit aktivierter Automatik braucht die Übergabe einen eigenen erfolgreichen Test und eine ausdrückliche Freigabe.
- Die Kommandozeile unterstützt dafür `--recovery test-episodes` und `--recovery apply-episodes`. Änderungen an Folgen, gesicherten Extras oder dem getesteten Plan erfordern einen neuen Test.

## v1.3.6

- Die [Seitenleiste](docs/WEBUI.md#dienste-in-der-seitenleiste) zeigt eingerichtete Dienste mit Originalsymbolen. Fehlen Adresse oder Zugangsdaten, bleibt der Eintrag ausgeblendet. Ein Klick öffnet die Verbindungseinstellungen.
- Der UI-Server prüft alle fünf Minuten die API jeder aktiven Radarr- und Sonarr-Instanz sowie die eingerichteten Verbindungen zu upPollo und qBittorrent. Alle Browserfenster teilen sich die Ergebnisse. Bei abgewiesenen qBittorrent-Zugangsdaten pausieren automatische Anmeldeversuche.
- Die Prüfung legt keine Aufträge an. Die reine Skriptinstallation läuft weiterhin unabhängig von der Weboberfläche.

## v1.3.5

- Bei Sonarr-Staffelpacks verlinkt ArrPorter die NFOs aus den Folgenordnern direkt neben den Videos. Das gilt auch im Modus „Nur Extras“. Die Ordnerstruktur der Untertitel und des Transits bleibt erhalten.
- **Ignorieren** verlinkt die passenden NFOs aus der Sicherung nach Abgleich der aktuellen Sonarr-Datei-IDs. Bei [bereits ignorierten Staffeln](docs/PACK-RECOVERY.md#nfos-bei-ignorierten-staffeln) holst du das mit **NFOs verlinken** oder `--recovery nfos` nach. Der Testmodus zeigt die geplante Anzahl.
- Eine verspätete Abschlussmeldung löst bei ignorierten Staffeln keinen Upload aus. Nach **Wieder aufnehmen** bleibt die Freigabe manuell. Bei einem NFO-Konflikt bleiben die vorhandenen Dateien erhalten und der wiederaufgenommene Auftrag lässt sich erneut prüfen.

## v1.3.4

- Bei manuellen Radarr-Importen über Usenet Blackhole prüft ArrPorter den Release-Namen vor den Gruppenfiltern. Als Quellen dienen Importdaten, Downloadordner, Originaldateiname sowie Radarr-Historie und Warteschlange mit passender Download-ID.
- Bei einem fehlenden Namen kann die optionale srrDB-Suche die MKV über Filmtitel, Jahr, Gruppe, Bytezahl und CRC32 zuordnen. Mehrdeutige Zuordnungen stoppen die Übergabe.
- Passende Untertitel mit `_ger` und `_ger_forced` gelangen unter `Subs/` in den Transit. Bei einem offenen früheren Auftrag oder belegten Kurzpfad stoppt die Übergabe. Die Weboberfläche zeigt den Grund.

## v1.3.3

- Radarr und Sonarr erkennen bei der [srrDB-Abfrage](docs/ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe) eine einmalige HTTP-302-Weiterleitung, wenn nur die Groß- und Kleinschreibung des Release-Namens abweicht. Die Zielantwort muss den Namen bestätigen. Die Prüfung der Dateien und CRC32-Werte bleibt aktiv.
- Der Transitordner erhält die bestätigte Schreibweise. Übergabe, Status und Cleanup verwenden denselben Pfad. Belegte Ziele unter der bisherigen oder neuen Schreibweise stoppen die Übergabe. Die Download- und Bibliotheksordner behalten ihre Namen.
- Die [Weboberfläche](docs/WEBUI.md#bibliothekstitel-und-cover) zeigt bei Sonarr Staffelpack, Einzel- und Mehrfachfolgen in Listen, Suche und Auftragsdetails. Die Anzeige nutzt auch gespeicherte Sonarr-Meldungen für übersprungene Aufträge.

## v1.3.2

- Die [srrDB-Prüfung](docs/ANLEITUNG.md#lokale-untertitelprüfung) erkennt Untertitel auch dann, wenn srrDB den Ordner als `SUBS/` oder `subs/` führt. Das gilt für einzelne Dateieinträge und Archivhinweise. Beim Abruf von SRR-Dateien bleibt der Originalpfad erhalten.
- Radarr verwendet im Transit immer `Subs/`. Lose Untertitel bleiben im Filmordner neben der MKV und der NFO. Vorhandene Unterordner bleiben in der Bibliothek erhalten.
- Bei mehreren Schreibweisen im selben Quellverzeichnis stoppt die Zuordnung. Prüfsummen, Sprachordner und die Vollständigkeit von IDX/SUB-Paaren werden weiterhin geprüft.

## v1.3.1

- Radarr und Sonarr prüfen [mehrere lokale NFOs](docs/ANLEITUNG.md#mehrere-lokale-nfos) im selben Ordner anhand der CRC32, wenn srrDB genau eine Original-NFO nennt. Nur wenn keine lokale Datei passt, laden sie die NFO nach.
- Die geprüfte NFO erscheint unter dem Originalnamen als Hardlink in der Bibliothek und im Transit. Nur bei eindeutig zugeordneten Usenet- und Blackhole-Importen können auch die überzähligen NFOs im Download entfallen. Quell-Torrents bleiben unverändert.
- Die [Auftragsdetails](docs/WEBUI.md#filmtitel-und-fehlergründe) erklären srrDB-Fehler mit geprüften Dateinamen und verfügbaren CRC32-Werten. Ältere Aufträge profitieren davon, soweit ihre Protokolle den Grund enthalten.
- Beim Wechsel von v1.3.0 prüft der Container den bisherigen Skriptbestand, bevor er die neuen Hooks unter `config/live` aktiviert. Bestehende Aufträge und Medien werden beim Update nicht verändert.

## v1.3.0

- Mehrere [Radarr- und Sonarr-Instanzen](docs/INSTANZEN.md) mit eigenen Skripten, Filtern, Transitordnern, Statusdateien und Cleanup-Prozessen. Standardinstallationen verwenden ihre bisherigen Pfade weiter.
- Die optionale Weboberfläche bietet eine Einrichtungshilfe, Verbindungstests, getrennte Einstellungen je Instanz und einen gemeinsamen Bereich für upPollo, qBittorrent, xREL und srrDB. Vor dem Überschreiben lokaler Einstellungen wird eine private Sicherung angelegt.
- Auftragsliste und Details laden Titel und Poster aus der zugehörigen Bibliothek. Für die Titelsprache stehen die Bibliotheksvorgabe, Deutsch, Englisch und Originaltitel zur Wahl.
- Die Skriptinstallation kann über `scripts/instance_setup.py` weitere Instanzen einrichten. Die UI bleibt optional.

## v1.2.5

- Das Container-Update erkennt unveränderte Skriptversionen von v1.2.0 bis v1.2.3 wieder. In v1.2.4 konnte die neue Untertitelprüfung den Wechsel von `config/live` verhindern.
- ArrPorter prüft die Dateiliste der installierten Version und die vollständige neue Version getrennt. Bei unerwarteten Einträgen, fehlenden Dateien oder einer falschen Prüfsumme bleibt der bisherige Pfad aktiv.

## v1.2.4

- Radarr und Sonarr können ein Release mit einer Warnung übergeben, wenn srrDB nur das Untertitelarchiv nennt oder für gelistete Untertitel die CRC32 fehlt. ArrPorter prüft dann die passenden lokalen Dateien einschließlich aller IDX-Verweise auf die SUB.
- Fehlende Spuren, unvollständige Paare und widersprüchliche Prüfsummen stoppen die Übergabe weiterhin. Die Oberfläche zeigt die Warnung im Protokoll und erklärt Abbrüche in den Auftragsdetails.

## v1.2.3

- Radarr protokolliert Filmtitel und Jahr vor der Filterprüfung. Die Weboberfläche zeigt bei frühen Abbrüchen einen Kurzgrund in der Liste und die Fehlerbeschreibung in den Auftragsdetails.
- Treffer auf der Quelltracker-Sperrliste erscheinen als **Übersprungen**. Die Sperre verhindert weiterhin die Übergabe an upPollo.
- Für ältere Aufträge ohne Filmtitel kann die Oberfläche die letzten 200 Radarr-Ereignisse anhand der exakten Auftrags-ID abgleichen. Der Abgleich liest nur Daten.

## v1.2.2

- **Letzte Aufträge** und die Transitsumme aktualisieren sich bei neuen Importen, Statuswechseln und Bereinigungen automatisch. Die Übersicht prüft alle drei Sekunden auf Änderungen und behält den Quellenfilter bei.
- Auf anderen Seiten und in ausgeblendeten Tabs pausiert die Prüfung. Beim Zurückkehren wird die Übersicht direkt neu geladen. Falls die Verbindung kurz ausfällt, bleiben die letzten Daten sichtbar.

## v1.2.1

- **Im Transit** zählt vorhandene Dateien anhand der Radarr- und Sonarr-Aufträge. Historische Größenangaben, wiederverwendete Pfade und alte Sonarr-Übergabemeldungen verfälschen die Summe nicht mehr. Die Auftragsdetails erklären fehlende oder nicht prüfbare Dateien.
- **Ohne Zuordnung** zeigt die Aufteilung nach Dienst. Bei fehlenden Namen helfen der gespeicherte Client-Typ und passende ältere Importmeldungen. Blackholes mit unbekanntem Client bleiben getrennt von namentlich erkannten Quellen.
- Das P2-Logo sitzt direkt auf der Seitenleiste und passt sich dem hellen und dunklen Design an.

## v1.2.0

- Für Unraid und Compose gibt es das Linux-Image `ghcr.io/xelator23/arrporter:latest` und einen festen Tag pro Version. Das lokale Bauen bleibt möglich.
- [Gemeinsame Updates](docs/WEBUI.md#gemeinsame-updates) versorgen die Weboberfläche und die Skripte über denselben Container. Nach der einmaligen Umstellung der Pfade nutzen neue Importe die aktive Version unter `config/live`. Laufende Aufträge behalten ihre Skripte. Der integrierte Cleanup wechselt zwischen Durchläufen.
- In der [Auftragsansicht](docs/WEBUI.md#auftragsprotokoll) lässt sich das Protokoll direkt neben der ID öffnen und aktualisieren. Vertrauliche Angaben bleiben verborgen. Lange Logs zeigen bis zu 200 Zeilen.
- Das P2-Motiv verbindet GitHub-Banner, Logo, App-Icon und den Datenfluss in der Weboberfläche.

## v1.1.0

- Im Menü [Quellen](docs/WEBUI.md#quellen-verwalten) lassen sich bis zu 32 Einträge anlegen, umbenennen, neu zuordnen und entfernen. Die Einstellungen gelten für alle Browser. Die Standardquellen lassen sich wiederherstellen.
- Mehrere Blackholes lassen sich nach ihrem Clientnamen unterscheiden. Radarr protokolliert dafür ab dieser Version den geprüften Anzeigenamen. Sonarr liest ihn aus vorhandenen Importmeldungen. Ohne passenden Namen greift die Zuordnung nach Typ oder Gruppe.
- Die Auftragssuche findet auch Clientnamen und Quellen. Die Übersicht zeigt zusätzliche Quellen über **Weitere**. Unten links öffnet der Link mit GitHub-Symbol und Version das Repository.
- Die optionale `sources.json` bleibt beim Wechsel von uv zur Docker-Installation erhalten. Das Skriptpaket funktioniert weiterhin eigenständig.

## v1.0.0

- Vier [Linux-Pakete](README.md#linux-pakete) mit gemeinsamen Skripten und SHA-256-Prüfsummen. Die Skripte, die UI und das lokale Container-Image tragen dieselbe Versionsnummer.
- [Optionale Weboberfläche](docs/WEBUI.md) mit Energiering und P2-Logo, Aufträgen, Namensprüfung, getrennten Filtern, Cleanup und Staffelprüfung. Start unter Unraid, Docker Compose oder uv.
- Der Livebetrieb verwendet HTTP ohne Anmeldung. Die UI ist nur für lokale oder vertrauenswürdige Netze vorgesehen. Wer die Testversion verwendet hat, sollte die neue Instanz separat auf Port 8781 einrichten.
- Die Docker-Vorbereitung sichert bestehende Konfigurationen und erhält ihre bisherigen Pfade über relative Links.

## Dezember 2026

### 31. Dezember – Sonarr-Staffeln mit fehlender Abschlussmeldung

ArrPorter gleicht Einzelmeldungen, reguläre Folgen, aktuelle Datei-IDs und Importhistorie ab. Der gemeinsame Hintergrundprozess prüft offene Staffelpacks unabhängig vom Cleanup. Der Standard `manual` erfordert eine Freigabe. Die [Webansicht und die CLI](docs/PACK-RECOVERY.md) verwenden dieselben Prüfungen.

### 30. Dezember – Lose Sample-Videos beim srrDB-Abgleich

Radarr und Sonarr verlangen keine separat gelisteten Sample-Videos wie `film-1080p-sample.mkv` mehr. Das Joblog nennt übersprungene Dateien. Die Prüfung des Hauptvideos und der Begleitdateien bleibt aktiv. [Erkennungsregeln](docs/ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe)

### 30. Dezember – Sonarr verlinkt Extras im Staffelordner

Sonarr verlinkt NFOs, Untertitel und IFO-Dateien jetzt auch im Upload-Modus im Ordner der importierten Folgen. Beide Modi verwenden Hardlinks für lokale Extras. Download, Transit und Bibliothek müssen auf demselben Dateisystem liegen. [Einstellungen und Beispiel](docs/SONARR.md#extras-im-staffelordner)

### 29. Dezember – Nachgeladene Radarr-NFOs im Download und in der Bibliothek

Bei SABnzbd, NZBGet und Usenet Blackhole ersetzt ArrPorter im Radarr-Livebetrieb eine vorhandene NFO mit abweichender CRC32 am ursprünglichen Downloadpfad. Fehlt die Datei, legt ArrPorter dort keine an. Quell-Torrents bleiben unverändert. Filmordner, Auftragsverzeichnis und Transit teilen sich die geprüfte Original-NFO von srrDB über Hardlinks. [Details und Verhalten bei Upgrades](docs/RADARR.md#srrdb-im-probelauf-prüfen)

### 29. Dezember – Originalnamen im Transit und IFO-Dateien

Radarr und Sonarr ordnen umbenannte Videos und Extras anhand eindeutiger CRC32-Werte zu. Endung und relativer Unterordner müssen passen. Bei genau einer verbleibenden lokalen und einer erwarteten NFO im selben Verzeichnis kann ArrPorter auch bei abweichendem Namen und Inhalt das geprüfte Original nachladen. IFO-Dateien werden jetzt zusammen mit den bereits unterstützten SUP-Dateien erfasst und gegen srrDB geprüft. [Regeln und Beispiele](docs/ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe)

### 29. Dezember – Untertitel in Subs-SRR mit Wiederherstellungsdaten

Radarr und Sonarr können Subs-SRR-Dateien mit RAR-Metadaten vom Typ `0x7a` auswerten. Der bisherige Abbruch bei einem solchen Wiederherstellungseintrag entfällt. ArrPorter prüft weiterhin Namen, Pfade und CRC32 aller aufgeführten Untertitel, einschließlich separater IDX/SUB-Paare für erzwungene Untertitel. [So funktioniert der Abgleich](docs/ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe)

### 29. Dezember – MKV-Schreibweise bei Radarr und Sonarr

Wenn xREL eine andere Groß- und Kleinschreibung vorschlägt, hat der eindeutige Dateiname in der srrDB-Liste Vorrang. So kann im Ordner `Film.2020-GROUP` die Datei `film.2020-group.mkv` liegen. Pfad und CRC32 müssen stimmen. Ohne srrDB-Eintrag bleibt der xREL-Vorschlag bestehen. [Prüfregeln](docs/ANLEITUNG.md#xrel-schreibweise-der-mkv) · [Änderung](https://github.com/Xelator23/ArrPorter/commit/eb875863fc6a687cf8e031f8d6cdca158465cd81)

### 28. Dezember – Lose Filme in Radarr

Bei einem Film direkt im gemeinsamen Downloadordner prüft ArrPorter nur passende Begleitdateien daneben. Fremde NFOs und Untertitel aus anderen Release-Ordnern bleiben unberührt. Ohne passende Extras und bei ausdrücklich fehlendem srrDB-Eintrag geht die Videodatei unabhängig von der Gruppe direkt in den Transit. [Beispiele](docs/RADARR.md#einzelne-filme-im-gemeinsamen-downloadordner) · [Änderung](https://github.com/Xelator23/ArrPorter/commit/17677279d040c6733d9622d6adb60e10456f391c)

### 26. Dezember – Alternative xREL-API

Bei HTTP 403 auf `api.xrel.to` wiederholt ArrPorter die Abfrage über `api-alternate.xrel.top`. Schlägt auch dieser Abruf fehl, stoppt die Übergabe. [Änderung](https://github.com/Xelator23/ArrPorter/commit/d44feeb07b3ebe9df93f60656d9b048f6807d002)

### 13. Dezember – Sonarr nur für Extras

Mit `SONARR_EXTRAS_ONLY=true` übernimmt Sonarr lokale NFOs und Untertitel in die Bibliothek, ohne eine externe API aufzurufen oder Videos zu übergeben. `SONARR_DRY_RUN=true` zeigt zuerst die geplanten Änderungen. [Einrichtung](docs/SONARR.md#nur-extras-ohne-upload) · [Änderung](https://github.com/Xelator23/ArrPorter/commit/dc888da21b26e1d23e6ce06ca8b3e85be6981a3a)

### 11. Dezember – xREL-Abgleich

ArrPorter prüft die Schreibweise passender MKV-Namen für den Transit anhand von xREL. Das Video in der Bibliothek behält seinen Namen. `XREL_CHECK=false` schaltet diesen Abgleich für beide Dienste aus. [Änderung](https://github.com/Xelator23/ArrPorter/commit/5f737f0c594344f50ba45e24caf93098fa989520)

### 9. Dezember – Strukturierte upPollo-Logs

Der Cleanup ordnet die Meldungen von upPollo v1.22.0 anhand der `upload_id` zu. Er unterstützt weiterhin das bisherige Logformat und prüft bereits vorhandene Tageslogs erneut. [Cleanup einrichten](docs/ANLEITUNG.md#5-cleanup-integriert-aktivieren) · [Änderung](https://github.com/Xelator23/ArrPorter/commit/78dfba8413e4db3a344207febc7f4b5b2e961b28)

### 4. Dezember – Screenshots im Hintergrund

Kündigt upPollo nach dem Upload weitere Screenshots an, wartet der Cleanup auf die Bestätigung für die jeweilige Torrent-ID und den Tracker. [Änderung](https://github.com/Xelator23/ArrPorter/commit/894f2ce6175932f504bef361f30bde195024d0f4)
