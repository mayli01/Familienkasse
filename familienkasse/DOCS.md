# Familienkasse

Fixkosten und einzelne Rechnungen zwischen zwei Seiten einer Familie teilen und pro Jahr abrechnen.
Läuft als App (früher: Add-on) in Home Assistant und erscheint in der Seitenleiste.

## Daten

- Alle Einträge liegen in der App unter `/data/familienkasse.json` und sind in den
  Home-Assistant-Backups enthalten.
- Hochgeladene Rechnungen und Belege liegen unter `/data/belege/` und sind ebenfalls in den
  Home-Assistant-Backups enthalten.
- In der App unter „Einstellungen" lässt sich eine Sicherung herunterladen und wieder einspielen.
  Diese Sicherung enthält nur die Einträge, nicht die Belege.
- Die Oberfläche ist nur über Home Assistant erreichbar, es wird kein eigener Port geöffnet.
- Beim Deinstallieren der App werden die Daten gelöscht. Vorher eine Sicherung herunterladen.

## Weitere Benutzer

Der Eintrag in der Seitenleiste ist auch für Benutzer ohne Administratorrechte freigegeben
(`panel_admin: false`). Jeder angemeldete Home-Assistant-Benutzer kann Einträge anlegen und ändern.

## Sensoren

Die App meldet diese Werte an Home Assistant (nach jeder Änderung und alle 5 Minuten):

| Sensor | Inhalt |
|---|---|
| `sensor.familienkasse_offener_betrag` | Offener Betrag bis Ende des laufenden Monats inkl. Vorjahre. Positiv: Seite 2 schuldet Seite 1 |
| `sensor.familienkasse_anteile_an_a` | Anteile der Seite 2 an Kosten, die Seite 1 bezahlt hat (laufendes Jahr) |
| `sensor.familienkasse_anteile_an_b` | Anteile der Seite 1 an Kosten, die Seite 2 bezahlt hat (laufendes Jahr) |
| `sensor.familienkasse_zahlungen` | Ausgleichszahlungen für das laufende Jahr |
| `sensor.familienkasse_uebertrag` | Offener Betrag aus Vorjahren |

Nach einem Neustart von Home Assistant fehlen die Sensoren bis zu 5 Minuten lang.
