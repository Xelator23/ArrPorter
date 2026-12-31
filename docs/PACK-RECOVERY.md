# Sonarr · Fehlenden Staffelabschluss nachholen

Alle Folgen liegen im Serienordner, aber das Auftragslog endet bei `Warte auf On Import Complete`? ArrPorter kann die fehlende Sammelmeldung aus den gespeicherten Einzelmeldungen und der Sonarr-Historie rekonstruieren. Lass die Dateien in der Bibliothek und die Sicherungen im Transit stehen. Du brauchst den Download dafür nicht erneut ins Blackhole zu legen.

**Starte mit `manual`.** Damit entscheidest du bei jedem wiederhergestellten Paket selbst über die Übergabe. Reguläre Sonarr-Importe mit vollständiger Abschlussmeldung laufen wie bisher. Radarr bleibt unverändert.

## Testbranch parallel ausprobieren

Wenn dein Git-Checkout auf Unraid unter `/mnt/user/appdata/scripts/arrporter` liegt und der Sonarr-Container den übergeordneten Ordner als `/scripts` einbindet, kannst du die Offline-Tests separat ausführen. Ersetze `UID:GID` durch den Sonarr-Dienstbenutzer. Der neue Ordner `arrporter-test` muss frei sein.

```bash
cd /mnt/user/appdata/scripts/arrporter &&
git fetch origin feature/sonarr-pack-recovery &&
git worktree add --detach ../arrporter-test FETCH_HEAD &&
docker exec --user UID:GID -w /scripts/arrporter-test Sonarr bash scripts/test.sh
```

Diese Tests verwenden Beispieldaten. Die laufende Installation und ihre Konfiguration bleiben unverändert. Die folgenden Abschnitte beziehen sich auf die eingerichtete Installation, in der du die neue Version einsetzen möchtest.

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
- `SONARR_DRY_RUN=true` sperrt echte Übergaben und pausiert den Sonarr-Hintergrundprozess einschließlich Cleanup. Die manuelle Suche und der Probelauf für einen Auftrag bleiben im Upload-Modus möglich. Für den Test eines einzelnen Pakets genügt **Probelauf** ohne Änderung der globalen Einstellung.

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
| `--recovery ignore "$JOB"` | Auftrag aus der Prüfung nehmen. Die Dateien bleiben erhalten. |
| `--recovery restore "$JOB"` | Ignorierten Auftrag wieder zur manuellen Prüfung vormerken. |
| `--recovery mode manual` | Modus in der gemeinsamen Konfiguration speichern, sofern diese bearbeitbar ist. |

Die Wiederherstellung verwendet eigene Befehle. Kombiniere sie nicht mit `--replay`, `--dry-run` oder Optionen zum Bestätigen fehlender Extras.

## Optionale Weboberfläche

Die Seite **Aufträge** verwendet dieselben Prüfungen wie die Kommandozeile. Der Hintergrundprozess funktioniert auch bei geschlossenem Browser. Die Weboberfläche startet separat.

### Anmeldung einrichten

Lege einmalig ein Passwort mit mindestens zwölf Zeichen fest. Verwende ein interaktives Terminal. Der Benutzername lautet `arrporter`. Der Passwortprüfwert liegt unter `SONARR_TRANSIT_BASE/_state/.recovery-ui.auth` mit Dateimodus `0600`. Starte die Oberfläche mit demselben Dienstbenutzer.

```bash
# Im Unraid-Terminal
docker exec -it --user UID:GID -w /scripts/arrporter Sonarr python3 -B sonarr/recovery_ui.py --init
```

```bash
# Alternativ nativ im Projektordner
python3 -B sonarr/recovery_ui.py --init
python3 -B sonarr/recovery_ui.py
```

