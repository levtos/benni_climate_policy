# Änderungsverlauf

## 0.1.15

- Wohnzimmer und Küche heizen auch vor der Weckzeit, wenn du schon wach bist. Am späten Abend gilt höchstens Komfort. Nachts liegt das Raumziel bei 21 °C, auch in der Freizeit. Bei mildem Wetter bleibt die Heizung aus.
- Beim Lüften schaltet die Heizung sofort ab. Nach dem Schließen heizt sie weiter, wenn vorher Bedarf bestand und die Bedingungen noch passen. Fehlende Startwerte löschen den Bedarf nicht.
- Fehlen Angaben zu Schlaf oder Anwesenheit, rechnet die Regel mit wach und zuhause. Ein unbekannter Fensterzustand sperrt die Heizung weiterhin.
- Sensoren melden nur geänderte Endergebnisse. Das vermeidet unnötige Einträge im Verlauf.
- Die Integration heißt Benni Climate Policy und verwendet das Symbol ohne Schriftzug. Die vorhandene Einrichtung bleibt erhalten.
