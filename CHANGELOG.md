# Changelog

Alle nennenswerten Änderungen an diesem Projekt werden hier dokumentiert.

Format basiert auf [Keep a Changelog](https://keepachangelog.com/de/1.0.0/).
Ein Release wird automatisch erstellt, sobald nach dem Merge auf `main` die Version in
`custom_components/euromoto/manifest.json` erhöht ist; die Release-Notes kommen aus dem
passenden Abschnitt hier.

---

## [0.4.1] – 2026-12-08

### Behoben

- Kalenderabfragen behandeln Zeitfenstergrenzen korrekt. Angrenzende Abfragen liefern keine doppelten Rennwochenenden oder Sessions an der Grenze.

## [0.4.0] – 2026-11-28

Fit für die IDM-Saison 2027. Alle Datenquellen wurden gegen die echten Seiten geprüft
statt erraten.

### Neu

- **IDM 2027** – Kalender 2027 hinterlegt (inkl. Lausitzring), Serie heißt wieder „IDM“; Entity-IDs bleiben gleich
- **Ergebnisse werden automatisch gefunden** – der Dateibaum von results.bike-promotion.com wird gelesen, egal ob Ordner „EURO MOTO“ oder „IDM“ heißen; korrigierte (*amended*) PDFs werden bevorzugt
- **Neue Sensoren pro Klasse:** Race 1 / Race 2 (Podium, komplettes Ergebnis, schnellste Runde, Rennmeldungen), Qualifying/Superpole, letzte Session
- **Live-Timing** nach dem echten Protokoll von livetiming.raceresults.de, Kanal wird automatisch gefunden; Positionen, Abstände, Rundenzeiten, Sektoren, Flagge, Vorfälle
- **Events für Automationen:** `euromoto_race_result`, `euromoto_session_result`, `euromoto_leader_changed`, `euromoto_live_flag`, `euromoto_live_session_started/_finished`, `euromoto_live_leader_changed`
- **Blueprints:** Erinnerung vor Session-Start, Rennergebnis / Lieblingsfahrer auf dem Podium, rote Flagge mit Licht
- **Reparatur-Hinweise**, wenn der Ergebnis-Server nicht erreichbar ist, Ergebnisse fehlen oder der Kalender nicht lesbar ist
- **Diagnose-Download** und Dienst `euromoto.refresh`
- **Wettervorhersage** (stündlich/täglich) für die Renntage
- Fahrer mit **Foto**, Team, Motorrad, Nation, Alter; Lieblingsfahrer mit letzten Rennen, Grid-Platz und Live-Position
- Offizielle **Zeitplan-Bilder** im Dashboard, neuer Dashboard-Tab „Ergebnisse“
- Option: Kalender nur mit Sessions der gewählten Klassen
- In der Winterpause zeigen Standings/Ergebnisse den **Endstand der Vorsaison**

### Bugfixes

- **Punktestand zeigte falsche Punkte** – es wurden die Punkte des letzten Rennens statt der Gesamtpunkte angezeigt
- **Startaufstellung war immer leer** – die PDF-Adressen waren geraten und existierten nicht
- **Live-Timing kam nie an** – es wurde ein SignalR-Endpunkt angesprochen, den es nicht gibt
- **Fahrerliste fehlerhaft** – das Alter „[26]“ wurde als Startnummer gelesen, Namen enthielten Wohnort und Team
- **Neue Saison wurde nicht angezeigt** – nur der Kalender 2026 war fest eingebaut
- **Session-/Rennen-aktiv-Sensoren schalteten bis zu 30 Minuten zu spät** – werden jetzt jede Minute neu bewertet
- PDF-Auswertung blockierte Home Assistant – läuft jetzt im Hintergrund
- Ein ausgefallener Datenquelle ließ das komplette Update scheitern; vorhandene Daten bleiben jetzt erhalten
- Zeiten wurden in der Zeitzone des HA-Servers statt in Ortszeit der Strecke verglichen
- Antworten mit Brotli-Kompression konnten nicht gelesen werden
