![ArrPorter im Xelavie-Stil – Radarr · Sonarr → upPollo](assets/arrporter-xelavie.png)

# ArrPorter

**Originalname bleibt. Release kommt an.** Radarr und Sonarr können Videos beim Import umbenennen. ArrPorter legt im Transit einen Hardlink mit dem ursprünglichen Dateinamen an und übergibt das Release an upPollo. Die Importskripte brauchen kein Docker; Bibliothek und Transit müssen Hardlinks auf demselben Dateisystem erlauben.

| Eingang | Was ArrPorter macht |
|---|---|
| Filmimport oder Upgrade | Aktuelle Extras übernehmen, Release prüfen und einen Auftrag übergeben. Untertitel inklusive IDX/SUB liegen im Transit unter `Subs/`; SFV wird nicht übernommen. |
| Einzelne Folge | Ursprünglichen Namen über die Sonarr-Historie rekonstruieren. Für bestimmte Gruppen kann genau eine MKV ohne Extras direkt übergeben werden. |
| [Sonarr nur für Extras](docs/SONARR.md#nur-extras-in-die-bibliothek-kopieren) | Mit `SONARR_EXTRAS_ONLY=true` lokale NFOs und Untertitel in den Ordner der importierten Folgen kopieren. Der Hook arbeitet dann ohne Netzwerkzugriff und ohne Upload. |
| Staffelpack | Einzelmeldungen sammeln, Vollständigkeit prüfen und das Pack einmal übergeben. Echte Episoden-Unterordner bleiben erhalten; eine doppelte identische äußere Ordnerebene wird normalisiert. |
| Integrierter automatischer Cleanup | Startet bei aktivierter Automatik mit dem Liveimport und prüft regelmäßig Tageslogs, Jobstatus und qBittorrent vor der Bereinigung. Läuft unter Linux und in Linux-Containern. |

**[Gemeinsame Konfiguration und Migration](docs/ANLEITUNG.md)** · [Radarr einrichten](docs/RADARR.md) · [Sonarr einrichten](docs/SONARR.md) · [Konfigurationsvorlage](arrporter.conf.example)

## MKV-Schreibweise mit xREL abgleichen

Radarr und Sonarr fragen vor srrDB nach einem passenden Scene- oder P2P-Eintrag bei xREL. Stimmt der MKV-Dateiname ohne Endung bis auf die Groß- und Kleinschreibung mit dem Release-Namen überein, schlägt xREL dessen Schreibweise für den Transit vor. **Bei einem Konflikt hat die eindeutige Schreibweise der MKV in der srrDB-Dateiliste Vorrang.** So kann der Ordner `Film.2020-GROUP` die Datei `film.2020-group.mkv` enthalten. Ohne srrDB-Eintrag gilt der xREL-Vorschlag. Die Bibliotheksdatei behält ihren Namen.

Bei HTTP 403 auf `api.xrel.to` wiederholt ArrPorter die Anfrage automatisch über die [offizielle alternative API](https://www.xrel.to/wiki/1681/API.html?lang=en_US) unter `api-alternate.xrel.top`. Scheitert auch diese Abfrage, stoppt die Übergabe.

Ohne xREL-Eintrag laufen die bisherigen Prüfungen weiter. Die anschließende srrDB-Prüfung kontrolliert die endgültig geplanten Namen und CRC-Prüfsummen. `XREL_CHECK=true` ist auch ohne Konfigurationseintrag aktiv. Mit `XREL_CHECK=false` lässt sich der Abgleich für beide Dienste abschalten. [Verhalten, Probelauf und Grenzen](docs/ANLEITUNG.md#xrel-schreibweise-der-mkv)

## srrDB-Prüfung vor dem Upload

Radarr und Sonarr fragen beim Import den exakten Release-Namen bei srrDB ab. Gibt es einen Eintrag, vergleicht ArrPorter die geplanten Originalnamen und Unterordner einschließlich Groß-/Kleinschreibung. Für jedes Video, jede NFO und jeden unterstützten Untertitel liest ArrPorter die Datei vollständig und vergleicht ihre CRC32 mit der Referenz. Das gilt auch im Probelauf.

| Meldung im Joblog | Was beim Import passiert |
|---|---|
| `srrDB OK` | Namen, Pfade und Prüfsummen stimmen. Der Import-Hook fährt fort. |
| `Original-NFO geladen und geprüft` | Eine bei srrDB gelistete NFO fehlt im Download oder hat eine andere CRC32. ArrPorter lädt sie für genau dieses Release und übernimmt sie unter ihrem Originalnamen, sobald die CRC32 stimmt. |
| `fehlt`, `unerwarteter Name/Pfad` oder `CRC32 weicht ab` | ArrPorter stoppt vor der Übergabe an upPollo. Das Log nennt die betroffene Datei und bei einem CRC32-Fehler beide Prüfwerte. |
| `Kein Eintrag` | Das Release wird mit den lokalen Prüfungen weiterverarbeitet. Das gilt auch für P2P-Releases ohne srrDB-Eintrag. |

Liegt ein Radarr-Film direkt im gemeinsamen Downloadordner und meldet srrDB `Kein Eintrag`, landet das Video ohne passende Extras [direkt im Transit](docs/RADARR.md#einzelne-filme-im-gemeinsamen-downloadordner). ArrPorter übernimmt dabei keine Dateien aus den Unterordnern anderer Filme.

Ist srrDB nicht erreichbar oder fehlt eine benötigte Referenz-Prüfsumme in einem bekannten Release, stoppt die Übergabe ebenfalls. [Details zum srrDB-Abgleich](docs/ANLEITUNG.md#srrdb-abgleich-vor-der-übergabe)

## Konfiguration und Probelauf

Adressen und Zugangsdaten stehen einmal in der privaten `arrporter.conf`. Jeder Dienst hat seine eigene `filters.conf`, seinen Transitpfad und seinen eigenen Schalter für den Probelauf.

Beide Dienste starten in der Vorlage im Probelauf. ArrPorter prüft Radarr-Extras in einem temporären Verzeichnis. Sonarr sichert Extras für das spätere Sammelereignis. Der reguläre Bibliotheksimport durch Radarr oder Sonarr findet in beiden Fällen statt.

Mit `RADARR_AUTO_CLEANUP=true` bzw. `SONARR_AUTO_CLEANUP=true` startet der Import-Hook einen eigenen Hintergrundprozess. `CLEANUP_INTERVAL=600` prüft alle zehn Minuten. `UPPOLLO_LOG_DIR` muss aus Sicht des Dienstes auf die lesbaren upPollo-Tageslogs zeigen. Die Aktivierung und der Wechsel vom bisherigen Unraid-Zeitplan sind beschrieben. [Cleanup einrichten](docs/ANLEITUNG.md#5-cleanup-integriert-aktivieren)

Bei angekündigten Hintergrund-Screenshots wartet der Cleanup zusätzlich auf deren Bestätigung für die jeweilige Torrent-ID und den Tracker. Erst danach folgen die bestehenden Ziel- und Dateiprüfungen.

Die Logauswertung unterstützt auch upPollo **v1.22.0**: Strukturierte Meldungen werden über ihre `upload_id` zugeordnet; `upload finished` mit `outcome=success` bestätigt den Hauptupload. Alte Logs bleiben unterstützt. Ein Update von ArrPorter wertet auch bereits vorhandene Tageslogs erneut aus; ein erneuter Upload ist dafür nicht nötig.

ArrPorter ist eigenständig. Die Installation von upPollo, Tracker, Indexer und Download-Clients gehört nicht zum Paket.
