# Sonarr · Fehlenden Staffelabschluss nachholen

Alle Folgen liegen im Serienordner, aber das Auftragslog endet bei `Warte auf On Import Complete`? ArrPorter kann die fehlende Sammelmeldung aus den gespeicherten Einzelmeldungen und der Sonarr-Historie rekonstruieren. Lass die Dateien in der Bibliothek und die Sicherungen im Transit stehen. Du brauchst den Download dafür nicht erneut ins Blackhole zu legen.

**Starte mit `manual`.** Damit entscheidest du bei jedem wiederhergestellten Paket selbst über die Übergabe. Reguläre Sonarr-Importe mit vollständiger Abschlussmeldung laufen wie bisher. Radarr bleibt unverändert.

## Einrichten und aktualisieren

Verwende den [Sonarr-Hook](SONARR.md) mit **On Grab**, **On File Import**, **On File Upgrade** und **On Import Complete**. Der Hintergrundprozess nutzt die gemeinsame `arrporter.conf`. Du kannst die folgenden beiden Zeilen ergänzen oder die Standardwerte beibehalten.

```bash
SONARR_PACK_RECOVERY=manual
SONARR_PACK_RECOVERY_DELAY=600
```

| Modus | Verhalten bei fehlendem Abschluss |
|---|---|
| `off` | Die Wiederherstellung ist aus. Vorhandene Berichte bleiben lesbar. |
| `manual` | ArrPorter prüft und merkt geeignete Pakete zur Freigabe vor. |
| `auto` | ArrPorter darf geeignete **neue Liveimporte** nach erfolgreicher Prüfung selbst an upPollo übergeben. |

Die Automatik gilt nur für Aufträge, deren erste Einzelmeldung bereits im aktiven Automatikmodus eingegangen ist. Ein Wechsel zu `auto` gibt alte Aufträge, Replays oder Probeläufe nicht nachträglich frei. Nach einer fehlgeschlagenen Prüfung bleibt der betroffene Auftrag zur manuellen Klärung stehen.

- `SONARR_PACK_RECOVERY_DELAY` ist die Mindestwartezeit seit der letzten Einzelmeldung in Sekunden, zulässig sind 60 bis 86400. Sie gibt Sonarr Zeit für den regulären Abschluss. Erst die Datenprüfung bestätigt die Vollständigkeit.
- `CLEANUP_INTERVAL` bestimmt den Abstand zwischen den Durchläufen des gemeinsamen Hintergrundprozesses. Stehen beide Werte auf 600, ist die Staffel nach zehn Minuten prüfbar. Der Hintergrundprozess berücksichtigt sie beim nächsten Durchlauf.
- `SONARR_EXTRAS_ONLY=true` pausiert die Wiederherstellung. Aufträge aus dem reinen Extras-Modus sind ausgeschlossen.
- `SONARR_DRY_RUN=true` sperrt echte Übergaben und pausiert den Sonarr-Hintergrundprozess einschließlich Cleanup. Die manuelle Suche und der Probelauf für einen Auftrag bleiben im Upload-Modus möglich. Für den Test eines einzelnen Pakets genügt **Testlauf** ohne Änderung der globalen Einstellung.

**Nach einem Update** warte laufende Importe ab und starte den Sonarr-Container neu, damit ein bereits laufender Hintergrundprozess die neue Programmversion verwendet. Bei nativer Installation starte den von dir verwendeten Dienst für den ArrPorter-Hintergrundprozess neu. Ein separat gestarteter Webserver benötigt ebenfalls einen Neustart.

## Einen Auftrag prüfen und freigeben

Führe die Befehle als Sonarr-Dienstbenutzer aus. Unter Linux ohne Container wechselst du in den ArrPorter-Ordner. Unter Unraid ersetzt du `UID:GID` durch die Benutzer- und Gruppen-ID des Sonarr-Prozesses und passt bei Bedarf den Containernamen und den Pfad an.

**Im Unraid-Terminal**

```bash
docker exec --user UID:GID -w /scripts/arrporter Sonarr bash sonarr/sonarr-uppollo.sh --recovery refresh
docker exec --user UID:GID -w /scripts/arrporter Sonarr bash sonarr/sonarr-uppollo.sh --recovery list
```

**Nativ unter Linux**

```bash
bash sonarr/sonarr-uppollo.sh --recovery refresh
bash sonarr/sonarr-uppollo.sh --recovery list
```

