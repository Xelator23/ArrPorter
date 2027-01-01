# ArrPorter unter Linux und in Containern einrichten

Für zusätzliche [Radarr- und Sonarr-Instanzen](INSTANZEN.md) kannst du dieselbe Installation nutzen.

**Skripte oder Skripte mit Weboberfläche?** Diese Anleitung richtet die eigenständig nutzbaren Skripte ein. Ab v1.0.0 kannst du danach die [optionale Oberfläche mit Unraid, Docker Compose oder uv](WEBUI.md) ergänzen. Sie arbeitet per HTTP ohne Anmeldung. Verwende sie nur auf dem lokalen Rechner oder in einem vertrauenswürdigen Heimnetz.

Radarr und Sonarr starten die Importskripte direkt als **Custom Script**. Bei einer nativen Linux-Installation trägst du dafür den absoluten Pfad zum jeweiligen Skript ein. Die Werkzeuge und Dateirechte müssen für den Benutzer verfügbar sein, unter dem Radarr bzw. Sonarr läuft. Zum manuellen Test führst du das Skript als dieser Benutzer aus, zum Beispiel im Projektordner mit `radarr_eventtype=Test bash radarr/radarr-import-chain.sh` oder `sonarr_eventtype=Test bash sonarr/sonarr-uppollo.sh`.

Die folgenden Mounts und Containerbefehle zeigen die Einrichtung auf **Unraid mit containerisierten Diensten**. Bei einer nativen Linux-Installation wählst du einen lokalen Installationspfad und führst die Skripte direkt als Dienstbenutzer aus. Der integrierte Cleanup läuft in derselben Umgebung wie der Import-Hook.

## 1. Voraussetzungen und Pfade

Für die Übergabe brauchst du einen funktionierenden Radarr- oder Sonarr-Import und einen upPollo-Server mit aktivierter API. Der Cleanup benötigt zusätzlich qBittorrent mit Web-API. Der jeweilige Dienst braucht Lesezugriff auf den ursprünglichen Download und die importierte Datei. upPollo und qBittorrent müssen Transit und endgültiges Seeding-Ziel unter den erwarteten Pfaden sehen. Für den integrierten Cleanup braucht der Dienst zusätzlich Zugriff auf die datierten upPollo-Logs und das Seeding-Ziel.

