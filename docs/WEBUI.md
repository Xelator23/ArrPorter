# ArrPorter v1.3.7 · Optionale Weboberfläche

Die [Skriptinstallation](ANLEITUNG.md) genügt für Importe, Extras, Cleanup und die [Wiederherstellung von Staffeln](PACK-RECOVERY.md). Radarr startet weiter `radarr/radarr-import-chain.sh`, Sonarr `sonarr/sonarr-uppollo.sh`. Ergänze bei Bedarf **eine** der drei Varianten unten. Die Oberfläche arbeitet mit deinen echten Aufträgen und Einstellungen.

> **HTTP ohne Anmeldung oder Verschlüsselung.** Jeder mit Zugriff kann Aufträge sehen, Einstellungen ändern und Übergaben an upPollo auslösen. Nutze die Oberfläche nur lokal oder in einem vertrauenswürdigen Heimnetz. Sperre den Port für Gäste und fremde Netze. Keine Freigabe ins Internet.

## Vor dem Start

- Bei einer **Neuinstallation** legt der Unraid-Installer die Vorlagen im Testmodus an. Für Compose oder uv führe vorher einmal `bash scripts/initialize.sh` im Projektordner aus. Alternativ kannst du die [gemeinsame Konfiguration und Filter](ANLEITUNG.md#3-private-konfiguration) selbst anlegen. Eine bestehende Installation braucht diesen Schritt nicht.
- Trage Adressen ein, die aus den Importdiensten und der Weboberfläche erreichbar sind. `127.0.0.1` im UI-Container führt zum UI-Container selbst.
- Starte die UI mit dem Benutzer der Arr-Dienste ohne Root-Rechte. Prüfe dessen UID und GID, auf Unraid zum Beispiel `99:100`. Die Docker-Vorbereitung setzt für die privaten Ordner `0700` und für Dateien `0600`. Wenn Radarr und Sonarr unterschiedliche UIDs verwenden, nutze für die Docker-Variante zuerst einen gemeinsamen Dienstbenutzer oder wähle die native Variante mit passenden Gruppenrechten.
- Führe die Befehle im ArrPorter-Projektordner aus. Verwende für den Browser die eingestellte IPv4-Adresse, etwa `http://192.168.1.20:8781/`. Ersetze die Beispiel-IP durch die Adresse deines Servers.

### Was sich für Docker ändert

Warte laufende Importe ab. `scripts/prepare-ui.sh` sichert die vorhandenen Dateien in einem privaten Ordner `backup-ui-…` und richtet `config/arrporter.conf`, `config/radarr/filters.conf` und `config/sonarr/filters.conf` für die vorhandenen Konfigurationen ein. Relative Symlinks an den bisherigen Stellen erhalten die Skriptpfade. Binde deshalb bei Radarr und Sonarr weiterhin den ganzen Projektordner oder dessen Elternordner ein. Bearbeite nach der Umstellung direkt die Dateien unter `config/`, damit die Links erhalten bleiben. Schütze auch die Sicherung, sie enthält die Zugangsdaten.

Unraid und Compose laden das Linux-Image für AMD64 standardmäßig von GitHub. [Lokale Builds](#lokal-bauen) bleiben möglich. Die UI bekommt im Bridge-Netz nur zwei schreibbare Host-Verzeichnisse, `./config` unter `/app/config` und deinen gemeinsamen Datenordner unter `/data`. Sie benötigt keinen Docker-Socket. Die Pfade für Downloads, Bibliothek, Transit und Seeding müssen mit denen der Arr-Dienste übereinstimmen. Der Cleanup läuft weiterhin bei den Importskripten. Den Zugriff auf die upPollo-Logs brauchen die [Arr-Dienste](ANLEITUNG.md#5-cleanup-integriert-aktivieren).

## 1. Unraid mit Vorlage

Öffne das Unraid-Terminal und starte den Installer. Er fragt nach der privaten IPv4-Adresse von Unraid, lädt das Image, führt die Docker-Vorbereitung automatisch aus und installiert `my-ArrPorter.xml`.

```bash
cd /mnt/user/appdata/scripts/arrporter
bash deploy/unraid/install.sh
```

Wähle **Docker → Add Container → Template → ArrPorter**. Prüfe IP, Port und Pfade, klicke **Apply** und öffne **WebUI** am Container. Für [gemeinsame Updates](#gemeinsame-updates) richte nach dem Start die beiden Skriptpfade ein.

Die Standardwerte sind `ARRPORTER_DATA=/mnt/user/data`, `ARRPORTER_UID=99`, `ARRPORTER_GID=100` und `ARRPORTER_PORT=8781`. Für abweichende Werte kannst du dem Installer die Variablen direkt mitgeben. Mit `ARRPORTER_HOST` entfällt die IP-Abfrage.

```bash
ARRPORTER_HOST=192.168.1.20 ARRPORTER_PORT=8781 ARRPORTER_DATA=/mnt/user/data \
  ARRPORTER_UID=99 ARRPORTER_GID=100 bash deploy/unraid/install.sh
```

## 2. Docker Compose unter Linux

Kopiere die Vorlage einmalig neben `compose.yaml`. Passe in `.env` Datenpfad, Benutzer, Gruppe, IP und Port an. `ARRPORTER_HOST=127.0.0.1` erlaubt den Aufruf auf dem Server selbst. Für Zugriff im Heimnetz trage dort dessen private IPv4-Adresse ein.

```bash
cp -n deploy/compose.env.example .env
```

Verwende bei der Vorbereitung dieselbe UID und GID wie in `.env`. Der Datenordner muss bereits existieren. Führe die Vorbereitung als Dienstbenutzer oder bei einem Eigentümerwechsel als root durch.

```bash
bash scripts/prepare-ui.sh 99:100
docker compose up -d --pull always
docker compose logs --tail=30 ui
```

Damit deine Importskripte mit jeder neuen Image-Version aktualisiert werden, richte [gemeinsame Updates](#gemeinsame-updates) ein.

## 3. Nativ unter Linux mit uv

Verwende den Dienstbenutzer und die [Werkzeuge der Skriptinstallation](ANLEITUNG.md#2-skripte-installieren), darunter Bash, jq, GNU coreutils und flock. Mit installiertem `uv` startet die Oberfläche im Vordergrund. Die vorhandenen Konfigurationsdateien können an ihren ursprünglichen Orten bleiben.

```bash
uv run --no-project --python 3.12 sonarr/recovery_ui.py --bind 127.0.0.1
```

Öffne lokal [http://127.0.0.1:8781](http://127.0.0.1:8781). Für das Heimnetz ersetze `127.0.0.1` bei `--bind` durch die private IPv4-Adresse des Servers. Mit `--port 8782` wählst du beispielsweise einen anderen Port. Für den Dauerbetrieb gibt es eine [systemd-Vorlage](../deploy/uv/arrporter.service.example). Passe Benutzer, Gruppe, Arbeitsverzeichnis, uv-Pfad und Bindung an.

## Bedienung und erster Test

1. Öffne **Einstellungen → Einrichtung**. Trage unter **Instanzen** die Adressen und API-Keys für Radarr und Sonarr ein. Richte zusätzlich **upPollo** und **qBittorrent** ein. Das Logverzeichnis für upPollo und die Upload-Ziele gelten aus Sicht der Importdienste. **Verbindung testen** prüft vom UI-Server aus und legt keinen Auftrag an.
2. Unter **Instanzen** findest du den Skriptpfad für jede Verbindung. Kopiere ihn in den passenden Arr-Dienst und verwende dort **Test**. Prüfe den ersten Import im Testmodus. [Alle Schritte für mehrere Instanzen](INSTANZEN.md).
3. Unter **Filter** bearbeitest du Tags, Auflösungen, Gruppen und gesperrte Quellen je Instanz. **Release prüfen** zeigt eine lokale Vorschau der Namensfilter. Dateien, Quellen und Metadaten prüft erst der Import. Die Schalter unter **Einstellungen → Release-Prüfung** gelten für alle Instanzen.
4. **Cleanup** steuert die Bereinigung pro Instanz und das gemeinsame Intervall. Ein laufender Cleanup liest die Einstellungen vor dem nächsten Durchlauf neu ein. Bei einem fehlenden Sonarr-Abschluss wähle zunächst **Manuell** und prüfe den Auftrag im **Testlauf**. [Voraussetzungen und Automatik](PACK-RECOVERY.md)

Leere Geheimnisfelder behalten beim Speichern den hinterlegten Wert. Änderst du die Adresse oder den qBittorrent-Benutzernamen, gib den zugehörigen Schlüssel oder das Passwort erneut ein. Die UI sendet gespeicherte Geheimnisse nicht an den Browser. Neu eingegebene Zugangsdaten werden über die HTTP-Verbindung übertragen. Die Sicherungen in `.backups/` neben der jeweiligen Datei enthalten die bisherigen Werte. Schütze diese Ordner wie die aktuelle Konfiguration.

Wenn ein Bereich nur lesbar ist, prüfe Eigentümer, Schreibrechte der Datei und des Elternordners sowie die Schreibweise laut Vorlage. Mehrfache oder dynamische Zuweisungen können die Bearbeitung sperren. Bei gleichzeitig geänderten Einstellungen lade die Ansicht neu.

## Dienste in der Seitenleiste

Jede Radarr- und Sonarr-Instanz, upPollo und qBittorrent erscheinen erst, wenn die Adresse und alle erforderlichen Zugangsdaten gespeichert sind. Ist keine Verbindung eingerichtet, entfällt der gesamte Bereich. Unter **Einstellungen** kannst du die Dienste jederzeit einrichten. Ein Klick auf einen sichtbaren Dienst öffnet seine Verbindungseinstellungen. Die [Originalsymbole der Dienste](https://github.com/Xelator23/ArrPorter/blob/v1.3.7/sonarr/web/service-icons/README.md) lädt der Browser direkt von ArrPorter.

Der UI-Server prüft die gespeicherten Verbindungen beim Start, nach Änderungen der Zugangsdaten und alle fünf Minuten. Die Prüfung läuft auch bei geschlossenem Browser. Alle geöffneten Ansichten lesen dasselbe Ergebnis. Die reine Skriptinstallation führt diese Hintergrundprüfung nicht aus.

| Punkt | Bedeutung |
| --- | --- |
| Grün | Die API hat die letzte Prüfung erfolgreich beantwortet. |
| Rot | Der Dienst war nicht erreichbar oder hat unerwartet geantwortet. |
| Orange | Die Prüfung läuft oder der Dienst hat den Zugriff verweigert. |
| Grau | Der Dienst ist deaktiviert oder es liegt kein aktuelles Ergebnis vor. |

Halte den Mauszeiger über einen Eintrag, um den Grund und den letzten Prüfzeitpunkt zu sehen. Im mobilen Menü steht der Status neben dem Namen. **Verbindung testen** aktualisiert den Punkt sofort, wenn du die gespeicherten Verbindungsdaten testest.

Radarr und Sonarr liefern ihren Systemstatus. upPollo erhält eine Prüfanfrage ohne Dateipfad und ohne InfoHash. Dabei entsteht kein Upload. Für qBittorrent meldet sich ArrPorter an, liest die Version und meldet sich wieder ab. Lehnt qBittorrent die Anmeldung ab, pausieren weitere automatische Anmeldeversuche. Prüfe die Zugangsdaten und speichere die Korrektur oder bestätige die bestehende Verbindung mit **Verbindung testen**.

## Bibliothekstitel und Cover

ArrPorter ordnet Medien über die Kennungen der jeweiligen Instanz zu. Die Liste zeigt bei einem Treffer den Bibliothekstitel und das lokale Poster. Sonarr bevorzugt ein lokal verfügbares Staffelbild und verwendet sonst das Serienposter. Fehlt ein lokales Bild, bleibt das bisherige Symbol sichtbar. Die Auftragsdetails enthalten auch den Release-Namen. Eine Änderung der Anzeige benennt keine Medien um.

Unter **Einstellungen → Allgemein** kannst du die Bibliotheksvorgabe, Deutsch, Englisch oder den Originaltitel wählen. Gibt es keine eindeutige Übersetzung, bleibt der Bibliothekstitel erhalten. Die UI ruft Bilder über die eigene Instanz ab und folgt keinen fremden Bildadressen. Die Zuordnung läuft im Hintergrund. Das erste Laden kann deshalb zunächst die bisherigen Titel und Symbole zeigen.

Bei Sonarr zeigen **Letzte Aufträge**, **Aufträge** und die Auftragsdetails zum Beispiel **Staffel 3 Pack**, **Staffel 3 Folge 11** oder **Staffel 3 Folgen 11–12**. Das funktioniert auch bei übersprungenen Importen, sofern die Sonarr-Meldung die Zuordnung enthält. Ist nur die Staffel bekannt, steht dort weiterhin **Staffel 3**. Nach diesen Angaben kannst du in der Auftragsliste suchen.

Zeigt ein Sonarr-Auftrag **Pack prüfen**, kannst du bei Usenet Blackhole die [gesicherten Folgenordner prüfen](PACK-RECOVERY.md#gesicherte-folgenordner-verwenden). Die Übergabe erfordert einen erfolgreichen Test und deine gesonderte Freigabe.

Fehlt die Abschlussmeldung einer Staffel, kannst du den Auftrag **ignorieren**. ArrPorter verlinkt passende NFOs direkt neben den Folgen und zeigt die Anzahl an. Bei bereits ignorierten Staffeln wähle **NFOs verlinken** oder im Testmodus **NFOs prüfen**. Der Auftrag bleibt ignoriert. Für eine spätere Übergabe wähle **Wieder aufnehmen → Testlauf** und prüfe den Plan vor der Freigabe. [NFOs bei ignorierten Staffeln](PACK-RECOVERY.md#nfos-bei-ignorierten-staffeln)

## Filmtitel und Fehlergründe

Bei neuen Radarr-Importen protokolliert das Skript den von Radarr gemeldeten Filmtitel und das Jahr vor der ersten Filterprüfung. In **Letzte Aufträge** und **Aufträge** steht der Kurzgrund direkt unter dem Titel. Du kannst nach Titel, Jahr oder Kurzgrund suchen.

- **Übersprungen · Quelltracker ausgeschlossen** bedeutet, dass der Tracker auf der Sperrliste steht. ArrPorter übergibt den Film nicht an upPollo und versucht den Upload für diesen Import auch später nicht erneut.
- **Blockiert** zeigt andere Filtertreffer an, etwa eine gesperrte Release-Gruppe oder Auflösung.
- **Fehler** öffnet mit einem Klick auf den Auftrag die **Fehlerbeschreibung**. Dort siehst du zum Beispiel, ob mehrere NFO-Dateien im Hauptordner infrage kommen, ein Untertitel fehlt oder die CRC32 abweicht. Bei srrDB zeigt ArrPorter bis zu sechs Abweichungen mit erkannten Dateinamen und verfügbaren Prüfsummen. Auch ältere Aufträge profitieren davon, solange ihre Protokolle noch vorliegen. Private Pfade, Adressen und unbekannte Diagnoseausgaben bleiben ausgeblendet.
- **srrDB · NFO nicht eindeutig** bedeutet, dass ArrPorter keine eindeutige NFO zuordnen konnte. Meldet das Skript zwei lokale Kandidaten, zeigt die UI die geprüften Dateinamen und ob ihr Inhalt übereinstimmt. Alte Protokolle enthalten nur den betroffenen Ordner. Bei neuen Aufträgen kann ArrPorter [unter mehreren NFOs die passende auswählen](ANLEITUNG.md#mehrere-lokale-nfos). Im Protokoll steht, ob die lokale CRC32 passte oder die Original-NFO nachgeladen wurde.

Bei älteren Radarr-Abbrüchen ohne gespeicherten Titel nutzt die Oberfläche nach Möglichkeit den Radarr-Verlauf. Dafür muss Radarr über `RADARR_URL` und `RADARR_API_KEY` aus der gemeinsamen Konfiguration für die Oberfläche erreichbar sein. Sie liest bei Bedarf die letzten 200 Ereignisse und speichert das Ergebnis für 15 Minuten im Arbeitsspeicher. Nur wenn Download-ID und importierter Dateipfad exakt dieselbe Auftrags-ID ergeben und der Film eindeutig ist, erscheint in den Details **Filmtitel aus · Radarr-Verlauf**.

Ohne Treffer bleibt der Name aus dem Release sichtbar. Fehlt auch dieser, zeigt die Liste **Titel unbekannt** und den Anfang der Auftrags-ID. Der Abgleich ändert keine Aufträge oder Dateien und löst keine Übergabe aus.

## Automatische Aktualisierung

Auf der **Übersicht** siehst du unter **Letzte Aufträge** die sieben zuletzt aktualisierten Aufträge. Wenn du eine Quelle auswählst, zeigt die Liste die letzten sieben Aufträge dieser Quelle. Die Transitsumme oben gilt weiterhin für alle geladenen Quellen.

Solange die Übersicht sichtbar ist, prüft ArrPorter alle drei Sekunden die Änderungsmerkmale der Auftragsdateien, Protokolle und Verzeichnisse. Sobald sich etwas ändert, lädt die Oberfläche die Daten neu. So siehst du auch Importe aus Radarr und Sonarr, Fehler und abgeschlossene Bereinigungen. Ein zusätzlicher Abgleich nach einer Minute erfasst auch Änderungen, die das Dateisystem nicht direkt gemeldet hat.

Wechselst du die Ansicht oder blendest du den Tab aus, pausiert die Prüfung. Beim Zurückkehren lädt die Übersicht den aktuellen Stand. Bei einer Verbindungsstörung bleiben die letzten Daten sichtbar und ArrPorter versucht es automatisch erneut. Über **Anzeige aktualisieren** kannst du weiterhin sofort neu laden.

Die automatische Prüfung liest ausschließlich Daten. Sie startet weder eine Staffelsuche noch eine Übergabe an upPollo oder einen Cleanup.

## Transitbestand

Beim Aktualisieren prüft ArrPorter die geplanten Dateien der zuletzt geladenen Aufträge direkt im Transit. Die Aktivitätsliste lädt bis zu 64 Aufträge pro Dienst. Die Übersicht und der Filter **Im Transit** zählen vorhandene Dateien und ihre aktuellen Größen. Sie zeigen das logische Datenvolumen der Hardlinks, keinen zusätzlich belegten Speicherplatz. Bei einem teilweise geleerten Ordner siehst du die verbleibenden Dateien und einen Hinweis im Auftrag.

| Status | Bedeutung |
|---|---|
| Im Transit | Mindestens eine zum Auftrag gehörende Datei ist noch vorhanden. |
| Kein Transit | Alle erwarteten Dateien fehlen. Der Verlauf bleibt sichtbar. Ein erfolgreicher Upload ist damit nicht belegt. |
| Abgelöst | Ein neuerer Auftrag belegt denselben Transitpfad. ArrPorter zählt den Bestand nur einmal. |
| Nicht prüfbar | Ein Pfad ist unsicher, die Leserechte fehlen oder das Prüflimit wurde erreicht. Der Auftrag zählt nicht zur Summe. |
| Übergeben | Eine Sonarr-Übergabemeldung allein belegt keinen aktuellen Transitbestand. |
| Bereinigt | Der Cleanup hat die Bereinigung im Auftragsstatus dokumentiert. |

Diese Prüfung liest nur Metadaten. Sie entfernt weder Dateien noch Aufträge und ändert den Cleanup nicht.

## Auftragsprotokoll

Öffne **Aufträge → Auftrag auswählen → Protokoll anzeigen** neben der Auftrags-ID. Das Kopiersymbol kopiert die ID oder markiert sie zum manuellen Kopieren, wenn der Browser unter HTTP den Zugriff auf die Zwischenablage sperrt. **Aktualisieren** lädt neue Meldungen nach. Mit **Esc** schließt du die Ansicht.

Die UI liest beim Öffnen ausschließlich `_logs/<Auftrags-ID>.log` aus dem Transit des gewählten Dienstes. Du siehst bekannte Meldungen, etwa Filterentscheidungen, Extras und den HTTP-Status. Private Pfade, vertrauliche Felder und unbekannte Diagnoseausgaben werden ausgeblendet. Lange Logs zeigen bis zu 200 Zeilen aus dem Anfang und dem neuesten Abschnitt. Das vollständige Original bleibt auf dem Server. Fehlt das Protokoll, prüfe den Transitpfad und die Leserechte der UI. Das allgemeine Cleanup-Log und die Logs von upPollo gehören nicht zur Auftragsansicht.

![Auftragsprotokoll mit Beispieldaten](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.7/assets/job-log.png)

## Quellen verwalten

Unter **Quellen** siehst du die zuletzt erkannten Clients. Klicke einen davon an oder wähle **Quelle hinzufügen**. Das Stiftsymbol ändert Anzeigename und Zuordnung. Der Papierkorb entfernt den Eintrag nach Bestätigung. Dabei bleiben Aufträge, Dateien, Importfilter und die Download-Clients selbst unverändert. **Standard wiederherstellen** setzt die Liste auf Torrent, Usenet, Blackhole und Sonstige zurück.

![Quellenverwaltung mit Beispielaufträgen](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.7/assets/sources.png)

### Mehrere Blackholes unterscheiden

Gib den Blackholes unter **Settings → Download Clients** in Radarr oder Sonarr unterschiedliche Namen. Wenn beide den Typ `Usenet Blackhole` haben, lege in ArrPorter pro Client eine Zuordnung über **Client-Name** an.

| Anzeigename in ArrPorter | Zuordnung über | Wert aus dem Auftrag |
|---|---|---|
| OCH | Client-Name | JDownloader |
| FTP | Client-Name | FTP Eingang |
| Blackhole | Quellgruppe | Blackhole |

Der konkrete Clientname hat Vorrang vor dem Clienttyp. Danach greift die allgemeine Quellgruppe. Bei Namen und Typen zählt der vollständige Wert, die Groß- und Kleinschreibung ist egal. Lässt du beim Anlegen den Clientnamen leer, übernimmt ArrPorter den Anzeigenamen als Zuordnung. Anschließend kannst du beide getrennt ändern. Gleiche Clientnamen in Radarr und Sonarr teilen sich dieselbe Zuordnung.

In den Auftragsdetails siehst du den verfügbaren Clientnamen und Typ. Sonarr verwendet die gespeicherte Importmeldung. Bei Radarr steht der Clientname ab v1.1.0 in neuen Auftragslogs. Ältere Aufträge ohne Namen bleiben beispielsweise unter **Blackhole**. Entfernst du eine Regel, greift die nächste passende Zuordnung. Ohne Treffer bleiben die Aufträge unter **Ohne Zuordnung** sichtbar. Die ursprüngliche Downloadseite wird nicht ermittelt. Ein Eintrag für FTP benennt einen vorhandenen Importweg und richtet keinen FTP-Client ein.

**Ohne Zuordnung** zeigt die Zahl der noch offenen Zuordnungen je Dienst. Wenn älteren Einträgen der Clientname fehlt und keine Regel passt, kann ArrPorter den bekannten Typ `qBittorrent`, `SABnzbd` oder `NZBGet` einer gleichnamigen Client-Regel zuordnen. In den Details steht dann, dass die Zuordnung auf dem Typ beruht. Bei einem Blackhole lässt sich der einzelne Client allein aus dem Typ nicht ermitteln. Du kannst unter **Aufträge ohne Client-Namen** den Typ auswählen und eine gemeinsame Quelle anlegen.

Die Liste enthält bis zu 32 Quellen. Ab fünf Einträgen erreichst du alle Quellen in der Übersicht über **Weitere**. Unter **Aufträge** kannst du nach Quelle und Client suchen. Die Auswahl verändert ausschließlich die Anzeige. Zugelassene Indexer und Tracker bearbeitest du weiter unter **Filter → Quellen**.

### Speicherort und Updates

Die UI legt beim ersten Speichern eine private `sources.json` neben der aktiven `arrporter.conf` an. Bei Unraid und Compose ist das `config/sources.json` im Projektordner. Die Datei gehört zum lokalen Backup. Beim Wechsel von einer nativen Installation zu Docker sichert und übernimmt die Vorbereitung auch diese Datei. Für die Bearbeitung braucht der Dienstbenutzer Schreibrechte im Konfigurationsordner.

Das GitHub-Symbol neben der Versionsnummer unten links öffnet das Repository in einem neuen Tab. Mobil findest du denselben Link im Menü.

## Aktualisieren

### Bestehende Docker-Installation einmalig umstellen

Sichere `config/` und warte laufende Importe ab. Wenn du bereits die UI aus v1.0 oder v1.1 verwendest, bleiben die vorhandenen Pfade für `/app/config` und `/data`, die Heimnetz-IP, der Port und die Benutzerkennung erhalten. Die Skripte und die Oberfläche greifen auf dieselben Einstellungen zu.

**Unraid** – In **Docker → ArrPorter → Edit** die erweiterte Ansicht öffnen.

1. Im Feld **Repository** `ghcr.io/xelator23/arrporter:latest` eintragen. Im Feld **Registry URL** kannst du [das Paket auf GitHub](https://github.com/Xelator23/ArrPorter/pkgs/container/arrporter) verlinken.
2. Unter **Extra Parameters** nur `--pull=never` entfernen. Alle anderen Parameter behalten. Unter **Icon URL** bei Bedarf `https://raw.githubusercontent.com/Xelator23/ArrPorter/main/assets/arrporter-icon.png` eintragen.
3. **Apply** wählen und das Containerprotokoll prüfen. Bei bestehender, bereits vorbereiteter Konfiguration ist kein neuer Installer nötig. Der Installer überschreibt keine gespeicherte Vorlage.

**Compose** – Aktuelles Paket im Projektordner einrichten oder im Git-Checkout einmal `git pull --ff-only` ausführen. Behalte deine `.env` und `config/`. Entferne lokale Overrides für alte Images und starte `docker compose up -d --pull always`.

### Gemeinsame Updates

Beim Containerstart erscheint im Docker-Log **ArrPorter-Hooks bereit unter config/live**. Dafür müssen die gemeinsame Konfiguration und beide Filter wie oben vorbereitet sein. Mit `ARRPORTER_PUBLISH_HOOKS=false` kannst du die Bereitstellung ausschalten. In diesem Fall verwaltest du die Skripte weiterhin selbst.

1. Stelle sicher, dass beide Arr-Dienste den kompletten Ordner `config` sehen. Bei der üblichen Einbindung von `/mnt/user/appdata/scripts` unter `/scripts` passt das bereits. Nur den Link `live` einzubinden reicht für den Versionswechsel und die relativen Konfigurationslinks nicht aus. Nutze das gemeinsame Dienstkonto ohne Root-Rechte.
2. Prüfe auf dem Unraid-Host die beiden Versionen. Passe `99:100` bei abweichendem Dienstkonto an.

   ```bash
   docker exec --user 99:100 Radarr bash /scripts/arrporter/config/live/radarr/radarr-import-chain.sh --version
   docker exec --user 99:100 Sonarr bash /scripts/arrporter/config/live/sonarr/sonarr-uppollo.sh --version
   ```

3. Wenn beide Aufrufe die Version der UI melden, ändere jeweils die **bestehende** Verbindung unter **Einstellungen → Verbindungen → Custom Script**. Behalte die bisherigen Auslöser. Teste und speichere die neuen Pfade. Verwende pro Dienst nur eine Verbindung.

   | Dienst | Pfad im Arr-Container |
   |---|---|
   | Radarr | `/scripts/arrporter/config/live/radarr/radarr-import-chain.sh` |
   | Sonarr | `/scripts/arrporter/config/live/sonarr/sonarr-uppollo.sh` |

4. Läuft noch ein Cleanup aus dem bisherigen Skriptordner, starte den betroffenen Arr-Dienst nach Abschluss laufender Importe einmal neu. So gibt der alte Prozess seine Sperre frei. Der nächste Live-Import startet bei aktivierter Automatik die neue Version.

**Weitere Updates** – Wähle in Unraid **Docker → Nach Updates suchen → ArrPorter → Update** oder führe bei Compose `docker compose up -d --pull always` aus. Der Tag `:latest` zeigt auf das neueste stabile Image. Erst beim Abruf und Neuerstellen des Containers wird es aktiv. Einen Zeitplan richtet ArrPorter nicht ein.

ArrPorter legt vollständige Skriptversionen in `config/versions/` ab und schaltet `config/live` erst nach der Prüfung um. Laufende Importe behalten ihre Version. Der integrierte Cleanup wechselt zwischen Durchläufen. Der Git-Checkout und die Einstellungen bleiben unverändert. Bei einem Fehler bleibt die vorherige Skriptversion erhalten. Prüfe bei einer Warnung im Containerlog die beiden Versionsausgaben und die Dateirechte. Ändere die Dateien unter `versions/` nicht von Hand. Die bisherigen Versionen bleiben für laufende Prozesse und einen Wechsel zurück erhalten.

**Warnung „Hook-Update übersprungen“ nach dem Wechsel auf v1.2.4**

Beim Prüfen älterer Skripte erwartete v1.2.4 bereits die neue Datei `scripts/subtitle_check.py`. So konnte die Oberfläche v1.2.4 anzeigen, während Radarr und Sonarr noch die vorige Version verwendeten. Aktualisiere den Container direkt auf v1.2.5 oder neuer und prüfe die beiden Versionsausgaben wie oben beschrieben. Lass `config/live` und `config/versions/` unverändert. Bleibt die Warnung bestehen, prüfe die genaue Meldung im Containerlog. Fehlende, zusätzliche oder veränderte Dateien können den Wechsel weiterhin verhindern.

**Feste Version** – Wähle ab v1.2.0 beispielsweise `ghcr.io/xelator23/arrporter:1.3.7` als Repository oder als `ARRPORTER_IMAGE` in der Compose-Datei `.env`. Erstelle den Container neu. Die bisherigen Versionen v1.0 und v1.1 kennen den Pfad `config/live` noch nicht.

### Lokal bauen

Unter Unraid baut `bash deploy/unraid/install.sh --local` das Image als `arrporter-ui:latest` und mit der lokalen Versionsnummer. Wähle dieses lokale Repository und verwende dafür `--pull=never`. Für Compose baue und starte im Projektordner mit den vorbereiteten Einstellungen.

```bash
docker build -t arrporter-ui:latest .
ARRPORTER_IMAGE=arrporter-ui:latest ARRPORTER_PULL_POLICY=never docker compose up -d --pull never
```

Für lokale Builds aktualisiere vor jedem Neubau den Projektordner. Setze bei dauerhafter Nutzung beide Variablen in `.env`.

### Skripte und uv

Bei den bisherigen Skriptpfaden ohne `config/live` aktualisierst du weiterhin den [Projektordner](ANLEITUNG.md#7-updates-und-bestehende-installationen). Bei uv starte zusätzlich den UI-Prozess oder den zugehörigen Dienst neu.
