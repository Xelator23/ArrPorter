# ArrPorter v1.0.0 · Optionale Weboberfläche

Die [Skriptinstallation](ANLEITUNG.md) genügt für Importe, Extras, Cleanup und die [Wiederherstellung von Staffeln](PACK-RECOVERY.md). Radarr startet weiter `radarr/radarr-import-chain.sh`, Sonarr `sonarr/sonarr-uppollo.sh`. Ergänze bei Bedarf **eine** der drei Varianten unten. Die Oberfläche arbeitet mit deinen echten Aufträgen und Einstellungen.

> **HTTP ohne Anmeldung oder Verschlüsselung.** Jeder mit Zugriff kann Aufträge sehen, Einstellungen ändern und Übergaben an upPollo auslösen. Nutze die Oberfläche nur lokal oder in einem vertrauenswürdigen Heimnetz. Sperre den Port für Gäste und fremde Netze. Keine Freigabe ins Internet.

## Vor dem Start

- Richte zuerst die [gemeinsame Konfiguration und Filter](ANLEITUNG.md#3-private-konfiguration) ein. Für die Staffelprüfung müssen Sonarr und upPollo aus der UI-Umgebung erreichbar sein. Bei getrennten Containern verwende erreichbare LAN-Adressen. `127.0.0.1` im UI-Container führt zum UI-Container selbst.
- Starte die UI mit dem Benutzer der Arr-Dienste ohne Root-Rechte. Prüfe dessen UID und GID, auf Unraid zum Beispiel `99:100`. Die Docker-Vorbereitung setzt für die privaten Ordner `0700` und für Dateien `0600`. Wenn Radarr und Sonarr unterschiedliche UIDs verwenden, nutze für die Docker-Variante zuerst einen gemeinsamen Dienstbenutzer oder wähle die native Variante mit passenden Gruppenrechten.
- Führe die Befehle im ArrPorter-Projektordner aus. Verwende für den Browser die eingestellte IPv4-Adresse, etwa `http://192.168.1.20:8781/`. Ersetze die Beispiel-IP durch die Adresse deines Servers.

### Was sich für Docker ändert

Warte laufende Importe ab. `scripts/prepare-ui.sh` sichert die vorhandenen Dateien in einem privaten Ordner `backup-ui-…` und richtet `config/arrporter.conf`, `config/radarr/filters.conf` und `config/sonarr/filters.conf` für die vorhandenen Konfigurationen ein. Relative Symlinks an den bisherigen Stellen erhalten die Skriptpfade. Binde deshalb bei Radarr und Sonarr weiterhin den ganzen Projektordner oder dessen Elternordner ein. Bearbeite nach der Umstellung direkt die Dateien unter `config/`, damit die Links erhalten bleiben. Schütze auch die Sicherung, sie enthält die Zugangsdaten.

Unraid und Compose bauen das Image lokal. Die UI bekommt im Bridge-Netz nur zwei schreibbare Host-Verzeichnisse, `./config` unter `/app/config` und deinen gemeinsamen Datenordner unter `/data`. Sie benötigt keinen Docker-Socket. Die Pfade für Downloads, Bibliothek, Transit und Seeding müssen mit denen der Arr-Dienste übereinstimmen. Der Cleanup läuft weiterhin bei den Importskripten. Den Zugriff auf die upPollo-Logs brauchen die [Arr-Dienste](ANLEITUNG.md#5-cleanup-integriert-aktivieren).

## 1. Unraid mit Vorlage

Öffne das Unraid-Terminal und starte den Installer. Er fragt nach der privaten IPv4-Adresse von Unraid, baut das Image, führt die Docker-Vorbereitung automatisch aus und installiert `my-ArrPorter.xml`.

```bash
cd /mnt/user/appdata/scripts/arrporter
bash deploy/unraid/install.sh
```

Wähle **Docker → Add Container → Template → ArrPorter**. Prüfe IP, Port und Pfade, klicke **Apply** und öffne **WebUI** am Container.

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
docker compose up -d --build
docker compose logs --tail=30 ui
```

## 3. Nativ unter Linux mit uv

Verwende den Dienstbenutzer und die [Werkzeuge der Skriptinstallation](ANLEITUNG.md#2-skripte-installieren), darunter Bash, jq, GNU coreutils und flock. Mit installiertem `uv` startet die Oberfläche im Vordergrund. Die vorhandenen Konfigurationsdateien können an ihren ursprünglichen Orten bleiben.

```bash
uv run --no-project --python 3.12 sonarr/recovery_ui.py --bind 127.0.0.1
```

Öffne lokal [http://127.0.0.1:8781](http://127.0.0.1:8781). Für das Heimnetz ersetze `127.0.0.1` bei `--bind` durch die private IPv4-Adresse des Servers. Mit `--port 8782` wählst du beispielsweise einen anderen Port. Für den Dauerbetrieb gibt es eine [systemd-Vorlage](../deploy/uv/arrporter.service.example). Passe Benutzer, Gruppe, Arbeitsverzeichnis, uv-Pfad und Bindung an.

## Bedienung und erster Test

1. Prüfe unter **Aufträge** die letzten Radarr- und Sonarr-Importe. Bei einer neuen Installation erscheinen hier erst mit den ersten Importen Daten.
2. Unter **Filter** bearbeitest du Tags, Auflösungen, Gruppen und gesperrte Quellen je Dienst. **Release prüfen** zeigt eine lokale Vorschau der Namensfilter ohne Upload. Dateien, Quellen und Metadaten prüft erst der Import.
3. Unter **Einstellungen** findest du Testmodus, Extras, xREL und die Wartezeit für Staffeln. **Cleanup** steuert die Bereinigung pro Dienst und das gemeinsame Intervall. Ein laufender Cleanup liest die Einstellungen vor dem nächsten Durchlauf neu ein. Adressen und Zugangsdaten pflegst du weiterhin direkt in `arrporter.conf`.
4. Bei einem fehlenden Sonarr-Abschluss wähle zunächst **Manuell**. Suche offene Staffeln und prüfe Folgen, Videos und Extras mit **Testlauf**. Erst die bestätigte Freigabe löst die manuelle Übergabe aus. [Voraussetzungen und Automatik](PACK-RECOVERY.md)

Wenn ein Bereich nur lesbar ist, prüfe Eigentümer, Schreibrechte der Datei und des Elternordners sowie die Schreibweise laut Vorlage. Mehrfache oder dynamische Zuweisungen können die Bearbeitung sperren. Bei gleichzeitig geänderten Einstellungen lade die Ansicht neu.

## Aktualisieren

Aktualisiere zuerst die [Skripte](ANLEITUNG.md#7-updates-und-bestehende-installationen). Sichere auch `config/`, wenn du die Docker-Vorbereitung genutzt hast.

- **Unraid** – Führe `bash deploy/unraid/install.sh` mit denselben Werten erneut aus. Die vorhandene Vorlage bleibt erhalten. Wähle **Docker → ArrPorter → Edit**, trage das vom Installer genannte lokale Image als Repository ein und erstelle den Container mit **Apply** neu. Vermeide **Force Update**, das Image wird lokal gebaut.
- **Compose** – Führe `docker compose up -d --build` erneut aus.
- **uv** – Starte den UI-Prozess oder den zugehörigen Dienst neu.