Wenn Sonarr ausschließlich lokale NFOs und Untertitel verlinken soll, folge der [Anleitung für den Extras-Modus](SONARR.md#nur-extras-ohne-upload). Dafür sind keine upPollo-Zugangsdaten erforderlich.

Beispiel für Docker-Pfadzuordnungen. Container-Namen und Hostordner sind Beispiele; die Containerpfade in der mittleren Spalte werden von den Befehlen unten verwendet.

| Unraid-Host | Container | Dienste |
|---|---|---|
| `/mnt/user/appdata/scripts` | `/scripts` | Radarr und Sonarr; Skripte les-/ausführbar. Zum Einrichten ggf. schreibbar. |
| Ein gemeinsamer Datenordner, z. B. `/mnt/user/data` | `/data` | Download-Client, Arr, upPollo und qBittorrent. Rechte passend zur jeweiligen Aufgabe. |
| upPollo-Logverzeichnis, z. B. `/mnt/user/appdata/uppollo/logs` | `/uppollo-logs` | Radarr und Sonarr, nur lesbar. Tagesdateien `upPollo_api_YYYY-MM-DD.log`. |

Lege Bibliothek, Transit und Seeding-Ziel als **getrennte** Verzeichnisse an. Bibliothek und Transit müssen Hardlinks erlauben. Für [Sonarr-Extras](SONARR.md#extras-im-staffelordner) muss auch der Downloadordner auf demselben Dateisystem liegen. Sonarr benötigt die Berechtigung, Hardlinks auf die Quelldateien anzulegen, sowie Schreibzugriff auf das Auftragsverzeichnis und den Staffelordner. Bei einem Fehler bricht ArrPorter ab, ohne auf Kopien auszuweichen.

Verwende in Docker möglichst einen gemeinsamen `/data`-Mount. Verschiedene Dateisysteme oder Mounts können `Invalid cross-device link` verursachen. Dieselben Containerpfade allein reichen nicht. Lege die Verzeichnisse vorab mit den passenden Rechten an. Lösche keine Dateien aus einem produktiven Transit, um einen Test zu wiederholen.

## 2. Skripte installieren

Für eine Neuinstallation kannst du den Git-Befehl unten verwenden oder eines der [vier Linux-Pakete](../README.md#linux-pakete) wählen. Bei einem Paket prüfst du den Download im selben Verzeichnis wie die heruntergeladene `SHA256SUMS` mit `sha256sum --check --ignore-missing SHA256SUMS`. Entpacke das gewählte Archiv mit `tar -xzf DATEINAME.tar.gz` in einen freien Ordner. Es enthält bereits das Verzeichnis `arrporter`. Überspringe dann die ersten beiden Zeilen und beginne bei `cd arrporter`.

Beispiel für eine Neuinstallation auf dem Unraid-Host

```bash
cd /mnt/user/appdata/scripts
git clone https://github.com/Xelator23/ArrPorter.git arrporter
cd arrporter
umask 077
cp -n arrporter.conf.example arrporter.conf
chmod 600 arrporter.conf
for app in radarr sonarr; do
    cp -n "$app/filters.conf.example" "$app/filters.conf"
    chmod 600 "$app/filters.conf"
done
find radarr sonarr upload_cleanup -type f -name '*.sh' -exec chmod 755 {} +
```

Beide Dienstbenutzer müssen die gemeinsame `arrporter.conf` lesen können. Bei gleicher UID genügt `0600` mit diesem Benutzer als Eigentümer. Bei verschiedenen UIDs verwende eine gemeinsame Gruppe und `0640`. Gib jeder App Leserechte auf ihre eigene Filterdatei. Beide Dienste erhalten Lesezugriff auf die API-Schlüssel in der gemeinsamen Datei. Prüfe die Rechte mit **Test** in beiden Oberflächen.

Für den vollen Funktionsumfang installiere in der Umgebung der Arr-Dienste Bash, **Python 3.11 oder neuer**, curl, jq, flock (util-linux), GNU coreutils, find, grep und awk. Die Radarr-Dateiprüfung verwendet [`hashlib.file_digest`](https://docs.python.org/3/library/hashlib.html#hashlib.file_digest). Bei Containern gehören zusätzliche Pakete ins Image oder dessen dokumentierten Init-Hook, damit sie nach einem Update verfügbar bleiben.

Für den optionalen Unraid-Host-Cleanup werden auf dem Host Docker-CLI, Bash, jq, awk, flock und GNU date benötigt.

## 3. Private Konfiguration

Bearbeite **nur die lokalen Kopien** `arrporter.conf` im Projektstamm und die zwei `filters.conf`. Sie sind ausführbare Bash-Konfiguration: Werte in einfache Anführungszeichen setzen, Schreibzugriff beschränken. Alle Adressen mit `.invalid` ersetzen. Zugangsdaten nie in Commits, Screenshots oder Fehlerberichte übernehmen.

| Einstellung | Wert |
|---|---|
| `UPPOLLO_URL` / `API_KEY` | Direkte URL inklusive `/api/upload` und Schlüssel des upPollo-Servers. |
| `RADARR_URL` / `RADARR_API_KEY` bzw. `SONARR_URL` / `SONARR_API_KEY` | Basisadresse der jeweiligen Arr-API, ohne `/api/v3`; Schlüssel unter Einstellungen → Allgemein. |
| `QBIT_URL`, `QBIT_USER`, `QBIT_PASS` | Basisadresse ohne abschließenden Slash und qBittorrent-Webzugang. Für Torrent-Quellprüfung und Cleanup. |
| `RADARR_TRANSIT_BASE` / `SONARR_TRANSIT_BASE` | Eigener Transit pro App. Bei bestehenden Installationen mit offenen Jobs den bestehenden Pfad behalten. |
| `CLIENT_UPLOAD_BASE` | Tatsächlicher endgültiger Speicherpfad in qBittorrent; für die Arr-Container unter demselben absoluten Pfad sichtbar. |
| `SPECIAL_GROUP` / `CLIENT_SPECIAL_BASE` | Optional: Gruppe, deren Name auch die qBittorrent-Kategorie ist, und deren Speicherort. Leer lassen für das Standardziel. In qBittorrent den Speicherpfad dieser Kategorie und die Torrent-Verwaltung passend einstellen. |
| `RADARR_BLACKHOLE_BASE` (Radarr) | Optionaler gemeinsamer Ordner für Film-Downloads. [Lose Videos und eigene Release-Ordner unterscheiden](RADARR.md#einzelne-filme-im-gemeinsamen-downloadordner). |
| `BLACKHOLE_BASE` (Sonarr) | Oberordner für abgeschlossene Blackhole-Downloads, aus Sicht von Sonarr. Bei diesem Client ist die ursprüngliche Downloadseite nicht verfügbar. |
| `RADARR_DRY_RUN` / `SONARR_DRY_RUN` | Zum Start `true`. Erst nach Prüfung auf `false` stellen. |
| `SONARR_EXTRAS_ONLY` | Mit `false` (Standard) verlinkt ArrPorter die geprüften Extras im Staffelordner und übergibt das Release an upPollo. Mit `true` verlinkt es ausschließlich [lokale Extras](SONARR.md#nur-extras-ohne-upload). Der Test bleibt dann lokal. |
| `XREL_CHECK` | Standard ist `true`. xREL schlägt die Schreibweise passender MKV-Namen vor. Ein eindeutiger, geprüfter Dateiname in der srrDB-Liste hat Vorrang. `false` deaktiviert nur die xREL-Abfrage für beide Dienste. |
| `SRRDB_CHECK` | Standard ist `true`. Aktiviert den [Dateiabgleich](#srrdb-abgleich-vor-der-übergabe), das Nachladen von Original-NFOs und bei Bedarf die [Suche nach einem fehlenden Radarr-Release-Namen](RADARR.md#manueller-import-aus-dem-blackhole). |

Beispiel-Filter: `EXCLUDED_GROUPS=('FuN' 'FUN-Low')` sperrt **beide** Endungen unabhängig von der Schreibweise. Kein führender Bindestrich; `FuN` allein sperrt `-FUN-Low` nicht. Persönliche Gruppen, die der Encoder separat übergibt, hier ergänzen. Weitere Optionen: gesperrte Quellen (`EXCLUDED_INDEXERS`), NFO-Pflicht je Gruppe, erlaubte Auflösungen und gesperrte Tags. Mindestens eine ausdrücklich erlaubte Auflösung muss erkannt werden. Eigene Filter vor dem Livebetrieb prüfen.

## 4. Arr-Verbindungen und erster Import

Dienstanleitungen mit den genauen Schritten und erwarteten Ergebnissen findest du unter [Radarr einrichten](RADARR.md) und [Sonarr einrichten](SONARR.md).

Trage den Pfad im jeweiligen Arr-Dienst unter **Einstellungen → Verbindungen → Custom Script** ein. Verwende nur eine Verbindung pro Instanz. Die Beispiele setzen voraus, dass der Projektordner im jeweiligen Container unter `/scripts/arrporter` liegt.

| Dienst | Eigenständig installierte Skripte | [Gemeinsame Docker-Updates](WEBUI.md#gemeinsame-updates) |
|---|---|---|
| Radarr | `/scripts/arrporter/radarr/radarr-import-chain.sh` | `/scripts/arrporter/config/live/radarr/radarr-import-chain.sh` |
| Sonarr | `/scripts/arrporter/sonarr/sonarr-uppollo.sh` | `/scripts/arrporter/config/live/sonarr/sonarr-uppollo.sh` |

- **Radarr** braucht **On Import** und **On Upgrade**. Je nach Oberfläche steht dort „On File Import/Upgrade“.
- **Sonarr** braucht **On Grab**, **On File Import**, **On File Upgrade** und **On Import Complete**.
- **Weitere Instanzen** erhalten [eigene Startskripte](INSTANZEN.md#beispiel-für-unraid-mit-gemeinsamen-updates).

In den beiden Testbefehlen unten steht `99:100` beispielhaft für UID und GID des jeweiligen Dienstes. Passe die Werte an deine Installation an. Für gemeinsame Docker-Updates verwende die Skriptpfade aus der rechten Spalte.

Kein zweites Extras-Skript parallel ausführen. Bei `SONARR_EXTRAS_ONLY=true` prüft **Test** in Sonarr nur die lokale Konfiguration. Im Upload-Modus testet **Test** auch die API-Verbindung ohne Medienpfad. Dabei entsteht kein Upload. ArrPorter wertet die Validierungsantwort von `/api/upload/check` aus und unterscheidet zwischen akzeptiertem Schlüssel und deaktivierter Authentifizierung. Nicht jede API-Version liefert dieselbe Antwort. Die Tracker-Regeln für ein konkretes Release werden erst beim Import geprüft.

```bash
docker exec --user 99:100 -e radarr_eventtype=Test Radarr bash /scripts/arrporter/radarr/radarr-import-chain.sh
docker exec --user 99:100 -e sonarr_eventtype=Test Sonarr bash /scripts/arrporter/sonarr/sonarr-uppollo.sh
```

1. Mit aktiviertem Probelauf ein Release importieren. Unter `TRANSIT_BASE/_logs/` nach `DRY RUN OK`, `SKIP` oder einer Fehlerursache sehen. ArrPorter prüft die Radarr-Extras im temporären Verzeichnis. Erst im Livebetrieb gleicht der Hook den NFO-Bestand im Filmordner ab. Ein Fehler beim srrDB-Abgleich lässt die Bibliotheks-NFOs erhalten. Findet die Chain im Download keine NFO, bewahrt sie eine vorhandene NFO mit dem Namen der aktuellen Videodatei im Filmordner. Sonarr speichert auch im Probelauf Ereignisse und sichert Extras unter `_events/`. Dabei entstehen keine neuen Extras im Staffelordner und kein Video-Transit.
2. Release-Name, Anzahl, Extras und Ziel prüfen. In Sonarr ist erst die Sammelmeldung für ein Staffelpack maßgeblich. Kein aktuelles Extra aus einem alten Bibliotheksrelease hinzumischen.
3. Für den gewünschten Dienst `RADARR_DRY_RUN=false` oder `SONARR_DRY_RUN=false` in der gemeinsamen Datei setzen. Bei einem neuen Import bedeutet `HTTP 2xx` (Radarr) bzw. `QUEUED` (Sonarr) nur die Annahme der Anfrage. Den tatsächlichen Erfolg in upPollo und qBittorrent prüfen.

### Wann entsteht ein Release-Ordner?

Im Regelfall legt ArrPorter einen Ordner an. Für die direkte Übergabe einer einzelnen Videodatei **ohne Extras** gelten folgende Ausnahmen.

| Dienst | Direkte Übergabe |
|---|---|
| Radarr und Sonarr | Genau eine MKV der Gruppe `snk`, `WeebPinn` oder `DRiFTKiNG` |
| Sonarr | Zusätzlich genau eine MKV von `ToonsHub` oder `Pudding-sama` |
| Radarr | Eine [lose MKV oder MP4 im gemeinsamen Downloadordner](RADARR.md#einzelne-filme-im-gemeinsamen-downloadordner), wenn srrDB keinen Eintrag hat oder der Abgleich deaktiviert ist. Die Ausnahme gilt unabhängig von der Gruppe. |

Die Groß- und Kleinschreibung der Gruppe spielt dabei keine Rolle. Gruppenfilter und NFO-Pflicht gelten weiter. Sobald eine NFO oder Untertitel mit in den Transit kommen, entsteht ein Release-Ordner. Das gilt auch für eine nachgeladene NFO.

### xREL-Schreibweise der MKV

Bei einem [manuellen Radarr-Import aus dem Blackhole](RADARR.md#manueller-import-aus-dem-blackhole) kann ArrPorter zunächst über srrDB den fehlenden Release-Namen ermitteln. Sobald der Name feststeht, prüft ArrPorter dessen Schreibweise über die öffentliche xREL-API. Es fragt zuerst [P2P](https://www.xrel.to/wiki/3697/api-p2p-rls-info.html) und bei ausdrücklich fehlendem Eintrag anschließend [Scene](https://www.xrel.to/wiki/1680/api-release-info.html) ab. Der xREL-Name dient ausschließlich als Referenz für die Groß- und Kleinschreibung. Der vollständige srrDB-Dateiabgleich folgt danach.

Wenn der Dateiname einer geplanten MKV **ohne Endung** bis auf Groß- und Kleinschreibung mit dem xREL-Release-Namen übereinstimmt, schlägt ArrPorter dessen Schreibweise vor. Für `example.2024.german.1080p-group.mkv` kann der Vorschlag etwa `Example.2024.German.1080p-GROUP.mkv` lauten. ArrPorter verwendet den endgültigen Namen beim Anlegen des Hardlinks im Transit. Die Bibliotheksdatei behält ihren Namen.

**Bei einem Konflikt mit dem xREL-Vorschlag zählt der geprüfte MKV-Dateiname bei srrDB.** Steht dort die kleingeschriebene MKV am selben relativen Ort, bleibt sie kleingeschrieben. Das gilt auch für die direkte Einzeldatei. Im Joblog erscheint nach erfolgreicher Prüfung `MKV-Schreibweise hat Vorrang vor xREL`. Auch vollständig andere Dateinamen kann der nachfolgende CRC32-Abgleich zuordnen. Ohne srrDB-Eintrag bleibt der xREL-Vorschlag erhalten.

Aus einem xREL-Eintrag allein lässt sich weder ein kurzer Dateiname wie `group-example.mkv` noch eine Episodennummer aus einem Staffelpack ableiten. Die Meldung `für diese MKV-Dateinamen lässt sich keine Korrektur ableiten` ist deshalb unkritisch. Ein abweichender **Release-Name** jenseits der Groß- und Kleinschreibung oder eine Namenskollision stoppt die Übergabe.

Antwortet `api.xrel.to` mit **HTTP 403**, fragt ArrPorter denselben Namen im selben Bereich über die [von xREL dokumentierte alternative API](https://www.xrel.to/wiki/1681/API.html?lang=en_US) ab. Im Joblog erscheint `xREL: HTTP 403 bei api.xrel.to. Wechsel zu api-alternate.xrel.top.` Auch eine anschließende Scene-Suche für diesen Release bleibt dort. Der nächste Import beginnt wieder bei der Hauptadresse. Der Wechsel ist in Radarr und Sonarr automatisch aktiv, solange der xREL-Abgleich eingeschaltet ist.

Fehlt der Release ausdrücklich in beiden xREL-Bereichen, erscheint ein Hinweis und die bisherigen Prüfungen laufen weiter. Ein zweiter HTTP 403, Rate-Limits (HTTP 429), anhaltende Netzwerkfehler und ungültige Antworten stoppen die Übergabe. Der Abgleich läuft auch beim echten Import im Probelauf. Die Test-Schaltfläche und der Sonarr-Modus `SONARR_EXTRAS_ONLY=true` rufen xREL nicht auf. Frühere abgebrochene Importe werden durch ein Update nicht automatisch wiederholt.

xREL bestätigt hier weder vollständige Extras noch Originalbytes. Seine NFO-API liefert [PNG-Bilder](https://www.xrel.to/wiki/6437/api-nfo-p2p-rls.html). Den Abgleich der Dateien und die Beschaffung von Original-NFOs übernimmt srrDB. In der gemeinsamen `arrporter.conf` ist `XREL_CHECK=true` voreingestellt. Zum Abschalten des xREL-Abgleichs `XREL_CHECK=false` setzen.

### srrDB-Abgleich vor der Übergabe

Beim fertigen Import fragt ArrPorter standardmäßig den exakten Release-Namen über die [srrDB-API](https://api.srrdb.com/v1/docs) ab. Der Abgleich läuft auch im Probelauf. Mit `SRRDB_CHECK=false` entfallen der externe Abgleich der Dateinamen und CRC32-Prüfsummen sowie das Nachladen von NFOs. Beim Skripttest in Radarr oder Sonarr fehlt ein Release-Name. Der Test überspringt deshalb den srrDB-Abgleich. In den Einstellungen der Weboberfläche kannst du die Verbindungen zu den Diensten einzeln prüfen.

**Schreibweise des Release-Ordners.** Weichen der gemeldete Release-Name oder der Ordnername nur in der Groß- und Kleinschreibung vom bestätigten srrDB-Eintrag ab, übernimmt ArrPorter nach erfolgreicher Prüfung den Namen aus srrDB für den Transit. Bei `Film.2021.German-GROUP` kann der geplante Pfad zum Beispiel `Film.2021.GERMAN-GROUP/film.2021.german-group.mkv` lauten. Die Schreibweise der MKV ergibt sich separat aus der Dateiliste. Der Download- und der Bibliotheksordner behalten ihre Namen. Bei direkter MKV-Übergabe entfällt der Ordnervergleich.

Für den Release-Namen akzeptiert ArrPorter genau eine HTTP-302-Weiterleitung innerhalb der srrDB-Detailabfrage, wenn sich ausschließlich die Groß- und Kleinschreibung ändert. Die Zielantwort muss diesen Namen exakt bestätigen. Ein leeres Ergebnis nach der Weiterleitung, ein anderer Release oder eine weitere Umleitung stoppen die Übergabe. Für die NFO und die Untertitel-Metadaten fragt ArrPorter direkt den bestätigten Namen ab.

Beim Anlegen prüft ArrPorter die bisherige und die neue Schreibweise im Transit und am Upload-Ziel. Ist ein Pfad schon belegt, stoppt der Auftrag. Bereits angelegte Ordner werden nie automatisch umbenannt. Übergabe, Status und Cleanup verwenden den neuen Pfad. Der Abgleich umfasst MKV/MP4, NFO, IFO und die Untertitelformate IDX, SUB, SUP, SRT, VTT, ASS und SSA.

**Wenn die Dateinamen abweichen**, reserviert ArrPorter zuerst alle exakten Pfade. Für jede übrige Datei muss die CRC32 im selben relativen Unterordner und mit derselben Endung sowohl lokal als auch in der Referenz eindeutig sein. Bei der Endung spielt die Großschreibung keine Rolle. ArrPorter übernimmt den vollständigen Zielnamen aus der Referenz. Die Korrektur gilt für den Transit und dessen Cleanup. Sie verändert weder die Quelldateinamen noch die Namen in der Bibliothek.

Damit kann etwa `Subs/Film 2020-forced.idx` zu `Subs/grp-film-forced.idx` werden. Für eine Umbenennung der zugehörigen `.sub` braucht ArrPorter deren eigene passende Prüfsumme. Ein Wechsel von `Subs/` nach `Subs/de/` oder von `.ifo` zu `.nfo` ist ausgeschlossen. Mehrdeutige Prüfsummen, fehlende Dateien und widersprüchliche Pfade stoppen die Übergabe. Das gilt auch bei deaktiviertem xREL-Abgleich.

ArrPorter liest diese Dateien blockweise vollständig und vergleicht die CRC32 ihrer Originalbytes mit srrDB. Bei großen Videos oder Staffel-Packs dauert der Probelauf entsprechend länger. Bei einer Abweichung zeigt das Joblog den Dateinamen sowie die CRC32 von srrDB und der lokalen Datei. Fehlt im bekannten Release eine Referenz-CRC32 für ein Video oder eine NFO, stoppt die Übergabe. Die angezeigte Dateigröße spielt für diesen Vergleich keine Rolle.

Für separat archivierte Untertitel liest ArrPorter zusätzlich die Subs-SRR-Metadaten, einschließlich dort aufgeführter IFO- und SUP-Dateien. Eine IFO allein belegt keine vollständige Untertitelspur. Fehlt etwa die IDX eines VobSub-Paars, enthält das Joblog den fehlenden Pfad. ArrPorter lädt weder IFOs noch Untertitel nach.

**Samples** gehören wie Proof, SFV und Archivteile nicht zum Transit. Beim srrDB-Abgleich ignoriert ArrPorter die Ordner `Sample/` und `Samples/` sowie MKV- und MP4-Dateien, deren letzter Namensbestandteil vor der Endung `sample` ist. Dazu gehören `sample.mkv`, `film-sample.mkv` und `film.Sample.mp4`. Groß- und Kleinschreibung spielen keine Rolle. `Sample.Story.1080p.mkv` und `film-sample.srt` bleiben prüfpflichtig. Fehlt das Hauptvideo oder weicht seine CRC32 ab, stoppt die Übergabe.

**Nur NFOs kann ArrPorter nachladen.** Fehlt eine bei srrDB gelistete NFO oder passt keine lokale CRC32, ruft ArrPorter die Original-NFO dieses Releases ab. Die Zuordnung zum Ordner und zur erwarteten NFO muss eindeutig sein. ArrPorter übernimmt die empfangenen Bytes einschließlich Kodierung und Zeilenenden erst nach erfolgreichem CRC32-Abgleich. Eine nachgeladene, brauchbare NFO erfüllt auch die NFO-Pflicht einer Release-Gruppe. Eine einzelne MKV wird dann zusammen mit der NFO im Release-Ordner übergeben. Fehlt die Referenz-CRC32 oder scheitert der Abruf, stoppt die Übergabe.

Im Radarr-Livebetrieb teilen sich Filmordner, Auftragsverzeichnis und Transit die nachgeladene NFO über [Hardlinks](RADARR.md#srrdb-im-probelauf-prüfen). Bei SABnzbd, NZBGet und Usenet Blackhole ersetzt ArrPorter zusätzlich eine vorhandene Download-NFO mit abweichender CRC32 unter ihrem bisherigen Namen. Dafür braucht der Radarr-Dienst Schreibzugriff auf das Verzeichnis der NFO. Fehlt sie, legt ArrPorter dort keine Datei an. Quell-Torrents bleiben unverändert.

Sonarr speichert die nachgeladene NFO bei den Extras des Auftrags und verlinkt sie im Livebetrieb im Staffelordner und im Transit. Eine einzelne Download-NFO bleibt in Sonarr unverändert. Im Probelauf testen beide Dienste den Abruf und die Prüfsumme, ohne die Download-NFO zu ändern. Bei einer ergänzten Datei steht im Joblog `lokal fehlend` zusammen mit der CRC32 des Originals.

Bei „Kein Eintrag“ laufen die lokalen Prüfungen wie bisher weiter. Für [manuelle Blackhole-Importe in Radarr](RADARR.md#manueller-import-aus-dem-blackhole) muss zuvor ein erkennbarer MKV-Kurzname eindeutig aufgelöst werden.

Bei einem Timeout während des Verbindungsaufbaus oder Lesens wiederholt ArrPorter den betroffenen srrDB-Abruf nach zwei Sekunden einmal. Das Socket-Timeout beträgt beim ersten Versuch 15 Sekunden, beim zweiten 30 Sekunden. Scheitert auch dieser Versuch, nennt die Fehlermeldung die betroffene URL. Netzwerkfehler und unlesbare Metadaten brechen die Übergabe ab. Prüfe das Joblog, behebe die Ursache und stoße den Import-Hook erneut an. Bereits vorhandene Jobstatus werden weiterhin gegen doppelte Übergaben geschützt.

#### Mehrere lokale NFOs

Ein Download enthält z. B. `film.nfo` und `film(1).nfo` mit unterschiedlichem Inhalt. Gibt srrDB für das gesamte Release genau eine NFO mit CRC32 vor, prüft ArrPorter jede erfasste NFO des Imports. Alle Kandidaten müssen im selben relativen Ordner wie die Referenz liegen.

- **Ein Treffer.** Passt nur `film(1).nfo`, verwendet ArrPorter deren Inhalt unter dem Originalnamen `film.nfo`. Die Metadaten von srrDB reichen dafür aus.
- **Mehrere Treffer.** Sind die passenden Dateien bytegleich, genügt eine davon. Haben sie trotz gleicher CRC32 unterschiedlichen Inhalt, stoppt ArrPorter vor der Übergabe.
- **Kein Treffer.** ArrPorter lädt die Original-NFO und prüft ihre CRC32. Auch unterschiedliche Zeilenenden ändern die CRC32. Scheitert der Abruf oder die Prüfung, bleiben alle lokalen NFOs erhalten und die Übergabe entfällt.

Im Livebetrieb verlinkt ArrPorter nur die geprüfte NFO im Film- oder Staffelordner und im Transit. Im eindeutig zugeordneten Downloadordner von SABnzbd, NZBGet oder Usenet Blackhole bleibt ebenfalls eine NFO übrig, sofern die erfassten Dateien noch unverändert vorliegen. ArrPorter behält dort den passenden lokalen Treffer oder legt das geprüfte Original als eigenständige Datei ab. Quell-Torrents bleiben unverändert. Sonarr verändert die Quelle auch bei Replay und Wiederherstellung nicht.

Ohne eindeutige srrDB-Vorgabe gibt es keine automatische Zusammenführung. Mehrere separat gelistete Episoden-NFOs bleiben eigenständige Dateien. Der Probelauf ändert weder Download noch Bibliothek und legt keinen Video-Transit an. Der reine Sonarr-Extras-Modus arbeitet weiterhin ohne srrDB.

#### Lokale Untertitelprüfung

Ab v1.2.4 gilt die Prüfung automatisch für Radarr und Sonarr bei bekannten Releases, auch im Probelauf. Sie greift in zwei Fällen.

- **Nur ein Archiv ist verzeichnet.** Bei `Subs/film-subs.sfv` oder `Subs/film-subs.rar` ohne einzelne Spuren sucht ArrPorter im geplanten Verzeichnis nach passenden Dateien wie `Subs/film.idx` und `Subs/film.sub`. Übliche Sprach- und Spurzusätze wie `.de` und `-forced` sind möglich. Eine IFO allein genügt nicht. SFV und RAR gelangen nicht in den Transit.
- **Ein Dateiname ist bekannt, die CRC32 fehlt.** Der Pfad muss exakt passen. Die Datei behält ihren Namen. Jede verfügbare Referenz-CRC32 bleibt verbindlich, auch für den anderen Teil eines IDX/SUB-Paars. Fehlerhafte Subs-SRR-Metadaten führen weiterhin zum Abbruch.

ArrPorter behandelt `SUBS/`, `subs/` und `Subs/` beim Abgleich als denselben Untertitelordner. Im Transit heißt er immer `Subs/`. Die Schreibweise von Episodenordnern, Sprachordnern und Dateinamen bleibt relevant. Enthält ein Verzeichnis mehrere Varianten des Untertitelordners, bricht die Prüfung ab. Bei Radarr bleiben lose Untertitel im Filmordner direkt neben der MKV. Vorhandene Unterordner des Downloads bleiben in der Bibliothek erhalten.

Bei VobSub müssen IDX und SUB im selben Ordner denselben Basisnamen haben. ArrPorter prüft alle IDX-Positionen auf passende MPEG-Pakete in der SUB. Für Textuntertitel, PGS-SUP und IFO prüft es die jeweilige Dateistruktur. Fehlende Partner, nicht lesbare Spuren oder unerwartete Dateien stoppen die Übergabe.

Nach bestandener Prüfung steht im Auftragsprotokoll `srrDB WARNUNG: Untertitel nur lokal geprüft`. ArrPorter fährt mit den übrigen Prüfungen fort. Ohne vollständige Referenz lassen sich weder die Originalbytes noch die Anzahl aller ursprünglich enthaltenen Spuren beweisen. Frühere Abbrüche werden durch ein Update nicht automatisch wiederholt.

## 5. Cleanup integriert aktivieren

Trage in die gemeinsame `arrporter.conf` ein, für welche Dienste der automatische Cleanup laufen soll. Der Logpfad gilt aus Sicht dieser Dienste.

```bash
RADARR_AUTO_CLEANUP=true
SONARR_AUTO_CLEANUP=true
CLEANUP_INTERVAL=600
UPPOLLO_LOG_DIR='/uppollo-logs'
```

In Containern das upPollo-Logverzeichnis nach `/uppollo-logs` einbinden, vorzugsweise nur lesbar. Bei nativer Installation den tatsächlichen lokalen Pfad angeben. Der Dienstbenutzer braucht außerdem Lesezugriff auf das qBittorrent-Ziel, Zugriff auf die qBittorrent-Web-API und Schreibrechte im Transit. Die Automatik verwendet die Zugangsdaten und dienstbezogenen Transitpfade aus `arrporter.conf`.

### Cleanup prüfen

`--check` prüft die offenen Aufträge der gewählten Instanz, ohne Transitdateien zu löschen. Ein separat laufender automatischer Cleanup bleibt aktiv. Für die Zuordnung brauchst du die Auftrags-ID aus den [Auftragsdetails](WEBUI.md#auftragsprotokoll). Suche diese ID in der Ausgabe und lies die folgenden Zeilen bis zum nächsten Auftrag.

**Unraid oder Docker mit gemeinsamen Updates** – Führe die passende Zeile auf dem Host aus. Ersetze `99:100` durch UID und GID des Dienstes, damit er seine Sperr- und Statusdateien weiterhin öffnen kann.

```bash
docker exec --user 99:100 Radarr bash /scripts/arrporter/config/live/upload_cleanup/run-local.sh radarr --check
docker exec --user 99:100 Sonarr bash /scripts/arrporter/config/live/upload_cleanup/run-local.sh sonarr --check
```

**Eigenständige Skripte im Container** – Verwende die gleiche Zeile mit `/scripts/arrporter/upload_cleanup/run-local.sh`. **Nativ unter Linux** führe im Projektordner als Dienstbenutzer `bash upload_cleanup/run-local.sh radarr --check` oder `bash upload_cleanup/run-local.sh sonarr --check` aus. Bei [weiteren Instanzen](INSTANZEN.md#was-gemeinsam-bleibt) gib zusätzlich `ARRPORTER_INSTANCE` an.

| Ausgabe | Bedeutung und nächster Schritt |
|---|---|
| `PENDING` | Ein eindeutiger Abschluss fehlt. Prüfe die folgende Dupe-Auswertung und das upPollo-Tageslog. Allein die Wartezeit gibt keine Löschung frei. |
| `LOG CONFIRMED` | Der Logeintrag passt zum Auftrag. Achte auf das Ergebnis der anschließenden Prüfung von qBittorrent und Zieldateien. |
| `CHECK OK` | Die geprüften Zieldateien stimmen mit dem Transit überein. Im nächsten automatischen Lauf prüft ArrPorter erneut und bereinigt den bestätigten Transit. |
| `DUPE CHECK OK` | ArrPorter hat die Ablehnung als Duplikat und die zugehörigen Dateien geprüft. Auch hier löscht der Prüflauf nichts. |
| `Permission denied` | Prüfe Dienstkonto, Zugriffsrechte auf `_state/` und den Lesezugriff auf `UPPOLLO_LOG_DIR` im betroffenen Dienst. |
| `CLEANED` im Automatikprotokoll | ArrPorter hat den geprüften Transit entfernt. Der Eintrag bleibt im Auftragsverlauf sichtbar. |

Bei einer [früheren Radarr-Übergabe unter einem Kurznamen](RADARR.md#frühere-übergabe-prüfen) prüfe zusätzlich beide Namen beim Tracker und im Client. Das Automatikprotokoll findest du unter `<Transitbasis>/_logs/cleanup.log`.

### Abschluss in den upPollo-Logs

Neuere upPollo-Versionen können nach `Upload processed successfully` noch Screenshots aus dem Transit erstellen. Kündigt upPollo dies mit `Screenshots for torrent … on … follow in the background` an, wartet ArrPorter zusätzlich auf `Screenshots added to torrent … on …` für jede angekündigte Torrent-ID und jeden Tracker. Eine allgemeine Meldung `Screenshots uploaded successfully!` reicht nicht zur Zuordnung. Fehlende, fehlerhafte oder mehrdeutige Bestätigungen lassen den Auftrag offen. Ohne angekündigte Hintergrund-Screenshots gilt weiterhin der normale Upload-Abschluss. Diese Prüfung gilt auch für den bisherigen Cleanup über Unraid User Scripts.

**upPollo v1.22.0:** Diese Version schreibt zusätzliche strukturierte Felder hinter den Meldungstext, beispielsweise `upload_id=abcd1234 endpoint=/api/upload`. Der Hauptabschluss heißt `upload finished` und muss `outcome=success` tragen. ArrPorter ordnet Start, Abschluss und angekündigte Hintergrund-Screenshots derselben Upload-ID zu. Ein Erfolg einer anderen ID oder eine allgemeine Fortschrittsmeldung bestätigt den Auftrag nicht. Das bisherige Logformat ohne Upload-ID bleibt unterstützt; überlappende Aufträge ohne eindeutige IDs bleiben offen.

Auch die Dupe-Prüfung berücksichtigt das neue Format. Dafür müssen alle im Start genannten Tracker ausdrücklich ein Duplikat ohne Übernahme in den Client melden und derselbe Auftrag mit `outcome=skipped` enden. Ein allgemeines `skipped`, etwa wegen eines Filters, reicht nicht. Die bestehenden Prüfungen der Bibliothek, Extras-Sicherung und Client-Nutzung bleiben Voraussetzung für die Dupe-Bereinigung.

Bleiben nach einem upPollo-Update abgeschlossene Aufträge auf `PENDING`, zuerst ArrPorter aktualisieren und anschließend als Dienstbenutzer `bash upload_cleanup/run-local.sh radarr --check` bzw. `sonarr --check` ausführen. Die Logauswertung liest die vorhandenen Tageslogs beim nächsten Durchlauf neu; bereits übergebene Aufträge müssen nicht erneut hochgeladen und ihre Statusdateien nicht zurückgesetzt werden. `LOG CONFIRMED` allein ist noch kein Dateinachweis: Die unveränderten qBittorrent-, Pfad- und Inhaltsprüfungen müssen anschließend ebenfalls erfolgreich sein. Pfad und Zeitfenster der ursprünglichen Übergabe werden weiterhin abgeglichen.

CrowdNFO ist davon getrennt: Die aktuelle upPollo-Implementierung übergibt dafür den bereits angelegten Client-Zielpfad und schreibt nach erfolgreichem Aufruf keine zusätzliche Erfolgsmeldung. Ein abschließendes `Release: Uploading` beweist daher keinen Fehler; ArrPorter wartet nicht auf eine CrowdNFO-Erfolgsmeldung. [Quellcode: upPollo v1.22.0-nightly.20261203](https://codeberg.org/upPollo/upPollo/src/tag/v1.22.0-nightly.20261203/internal/upload/process.go#L1065).

### Automatik starten

Die Automatik startet beim nächsten Liveimport, auch wenn bereits ein Jobstatus existiert. Für einen sofortigen Start mit vorhandenen Aufträgen nutze die passende Zeile. Passe `99:100` an das Dienstkonto an. Bei gemeinsamen Docker-Updates verwende `/scripts/arrporter/config/live/upload_cleanup/automatic.sh` als Skriptpfad.

```bash
docker exec --user 99:100 Radarr bash /scripts/arrporter/upload_cleanup/automatic.sh radarr start
docker exec --user 99:100 Sonarr bash /scripts/arrporter/upload_cleanup/automatic.sh sonarr start
```

Nativ im Projektordner lautet der Aufruf `bash upload_cleanup/automatic.sh radarr start`. Jeder Dienst hat einen eigenen Worker mit exklusiver Sperre. Weitere Importe verwenden den laufenden Worker. Das Statuskommando ist `automatic.sh radarr status` bzw. `sonarr status`. Das rotierende Log liegt unter dem jeweiligen `TRANSIT_BASE/_logs/cleanup.log`.

Bei `RADARR_DRY_RUN=true` bzw. `SONARR_DRY_RUN=true` startet die Automatik für diesen Dienst nicht. Ein laufender Worker liest die Konfiguration vor jedem Durchlauf erneut. Zum Abschalten des Cleanups die entsprechende `*_AUTO_CLEANUP`-Option auf `false` setzen. Der Sonarr-Worker kann weiterhin [offene Staffelpacks zur manuellen Freigabe prüfen](PACK-RECOVERY.md). Zum Abschalten beider Aufgaben zusätzlich `SONARR_PACK_RECOVERY=off` setzen. Der Hintergrundprozess läuft unabhängig von der [Weboberfläche](WEBUI.md).

Ein bereits laufender Prüfvorgang kann noch abschließen. Nach einem Neustart von Container oder Betriebssystem startet der Worker beim nächsten Liveimport oder über den obigen Startaufruf. Für einen unabhängig von Imports gestarteten Linux-Dienst kann ein vorhandener Prozessmanager `bash upload_cleanup/automatic.sh radarr run` im Vordergrund betreiben.

Beim Wechsel vom bisherigen Unraid User Script zuerst den lokalen Check durchführen und anschließend dessen Zeitplan deaktivieren. Danach die integrierte Automatik starten.

### Vorhandenen Unraid-Host-Cleanup weiterverwenden

Lokal `upload_cleanup/settings.conf.example` nach `upload_cleanup/settings.conf` kopieren; Container-Namen und **Hostpfad** der upPollo-Logs setzen. Dann:

```bash
cd /mnt/user/appdata/scripts/arrporter/upload_cleanup
bash setup.sh
bash cleanup.sh --check
```

Der Cleanup liest den qBittorrent-Zugang und die passenden Transit- und Zielpfade bei jedem Aufruf aus der gemeinsamen `arrporter.conf`. Damit gilt eine Passwortänderung auch für den nächsten Cleanup. Die Datei `upload_cleanup/settings.conf` enthält ausschließlich Host-Einstellungen für den Zeitplaner (Containernamen und Logverzeichnis). Sobald die erste Statusdatei pro App existiert, kann `bash test.sh` die Tests in den tatsächlichen Containern ausführen.

Bei `CHECK OK` sind die geprüften Zielinhalte mit dem Transit abgeglichen. `PENDING` bedeutet: noch kein eindeutiger Abschluss. Große Uploads brauchen Zeit; es gibt keine pauschale Löschfrist. Mehrdeutige Logsequenzen, fehlende Ziele oder ein Torrent, der noch den Transit verwendet, stoppen die Bereinigung. Ein eindeutig abgelehntes Duplikat wird separat geprüft. Bei plausibler Check-Ausgabe denselben Aufruf mit `--apply` ausführen. Für Unraid **User Scripts**:

```bash
#!/bin/bash
exec bash /mnt/user/appdata/scripts/arrporter/upload_cleanup/cleanup.sh --apply
```

Als Custom-Zeitplan `*/10 * * * *` eintragen. Nur **einen** Cleanup für dieselben Statusdateien laufen lassen. Sperren im Projekt verhindern Überlappungen innerhalb derselben Installation.

## 6. Diagnose und Wiederanlauf

| Beobachtung | Nächster Schritt |
|---|---|
| Verbindungstest grün, kein Upload im Log | Beim Test richtig. Bei echtem Import Ereignisse, `DRY_RUN` und das Joblog prüfen. Radarr zeigt erfolgreiche Skriptausgaben im Debug-Log. |
| Quelle verschwunden, Extras unbekannt | Prüfen, ob Grab, Upgrade und Einzelimport aktiviert waren. Sonarr: Bei vorhandenem gespeicherten Event zunächst nur einen Replay mit `--dry-run` ausführen. |
| Sonarr-Staffel unvollständig | History und erwartete Episoden derselben Download-ID vergleichen. Bei Blackhole muss die Staffelliste zum Pack passen. Nicht mehrere Download-IDs zusammenführen. |
| Ziel existiert, Timeout oder Status unklar | Prüfe upPollo-Tageslog, Tracker und qBittorrent. Bei Radarr kannst du den [Status einer einzelnen Auftrags-ID](RADARR.md#status-einer-auftrags-id-nachlesen) nachsehen. Führe den [Cleanup-Prüflauf](#cleanup-prüfen) aus, bevor du über eine erneute Übergabe entscheidest. |
| qBittorrent zeigt andere Kategorie/anderen Pfad | Tatsächlichen Speicherpfad und Automatik in qBittorrent prüfen; Container-Mounts und die Zielpfade in der gemeinsamen Konfiguration vergleichen. |
| Permission denied / Hardlink schlägt fehl | Ausführungsrecht des Hooks, Leserechte auf Konfiguration, UID/GID, Schreibrechte und gemeinsames Dateisystem prüfen. |

Für einen **Sonarr-Replay** setze `EVENT` auf den tatsächlichen Containerpfad zur Datei `<Transitbasis>/_events/<job>/latest-event.json`. Prüfe Dienstkonto und Skriptpfad wie bei der [Einrichtung](#4-arr-verbindungen-und-erster-import).

```bash
docker exec --user 99:100 Sonarr bash /scripts/arrporter/sonarr/sonarr-uppollo.sh --replay "${EVENT:?Pfad zur Ereignisdatei fehlt}" --dry-run
```

`--saved-extras-confirmed` nur wenn der Betreiber die Vollständigkeit der **vorhandenen Sicherung** unabhängig kennt; `--no-extras-confirmed` ausschließlich bei bestätigt extrasfreiem Download. Kein genereller Fallback. Ein bestehender Status schützt vor doppelter Übergabe.

### Administrative Archivierung

Diese einmalige Aufgabe ist für den [eingerichteten Unraid-Host-Cleanup](#vorhandenen-unraid-host-cleanup-weiterverwenden) vorgesehen. Führe die Befehle auf dem Host im Projektunterordner `upload_cleanup/` mit deiner `settings.conf` aus. Die Host-Helfer sind im vollständigen Projekt enthalten. Unter `config/live` läuft der [integrierte Cleanup](#cleanup-prüfen).

1. Prüfe mit `bash cleanup.sh --diagnose` die Statusdateien und Torrent-Zuordnungen. Die Ausgabe enthält lokale Pfade und Release-Namen.
2. **Nur wenn der Transitpfad bereits fehlt** und die Übergabe manuell geklärt ist, lege lokal `reconcile-jobs.json` an. Jeder Eintrag der JSON-Liste enthält `application` (`Radarr` oder `Sonarr`) sowie `job`, `release`, `path` und `submittedAt` exakt aus dem geprüften Auftrag.
3. Prüfe `bash reconcile.sh --check`. Der Host-Helfer verwendet die Standardbenutzer der Container. Prüfe vor dem Anwenden, ob sie den Dienstkonten entsprechen, damit neu geschriebene Statusdateien für den Cleanup lesbar bleiben. Nur wenn Konten und Einträge passen, führe einmalig `bash reconcile.sh --apply` aus.

Die Archivierung sichert den Originalstatus und behält die Statusdatei mit `archived` bei. Sie löscht keine Medien und bestätigt keinen erfolgreichen Upload. Derselbe Radarr-Auftrag bleibt vor einer erneuten Übergabe geschützt.

## 7. Updates und bestehende Installationen

**Unraid oder Compose mit `config/live`** – Nach der [einmaligen Umstellung der Skriptpfade](WEBUI.md#gemeinsame-updates) versorgt das Docker-Image die Oberfläche, beide Importskripte und den integrierten Cleanup mit derselben Version. Bei dieser Variante genügt ein Container-Update. Die folgenden Git-Schritte betreffen den separaten Projektordner.

### Normales Update mit vorhandener `arrporter.conf`

Wenn du die Docker-Vorbereitung der optionalen UI genutzt hast, liegen die privaten Dateien unter `config/`. Sichere den ganzen Ordner. Die bisherigen Dateipfade sind dann relative Symlinks. Behalte sie bei und [aktualisiere die Weboberfläche](WEBUI.md#aktualisieren) nach dem Skriptupdate.

Sichere deine privaten Konfigurationsdateien. Führe im Git-Projektordner `git pull --ff-only` aus. Für den Installationspfad aus dieser Anleitung genügt auf dem Unraid-Host der folgende Befehl.

```bash
git -C /mnt/user/appdata/scripts/arrporter pull --ff-only
```

Behalte `arrporter.conf`, die beiden `filters.conf` und die bestehenden Transitpfade. Die Migration entfällt. Vergleiche bei Bedarf die [letzten Änderungen](../CHANGELOG.md) und die [Vorlage](../arrporter.conf.example) mit deinen Einstellungen. Kopiere die Vorlage dabei nicht über deine private Konfiguration.

Mit `bash scripts/test.sh` kannst du im Projektordner unter Linux die Offline-Tests ohne Zugangsdaten ausführen. **Test** in Radarr und Sonarr prüft im Upload-Modus die upPollo-Verbindung. Für einen Test der xREL- und srrDB-Abfragen brauchst du einen [echten Import im Probelauf](#4-arr-verbindungen-und-erster-import).

Ein Update wiederholt abgebrochene Importe nicht automatisch. Bei bereits angenommenen Aufträgen prüfe zuerst den [Cleanup](#5-cleanup-integriert-aktivieren). Lass Transit und `_state` für diese Prüfung bestehen.

### Einmalige Migration von `uppollo.conf`

Sichere die bisherigen Einstellungen und wechsle in den aktuellen ArrPorter-Projektordner. **Lege vor der Migration keine `arrporter.conf` aus der Vorlage an.** Das Skript bricht ab, sobald die Zieldatei vorhanden ist. Verwende nur die Variante, die zu deiner bisherigen Installation passt.

#### Gemeinsame Datei unter `uppollo/common`

Liegt der alte Ordner `uppollo` neben `arrporter`, übernimm die bisherige gemeinsame Datei mit diesem Befehl.

```bash
bash scripts/migrate-config.sh --common ../uppollo/common/uppollo.conf
```

Ein optionaler letzter Parameter setzt den bisherigen Sonarr-Blackhole-Ordner aus Containersicht, wenn das Feld in der Quelldatei fehlt. Die Migration verwendet die beiden dienstspezifischen Transitpfade und übernimmt den bisherigen Probelauf für beide Dienste. Bei vorhandenem `CLIENT_XELAVIE_BASE` schreibt sie die Kategorie und ihren bisherigen Zielpfad in die neuen Felder. Kopiere die aktive Filterdatei jedes Dienstes in `radarr/filters.conf` bzw. `sonarr/filters.conf`. Nutzt auch Sonarr den gemeinsamen Filter, dient dieselbe Quelle für beide Kopien. Übernimm die Host-Einstellungen des aktiven Cleanups nach `upload_cleanup/settings.conf`. Die Zuordnung von Eigentümern und Leserechten sowie den Test der Hooks beschreibt Abschnitt 2 bzw. 4.

#### Getrennte Dateien für Radarr und Sonarr

Liegen `radarr/uppollo.conf` und `sonarr/uppollo.conf` bereits im Projekt, erkennt das Skript beide Dateien automatisch.

```bash
bash scripts/migrate-config.sh
```

Liegen die beiden Dateien noch an den früheren Unraid-Pfaden, verwende stattdessen diese Befehle.

```bash
bash scripts/migrate-config.sh /mnt/user/appdata/scripts/radarr/new/uppollo.conf /mnt/user/appdata/scripts/sonarr/uppollo.conf
cp -n /mnt/user/appdata/scripts/radarr/new/filters.conf radarr/filters.conf
cp -n /mnt/user/appdata/scripts/sonarr/filters.conf sonarr/filters.conf
```

Beide Eingabedateien sind vertrauenswürdige Bash-Dateien. Die Migration legt `arrporter.conf` mit Modus `0600` neu an und übernimmt die vorhandenen Transitpfade und Probelauf-Schalter. Unterscheiden sich gemeinsame Werte, meldet sie den Feldnamen ohne seinen Inhalt. Entscheide lokal, welcher Wert für beide gelten soll, oder fülle die gemeinsame Vorlage von Hand aus. Prüfe individuell ergänzte Einstellungen separat, insbesondere früher gruppenspezifisch benannte Zielvariablen. Für solche Ziele heißen die aktuellen Felder `SPECIAL_GROUP` und `CLIENT_SPECIAL_BASE`. Ein bisher explizit konfigurierter Radarr-Filterpfad wird als `RADARR_FILTER_CONFIG` übernommen. Kontrolliere diesen Pfad aus Sicht des Dienstes. Bestehende Filterdateien im Zielverzeichnis behalten durch `cp -n` Vorrang.

#### Nach der Migration

Gib beiden Diensten Leserechte wie in Abschnitt 2. Stelle die **vorhandenen** Custom-Script-Verbindungen auf die neuen Skripte um und drücke jeweils **Test**. Ohne `arrporter.conf` funktionieren im Projektlayout weiter die bisherigen dienstlokalen Konfigurationen. Ein ausdrücklich gesetztes `UPPOLLO_CONFIG` wählt beim Import weiterhin eine dienstlokale Datei aus. Entferne diesen Override, wenn die gemeinsame Konfiguration gelten soll.

Vergleiche beim bisherigen Cleanup besonders Transitbasis und Seeding-Ziel mit der neuen Datei, bevor du den Zeitplan umstellst. Führe `bash upload_cleanup/setup.sh` und `bash upload_cleanup/cleanup.sh --check` aus. Nur einen Zeitplan für dieselben Jobs aktivieren. Für einen Rückwechsel die vorherigen Hook- und Cleanup-Pfade wieder eintragen. Transit und Statusdateien werden für die Migration weiterverwendet.