`refresh` sucht nach offenen Paketen und schreibt Prüfberichte. Dieser Aufruf startet keinen Upload. `list` zeigt die gespeicherten Berichte mit Serienname, Staffel, Status und vollständiger Auftrags-ID. Für die maschinenlesbare Ausgabe ergänze `--json`.

**Wichtig bei `auto`** — Der Hintergrundprozess läuft unabhängig von der manuellen Suche weiter. Sein Befehl `--recovery scan` kann eine echte Übergabe auslösen. Ein erfolgreicher manueller Probelauf oder `refresh` hebt eine bestehende automatische Freigabe nicht auf. Wechsle vor der Diagnose zu `manual`, wenn du die Übergabe selbst auslösen möchtest.

Kopiere aus der Liste die 64-stellige ID des gewünschten Auftrags und starte den Probelauf. Im Container kannst du dazu einmal eine Shell öffnen.

```bash
docker exec -it --user UID:GID -w /scripts/arrporter Sonarr bash
```

Die folgenden Befehle gelten in dieser Shell oder direkt im ArrPorter-Ordner einer nativen Installation.

```bash
read -r -p 'Vollständige Auftrags-ID eingeben > ' JOB
bash sonarr/sonarr-uppollo.sh --recovery dry-run "$JOB"
```

Prüfe bei `PLAN OK` den Release-Namen, die Anzahl der Videos und Extras und den Zielpfad. `DRY RUN OK` bestätigt den Probelauf. ArrPorter darf den Prüfplan und gesicherte Extras aktualisieren. Es legt dabei keine Videos im Transit und keine neuen Hardlinks in der Bibliothek an. Die Einzelmeldungen und `latest-event.json` bleiben erhalten.

Wenn alles stimmt und `SONARR_DRY_RUN=false` gesetzt ist, löst dieser Befehl nach erneuter Prüfung die **echte Übergabe** aus.

```bash
bash sonarr/sonarr-uppollo.sh --recovery apply "$JOB"
```

