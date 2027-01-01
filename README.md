![ArrPorter · P2 Datenfluss](assets/arrporter-banner.png)

# ArrPorter v1.3.4

**Originalname bleibt. Release kommt an.** Radarr und Sonarr dürfen deine Videos beim Import umbenennen. ArrPorter stellt das Release unter den geprüften Originalnamen für upPollo bereit. Die Videos im Transit sind Hardlinks auf die Bibliotheksdateien. Dafür müssen Bibliothek und Transit auf demselben Dateisystem liegen.

[Installation](docs/ANLEITUNG.md) · [Radarr](docs/RADARR.md) · [Sonarr](docs/SONARR.md) · [Weboberfläche](docs/WEBUI.md) · [Updates](docs/ANLEITUNG.md#7-updates-und-bestehende-installationen) · [Änderungsverlauf](CHANGELOG.md)

## Was ist neu?

**v1.3.4** verbessert [manuelle Radarr-Importe aus dem Blackhole](docs/RADARR.md#manueller-import-aus-dem-blackhole). Bei kurzen MKV-Namen sucht ArrPorter den vollständigen Release-Namen in den Importdaten, im ursprünglichen Pfad und über die Radarr-API. Bei Bedarf kann srrDB die MKV anhand von Dateigröße und CRC32 eindeutig zuordnen. Auch deutsche Untertitelpaare mit `_ger` und `_ger_forced` werden erkannt.

**Ein früherer Auftrag ist noch offen?** [Prüfe zuerst die alte Übergabe](docs/RADARR.md#frühere-übergabe-prüfen). Ein Update lässt vorhandene Transitordner bestehen und löst keinen erneuten Upload aus.

## Linux-Pakete

Wähle ein Paket. Alle vier enthalten dieselben Importskripte für Radarr und Sonarr, den Cleanup und die Kommandozeile für die Staffelprüfung. Für die Skripte allein brauchst du weder Docker noch einen Webserver.

| Download | Einrichtung |
|---|---|
| [Nur Skripte](https://github.com/Xelator23/ArrPorter/releases/download/v1.3.4/ArrPorter-v1.3.4-scripts.tar.gz) | [Importskripte unter Linux](docs/ANLEITUNG.md) |
| [Skripte und Unraid-Vorlage](https://github.com/Xelator23/ArrPorter/releases/download/v1.3.4/ArrPorter-v1.3.4-unraid.tar.gz) | [Unraid mit :latest und P2-Icon](docs/WEBUI.md#1-unraid-mit-vorlage) |
| [Skripte und Docker Compose](https://github.com/Xelator23/ArrPorter/releases/download/v1.3.4/ArrPorter-v1.3.4-compose.tar.gz) | [Compose mit eigener .env](docs/WEBUI.md#2-docker-compose-unter-linux) |
| [Skripte und uv](https://github.com/Xelator23/ArrPorter/releases/download/v1.3.4/ArrPorter-v1.3.4-uv.tar.gz) | [Nativ starten, optional mit systemd](docs/WEBUI.md#3-nativ-unter-linux-mit-uv) |

[Release und SHA256SUMS](https://github.com/Xelator23/ArrPorter/releases/tag/v1.3.4) · Installierte Version mit `bash sonarr/sonarr-uppollo.sh --version` oder `bash radarr/radarr-import-chain.sh --version` prüfen.

## Erste Schritte

1. **Pfade einrichten.** Prüfe, ob die [Dienste auf dieselben Daten zugreifen](docs/ANLEITUNG.md#1-voraussetzungen-und-pfade). Unter Linux kannst du die Skripte direkt ausführen. Für Unraid und Compose gibt es ein [gemeinsames Update für UI und Skripte](docs/WEBUI.md#gemeinsame-updates) über `ghcr.io/xelator23/arrporter:latest`.
2. **Verbindungen konfigurieren.** Trage Adressen und Zugangsdaten in die private [`arrporter.conf`](arrporter.conf.example) oder in der Weboberfläche ein. Die Filter für [Radarr](radarr/filters.conf.example) und [Sonarr](sonarr/filters.conf.example) bleiben getrennt.
3. **Skript eintragen.** Wähle in Radarr oder Sonarr **Einstellungen → Verbindungen → Custom Script**. Verwende pro Instanz [genau einen Skriptpfad](docs/ANLEITUNG.md#4-arr-verbindungen-und-erster-import). Unter **Test** prüfst du die Verbindung zu upPollo, beim Sonarr-Modus „Nur Extras“ die lokale Konfiguration.
4. **Echten Import im Probelauf prüfen.** Lass den Testmodus zunächst an. Kontrolliere Release-Name, Extras und Transitpfad im Auftragsprotokoll. Schalte den gewünschten Dienst erst danach live und [richte den Cleanup ein](docs/ANLEITUNG.md#5-cleanup-integriert-aktivieren).

## Optionale Weboberfläche

Die [Weboberfläche](docs/WEBUI.md) verwendet dieselben Einstellungen wie die Skripte. Du kannst [mehrere Instanzen](docs/INSTANZEN.md) wie Radarr 4K und Sonarr Anime einrichten, [Quellen benennen](docs/WEBUI.md#quellen-verwalten) und mehrere Blackholes nach Client unterscheiden. Die Übersicht aktualisiert Aufträge und [Transitbestand](docs/WEBUI.md#transitbestand) automatisch.

> **HTTP ohne Anmeldung auf Port 8781.** Jeder mit Zugriff kann Einstellungen ändern und Übergaben auslösen. Verwende die UI nur lokal oder im vertrauenswürdigen Heimnetz.

![ArrPorter mit P2-Logo, Energiering und Aufträgen aus Beispieldaten](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.4/assets/dashboard.png)

## Weitere Funktionen

| Aufgabe | Anleitung |
|---|---|
| Film und Serie erkennen | [Bibliothekstitel und Cover](docs/WEBUI.md#bibliothekstitel-und-cover) mit Angaben wie „Staffel 3 Pack“ oder „Staffel 3 Folge 11“ |
| Abbrüche verstehen | [Fehlergründe](docs/WEBUI.md#filmtitel-und-fehlergründe) und [Protokoll zur Auftrags-ID](docs/WEBUI.md#auftragsprotokoll) öffnen |
| Download ohne eigenen Ordner verarbeiten | [Lose Filme in Radarr](docs/RADARR.md#einzelne-filme-im-gemeinsamen-downloadordner) von benachbarten Downloads trennen |
| NFOs und Untertitel prüfen | [Original-NFO per CRC32 auswählen](docs/ANLEITUNG.md#mehrere-lokale-nfos) und [Untertitel ohne Referenz-CRC lokal prüfen](docs/ANLEITUNG.md#lokale-untertitelprüfung) |
| Extras in der Bibliothek behalten | [Radarr-NFOs](docs/RADARR.md#srrdb-im-probelauf-prüfen) und [Sonarr-Extras im Staffelordner](docs/SONARR.md#extras-im-staffelordner) einrichten |
| Sonarr wartet auf „On Import Complete“ | [Staffel prüfen und manuell freigeben](docs/PACK-RECOVERY.md), wahlweise in der UI oder im Terminal |
| Transit bleibt nach der Übergabe bestehen | [Cleanup ohne Löschung prüfen](docs/ANLEITUNG.md#cleanup-prüfen) und die Rückmeldung einordnen |

## Was passiert beim Import?

| Eingang | Was ArrPorter macht |
|---|---|
| Filmimport oder Upgrade | Aktuelle Extras übernehmen, Release prüfen und einen Auftrag übergeben. Untertitel und Begleitdateien wie IDX, SUB, IFO und SUP liegen im Transit unter `Subs/`. SFV bleibt außen vor. |
| Einzelne Folge | Ursprünglichen Namen über die Sonarr-Historie rekonstruieren. Für [bestimmte Gruppen](docs/ANLEITUNG.md#wann-entsteht-ein-release-ordner) kann genau eine MKV ohne Extras direkt übergeben werden. |
| [Sonarr nur für Extras](docs/SONARR.md#nur-extras-ohne-upload) | Mit `SONARR_EXTRAS_ONLY=true` lokale NFOs, Untertitel und IFOs im Ordner der importierten Folgen per Hardlink verknüpfen. Der Hook arbeitet dann ohne Netzwerkzugriff und ohne Upload. |
| Staffelpack | Einzelmeldungen sammeln, Vollständigkeit prüfen und das Pack einmal übergeben. Echte Episoden-Unterordner bleiben erhalten. Zwei gleichnamige äußere Ordner werden zu einem zusammengefasst. |
| Integrierter automatischer Cleanup | Startet bei aktivierter Automatik mit dem Liveimport und prüft regelmäßig Tageslogs, Jobstatus und qBittorrent vor der Bereinigung. Läuft unter Linux und in Linux-Containern. |

## MKV-Schreibweise mit xREL abgleichen

Sobald der Release-Name feststeht, fragt ArrPorter bei aktiviertem xREL-Abgleich dessen Schreibweise ab. Stimmt der Name bis auf die Groß- und Kleinschreibung mit dem MKV-Dateinamen ohne Endung überein, schlägt ArrPorter die Schreibweise von xREL für den Transit vor. Die Bibliotheksdatei behält ihren Namen.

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

Mit `RADARR_DRY_RUN=true` und `SONARR_DRY_RUN=true` prüft ArrPorter einen echten Import ohne Übergabe an upPollo. Der Bibliotheksimport läuft normal weiter. ArrPorter prüft Radarr-Extras in einem temporären Verzeichnis und sichert Sonarr-Extras für das spätere Sammelereignis. [Probelauf auswerten und live schalten](docs/ANLEITUNG.md#4-arr-verbindungen-und-erster-import)

## Automatischer Cleanup

Bei Radarr bedeutet `HTTP 2xx`, bei Sonarr `QUEUED`, dass upPollo die Anfrage angenommen hat. Der Transit bleibt bestehen, bis ArrPorter den Abschluss im upPollo-Protokoll und die Zieldateien in qBittorrent bestätigt hat. Für abgelehnte Duplikate gelten [eigene Prüfungen](docs/ANLEITUNG.md#5-cleanup-integriert-aktivieren).

Mit `RADARR_AUTO_CLEANUP=true` bzw. `SONARR_AUTO_CLEANUP=true` startet der jeweilige Dienst die Automatik beim Liveimport. `CLEANUP_INTERVAL=600` bedeutet alle zehn Minuten. Die Dienste benötigen Lesezugriff auf die Tageslogs unter `UPPOLLO_LOG_DIR`.

[Cleanup einrichten und prüfen](docs/ANLEITUNG.md#5-cleanup-integriert-aktivieren) · [Offene Radarr-Aufträge](docs/RADARR.md#frühere-übergabe-prüfen) · [Fehlerdiagnose](docs/ANLEITUNG.md#6-diagnose-und-wiederanlauf)

ArrPorter ist eigenständig. Die Installation von upPollo, Tracker, Indexer und Download-Clients gehört nicht zum Paket.