Der native Start ohne weitere Optionen bindet den Webserver an [http://127.0.0.1:8780](http://127.0.0.1:8780). Im Container ist diese Adresse nur innerhalb des Containers erreichbar.

### Zugriff im Heimnetz über HTTPS

Für eine IPv4-Adresse außerhalb der lokalen Loopback-Schnittstelle verlangt ArrPorter `--cert` und `--key`. Verwende ein Zertifikat für den Namen, über den du die Seite aufrufst, und eine Zertifikatskette, der deine Geräte vertrauen. Halte den privaten Schlüssel außerhalb des Projektordners. Binde den Zertifikatsordner im Sonarr-Container nur lesbar ein, etwa unter `/certs`. Der Dienstbenutzer benötigt Leserechte auf beide Dateien.

Im Bridge-Modus veröffentlichst du in der Unraid-Containerkonfiguration TCP-Port `8780` des Containers auf dem gewünschten Heimnetz-Port des Hosts. Beschränke den Zugriff auf dein Heimnetz. Im Beispiel lauscht die Oberfläche auf allen IPv4-Schnittstellen im Container.

```bash
docker exec -d --user UID:GID -w /scripts/arrporter Sonarr \
  python3 -B sonarr/recovery_ui.py --bind 0.0.0.0 --port 8780 \
  --cert /certs/fullchain.pem --key /certs/privkey.pem
```

Öffne im Browser beispielsweise `https://arrporter.home.arpa:8780` mit deinem eigenen Hostnamen und Host-Port. Nach einem Containerneustart musst du den über `docker exec -d` gestarteten Webserver erneut starten. Für den Dauerbetrieb kannst du denselben Python-Aufruf im Vordergrund über deine Prozessverwaltung starten. Bei Startproblemen lasse zum Testen `-d` weg, damit die Fehlermeldung im Terminal erscheint.

### Bedienung

1. **Aufträge suchen** prüft gespeicherte Importe wie `refresh`. **Anzeige aktualisieren** liest nur die vorhandene Liste neu ein.
2. Wähle eine Staffel und vergleiche die regulären Folgen, die Scene-Nummerierung, die Videodateien, Mehrfachmeldungen und Extras.
3. Wähle **Probelauf**. Soll die geprüfte Staffel an upPollo gehen, klicke auf **Wiederherstellen & übergeben** und bestätige den Auftrag.
4. Mit **Ignorieren** und **Wieder aktivieren** steuerst du einzelne Aufträge.

Die Schalter **Aus**, **Manuell** und **Automatisch** ändern nur `SONARR_PACK_RECOVERY`. Dafür muss die reguläre, einfach verlinkte `arrporter.conf` dem Dienstbenutzer gehören. Datei und Projektordner müssen für ihn beschreibbar sein. Bei schreibgeschützter Installation, alternativer Konfiguration oder dynamischer bzw. mehrfacher Zuweisung änderst du den Wert direkt in der Konfiguration.

## Welche Pakete lassen sich wiederherstellen?

Eine Anime-Serie kann in Staffel 1 regulär 13 Folgen haben, während Sonarr derselben Scene-Staffel 153 Folgen zuordnet. Bei zweimaligem Import können 26 Einzelmeldungen vorliegen. ArrPorter wählt pro Folge die aktuelle Sonarr-Datei-ID und kontrolliert die Original- und Zielpfade. Stimmen alle Zuordnungen, ergibt sich ein Pack mit 13 Videos. Eine abweichende Scene-Anzahl allein verhindert die Wiederherstellung nicht.

- Mindestens zwei verschiedene reguläre Folgen derselben Serie, Staffel und Download-ID mit je einer eigenen Videodatei. Alle regulären Episoden-IDs der Staffel müssen exakt abgedeckt sein. Specials, Mehrfachfolgen in einer Datei, Teilstaffeln und gemischte Zielordner scheiden aus.
- Jede Zuordnung muss mit Sonarr, der Importhistorie und einer vorhandenen, nicht leeren Bibliotheksdatei übereinstimmen. Unterschiedliche Original- oder Zielpfade für dieselbe Folge stoppen die Prüfung.
- Beim Usenet-Blackhole muss ein eindeutiger Staffelordner wie `Serie.S01.1080p-GROUP` direkt unter `BLACKHOLE_BASE` liegen. Unterordner für einzelne Folgen sind möglich. Für SABnzbd, NZBGet und qBittorrent braucht ArrPorter einen passenden `SeasonPack`-Grab, den gleichnamigen Hauptordner und die vollständige Grab-Historie.
- Der ursprüngliche Download darf bereits entfernt sein. Eine erfolgreich geprüfte Extras-Sicherung des ganzen Staffelordners bleibt erforderlich, selbst wenn sie null Dateien enthält.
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
