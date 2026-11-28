# IDM (2026: Euro Moto) – Home Assistant Integration

Eine HACS Custom Component für Home Assistant mit allen Daten der
**Internationalen Deutschen Motorradmeisterschaft (IDM)**: Kalender, Rennablauf,
Ergebnisse, Punktestände, Startaufstellung und Live-Timing – automatisch, jede Saison.

Die Serie lief 2026 unter dem Namen *Euro Moto* und heißt ab 2027 (Veranstalter: ADAC)
wieder IDM. Die Integration kommt mit beiden Namen klar. Entity-IDs (`sensor.euromoto_*`)
bleiben unverändert, damit bestehende Dashboards und Automationen weiterlaufen.

[![HACS Validation](https://github.com/Jedrimos/ha-euromoto/actions/workflows/validate.yml/badge.svg)](https://github.com/Jedrimos/ha-euromoto/actions/workflows/validate.yml)

---

## Was die Integration automatisch holt

| Daten | Quelle | Wie |
|---|---|---|
| Rennkalender | `euromoto.racing` / `idm.de` | Website wird gelesen; Saisons, die dort noch fehlen, kommen aus dem eingebauten Kalender (2027 ist hinterlegt) |
| Punktestände | `results.bike-promotion.com` | **automatisch gefunden** über den Dateibaum des Ergebnis-Servers – egal ob „EURO MOTO“ oder „IDM“ im Namen |
| Rennergebnisse (Race 1/2) | `results.bike-promotion.com` | inkl. Podium, Abstände, Ausfälle, schnellste Runde, Rennmeldungen |
| Qualifying / Superpole | `results.bike-promotion.com` | Superpole 2 (SBK) bzw. Q1+Q2 (SSP/SPB) |
| Startaufstellung | `results.bike-promotion.com` | Grid des nächsten Rennens am Wochenende |
| Letzte Session | `results.bike-promotion.com` | FP, Q, Superpole, Warm-up, Rennen – sobald das PDF online ist |
| Fahrer & Teams | `euromoto.racing/klasse/…` | Name, Team, Motorrad, Nation, Alter, **Foto** |
| Zeitplan | Streckenseite | offizielle Zeitplan-Bilder; Session-Zeiten als Vorlage (`schedule_provisional`) |
| Live-Timing | `livetiming.raceresults.de` | WebSocket; Kanal der IDM wird automatisch gefunden |
| Streckenwetter | Open-Meteo | aktuell + Vorhersage für die Renntage |

Der Ergebnis-Server liefert seinen kompletten Dateibaum als JSON (`scan.php`) und meldet
per Hash, ob sich etwas geändert hat. Die Integration lädt den Baum daher nur bei Änderungen
neu und PDFs nur, wenn sie neu oder korrigiert (*amended*) sind. PDFs werden im Hintergrund
(Executor) geparst und blockieren Home Assistant nicht.

Aktualisierung: alle **6 Stunden**, am Rennwochenende alle **30 Minuten**, Live-Timing in Echtzeit.
Session-/Rennen-aktiv-Sensoren und der Countdown werden zusätzlich **jede Minute** neu bewertet.

---

## Installation via HACS

1. HACS → **Integrationen** → ⋮ → **Benutzerdefinierte Repositories**
2. URL `https://github.com/Jedrimos/ha-euromoto`, Kategorie **Integration**
3. **IDM (Euro Moto)** herunterladen, Home Assistant neu starten
4. **Einstellungen → Geräte & Dienste → Integration hinzufügen → IDM**
5. Klassen wählen (Superbike, Supersport, Sportbike) und optional Lieblingsfahrer (Startnummern)

**Optionen** (Integration → Konfigurieren): Klassen, Lieblingsfahrer, „Kalender: nur Sessions
der gewählten Klassen“, Live-Timing-Kanal (normalerweise automatisch).

Ein Dashboard **IDM** wird automatisch in der Seitenleiste angelegt
(Übersicht, Live, Standings, Ergebnisse, Fahrer, Grid, Meine Fahrer, Info).

---

## Entities

`<k>` = `sbk` / `ssp` / `spb`

| Entity | State | Wichtige Attribute |
|---|---|---|
| `sensor.euromoto_next_event` | Strecke | `date_start`, `days_until`, `round`, `series`, Streckendaten, Links |
| `sensor.euromoto_season_calendar` | verbleibende Events | `season`, `events` (Status `completed`/`live`/`upcoming`) |
| `sensor.euromoto_<k>_standings` | Führender | `standings` (Pos, #, Name, Nation, Bike, Team, **Gesamtpunkte**, `race_points`), `season`, `is_previous_season` |
| `sensor.euromoto_<k>_p1` … `_p10` | Fahrer auf Platz X | Punkte, Bike, Nation |
| `sensor.euromoto_<k>_race1` / `_race2` | Sieger | `results`, `podium`, `fastest_lap`, `winning_margin`, `announcements`, `pdf_url` |
| `sensor.euromoto_<k>_qualifying` | Pole | `session` (Superpole 2 / Q1+Q2), `pole_time`, `results` |
| `sensor.euromoto_<k>_last_session` | z. B. „FP2“ | `leader`, `top10` |
| `sensor.euromoto_<k>_grid` | Pole | `race`, `grid` |
| `sensor.euromoto_<k>_riders` | Anzahl | `riders` (inkl. Foto, Team, Alter, Wohnort, Punkte), `bikes_overview` |
| `sensor.euromoto_rider_<nr>` | Fahrername | Position, Punkte, Team, Foto, `last_races`, `grid_position`, `live` |
| `sensor.euromoto_weekend_schedule` | nächste Session | Freitag/Samstag/Sonntag, `timetable_images`, `schedule_provisional` |
| `sensor.euromoto_session_countdown` | Minuten bis Start | Session, Klasse |
| `sensor.euromoto_live_*` | Flagge / Session / Leaderboard / Vorfälle | Positionen, Abstände, Rundenzeiten, Sektoren, Runden/Zeit bis Ende |
| `binary_sensor.euromoto_race_weekend` / `_session_active` / `_race_active` | on/off | |
| `calendar.euromoto_race_calendar` | | alle Wochenenden aller Saisons + Sessions des nächsten Wochenendes |
| `weather.euromoto_track_weather` | Wetter an der Strecke | stündliche + tägliche Vorhersage für die Renntage, `race_weekend_forecast` |
| `switch.euromoto_no_spoiler_modus` | | blendet Ergebnisse im Dashboard aus |

Bis die ersten Punkte einer neuen Saison online sind, zeigen Standings, Ergebnisse und
Qualifying die **Vorsaison** (`season`, `is_previous_season`).

---

## Events für Automationen

| Event | Wann | Daten |
|---|---|---|
| `euromoto_race_result` | neues Rennergebnis online | `class`, `race`, `event`, `winner`, `winner_number`, `podium`, `fastest_lap` |
| `euromoto_session_result` | neue Session-Ergebnisliste | `class`, `session`, `top3` |
| `euromoto_leader_changed` | Wechsel an der Tabellenspitze | `class`, `new_leader`, `previous_leader`, `points` |
| `euromoto_live_flag` | Flaggenwechsel live | `flag` (green/yellow/red/finish/stop), `session`, `class` |
| `euromoto_live_session_started` / `_finished` | Session beginnt / endet | `session`, `class`, `top3` |
| `euromoto_live_leader_changed` | neuer P1 im laufenden Rennen | `new_leader`, `new_leader_number` |

Fertige **Blueprints** in [`blueprints/automation/euromoto/`](blueprints/automation/euromoto/):

- `session_reminder.yaml` – Push X Minuten vor Session-/Rennstart
- `race_result.yaml` – Rennergebnis, optional nur wenn dein Fahrer auf dem Podium steht
- `live_flag.yaml` – rote Flagge / Start / Zielflagge, optional Licht in Flaggenfarbe

Service: `euromoto.refresh` lädt alles sofort neu.

### Beispiel

```yaml
automation:
  - alias: "IDM: Schrötter gewinnt"
    trigger:
      - platform: event
        event_type: euromoto_race_result
        event_data:
          class: Superbike
    condition:
      - "{{ trigger.event.data.winner_number == 23 }}"
    action:
      - service: notify.mobile_app_mein_handy
        data:
          title: "🏆 Sieg in {{ trigger.event.data.event }}!"
          message: "{{ trigger.event.data.winner }} gewinnt {{ trigger.event.data.race }}"
```

---

## Reparatur-Hinweise & Diagnose

Statt still leere Sensoren zu zeigen, meldet die Integration unter
**Einstellungen → System → Reparaturen**, wenn

- der Ergebnis-Server mehrfach nicht erreichbar war,
- für ein beendetes Wochenende keine Ergebnisse gefunden werden (Ordnerstruktur geändert?),
- der Kalender der laufenden Saison nicht von der Website gelesen werden konnte.

Unter Integration → ⋮ → **Diagnose herunterladen** gibt es einen Bericht, welche Quelle was
geliefert hat – ideal für Bug-Reports.

---

## Saisonwechsel

- Die „aktive Saison“ ist die des nächsten anstehenden Events (im Winter also schon die neue).
- Kalender: Website zuerst; Saisons, die die Website noch nicht listet, kommen aus
  `CALENDAR_FALLBACKS` in `const.py`. **Pro neuer Saison** dort einen Block ergänzen –
  sonst muss nichts angepasst werden: Ergebnisse und Punktestände werden automatisch gefunden.
- Neue Strecken: `KNOWN_TRACK_SLUGS`, `TRACK_SLUG_ALIASES`, `TRACK_COORDINATES`,
  `TRACK_DATA_FALLBACK` in `const.py`.

---

## Bekannte Einschränkungen

- **Zeitplan:** Der Veranstalter veröffentlicht den Zeitplan nur als Bilder. Diese werden angezeigt;
  die Session-Zeiten in Sensoren/Kalender stammen aus einer Vorlage (`schedule_provisional: true`).
- **Live-Timing** nutzt den WebSocket des offiziellen Live-Timings (Ports 8000–8050).
  Das Protokoll ist aus dem offiziellen Web-Client übernommen, konnte aber außerhalb der Saison
  nicht gegen eine laufende Session getestet werden. Feedback vom ersten Rennwochenende willkommen.
- **Links** zu Tickets/Livestream zeigen noch auf `euromoto.racing`, bis die IDM-2027-Seiten online sind.
- Ergebnis-PDFs sind digitale Kopien, keine offiziellen Ergebnisse.

---

## Entwicklung

```bash
git clone https://github.com/Jedrimos/ha-euromoto
cd ha-euromoto
pip install beautifulsoup4 pdfplumber aiohttp pyyaml pytest pytest-asyncio
pytest tests/ -v
```

Die Tests laufen gegen echte (gekürzte) Seiten und Ergebnis-PDFs in `tests/fixtures/`.

Issues und Pull Requests: [GitHub Issues](https://github.com/Jedrimos/ha-euromoto/issues)

---

## Lizenz

[MIT](LICENSE)
