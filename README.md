# Gravel-Kalender Österreich, Italien und Slowenien

Gravel-Rennen, Marathons, Unsupported- und Bikepacking-Abenteuer, Brevets, Ausfahrten und Festivals, auf einer Seite gesammelt.

- Gezeigt werden nur Eckdaten (Name, Datum, Ort, Art, Länge und Höhenmeter der Strecken) mit Link zur Quelle. Ohne Gewähr, bitte vor Anmeldung und Anreise beim Veranstalter nachsehen.
- Die Startseite `index.html` zeigt die Startorte auf einer Karte, `kalender.html` die Termine als Liste, Monat oder Woche.
- Unbestätigte Termine sind gekennzeichnet. Fällt eine Quelle aus, bleiben ihre letzten Daten stehen und die Seite zeigt einen Hinweis.
- Sammelkalender, die eine Übernahme nicht erlauben, und Facebook werden nicht ausgelesen.

**Aktualisieren:** automatisch täglich um 6:10 und 18:10 Uhr, bei viel Betrieb auf GitHub etwas später. Neu hinzugekommene Termine sind drei Tage lang hervorgehoben.

**Eigene Termine:** in `manuell.json` eintragen, Vorlage in der Datei. Alles darin ist öffentlich.

Du bist Veranstalter und möchtest etwas korrigieren oder entfernen lassen? Bitte unter „Issues“ melden.

## Woher die Termine kommen

- **Seiten der Veranstalter** (`veranstalter.json`): Das Datum wird bei jedem Lauf frisch von der Seite gelesen. Ort, Art und Strecken stehen in der Datei.
- **Verbände und Serien** (im Programm `update.py`): UCI Gravel World Series, Cycling Austria, Audax Randonneur Italia und der Terminfeed von prijavim.se.

Bevor eine Terminseite gelesen wird, prüft das Programm deren `robots.txt`.

**Karte:** Die Kartenbilder kommen von OpenStreetMap ([Regeln](https://operations.osmfoundation.org/policies/tiles/)), die Adresse steht als `KACHELN` in `update.py`. Neue Orte aus den Listen werden einmal bei Wikipedia nachgeschlagen und in `orte.json` gemerkt. Dort lassen sich falsche Koordinaten ausbessern.

## Veranstalter hinzufügen

In `veranstalter.json` einen Eintrag kopieren und anpassen:

| Feld | Bedeutung |
| --- | --- |
| `schluessel` | kurzer eindeutiger Name, danach nicht mehr ändern |
| `titel`, `url` | Name der Veranstaltung und Seite, auf der das Datum steht |
| `land`, `region`, `ort` | `AT`, `IT` oder `SI`, dazu Region und Startort |
| `lage` | Koordinaten für die Karte als `[[Breite, Länge]]`, auch mehrere. Fehlen sie, wird der Ort nachgeschlagen. |
| `lage_ungefaehr` | `true`, wenn der Startort nur ungefähr bekannt ist |
| `auch` | weitere Länder, durch die die Strecke führt |
| `art` | `Rennen`, `Marathon`, `Bikepacking`, `Brevet`, `Ausfahrt` oder `Festival` |
| `monate` | in welchen Monaten der Termin zu erwarten ist, schützt vor Verwechslungen mit Anmeldefristen |
| `nach` | Text, der auf der Seite knapp vor dem Datum steht (klein geschrieben, ohne Akzente, als regulärer Ausdruck) |
| `jahr_aus` | nur wenn beim Datum kein Jahr steht: Text mit der Jahreszahl |
| `tage` | nur wenn die Seite bloß den Start nennt: Dauer in Tagen |
| `jahr`, `strecken` | Strecken als `[km, Höhenmeter]` und das Jahr, für das sie gelten. In anderen Jahren werden sie nicht gezeigt. |
| `asphalt` | `true`, wenn die Strecke überwiegend über Asphalt führt |
| `hinweis` | kurzer Zusatz, der beim Termin erscheint |

## Auf dem eigenen Computer ausführen

`python3 update.py` erzeugt `index.html` und `kalender.html`. Nötig ist nur Python 3.9 oder neuer.
