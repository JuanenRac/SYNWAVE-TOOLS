<!-- =============================================================================
SYNWAVE-TOOLS
Copyright (C) JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
GPL-3.0-or-later - see LICENSE
============================================================================= -->

<p align="center">
  <img src="images/SYNWAVE_BANNER.svg" alt="SYNWAVE-TOOLS banner" width="100%">
</p>

# SYNWAVE-TOOLS

<p align="center">
  <a href="README.md">English</a> |
  <a href="README_spa.md">Español</a> |
  <b>Deutsch</b> |
  <a href="README_fra.md">Français</a> |
  <a href="README_ita.md">Italiano</a> |
  <a href="README_jpn.md">日本語</a> |
  <a href="README_zho.md">简体中文</a> |
  <a href="README_por.md">Português</a>
</p>

**Entwicklerwerkzeuge: Prüfer, Diagnose, Protokollanalyse und Laborhilfen.**

<p align="center">
  <img src="https://img.shields.io/badge/License-GPL%203.0--or--later-D90429.svg" alt="GPL-3.0-or-later">
  <img src="https://img.shields.io/badge/Language-Python-5E656E.svg" alt="Language: Python">
  <img src="https://img.shields.io/badge/Version-0.0.7-D90429.svg" alt="Version: 0.0.7">
  <img src="https://img.shields.io/badge/Maturity-functional-0B0B0D.svg" alt="Maturity: functional">
</p>

---

**Ehrlicher Stand:** Dieses Repository ist in einer frühen Phase. Umgesetzt ist nur, was unten aufgeführt ist, und nichts lief auf echter SYNWAVE-Hardware.

---

## 📋 Auf einen Blick

| | |
|---|---|
| Version | `0.0.7` |
| Reifegrad | Funktionsfähig |
| Technik | Python 3.11+ |
| Ziel | Entwicklerrechner |
| Lizenz | GPL-3.0-or-later |
| Tests | 166 (`unittest`) |

## 📡 Worum es geht

Entwicklerwerkzeuge: Prüfer, Diagnose, Protokollanalyse und Laborhilfen.

SYNWAVE ist ein Projekt für einen digitalen FM- (87-108 MHz) und DAB-Sender und -Steuersender (174-230 MHz) mit HF-Kleinsignalausgang für externe Verstärker. Es sind Entwurfsziele, keine Messwerte.

## 🧩 Architektur

<p align="center">
  <img src="images/architecture.svg" alt="Architektur" width="100%">
</p>

Keine Produktkomponente hängt zur Laufzeit von ihnen ab.

## 🔧 Was heute vorhanden ist

Ein Befehl, der das Manifest jedes benachbarten SYNWAVE-Checkouts liest und Versionen und Probleme meldet, mit Tests. Dazu kommen ein Frequenzplanrechner und ein Prüfer für Protokolleinträge gegen das Schema von SYNWAVE-CORE. Zwei Analysatoren lesen DAB-Ströme in ETI(NI) und EDI; sie teilen nichts mit dem Code, der die Ströme erzeugt, und können ihn daher prüfen. Ein Audioleser entnimmt einen Unterkanal aus ETI oder EDI: DAB-Ton als WAV, die DAB+-Audio-Superframes und Access Units (AAC-Ton nur über einen Decoder, den Sie bereitstellen), Dynamic Label und Slideshow. Ein Stream-Inspektor geht ETI oder EDI durch und liefert alles, was der FIC sagt (Dienste, Labels, Komponenten, Fehlerschutz, Signalisierung), wie oft jede FIG kommt und die Fehler, als Text oder JSON; in der CI wird sein Ergebnis mit dem von etisnoop verglichen. Ein Software-Empfänger (ohne Funk) listet die Dienste eines ETI- oder EDI-Stroms und gibt einen davon als WAV oder auf die Standardausgabe aus (AAC von DAB+ über die libfaad2 des Systems), mit Label, Slideshow und Pegelanzeige. Ein Stream-Konverter empfängt, konvertiert, schneidet, zeichnet auf und spielt ETI (roh, streamed, framed) und EDI (AF und PFT mit Fehlerschutz) über Dateien, UDP, TCP und WebSocket im Takt des Multiplexes ab, und eine Suche nennt die EDI-Server im lokalen Netz; in der CI wird er gegen odr-dabmux, dablin und odr-dabmod geprüft.

Der Konverter liest und schreibt auch ETI(NA), MPEG-Transportströme und ZeroMQ. Seine Server hören nur auf diesem Rechner, solange keine Adresse angegeben ist, und können ein Passwort verlangen (aus, solange nicht eingestellt; das ist keine Verschlüsselung). Nur mit simulierten Daten erprobt.

