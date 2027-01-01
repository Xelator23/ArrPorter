![ArrPorter · P2 Datenfluss](assets/arrporter-banner.png)

# ArrPorter v1.3.4

**Originalname bleibt. Release kommt an.** Radarr und Sonarr können Videos beim Import umbenennen. ArrPorter legt im Transit einen Hardlink mit dem ursprünglichen Dateinamen an und übergibt das Release an upPollo. Das funktioniert unter Linux mit und ohne Docker. Bibliothek und Transit müssen Hardlinks auf demselben Dateisystem erlauben.

**[Installation](docs/ANLEITUNG.md)** · [Radarr](docs/RADARR.md) · [Sonarr](docs/SONARR.md) · [Konfigurationsvorlage](arrporter.conf.example) · [Update und Migration](docs/ANLEITUNG.md#7-updates-und-bestehende-installationen) · [Änderungsverlauf](CHANGELOG.md)

## Linux-Pakete

Wähle ein Paket. Alle vier enthalten dieselben Importskripte für Radarr und Sonarr, den Cleanup und die Kommandozeile für die Staffelprüfung. Für die Skripte allein brauchst du weder Docker noch einen Webserver.

| Download | Einrichtung |
|---|---|
| [Nur Skripte](https://github.com/Xelator23/ArrPorter/releases/download/v1.3.4/ArrPorter-v1.3.4-scripts.tar.gz) | [Importskripte unter Linux](docs/ANLEITUNG.md) |
| [Skripte und Unraid-Vorlage](https://github.com/Xelator23/ArrPorter/releases/download/v1.3.4/ArrPorter-v1.3.4-unraid.tar.gz) | [Unraid mit :latest und P2-Icon](docs/WEBUI.md#1-unraid-mit-vorlage) |
| [Skripte und Docker Compose](https://github.com/Xelator23/ArrPorter/releases/download/v1.3.4/ArrPorter-v1.3.4-compose.tar.gz) | [Compose mit eigener .env](docs/WEBUI.md#2-docker-compose-unter-linux) |
| [Skripte und uv](https://github.com/Xelator23/ArrPorter/releases/download/v1.3.4/ArrPorter-v1.3.4-uv.tar.gz) | [Nativ starten, optional mit systemd](docs/WEBUI.md#3-nativ-unter-linux-mit-uv) |

[Release und SHA256SUMS](https://github.com/Xelator23/ArrPorter/releases/tag/v1.3.4) · Installierte Version mit `bash sonarr/sonarr-uppollo.sh --version` oder `bash radarr/radarr-import-chain.sh --version` prüfen.

## Optionale Weboberfläche

In der [Weboberfläche](docs/WEBUI.md) richtest du Radarr, Sonarr, upPollo und qBittorrent ein. Du kannst mehrere [Instanzen](docs/INSTANZEN.md) mit eigenen Filtern, Skriptpfaden und Transitordnern betreiben. Skripte und Oberfläche lesen dieselben Dateien.

> **HTTP ohne Anmeldung auf Port 8781.** Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende die UI nur lokal oder im vertrauenswürdigen Heimnetz.

![ArrPorter mit P2-Logo, Energiering und Aufträgen aus Beispieldaten](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.4/assets/dashboard.png)

## Was ist neu?

- **[Manuelle Radarr-Importe aus dem Blackhole](docs/RADARR.md#manueller-import-aus-dem-blackhole)** – ArrPorter ermittelt den vollständigen Release-Namen auch bei kurzen MKV-Namen. Fehlt der Name in den Importdaten, im Dateipfad und in Radarr, kann die srrDB-Suche das Video über die CRC32 zuordnen.
- **Untertitel und offene Aufträge** – Die Endungen `_ger` und `_ger_forced` werden erkannt. Ein noch offener Auftrag unter dem Kurznamen schützt vor einer zweiten Übergabe.

## Weitere Funktionen

- **[Schreibweise im Transit](docs/ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe)** – Radarr und Sonarr übernehmen den bestätigten srrDB-Namen für den Transitordner. Eine Weiterleitung von `German` auf `GERMAN` kann ArrPorter jetzt prüfen und verarbeiten.
- **[Staffelpack oder Einzelfolge](docs/WEBUI.md#bibliothekstitel-und-cover)** – Die Weboberfläche zeigt beispielsweise „Staffel 3 Pack“ oder „Staffel 3 Folge 11“. Du kannst auch nach diesen Angaben suchen.

- **[Untertitel im Transit](docs/ANLEITUNG.md#lokale-untertitelprüfung)** – Radarr legt Untertitel unter `Subs/` ab. Auch wenn srrDB `SUBS/` oder `subs/` meldet, erkennt ArrPorter passende Spuren. Lose Untertitel bleiben im Filmordner neben der MKV.
- **[NFO-Auswahl per CRC32](docs/ANLEITUNG.md#mehrere-lokale-nfos)** – Bei mehreren NFOs im gleichen Ordner und einer eindeutigen srrDB-Vorgabe übernehmen Radarr und Sonarr die passende Datei. Nur wenn keine passt, lädt ArrPorter das Original.
- **[srrDB-Fehler im Auftrag](docs/WEBUI.md#filmtitel-und-fehlergründe)** – Die Details zeigen fehlende Dateien, abweichende Prüfsummen und Konflikte bei der Zuordnung direkt an.
- **[Mehrere Instanzen](docs/INSTANZEN.md)** – Zum Beispiel Radarr 4K und Sonarr Anime. Bestehende Verbindungen und Pfade bleiben erhalten. Neue Instanzen lassen sich auch ohne UI einrichten.
- **[Einstellungen](docs/WEBUI.md#bedienung-und-erster-test)** – Verbindungen testen, Pfade eintragen, Filter übernehmen und Betriebsarten wählen. Gespeicherte Schlüssel bleiben im Backend.
- **[Bibliothekstitel und Cover](docs/WEBUI.md#bibliothekstitel-und-cover)** – Die Aufträge zeigen nach Möglichkeit das passende Film- oder Staffelposter. Du kannst die Titelsprache wählen und den Release-Namen in den Details nachsehen.
- **[Lokale Untertitelprüfung](docs/ANLEITUNG.md#lokale-untertitelprüfung)** – Führt srrDB nur das Untertitelarchiv auf oder fehlt einer Untertiteldatei die CRC32, prüfen Radarr und Sonarr die passenden Dateien lokal. Das Protokoll weist auf die eingeschränkte Prüfung hin.
- **[Filmtitel und Fehlergründe](docs/WEBUI.md#filmtitel-und-fehlergründe)** – Die Liste zeigt Titel, Jahr und einen kurzen Grund auch bei frühen Radarr-Abbrüchen. Die Auftragsdetails erklären die Ursache. Ausgeschlossene Quelltracker erscheinen als **Übersprungen**.
- **[Letzte Aufträge](docs/WEBUI.md#automatische-aktualisierung)** – Die offene Übersicht erkennt neue Importe, Statuswechsel und Cleanup-Läufe automatisch. Die Transitsumme aktualisiert sich mit der Liste. Deine Quellenauswahl bleibt erhalten.
- **[Aktueller Transitbestand](docs/WEBUI.md#transitbestand)** – Die Übersicht zählt die tatsächlich vorhandenen Dateien der geladenen Aufträge. Wenn mehrere Übergaben denselben Pfad nutzen, zählt er nur einmal. Die Auftragshistorie bleibt erhalten.
- **[Quellen](docs/WEBUI.md#quellen-verwalten)** – Die UI erkennt bei älteren Importen auch passende Client-Typen und zeigt, wie viele Aufträge pro Dienst noch keine Zuordnung haben.

- **[Ein Update für UI und Importskripte](docs/WEBUI.md#gemeinsame-updates)** – Unraid und Compose verwenden `ghcr.io/xelator23/arrporter:latest`. Stell Radarr und Sonarr einmal auf die Skripte unter `config/live` um. Ab dann aktiviert ein Container-Update die passende Version für beide Dienste und den Cleanup. Wer eine Version festlegen möchte, verwendet zum Beispiel `:1.3.4`.
- **[Auftragsprotokoll](docs/WEBUI.md#auftragsprotokoll)** – Öffne in den Auftragsdetails neben der ID die letzten Meldungen von Radarr oder Sonarr. Die ID lässt sich direkt kopieren. Vertrauliche Angaben werden ausgeblendet.
- **P2 Datenfluss** – [Logo](assets/arrporter-logo.png), [App-Icon](assets/arrporter-icon.png) und [Banner](assets/arrporter-banner.png) verwenden das gemeinsame Motiv mit dem goldenen und blauen Datenstrom.

- **[Quellen verwalten](docs/WEBUI.md#quellen-verwalten)** – Benenne Quellen um, lege eigene an und unterscheide mehrere Blackholes nach dem Clientnamen. Die Namen gelten für die Übersicht, die Aufträge und die Suche. Beim Entfernen einer Quelle bleiben alle Importe und Dateien erhalten.
- **Direkt zum Repository** – Das GitHub-Symbol und die Versionsnummer unten links öffnen ArrPorter auf GitHub. Auf dem Handy findest du den Link im Menü.
- **Fehlender Sonarr-Abschluss** – Die neue [Auftragsansicht und CLI](docs/PACK-RECOVERY.md) prüfen die regulären Folgen einer Staffel auch bei abweichender Scene-Nummerierung. Standardmäßig entscheidest du selbst über die Freigabe. Die Automatik ist optional.
- **Sonarr-Extras im Staffelordner** – ArrPorter [verlinkt NFOs und Untertitel](docs/SONARR.md#extras-im-staffelordner) jetzt auch beim Upload in der Bibliothek. Für die Hardlinks müssen Download, Transit und Serienordner auf demselben Dateisystem liegen.
- **NFO im Radarr-Downloadordner** – Bei SABnzbd, NZBGet und Usenet Blackhole [ersetzt ArrPorter eine abweichende NFO](docs/RADARR.md#srrdb-im-probelauf-prüfen) im Livebetrieb durch das CRC32-geprüfte srrDB-Original. Quell-Torrents bleiben unverändert.
- **Originalnamen per CRC32** – Auch bei komplett umbenannten Dateien kann ArrPorter die [srrDB-Namen im Transit wiederherstellen](#srrdb-prüfung-vor-dem-upload). Dazu müssen Prüfsumme, Endung und Unterordner eindeutig passen.
- **Weitere Begleitdateien** – Radarr und Sonarr übernehmen jetzt auch `.ifo`. Die Prüfung umfasst sowohl `.ifo` als auch `.sup`, einschließlich Einträgen in der Subs-SRR.
- **Lose Filme in Radarr** – ArrPorter lässt Extras anderer Downloads im gemeinsamen Ordner liegen. Ohne passende Extras und ohne srrDB-Eintrag geht das Video [direkt in den Transit](docs/RADARR.md#einzelne-filme-im-gemeinsamen-downloadordner).
- **xREL bei HTTP 403** – ArrPorter versucht die Abfrage automatisch über die alternative API. Dafür ist keine Änderung in `arrporter.conf` nötig.

## Was passiert beim Import?

| Eingang | Was ArrPorter macht |
|---|---|
| Filmimport oder Upgrade | Aktuelle Extras übernehmen, Release prüfen und einen Auftrag übergeben. Untertitel und Begleitdateien wie IDX, SUB, IFO und SUP liegen im Transit unter `Subs/`. SFV bleibt außen vor. |
| Einzelne Folge | Ursprünglichen Namen über die Sonarr-Historie rekonstruieren. Für [bestimmte Gruppen](docs/ANLEITUNG.md#wann-entsteht-ein-release-ordner) kann genau eine MKV ohne Extras direkt übergeben werden. |
| [Sonarr nur für Extras](docs/SONARR.md#nur-extras-ohne-upload) | Mit `SONARR_EXTRAS_ONLY=true` lokale NFOs, Untertitel und IFOs im Ordner der importierten Folgen per Hardlink verknüpfen. Der Hook arbeitet dann ohne Netzwerkzugriff und ohne Upload. |
| Staffelpack | Einzelmeldungen sammeln, Vollständigkeit prüfen und das Pack einmal übergeben. Echte Episoden-Unterordner bleiben erhalten. Zwei gleichnamige äußere Ordner werden zu einem zusammengefasst. |
| Integrierter automatischer Cleanup | Startet bei aktivierter Automatik mit dem Liveimport und prüft regelmäßig Tageslogs, Jobstatus und qBittorrent vor der Bereinigung. Läuft unter Linux und in Linux-Containern. |

## MKV-Schreibweise mit xREL abgleichen

ArrPorter fragt für Radarr und Sonarr zuerst xREL nach dem Release-Namen. Stimmt dieser bis auf die Groß- und Kleinschreibung mit dem MKV-Dateinamen ohne Endung überein, schlägt ArrPorter die Schreibweise von xREL für den Transit vor. Die Bibliotheksdatei behält ihren Namen.

Im folgenden Beispiel heißt das Release bei xREL `Film.2020-GROUP`. Beim Download war der MKV-Name komplett kleingeschrieben.

| Ergebnis der srrDB-Abfrage | Geplanter Dateiname im Transit |
|---|---|
| srrDB führt `film.2020-group.mkv` am selben relativen Pfad eindeutig auf und die CRC32 stimmt. | `film.2020-group.mkv` |
| srrDB meldet ausdrücklich `Kein Eintrag` für das Release. | `Film.2020-GROUP.mkv` gemäß xREL, sofern die lokalen Prüfungen erfolgreich sind |
| Die MKV ist mehrdeutig, der Unterordner weicht ab oder die CRC32 stimmt nicht. | Abbruch vor der Übergabe |

Bei HTTP 403 auf `api.xrel.to` wiederholt ArrPorter die Anfrage automatisch über die [offizielle alternative API](https://www.xrel.to/wiki/1681/API.html?lang=en_US) unter `api-alternate.xrel.top`. Scheitert auch diese Abfrage, stoppt die Übergabe.

Ohne xREL-Treffer läuft die srrDB-Prüfung mit den ursprünglichen Namen weiter. `XREL_CHECK=true` ist der Standard. `XREL_CHECK=false` deaktiviert nur xREL für beide Dienste. [Verhalten, Probelauf und Grenzen](docs/ANLEITUNG.md#xrel-schreibweise-der-mkv)

## srrDB-Prüfung vor dem Upload

Radarr und Sonarr fragen beim Import den exakten Release-Namen bei srrDB ab. Bei einem Treffer prüft ArrPorter die geplanten Pfade und alle verfügbaren CRC32-Werte. Für Videos und NFOs ist die Referenz-CRC32 Pflicht. Das gilt auch im Probelauf.

Weicht nur die Groß- und Kleinschreibung ab, übernimmt ArrPorter nach erfolgreicher Prüfung den srrDB-Namen für den **Transitordner**. So kann aus `Film.2021.German.1080P-GROUP` im Transit `Film.2021.GERMAN.1080P-GROUP` werden. Die Download- und Bibliotheksordner behalten ihre Namen.

Aus `Subs/Langer Filmtitel-forced.idx` kann im Transit `Subs/grp-film-forced.idx` werden, wenn beide Dateien dieselbe CRC32 haben und die Zuordnung in beide Richtungen eindeutig ist. Der Unterordner und die Dateiendung müssen übereinstimmen. Bei `Subs/` ignoriert ArrPorter die Groß- und Kleinschreibung des Ordnernamens und verwendet im Transit immer `Subs/`. Jede `.sub` wird separat geprüft. Video- und Untertiteldateien in der Bibliothek behalten ihre Namen.

| Meldung im Joblog | Was beim Import passiert |
|---|---|
| `Schreibweise für den Transitordner bestätigt` | ArrPorter verwendet den srrDB-Namen für Transit, Übergabe und Cleanup. |
| `MKV-Schreibweise hat Vorrang vor xREL` | ArrPorter verwendet den geprüften MKV-Namen aus der srrDB-Dateiliste. Die MKV kann anders geschrieben sein als der Ordner. |
| `Transitname laut CRC32` | Eine Datei mit abweichendem Namen wurde eindeutig zugeordnet. Das Log zeigt den bisherigen und den geplanten Namen. |
| `srrDB OK` | Namen, Pfade und Prüfsummen stimmen. Der Import-Hook fährt fort. |
| `srrDB WARNUNG: Untertitel nur lokal geprüft` | Die Untertitel haben die lokale Prüfung bestanden. Die Originalbytes aller Spuren lassen sich damit nicht bestätigen. Der Import-Hook fährt fort. |
| `Lokale NFO bestätigt, kein Download erforderlich` | ArrPorter hat unter mehreren NFOs eine mit passender CRC32 gefunden und verwendet sie unter dem Originalnamen. |
| `Original-NFO geladen und geprüft` | Die NFO fehlte oder keine lokale NFO hatte die erwartete CRC32. ArrPorter hat das Original bei srrDB abgerufen und geprüft. |
| `Mehrdeutige CRC32-Zuordnung` oder `Mehrdeutige NFO-Zuordnung` | Die Dateien lassen sich nicht eindeutig zuordnen. ArrPorter stoppt vor der Übergabe. |
| `fehlt`, `unerwarteter Name/Pfad` oder `CRC32 weicht ab` | ArrPorter stoppt vor der Übergabe an upPollo. Das Log nennt die betroffene Datei und bei einem CRC32-Fehler beide Prüfwerte. |
| `Kein Eintrag` | Das Release wird mit den lokalen Prüfungen weiterverarbeitet. Das gilt auch für P2P-Releases ohne srrDB-Eintrag. |

Ist srrDB nicht erreichbar, fehlen angekündigte Untertitel oder passt eine IDX nicht zur SUB, stoppt die Übergabe. [Details zum srrDB-Abgleich](docs/ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe)

## Konfiguration und Probelauf

Adressen und Zugangsdaten stehen einmal in der privaten `arrporter.conf`. Jeder Dienst hat seine eigene `filters.conf`, seinen Transitpfad und seinen eigenen Schalter für den Probelauf.

Mit `RADARR_DRY_RUN=true` und `SONARR_DRY_RUN=true` starten beide Dienste im Probelauf. **Test** prüft im Upload-Modus die upPollo-Verbindung. Erst ein echter Import prüft die Dateinamen und Extras. Dabei läuft der Bibliotheksimport normal weiter. ArrPorter prüft Radarr-Extras in einem temporären Verzeichnis und sichert Sonarr-Extras für das spätere Sammelereignis.

## Automatischer Cleanup

`HTTP 2xx` bei Radarr oder `QUEUED` bei Sonarr bestätigt die Annahme der Anfrage. Der Transit bleibt erhalten, bis der Cleanup den Abschluss und die Zieldateien geprüft hat. Für abgelehnte Duplikate gelten [eigene Prüfungen](docs/ANLEITUNG.md#5-cleanup-integriert-aktivieren).

Mit `RADARR_AUTO_CLEANUP=true` bzw. `SONARR_AUTO_CLEANUP=true` startet der Import-Hook einen eigenen Hintergrundprozess. `CLEANUP_INTERVAL=600` prüft alle zehn Minuten. `UPPOLLO_LOG_DIR` muss aus Sicht des Dienstes auf die lesbaren upPollo-Tageslogs zeigen. Die Aktivierung und der Wechsel vom bisherigen Unraid-Zeitplan sind beschrieben. [Cleanup einrichten](docs/ANLEITUNG.md#5-cleanup-integriert-aktivieren)

Bei angekündigten Hintergrund-Screenshots wartet der Cleanup zusätzlich auf deren Bestätigung für die jeweilige Torrent-ID und den Tracker. Erst danach folgen die bestehenden Ziel- und Dateiprüfungen.

Bei upPollo **v1.22.0** ordnet ArrPorter strukturierte Meldungen über ihre `upload_id` zu. `upload finished` mit `outcome=success` bestätigt den Hauptupload. Der Cleanup liest auch ältere Tageslogs beim nächsten Durchlauf erneut. Bereits übergebene Aufträge musst du dafür nicht erneut senden.

ArrPorter ist eigenständig. Die Installation von upPollo, Tracker, Indexer und Download-Clients gehört nicht zum Paket.
