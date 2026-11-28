# IDM (2026: Euro Moto) – Home Assistant Integration

Eine HACS Custom Component für Home Assistant, die Daten der
**Internationalen Deutschen Motorradmeisterschaft (IDM)** bereitstellt.
Die Serie lief 2026 unter dem Namen *Euro Moto* und heißt ab 2027 (Veranstalter: ADAC)
wieder IDM. Die Integration kommt mit beiden Namen klar – Entity-IDs (`sensor.euromoto_*`)
bleiben unverändert, damit bestehende Dashboards und Automationen weiterlaufen.

[![HACS Validation](https://github.com/Jedrimos/ha-euromoto/actions/workflows/validate.yml/badge.svg)](https://github.com/Jedrimos/ha-euromoto/actions/workflows/validate.yml)

---

## Was macht diese Integration?

Die Integration ruft folgende Daten von `euromoto.racing` / `idm.de` und `results.bike-promotion.com` ab und stellt sie als Home-Assistant-Sensoren bereit:

- **Rennkalender** – alle Rennwochenenden der aktuellen Saison mit Datum, Strecke und Status
- **Nächstes Event** – detaillierte Streckeninfos (Länge, Kurven, Adresse) und Links zu Tickets/Livestream
- **Meisterschaftsstände** – aus den offiziellen PDF-Ergebnisberichten (Superbike, Supersport, Sportbike)
- **Rennwochenende-Sensor** – aktiv/inaktiv, ideal für Automationen

Daten werden alle **6 Stunden** aktualisiert, während eines Rennwochenendes alle **30 Minuten**.
Session-/Rennen-aktiv-Sensoren und der Countdown werden zusätzlich **jede Minute** neu bewertet.

### Saisonwechsel

- Der Kalender von der Website wird mit einem fest hinterlegten Kalender pro Saison (`const.py`,
  `CALENDAR_FALLBACKS`) zusammengeführt. Listet die Website eine Saison noch nicht (z. B. im Winter,
  wenn sie noch die alte Saison zeigt), kommen die Termine aus dem hinterlegten Kalender.
  Der **IDM-Kalender 2027** ist bereits hinterlegt.
- Die „aktive Saison" ist die des nächsten anstehenden Events. Im Winter 2026/27 zeigen Kalender- und
  Next-Event-Sensoren also schon 2027.
- Bis die ersten Punktestände der neuen Saison veröffentlicht sind, zeigen die Standings-Sensoren den
  **Endstand der Vorsaison** (Attribute `season` und `is_previous_season`).
- Solange der offizielle Zeitplan eines Wochenendes nicht veröffentlicht ist, wird eine Vorlage aus
  einem früheren Event verwendet – erkennbar an `schedule_provisional: true` bzw. `schedule_source: fallback`.

**Für jede neue Saison:** neuen Block `CALENDAR_FALLBACK_<Jahr>` in `const.py` ergänzen, in
`CALENDAR_FALLBACKS` eintragen und ggf. neue Strecken in `KNOWN_TRACK_SLUGS`, `TRACK_SLUG_ALIASES`,
`TRACK_COORDINATES` und `TRACK_DATA_FALLBACK` ergänzen.

---

## Installation via HACS

### Schritt 1 – Custom Repository hinzufügen

1. HACS öffnen → **Integrationen** → Drei-Punkte-Menü (oben rechts) → **Benutzerdefinierte Repositories**
2. URL eingeben: `https://github.com/Jedrimos/ha-euromoto`
3. Kategorie: **Integration**
4. **Hinzufügen** klicken

### Schritt 2 – Integration installieren

1. In HACS nach **IDM (Euro Moto)** suchen
2. **Herunterladen** klicken
3. Home Assistant neu starten

### Schritt 3 – Integration einrichten

1. **Einstellungen → Geräte & Dienste → Integration hinzufügen**
2. Nach **EURO MOTO** suchen
3. Gewünschte Klassen-Standings auswählen (Superbike, Supersport, Sportbike)

---

## Sensoren

### `sensor.euromoto_next_event`

**State:** Name der nächsten Strecke, z.B. `Sachsenring`

| Attribut | Beispiel |
|---|---|
| `date_start` | `2026-05-08` |
| `date_end` | `2026-05-10` |
| `days_until` | `0` (laufend) |
| `is_race_weekend` | `true` |
| `country` | `DE` |
| `track_url` | `https://euromoto.racing/strecke/sachsenring/` |
| `track_length_km` | `3.67` |
| `track_corners_right` | `3` |
| `track_corners_left` | `10` |
| `track_longest_straight_m` | `780` |
| `track_address` | `Hohensteiner Str. 2, 09353 Oberlungwitz` |
| `tickets_url` | `https://tickets.euromoto.racing/` |
| `livestream_url` | `https://euromoto.racing/live/` |
| `livetiming_url` | `http://livetiming.bike-promotion.com/#/channel/c1` |

---

### `sensor.euromoto_season_calendar`

**State:** Anzahl verbleibender Events, z.B. `6`

**Attribute:** `season`, `total_events`, `completed_events`, `remaining_events`, `events` (Liste aller Runden mit Status `completed` / `live` / `upcoming`)

---

### `sensor.euromoto_sbk_standings`

**State:** Name des Führenden in der Superbike-Klasse, z.B. `Marcel Schrötter`

**Attribute:**

```yaml
class: Superbike
season: 2026
last_updated: "2026-05-10T18:30:00+00:00"
standings:
  - pos: 1
    number: 94
    name: Marcel Schrötter
    nation: DE
    bike: BMW
    points: 50
  - pos: 2
    ...
```

Analog: `sensor.euromoto_ssp_standings` (Supersport), `sensor.euromoto_spb_standings` (Sportbike)

---

### `sensor.euromoto_race_weekend`

**State:** `active` / `inactive`

**Attribute:** `event_name`, `day` (z.B. `Saturday`), `livetiming_url`, `livestream_url`

---

## Beispiel-Automationen

### Benachrichtigung 30 Minuten vor dem nächsten Rennen

```yaml
automation:
  - alias: "IDM Rennen startet bald"
    trigger:
      - platform: template
        value_template: >
          {{ state_attr('sensor.euromoto_next_event', 'days_until') | int == 0
             and now().hour == 9 and now().minute == 30 }}
    action:
      - service: notify.mobile_app_mein_handy
        data:
          title: "IDM Rennen heute!"
          message: >
            Heute Rennen auf dem {{ states('sensor.euromoto_next_event') }}.
            Live: {{ state_attr('sensor.euromoto_next_event', 'livestream_url') }}
```

### Licht einschalten während des Rennwochenendes

```yaml
automation:
  - alias: "IDM Rennwochenende – Licht an"
    trigger:
      - platform: state
        entity_id: sensor.euromoto_race_weekend
        to: "active"
    action:
      - service: light.turn_on
        target:
          entity_id: light.wohnzimmer
        data:
          brightness_pct: 100
          color_name: red
```

### TTS-Ansage wenn Führungswechsel

```yaml
automation:
  - alias: "IDM Neuer Führender"
    trigger:
      - platform: state
        entity_id: sensor.euromoto_sbk_standings
    condition:
      - condition: template
        value_template: "{{ trigger.from_state.state != trigger.to_state.state }}"
    action:
      - service: tts.speak
        data:
          message: >
            Führungswechsel in der IDM Superbike!
            Neuer Führender: {{ states('sensor.euromoto_sbk_standings') }}
```

---

## Known Limitations

- **Live-Timing:** Die Live-Timing-Anbindung ist experimentell (reverse-engineered SignalR-Protokoll) und kann bei Änderungen beim Anbieter ausfallen.
- **Standings-Aktualisierung:** Die Meisterschaftsstände werden nur nach abgeschlossenen Rennwochenenden veröffentlicht. Vor dem ersten Rennen einer Saison wird der Endstand der Vorsaison angezeigt.
- **Ergebnis-Ordner 2027:** Die genauen Datei-/Ordnernamen auf `results.bike-promotion.com` für 2027 sind noch nicht bekannt. Es werden sowohl die „EURO MOTO"- als auch die „IDM"-Schreibweisen probiert; sollte der Veranstalter etwas ganz anderes verwenden, muss `PDF_URL_TEMPLATES` in `const.py` angepasst werden.
- **Website-Struktur:** Die Seite `euromoto.racing` basiert auf WordPress; ob sie 2027 weiterbetrieben wird, ist offen (dann greift der hinterlegte Kalender). Bei größeren Layout-Änderungen kann das Parsing fehlschlagen. Fehler werden im HA-Log protokolliert, die Integration stürzt nicht ab.
- **PDF-Verfügbarkeit:** Ergebnis-PDFs werden nach jedem Rennwochenende manuell hochgeladen. Es kann einige Stunden dauern bis sie verfügbar sind.

---

## Entwicklung & Beitragen

```bash
git clone https://github.com/Jedrimos/ha-euromoto
cd ha-euromoto
pip install beautifulsoup4 pdfplumber aiohttp pytest pytest-asyncio homeassistant
pytest tests/ -v
```

Issues und Pull Requests sind willkommen: [GitHub Issues](https://github.com/Jedrimos/ha-euromoto/issues)