Ein Player (`python -m synwave_tools.player`, ab Version 0.0.5) zeigt die Dienste eines ETI- oder EDI-Stroms auf einer Webseite in acht Sprachen und spielt einen im Browser ab, mit Text, Bild und Pegel. Nichts startet ihn von selbst, und er hört nur auf diesem Rechner, solange keine Adresse angegeben ist; ein Passwort kann verlangt werden.

## 📸 Bildschirmfotos

Echte Ausgabe der gezeigten Befehle, als Bild gezeichnet von `tools/screenshots.py` (Workflow `Screenshots`). Gelesen werden die Manifeste der öffentlichen Repositories: Versionen und Reifegrad zum Zeitpunkt der Aufnahme.

<p align="center">
  <img src="docs/screenshots/manifest-scan.png" alt="Durchsicht der Manifeste der Familie" width="90%">
  <br>
  <sub>Durchsicht der Manifeste der Familie</sub>
</p>

## 📊 Projektstatus

| Punkt | Stand |
|---|---|
| Struktur, Tests und CI | 🟡 |
| Funktionen | 🟡 |
| Prüfung auf echter Hardware | 🔴 |

🟡 begonnen, 💡 geplant, 🔴 nicht erfolgt.

## 📂 Aufbau des Repositorys

```text
SYNWAVE-TOOLS/
├── .github/
│       # Workflows und Vorlagen
├── docs/
│       # Dokumentation und Grafikquellen
├── images/
│       # Banner, Symbol und Grafiken
├── src/
│       # Quellcode
├── tests/
│       # Tests
├── tools/
│       # Werkzeuge und Prüfskript
├── README.md, README_deu.md, README_fra.md, README_ita.md
│   README_jpn.md, README_por.md, README_spa.md, README_zho.md
│       # Dieses Dokument in acht Sprachen
├── CODE_OF_CONDUCT.md, CONTRIBUTING.md, SECURITY.md
│   SUPPORT.md
│       # Mitarbeit, Verhalten, Sicherheit und Support
├── .gitattributes, .gitignore
│       # Git-Einstellungen
├── pyproject.toml
│       # Build-Konfiguration
├── build-test.bat, build-test.sh, build.bat, build.sh
│   run.bat, run.sh, test.bat, test.sh
│       # Startskripte für Bauen, Testen und Ausführen
├── CHANGELOG.md
│       # Änderungsverlauf
├── LICENSE
│       # Lizenztext
└── synwave.project.json
        # Projektmanifest
```

<p align="center">
  <img src="images/repository-structure.svg" alt="Aufbau des Repositorys" width="100%">
</p>

## 🚀 Erste Schritte

Prüfen Sie das Repository, dann bauen und testen Sie es. Builds laufen auch in GitHub Actions.

```bash
python tools/synwave_ci_validate.py
python -m compileall -q tools tests
python -m unittest discover -s tests -v
```

## 🛡️ Sicherheit

Standardmäßig wird nichts gesendet. Scharfschalten ist vom Konfigurieren getrennt, die unabhängige Hardware-HF-Sperre hat das letzte Wort, und ein veralteter oder fehlender Wert ist unbekannt, nie gültig. Senden erfordert in den meisten Ländern eine Lizenz.

## 🔗 Verwandte Repositorys

**SYNWAVE** besteht aus unabhängigen Repositorys. Jedes hat seine eigene Version, eigene Tests und ein eigenes README; das ist die ganze Familie:

