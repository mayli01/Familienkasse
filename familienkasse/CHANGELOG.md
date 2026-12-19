# Änderungen

## 1.4.0

- Oberfläche neu gestaltet: Menü mit Symbolen, am Handy fest am unteren Rand
- Größere Knöpfe und Eingabefelder, Formulare öffnen sich am Handy von unten, „Speichern“ bleibt immer sichtbar
- Listen übersichtlicher: Name und Betrag oben, Knöpfe darunter

## 1.3.0

- Rechnungen, Fixkosten und Zahlungen können Belege bekommen: Foto der Rechnung oder PDF hochladen, ansehen und wieder entfernen
- Fotos werden vor dem Hochladen verkleinert; in den Listen zeigt „Beleg ansehen“, wo einer hinterlegt ist

## 1.2.3

- Jahre werden in allen Formularen aus einer Liste ausgewählt statt über die Tastatur eingetippt

## 1.2.2

- Der Gesamtbetrag kann leer bleiben, wenn der Anteil als Euro-Betrag eingetragen wird
- Neuer Reiter „Zahlungen" zum Ansehen, Bearbeiten und Löschen; die Reiter brechen am Handy um, statt abgeschnitten zu werden

## 1.2.1

- „Preis ändern": Betrag ist vorbelegt, damit man auch nur den Anteil ändern kann; der Verlauf zeigt jetzt auch den Anteil
- Ein beendeter Eintrag läuft automatisch weiter, wenn ein späterer Preis eingetragen wird; Warnung, falls ein Preis nach dem Ende liegt
- Übersicht zeigt, wie viel vom offenen Betrag aus dem gewählten Jahr und wie viel aus Vorjahren stammt

## 1.2.0

- Preisänderungen bei Fixkosten: „Preis ändern" mit Datum, frühere Monate behalten den alten Preis
- Erinnerung an die jährliche Preisanpassung (Monat frei wählbar)
- Einfachere Eingabe: ein Knopf „Neuer Eintrag", Teilung per „Halbe-Halbe", „zahlt alles" oder eigener Anteil
- Abrechnung als PDF zum Ausdrucken

## 1.1.1

- Sensoren werden jetzt tatsächlich gemeldet (Startvorgang korrigiert)

## 1.1.0

- Meldet offenen Betrag, Jahresanteile, Zahlungen und Übertrag als Sensoren an Home Assistant
  (`sensor.familienkasse_*`), damit sie in Dashboards angezeigt werden können

## 1.0.0

- Erste Version: Fixkosten, Rechnungen, Zahlungen, Jahresabrechnung und Grafiken
- Anteil in Prozent oder als Betrag
- Sicherung herunterladen und einspielen
