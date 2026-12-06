# Nachtradio DJ

Kiest zelf elk volgend Nachtradio-nummer en zet het in de wachtrij van Music Assistant.
De Tidal-playlists blijven bestaan, maar de DJ gebruikt ze niet: hij leest `state.json`
uit de repo (alle nummers met hun rustscore) en zet telkens één nummer klaar.

- Overdag (6u-20u) alles, 's avonds (20u-22u) rust 1-3, 's nachts (22u-6u) rust 1-2.
- Wat sinds 6u al speelde, komt die dag niet terug. Dezelfde artiest pas na 3 uur.
- Wat het langst niet speelde, krijgt voorrang.
- Blokkades uit `blokkades.txt` gelden meteen (elke 10 minuten opnieuw gelezen).

## Aan en uit

De DJ draait zolang de schakelaar `input_boolean.nachtradio_dj` aan staat.
Aanzetten = wachtrij vervangen en beginnen. Speelt er iets anders op de speler
(tv, radio, album), of wordt de speler uitgezet, dan zet de DJ zichzelf uit.

## Sensor

`sensor.nachtradio_dj`: status, blok (dag/avond/nacht), aantal nummers in het blok,
hoeveel er vandaag al speelden en de laatste keuzes.

## Jazz DJ (sinds 0.4.0)

Dezelfde app speelt ook Ochtendjazz. Schakelaar `input_boolean.jazz_dj`, sensor `sensor.jazz_dj`.
Hij leest `state_jazz.json`, wisselt zang en instrumentaal af en speelt een nummer pas na
5 dagen opnieuw (`jazz_rust_dagen`; zakt naar 3 dagen als er te weinig keuze is).
Dezelfde artiest pas na 1 uur (`jazz_zelfde_artiest_uren`). Er speelt altijd maar één DJ:
zet je de ene aan, dan gaat de andere uit.