`QUEUED` bestätigt die Annahme durch upPollo. Der Abschluss und das endgültige Ziel werden beim [Cleanup](ANLEITUNG.md#5-cleanup-integriert-aktivieren) separat geprüft.

| Weitere Aktionen | Wirkung |
|---|---|
| `--recovery ignore "$JOB"` | Auftrag ignorieren und passende gesicherte NFOs im Medienordner verlinken. |
| `--recovery nfos "$JOB"` | NFOs bei einem bereits ignorierten Auftrag nachholen oder erneut prüfen. |
| `--recovery restore "$JOB"` | Ignorierten Auftrag wieder zur manuellen Prüfung vormerken. |
| `--recovery mode manual` | Modus in der gemeinsamen Konfiguration speichern, sofern diese bearbeitbar ist. |

Die Wiederherstellung verwendet eigene Befehle. Kombiniere sie nicht mit `--replay`, `--dry-run` oder Optionen zum Bestätigen fehlender Extras.

## Optionale Weboberfläche

Mit der [Weboberfläche für Unraid, Docker Compose oder uv](WEBUI.md) kannst du dieselben Prüfungen und Freigaben im Browser ausführen. Die Oberfläche verwendet HTTP ohne Anmeldung. Beschränke den Zugriff auf vertrauenswürdige Geräte. Die Skripte und der Hintergrundprozess laufen auch bei geschlossener Oberfläche.

1. Wähle bei **Staffeln wiederherstellen** zunächst **Manuell**. Öffne **Aufträge** und klicke **Aufträge suchen**. Die Suche aktualisiert die Prüfberichte.
2. Vergleiche bei der gewünschten Staffel die regulären Folgen, die Scene-Nummerierung, die Videodateien, Mehrfachmeldungen und Extras.
3. Klicke **Testlauf**. Erst wenn die Prüfung erfolgreich war und die Staffel wirklich hochgeladen werden soll, wähle **An upPollo übergeben** und bestätige mit **Jetzt übergeben**.
4. Soll die Staffel lokal bleiben, wähle **Ignorieren**. Für eine spätere Übergabe wähle **Wieder aufnehmen** und dann **Testlauf**. Ein erneuter Import ist bei vollständigen Einzelmeldungen und Sicherungen unnötig.

### Gesicherte Folgenordner verwenden

Bei manuellen Importen über **Usenet Blackhole** kann der Sonarr-Eintrag in der Warteschlange fehlen. Ab v1.3.7 prüft ArrPorter beim ersten Liveimport auch ein eindeutiges Ordnerpaar wie `Serie.2024.S01.1080p-GROUP/Serie.2024.S01E01.1080p-GROUP/`. Stimmen Staffel, Folge und Release überein, kann es die Extras aus dem gesamten Staffelordner sichern. Der Serienordner in der Bibliothek darf `Serie (2025)` heißen. Der gemeinsame Downloadordner bleibt ausgeschlossen.

Bei einem alten Auftrag mit **„Vollständige Sicherung des Pack-Hauptordners fehlt“** lässt sich die Staffel häufig ohne erneuten Import wiederherstellen. Die Prüfung umfasst in diesem Fall nur die gespeicherten Folgenordner. **Bestätige nur, wenn du weißt, dass außerhalb dieser Ordner keine weiteren NFOs oder Untertitel lagen.** Auch ein separater Ordner `Subs` direkt unter dem Staffelordner wäre nicht erfasst.

1. Öffne **Aufträge** und wähle die Staffel. Steht dort noch **Warten**, lass nach der Wartezeit **Aufträge suchen** oder den normalen **Testlauf** laufen.
2. Wähle **Folgenordner prüfen → Bestätigen und testen**. ArrPorter verlangt für jede reguläre Folge einen eigenen, vollständig geprüften Ordner direkt unter dem Packordner. Auch ein leerer Extras-Bestand braucht diesen Nachweis. Die Sicherungen müssen alle gespeicherten Extras abdecken. Widersprüche, beschädigte Sicherungen und nicht zugeordnete Ordner stoppen die Prüfung.
3. Vergleiche **Release, Staffel, Videos und Extras** mit deinem Download. Der Test legt keine Medien-Hardlinks an und sendet nichts an upPollo.
4. Passt alles, wähle **An upPollo übergeben → Jetzt übergeben**. ArrPorter prüft alle Zuordnungen und den Plan erneut. Änderungen erfordern einen neuen Test. Die Automatik nutzt diese Ausnahme auch im Modus `auto` nie.

Ohne Weboberfläche verwendest du nach dem [Wechsel in den Skriptordner](#einen-auftrag-prüfen-und-freigeben) dieselbe Auftrags-ID in beiden Schritten. Der erste Befehl bestätigt den eingeschränkten Prüfumfang und startet nur den Test.

```bash
bash sonarr/sonarr-uppollo.sh --recovery test-episodes "$JOB"
```

Nur nach erfolgreichem Test und eigener Kontrolle folgt die **echte Übergabe**.

```bash
bash sonarr/sonarr-uppollo.sh --recovery apply-episodes "$JOB"
```

### NFOs bei ignorierten Staffeln

**Ignorieren** sperrt die Übergabe auch bei einer verspäteten Abschlussmeldung. ArrPorter gleicht die gespeicherten Einzelmeldungen mit den aktuellen Datei-IDs in Sonarr ab. Es legt passende NFOs aus der Sicherung als Hardlinks direkt neben die Folgen, auch wenn der Download schon entfernt wurde. Der ursprüngliche NFO-Dateiname bleibt erhalten. Die NFO muss zum Dateistamm des Quellvideos oder zum Namen des zugehörigen Release-Ordners passen. Eine Teilstaffel genügt für diese lokale Aktion.

Für ältere ignorierte Aufträge kannst du **NFOs verlinken** wählen. Im Testmodus heißt der Knopf **NFOs prüfen** und zeigt die geplante Anzahl. Beide Aktionen lassen den Auftrag ignoriert und starten weder einen Video-Transit noch eine Übergabe. Die Sicherung und vorhandene Dateien bleiben erhalten. Bei einem Namenskonflikt oder einer fehlgeschlagenen Prüfung bleibt die Übergabe gesperrt. Prüfe das Auftragsprotokoll und nutze nach der Korrektur erneut **NFOs verlinken**.

Der Wiederherstellungsmodus ändert nur `SONARR_PACK_RECOVERY`. Falls die Konfiguration in der Oberfläche schreibgeschützt ist, prüfe die [Dateirechte](WEBUI.md#bedienung-und-erster-test).

## Welche Pakete lassen sich wiederherstellen?

Eine Anime-Serie kann in Staffel 1 regulär 13 Folgen haben, während Sonarr derselben Scene-Staffel 153 Folgen zuordnet. Bei zweimaligem Import können 26 Einzelmeldungen vorliegen. ArrPorter wählt pro Folge die aktuelle Sonarr-Datei-ID und kontrolliert die Original- und Zielpfade. Stimmen alle Zuordnungen, ergibt sich ein Pack mit 13 Videos. Eine abweichende Scene-Anzahl allein verhindert die Wiederherstellung nicht.

- Mindestens zwei verschiedene reguläre Folgen derselben Serie, Staffel und Download-ID mit je einer eigenen Videodatei. Alle regulären Episoden-IDs der Staffel müssen exakt abgedeckt sein. Specials, Mehrfachfolgen in einer Datei, Teilstaffeln und gemischte Zielordner scheiden aus.
- Jede Zuordnung muss mit Sonarr, der Importhistorie und einer vorhandenen, nicht leeren Bibliotheksdatei übereinstimmen. Unterschiedliche Original- oder Zielpfade für dieselbe Folge stoppen die Prüfung.
- Beim Usenet-Blackhole muss ein eindeutiger Staffelordner wie `Serie.S01.1080p-GROUP` direkt unter `BLACKHOLE_BASE` liegen. Unterordner für einzelne Folgen sind möglich. Für SABnzbd, NZBGet und qBittorrent braucht ArrPorter einen passenden `SeasonPack`-Grab, den gleichnamigen Hauptordner und die vollständige Grab-Historie.
- Der ursprüngliche Download darf bereits entfernt sein. Die reguläre Wiederherstellung benötigt eine erfolgreiche Prüfung des ganzen Staffelordners, auch bei null Extras. Nur bei Usenet Blackhole gibt es zusätzlich die [manuell bestätigte Prüfung der Folgenordner](#gesicherte-folgenordner-verwenden).
- Im Automatikmodus kontrolliert ArrPorter vor der Übergabe zusätzlich die Sonarr-Warteschlange. Es wartet bei aktiven oder pausierten Downloads. Ein als abgeschlossen und `importBlocked` markierter Download darf bei passender Serie und identischem Quellpfad weiter geprüft werden.
- Die regulären Quellen- und Releasefilter, die konfigurierten xREL- und srrDB-Prüfungen sowie die Prüfungen von Hardlinks und Zielpfaden bleiben beim Probelauf und der Übergabe aktiv.

## Hintergrundprozess und Fehlerdiagnose

Der gemeinsame Prozess startet beim nächsten Liveimport. Die Pack-Prüfung kann auch bei `SONARR_AUTO_CLEANUP=false` laufen. Nur der Cleanup benötigt die upPollo-Logs. Die Konfiguration wird zwischen den Durchläufen erneut gelesen.

In einer bestehenden Installation kannst du den Prozess als Sonarr-Dienstbenutzer im Projektordner prüfen und bei Bedarf starten. Bei aktiviertem Cleanup oder Automatikmodus kann der Start sofort produktive Aktionen auslösen.

```bash
bash upload_cleanup/automatic.sh sonarr status
bash upload_cleanup/automatic.sh sonarr start
```

Alle folgenden Pfade sind relativ zu `SONARR_TRANSIT_BASE`.

| Beobachtung | Nächster Schritt |
|---|---|
| **Wartend** | Warte die Mindestzeit seit der letzten Meldung ab. Prüfe danach erneut mit `refresh`. |
| **Bereit** | Die Rekonstruktion ist gelungen. Mit **Probelauf** prüfst du zusätzlich die Übergabe. |
| **Blockiert** | Lies die Meldung in `_events/<Job>/recovery.json` und das Auftragslog unter `_logs/<Job>.log`. Nach der Korrektur erneut prüfen. Bei vorhandenem Übergabestatus bleiben weitere Aktionen gesperrt. |
| **Geprüft** | Der Probelauf war erfolgreich. Den Prüfplan findest du unter `_events/<Job>/recovery-plan.json`. |
| **Übergeben** | Prüfe bei Bedarf den Status in `_state/<Job>.json` und das upPollo-Log. |
| Kein Auftrag sichtbar | Prüfe `_logs/cleanup.log` für den Hintergrundprozess und die vier Sonarr-Auslöser. Ein regulärer Abschluss, ein bestehender normaler Plan oder ein Auftragsstatus schließen eine erneute Wiederherstellung aus. |

Lösche bei einem unklaren Übergabeergebnis keine Status- oder Sperrdateien. Prüfe zuerst, ob upPollo den Auftrag bereits angenommen hat.
