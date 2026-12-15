# Familienkasse

Fixkosten und einzelne Rechnungen zwischen zwei Seiten einer Familie teilen und pro Jahr abrechnen.
Läuft als App (früher: Add-on) in Home Assistant und erscheint in der Seitenleiste.

## Daten

- Alle Einträge liegen in der App unter `/data/familienkasse.json` und sind in den
  Home-Assistant-Backups enthalten.
- In der App unter „Einstellungen" lässt sich eine Sicherung herunterladen und wieder einspielen.
- Die Oberfläche ist nur über Home Assistant erreichbar, es wird kein eigener Port geöffnet.
- Beim Deinstallieren der App werden die Daten gelöscht. Vorher eine Sicherung herunterladen.

## Weitere Benutzer

Der Eintrag in der Seitenleiste ist auch für Benutzer ohne Administratorrechte freigegeben
(`panel_admin: false`). Jeder angemeldete Home-Assistant-Benutzer kann Einträge anlegen und ändern.