* **[SYNWAVE-CORE](https://github.com/JuanenRac/SYNWAVE-CORE)** - Das gemeinsame Modell von SYNWAVE: die Verträge und Definitionen, auf denen die anderen Repositorys aufbauen.
* **[SYNWAVE-DOCS](https://github.com/JuanenRac/SYNWAVE-DOCS)** - Die öffentliche Dokumentation von SYNWAVE und die Werkzeuge, die die Marke zeichnen und die README-Dateien aller Repositorys schreiben.
* **[SYNWAVE-SERVER](https://github.com/JuanenRac/SYNWAVE-SERVER)** - Der Server von SYNWAVE: der einzige Ansprechpunkt der Clients für API, Zustand und Orchestrierung.
* **[SYNWAVE-STUDIO](https://github.com/JuanenRac/SYNWAVE-STUDIO)** - Die Webanwendung, um SYNWAVE von einem Computer aus zu konfigurieren und zu bedienen.
* **[SYNWAVE-HMI](https://github.com/JuanenRac/SYNWAVE-HMI)** - Die lokale Bedienkonsole des Geräts auf einem ESP32-P4-Touchdisplay.
* **[SYNWAVE-ANDROID](https://github.com/JuanenRac/SYNWAVE-ANDROID)** - Die Android-App, um SYNWAVE vom Telefon oder Tablet aus zu überwachen und zu steuern.
* **[SYNWAVE-IOS](https://github.com/JuanenRac/SYNWAVE-IOS)** - Die iPhone-App, um SYNWAVE zu überwachen und zu steuern, eine Portierung der Android-App.
* **[SYNWAVE-WATCH-ANDROID](https://github.com/JuanenRac/SYNWAVE-WATCH-ANDROID)** - Die Wear-OS-App für Warnungen und eine kurze Statusübersicht am Handgelenk.
* **[SYNWAVE-MEDIA](https://github.com/JuanenRac/SYNWAVE-MEDIA)** - Medieneingang: Quellen, Puffer, Resampling und Metadaten vor der Codierung.
* **[SYNWAVE-ENCODER](https://github.com/JuanenRac/SYNWAVE-ENCODER)** - Die projekteigenen Codierungs-Engines von SYNWAVE.
* **[SYNWAVE-MUX](https://github.com/JuanenRac/SYNWAVE-MUX)** - Multiplexing je nach Rundfunkstandard, für FM und DAB.
* **[SYNWAVE-BROADCAST](https://github.com/JuanenRac/SYNWAVE-BROADCAST)** - Planung und Koordination der ausgestrahlten Dienste: Profile, Kontinuität und Ausfallumschaltung.
* **[SYNWAVE-CONTROL](https://github.com/JuanenRac/SYNWAVE-CONTROL)** - Die Grenze zwischen Diensten und Hardware: Abstraktion, Treiber und Überwachung.
* **[SYNWAVE-FPGA](https://github.com/JuanenRac/SYNWAVE-FPGA)** - Das FPGA-Design: der Echtzeitteil des Signalwegs und seine Schutzlogik.
* **[SYNWAVE-RF](https://github.com/JuanenRac/SYNWAVE-RF)** - HF-Steuerung: Profile, Sendefreigabe, Kalibrierdaten und Telemetrie.
* **[SYNWAVE-RF-ANALYZER](https://github.com/JuanenRac/SYNWAVE-RF-ANALYZER)** - Erfassung und Messung an einer ausgekoppelten Probe des Ausgangssignals.
* **[SYNWAVE-HARDWARE](https://github.com/JuanenRac/SYNWAVE-HARDWARE)** - Die Entwurfsdateien der Trägerplatine: Wandler, Takte, HF-Kleinsignal und Verriegelung.
* **[SYNWAVE-PA](https://github.com/JuanenRac/SYNWAVE-PA)** - Der Entwurf getrennter FM- und DAB-Endstufen mit Filtern und Kühlung.
* **[SYNWAVE-POWER](https://github.com/JuanenRac/SYNWAVE-POWER)** - Der Entwurf von Stromversorgung, Gleichstromverteilung, Schutz und Einschaltreihenfolge.
* **[SYNWAVE-FIRMWARE](https://github.com/JuanenRac/SYNWAVE-FIRMWARE)** - Die Firmware der Controller in den Modulen: Endstufenpaletten, Netzteile und Hilfsüberwachung.
* **[SYNWAVE-OS](https://github.com/JuanenRac/SYNWAVE-OS)** - Das Linux-Abbild des Rechenmoduls mit Diensten, Aktualisierung und Wiederherstellung.
* **[SYNWAVE-INFRA](https://github.com/JuanenRac/SYNWAVE-INFRA)** - Auslieferung: Paketierung, Signierung, Komponentenlisten, Bereitstellung und Rücknahme.
* **SYNWAVE-TOOLS** (dieses Repository) - Entwicklerwerkzeuge: Prüfer, Diagnose, Protokollanalyse und Laborhilfen.
* **[SYNWAVE-TEST](https://github.com/JuanenRac/SYNWAVE-TEST)** - Simulatoren, Konformitätsvektoren und Prüfstände für das gesamte Ökosystem.
* **[SYNWAVE-SDK](https://github.com/JuanenRac/SYNWAVE-SDK)** - Client-Bibliotheken für Programme, die die öffentliche API von SYNWAVE nutzen.
* **[SYNWAVE-UPDATER](https://github.com/JuanenRac/SYNWAVE-UPDATER)** - Findet, installiert und aktualisiert die SYNWAVE-Repositorys auf einem Rechner, Projekt für Projekt, per Kommandozeile oder in einem Fenster in acht Sprachen.

## 👤 Autor

**JuanenRac (Electro Hobby 3D)** · electrohobby3d@gmail.com

## 📄 Lizenz

Siehe [LICENSE](LICENSE) (GPL-3.0-or-later).
