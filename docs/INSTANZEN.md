# Radarr und Sonarr mit mehreren Instanzen

Deine bisherigen Radarr- und Sonarr-Verbindungen behalten ihre Einstellungen und Skriptpfade. Eine zweite Verbindung brauchst du nur, wenn du tatsächlich einen weiteren Dienst betreibst, etwa **Radarr 4K** oder **Sonarr Anime**.

![Vier Beispielinstanzen mit simulierten Verbindungstests](https://raw.githubusercontent.com/Xelator23/ArrPorter/v1.3.2/assets/instances.png)

## Im Browser hinzufügen

1. Öffne **Einstellungen → Instanzen → Instanz hinzufügen** und wähle Radarr oder Sonarr.
2. Trage einen Anzeigenamen und eine kurze Kennung ein. Aus `4k` wird bei Radarr die feste ID `radarr-4k`. Verwende 1 bis 40 Kleinbuchstaben, Ziffern oder Bindestriche und beginne mit einem Buchstaben oder einer Ziffer. Der Anzeigename lässt sich später ändern. In der UI sind bis zu 32 Instanzen einschließlich der beiden Standardverbindungen möglich.
3. Übernimm bei Bedarf Filter und Importoptionen einer Instanz desselben Typs. Die Kopie ist unabhängig. Prüfe besonders den Testmodus, den automatischen Cleanup und die Sonarr-Wiederherstellung. **Starte mit eingeschaltetem Testmodus.** Ohne Vorlage gelten die mitgelieferten Beispielfilter. Für 4K prüfe unter **Filter → Auflösungen**, ob 2160p erlaubt ist.
4. Gib die Server-Adresse und den API-Key der neuen Instanz ein und teste die Verbindung. Im Sonarr-Modus **Nur Extras** kannst du lokale Extras auch ohne API-Key verknüpfen. Ohne Bibliothekszugriff stehen keine Cover zur Verfügung.
5. Lege einen eigenen Transitordner fest. Halte ihn von allen anderen Transitordnern und den endgültigen Upload-Zielen getrennt. Das optionale Blackhole-Verzeichnis ist der Downloadordner aus Sicht der jeweiligen Instanz.
6. Speichere und kopiere den angezeigten Skriptpfad. Trage ihn in der **passenden** Instanz unter **Einstellungen → Verbindungen → Custom Script** ein. Verwende pro Instanz genau eine Verbindung und die Auslöser aus der [Radarr-Anleitung](RADARR.md) oder [Sonarr-Anleitung](SONARR.md).
7. Teste das Skript im jeweiligen Arr-Dienst und prüfe den ersten Import im Testmodus. Schalte erst dann den Testmodus für diese Instanz aus.

Der Verbindungstest in ArrPorter läuft vom UI-Server aus. Der Skripttest in Radarr oder Sonarr läuft dagegen im jeweiligen Dienst. Kontrolliere die Pfade aus Sicht des Dienstes. Bei Docker ist `/scripts/arrporter` der vorgeschlagene Projektpfad. Bei abweichenden Mounts kannst du für die Kopiervorlage die Umgebungsvariable `ARRPORTER_SCRIPT_BASE` am UI-Container setzen. Sie ändert keine Mounts.

## Beispiel für Unraid mit gemeinsamen Updates

| Instanz | Skriptpfad |
|---|---|
| Radarr | `/scripts/arrporter/config/live/radarr/radarr-import-chain.sh` |
| Sonarr | `/scripts/arrporter/config/live/sonarr/sonarr-uppollo.sh` |
| Radarr 4K | `/scripts/arrporter/config/instances/radarr-4k/radarr-import-chain.sh` |
| Sonarr Anime | `/scripts/arrporter/config/instances/sonarr-anime/sonarr-uppollo.sh` |

Die zusätzlichen Startskripte wählen die passende Instanz und verwenden automatisch die aktiven Skripte unter `config/live`. Binde bei allen Diensten denselben Projektordner oder dessen Elternordner ein. Verwende ein gemeinsames Dienstkonto und ein gemeinsames Dateisystem für Hardlinks. Weitere ArrPorter-Container sind dafür nicht erforderlich.

## Ohne Weboberfläche

Führe die Befehle im installierten Projektordner unter dem Dienstkonto aus. Bei einer **frischen** Installation legt `bash scripts/initialize.sh` einmalig die gemeinsamen Vorlagen an. Fülle `arrporter.conf` und die Standardfilter gemäß [Anleitung](ANLEITUNG.md) aus. Vorhandene Installationen überspringen diesen Schritt.

```bash
python3 -IB scripts/instance_setup.py radarr-4k
python3 -IB scripts/instance_setup.py sonarr-anime
```

Der Befehl erzeugt je Instanz einen privaten Ordner neben der gemeinsamen Konfiguration und meldet den genauen Skriptpfad. Im reinen Skriptbetrieb liegt er unter `instances/<id>/`, nach der Docker-Vorbereitung unter `config/instances/<id>/`. Die neue Instanz ist zunächst deaktiviert. Trage in ihrer `settings.conf` die passenden Daten ein und prüfe die eigene `filters.conf`. So könnte die Konfiguration für Radarr 4K im Testmodus aussehen.

```bash
RADARR_NAME='Radarr 4K'
RADARR_ENABLED=true
RADARR_URL='http://radarr-4k:7878'
RADARR_API_KEY='hier-den-schluessel-eintragen'
RADARR_TRANSIT_BASE='/data/arrporter-transit/radarr-4k'
RADARR_BLACKHOLE_BASE='/data/downloads/complete/movies-4k'
RADARR_DRY_RUN=true
RADARR_AUTO_CLEANUP=false
```

Sonarr verwendet die entsprechenden `SONARR_*`-Werte und `BLACKHOLE_BASE`. Zusätzlich steuerst du `SONARR_EXTRAS_ONLY`, `SONARR_PACK_RECOVERY` und `SONARR_PACK_RECOVERY_DELAY` je Instanz. Verwende einfache Zuweisungen wie in den erzeugten Vorlagen. Der Dienstbenutzer braucht eigene Ordner und Startskripte mit Modus 0700 und private Konfigurationsdateien mit 0600.

## Was gemeinsam bleibt

- upPollo, qBittorrent, Upload-Ziele, Logverzeichnis, Prüfintervall und die Schalter für xREL und srrDB stehen in `arrporter.conf`.
- Die Filter, Aufträge, Protokolle, Staffelprüfung und der automatische Cleanup gehören zur jeweiligen Instanz. Auch derselbe Auftragswert in zwei Instanzen führt zu zwei getrennten Einträgen.
- Die Zuordnungen unter **Quellen** gelten für die gesamte UI. Wenn zwei Blackhole-Clients unterschiedlich erscheinen sollen, gib ihnen in den Arr-Diensten unterschiedliche Namen.

Der integrierte Cleanup startet bei aktivierter Automatik mit einem Liveimport in der jeweiligen Instanz. Für einen manuellen Prüflauf verwende die passende Kennung im Dienst. Bei Docker mit gemeinsamen Updates ist das Arbeitsverzeichnis dafür `/scripts/arrporter/config/live`.

```bash
ARRPORTER_INSTANCE=radarr-4k bash upload_cleanup/run-local.sh radarr --check
ARRPORTER_INSTANCE=sonarr-anime bash upload_cleanup/run-local.sh sonarr --check
```

## Deaktivieren und Archivieren

Schließe laufende Importe und Bereinigungen ab. Zum Pausieren schalte **Instanz aktiv** aus. Die Standardverbindungen lassen sich deaktivieren. Bei einer zusätzlichen Instanz kannst du auch die Verbindung im Arr-Dienst entfernen und anschließend die Instanz in der UI archivieren.

Das Archiv liegt in `instances/.archived-<id>` und enthält die Einstellungen einschließlich Zugangsdaten. Die Medien und Transitdaten bleiben erhalten. Kennung und Transitpfad bleiben reserviert. Das Ändern eines Transitpfads verschiebt keine Aufträge. Sichere vor Änderungen am Speicherort die Konfiguration und beende offene Aufträge auf dem bisherigen Pfad.
