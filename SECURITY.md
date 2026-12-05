# Sicherheit

## Unterstützte Versionen

Diese Open-Source-Version ist eine **Wartungslinie**: Version **1.52.x** bekommt keine neuen
Funktionen mehr, aber Sicherheitsupdates, Fehlerbehebungen und Anpassungen an neue Python- und
Abhängigkeitsversionen — **mindestens bis 31.12.2028**.

| Version | Unterstützt |
|---------|-------------|
| 1.52.x  | ja, Sicherheitsupdates bis mind. 31.12.2028 |
| < 1.52  | nein — bitte auf die neueste 1.52.x aktualisieren |

Updates erscheinen als Releases `v1.52.1`, `v1.52.2` usw. Sie ändern das Datenbankschema
nicht (`flask --app run upgrade-db` ist danach trotzdem unschädlich).

## Sicherheitslücke melden

Bitte **kein öffentliches Issue** anlegen. Melden Sie Sicherheitsprobleme vertraulich über
GitHub („Security“ → „Report a vulnerability“ im Repository) oder per E-Mail an
**kontakt@quellstube.at** mit dem Betreff „Sicherheit wasserklar“.

Hilfreich sind: betroffene Version, Schritte zum Nachvollziehen, mögliche Auswirkungen. Wir
bestätigen den Eingang innerhalb von 5 Werktagen und melden uns mit einer Einschätzung und
einem Zeitplan für die Behebung. Nach der Veröffentlichung des Fixes nennen wir Sie gern als
Finder (wenn Sie das möchten).
