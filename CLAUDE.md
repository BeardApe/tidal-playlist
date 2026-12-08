# CLAUDE.md: Nachtradio en Ochtendjazz

Deze repo vult automatisch twee Tidal-playlists van PJ (Pieter Jan Rosiers, Gent).
Lees dit eerst. Het vat samen wat in eerdere sessies is gebouwd, beslist en fout liep.

## Over PJ

- Absolute beginner met GitHub en Python, werkt op Windows. Leg technische dingen eenvoudig uit, in het Nederlands (Vlaams).
- Schrijf kort, droog en concreet. Geen em-dashes, geen pakkende antithese-zinnen, geen AI-woorden ("ritueel", "reflex" en zo).
- Hij wil één definitief antwoord, geen lijst varianten.
- Hij wil dat je zelf pusht en zelf de run start. Laat hem geen code kopiëren als je het zelf kan doen.
- Repo: `BeardApe/tidal-playlist` (publiek). Er staan geen geheimen in de code, alleen in GitHub Secrets.

## De twee playlists

| Playlist | Tidal-ID | Script | Workflow | Ritme |
|---|---|---|---|---|
| Nachtradio (in Home Assistant de knop "Indie") | `3defe40a-5161-4933-8e58-8b38c6c024e5` (secret `TIDAL_PLAYLIST_ID`) | `main.py` | `daily.yml` | elke dag 06:00 UTC |
| Ochtendjazz | `efc92d5f-7912-453b-9576-8a63bde1dd29` (in `jazz.py`) | `jazz.py` + `jazz_bronnen.py` | `jazz.yml` | elke dag 06:00 UTC |

Nachtradio is achtergrondmuziek die thuis de hele dag speelt. Ochtendjazz is zachte, trage cocktailbarjazz om wakker te worden (afwisselend zang en instrumentaal). PJ is fan van Stan Getz, Chet Baker, João en Astrud Gilberto, Nina Simone, Billie Holiday en Spotify's Coffee Table Jazz, en wil zijn horizon verruimen (Braziliaans, Japans, Portugees mag zeker).

## Muzieksmaak (Nachtradio)

- Wel: rustig, intiem, licht melancholisch. Trip-hop, downtempo, warme folk en singer-songwriters, soulvol en jazzy, dream pop, queer stemmen (fan van Dressed Like Boys), Belgische artiesten, nostalgie 90s/00s.
- Niet: rap (absoluut niet), stevige of rauwe rock, punk, metal, emo, techno, repetitieve minimal/IDM, ambient. Rock via Studio Brussel (Queens of the Stone Age, Foo Fighters) mag wel.
- Volgt de radioprogramma's Duyster (Radio 1, maandag 22-24u) en Vuurland. "Vuurland" is het programma op Studio Brussel (zondag 20-22u), niet de 24/7-zender Vuurland.

## Hoe `main.py` werkt (één run)

1. `blokkades.txt` inlezen (genres en artiesten).
2. Tidal-sessie laden uit `/tmp/tidal_session.json` (geschreven door `normalize_session.py` uit secret `TIDAL_SESSION_JSON`, geneste tidalapi-vorm, niet normaliseren).
3. `remove_old_tracks`: nummers ouder dan 30 dagen uit de playlist (zachte na 60). PJ wil de 30 dagen houden ("altijd een frisse playlist") maar verder een zo vol mogelijke lijst. Veiligheidsgrens `MAX_PLAYLIST` (9.000): daarboven gaan ook jongere nummers eruit, oudste eerst.
4. `backfill_playlist_log`: ontbrekende artiest/titel aanvullen en status opruimen voor nummers die niet meer in de playlist staan.
5. `purge_unwanted`: alles uit de playlist halen dat nu geblokkeerd is (artiest, genre, genre per bron, stopgezette bron). Genres die nog niet bekend zijn, worden eenmalig opgezocht.
6. Kandidaten verzamelen:
   - Spotify-playlists van curatoren (`SPOTIFY_PLAYLISTS`, client-credentials, alle nummers).
   - Ontdekkingen via Deezer (`muziekinfo.py`, gratis, zonder sleutel): 20 willekeurige startartiesten uit `startartiesten.txt`, sectie `[actief]`. PJ keurt startartiesten zelf goed: voorstellen van Claude gaan in `[voorstel]` en PJ keurt ze goed of schrapt ze in het dashboard (tab Startartiesten). Zet nooit zelf iets in `[actief]` zonder zijn akkoord. Hij herkent graag nummers uit zijn twintigerjaren (90s/00s)., telkens 2 vergelijkbare artiesten, 3 topnummers. Bron heet `Deezer~<seed>` (oudere nummers: `LastFM~<seed>`).
   - Radioprogramma's (`RADIO_PROGRAMS`): volledige tracklist van elke nieuwe uitzending van Duyster, Vuurland en Vox (Radio 1, zaterdag 9-11u), via relisten.be (de officiële VRT-afspeellijst per dag). Verwerkte uitzendingen staan in `state["programs_done"]`, tot 14 dagen terug.
   - BBC 6 Music-shows (`BBC_SHOWS`): tracklist van elke nieuwe uitzending van Cerys Matthews (zondag). Dream Time van Zakia is op 7 december 2026 geschrapt (slaapliedjes, kinderkoren en klassiek; staat in `BLOCKED_SOURCES`), gevonden via het 6 Music-schema (`bbc.co.uk/schedules/p00fzl65/JJJJ/MM/DD`) en de afleveringspagina (`li.segments-list__item--music`). Status in `programs_done`. Tom Ravenscroft zit niet meer op 6 Music (nu Rinse FM, elektronisch) en is bewust niet toegevoegd.
   - Zenders (`STATIONS`): Radio Paradise Mellow Mix, SomaFM Lush, Groove Salad en Indie Pop Rocks (`somafm.com/songs/<kanaal>.json`), KCRW Eclectic24 (`tracklist-api.kcrw.com/Music/all/1`, strikte rockregel), BBC 6 Music (de wekelijkse A/B/C-playlist op bbc.co.uk/6music/playlist, StuBru-regels), Double J (ABC-API), The Current (JSON in de pagina) en Studio Brussel (relisten.be, dag van gisteren, alleen wat minstens 2 keer speelde = de rotatie met nieuwe singles). Sinds 4 december 2026 ook de trendlijsten: radioeins (rbb Berlijn, playlists van de laatste 24 uur, minstens 2 keer gespeeld) en NPO 3FM (`npo3fm.nl/gedraaid/DD-MM-JJJJ?page=N`, `__NEXT_DATA__`, gisteren, minstens 3 keer gespeeld, StuBru-regels: pop mag, rap niet). KINK (te veel klassieke rock), FluxFM en De Afrekening (VRT MAX, alleen JavaScript) bleken onbruikbaar; de StuBru-rotatie dekt De Afrekening. Trendbronnen (`TREND_SOURCES`: StuBru, BBC 6 Music, 3FM, radioeins) gaan na de programma's maar voor de andere zenders. Duyster-archief: duyster-online.be, elke uitzending sinds 2001 (`playlist.php?pid=N`), per run 4 willekeurige oude uitzendingen. Geen aantal per zender of per Spotify-lijst meer (PJ, 4 december 2026; was 25 per zender en 20 per lijst); alleen de veiligheidsgrens van 300 per run. Verder: Duyster-archief 4 uitzendingen, 20 Deezer-startartiesten (was 10).
7. Genres bepalen: Spotify-genres, anders MusicBrainz-tags (`muziekinfo.artiest_tags`, max. 1 verzoek per seconde; Spotify laat veel genres leeg). Dan filteren op genre, genre per bron en artiest. Seed-artiesten zijn immuun voor genrefilters, niet voor de artiestenblokkade.
8. Elk nummer opzoeken op Tidal (alleen een versie van de juiste artiest, zie `artist_matches`; anders overslaan), dubbels overslaan (`seen` onthoudt alles ooit toegevoegd, ook na uitrouleren; sinds 4 december 2026 ook andere versies via `kern_key`: eerste artiest + titel zonder remix/live/feat), toevoegen.
9. `rust.py`: elk nummer krijgt `rust` 1 (zacht) tot 5 (stevig) uit audio-features van ReccoBeats (gratis API, zonder sleutel, opgezocht op ISRC; formule in `intensiteit`, grenzen in `GRENZEN`). Niet gevonden = schatting uit bron en genres (`rust_bron: schatting`, wordt elke run opnieuw geprobeerd). Daarna worden de Tidal-playlists "Nachtradio Avond" (rust 1-3) en "Nachtradio Nacht" (rust 1-2) gelijkgezet met Nachtradio. Hun id's staan in `state["rust_playlists"]`. Ze hebben geen eigen boekhouding: rotatie en blokkades lopen via Nachtradio. Gebeurt ook in de opkuisrun. Sinds 4 december 2026 staat dit uit (`SYNC_RUST_PLAYLISTS = False` in `main.py`): de Nachtradio DJ kiest zelf op rust. Met PJ's akkoord (4 december 2026) verwijdert de eerstvolgende run de twee lijsten van Tidal (`verwijder_rust_playlists` in `rust.py`) en daarna `state["rust_playlists"]`.
10. `state.json` en `run.log` worden door de workflow teruggecommit.

Zachte nummers (rust 1-2, dus de Nacht-lijst) blijven 60 dagen (`MAX_AGE_ZACHT`, sinds 2 december 2026), de rest 30: Nacht had maar 150 nummers en speelde elke nacht rond. PJ wil de lijsten niet scheiden (overdag ook de zachte nummers horen). Herhaling vermijdt de Nachtradio DJ zelf (geen nummer binnen 5 dagen); de losse HA-automation `vandaag_gespeeld.yaml` is daarom geschrapt.

Sinds 4 december 2026 geen dagelijkse limiet meer op vraag van PJ: `MAX_NEW_PER_RUN` = 300 als veiligheidsgrens (daarvoor 60). De Nachtradio DJ voorkomt herhaling, dus een grotere lijst is welkom. Daarbovenop zoekt `zachte_extras` (sinds 3 december 2026) in de overgebleven kandidaten tot 20 nummers die ReccoBeats als rust 1-2 meet (`EXTRA_ZACHT`, max. 150 Tidal-zoekopdrachten, zachte bronnen eerst). Daarvoor haalt `get_zachte_ontdekkingen` per run ongeveer 70 extra Deezer-kandidaten op (8 startartiesten uit `[actief]`, wie al zachte ontdekkingen opleverde krijgt meer kans); die tellen niet mee voor de gewone 60. Niet-zachte kandidaten gaan niet in `seen`. Duyster en Vuurland gaan voor (`PRIORITY_SOURCES`). Rotatie gebeurt op leeftijd (30 dagen). Sinds 2 december 2026 draait de run elke dag in plaats van op dinsdag: PJ hoorde te veel herhaling. Met ongeveer 100 nieuwe per week hoorde hij elk nummer een twaalftal keer in zijn maand, en Nacht (95 nummers) speelde elke nacht helemaal rond. Doel: 1.500 tot 1.800 nummers, elk nummer 3 à 4 keer per maand. Langer bewaren helpt niet tegen herhaling, alleen meer nieuwe nummers per dag.

## Filters

- `blokkades.txt`: gewone genres, artiesten en losse nummers (`[nummers]`, vorm `artiest | titel | tidal-id | bron`; de bron zet `nooit_meer.py` erbij sinds 6 december 2026, de Nachtradio DJ toont ze ook als attribuut `bron` op zijn sensor, gematcht op id of op artiest plus titel zonder versie-aanduiding). PJ past dit zelf aan via het dashboard. Een genre matcht als deelwoord ("rock" pakt ook "indie rock"), behalve de genres in `GENRE_UITZONDERINGEN` (neoclassical, modern/contemporary/electronic/indian classical): de blokkade "classical" (PJ, 7 december 2026) houdt echte klassiek en opera tegen, niet de neoklassieke piano van Duyster en Vuurland. Artiesten matchen exact, in kleine letters.
- In `main.py`:
  - `STRICT_SOURCES` (The Current, Double J, WFUV, WXPN, NPR, KCRW en "onbekend"): alles met rock, punk, garage, grunge, metal, hardcore of emo is geblokkeerd, en nummers zonder genre-info komen er niet in. Die zenders brachten veel rock binnen. Geldt zowel bij het binnenhalen als bij de purge (tot 2 december 2026 enkel bij de purge, waardoor rock eerst binnenkwam en pas bij de volgende opkuis wegging).
  - `StuBru` en `BBC6Music`: rock en pop mogen (ook hitparadepop: Charli XCX, Merol, Eefje de Visser; PJ wil trendy pop, 4 december 2026), alleen rap, emo, screamo, grunge en schlager worden extra tegengehouden (`_STUBRU`, geldt ook voor 3FM en radioeins; daarvoor ook dance, house en r&b, waardoor "dance pop" wegviel). Zonder genre-info mag een nummer wel binnen (nieuwe artiesten hebben zelden al een genre), maar meet ReccoBeats het als rust 5, dan haalt de purge het meteen weer weg (`ONBEKEND_GENRE_MET_METING`). Bij namen met meerdere artiesten ("X, Y", "X Ft. Y", "X & Y") wordt het genre van de eerste artiest opgezocht als de hele naam niets oplevert (`eerste_artiest`). PJ wil mee zijn met nieuwe muziek, maar "echt goede muziek".
  - `BLOCKED_SOURCES`: stopgezette bronnen waarvan alles gepurged wordt (FIP-Live, Vuurland-zender, KEXP-NewThisWeek).
- Een bron schrappen = uit de lijst halen én in `BLOCKED_SOURCES` zetten, zodat de bestaande nummers ook weg gaan.

## `state.json`

- `seen`: `{"artiest|titel": {date, source}}`. Nooit opnieuw toevoegen wat hierin staat.
- `playlist_log`: `{tidal_id: {date, artist, title, source, genres, isrc, rust, rust_bron, intensiteit}}`. Wat nu in de playlist staat. `date` stuurt de rotatie.
- `programs_done`: per programma de verwerkte uitzendingsdata.
- `migrated_vuurland_program`: eenmalige migratie is gebeurd.
- Bron "onbekend" = nummer dat niet (meer) herleidbaar is tot een bron. Krijgt een datum zodat het uitrouleert.

## Workflows

- `daily.yml` (Nachtradio): elke dag 06:00 UTC, handmatig, en bij elke push die `main.py`, `blokkades.txt` of `requirements.txt` wijzigt. Pushen is dus de manier om een run te starten; de "Run workflow"-API is niet toegankelijk met de tokens die we krijgen.
- `nooit_meer.yml`: knop "Nooit meer" in Home Assistant stuurt een `repository_dispatch` (type `nooit-meer`, payload `artiest`, `titel`, `id`, `artiest_blokkeren`, `genres`). `nooit_meer.py` zet het in `blokkades.txt` en pusht (geen concurrency, elke klik moet landen), daarna start de workflow `daily.yml` met `alleen_opkuis=1`: alleen backfill, rotatie en purge, geen nieuwe nummers. HA heeft daarvoor een fine-grained token (alleen deze repo, Contents read/write) in zijn `secrets.yaml`.
- `jazz.yml` (Ochtendjazz): elke dag (sinds 6 december 2026, PJ: "zo groot mogelijke, verse lijst"), en bij push van `jazz.py`, `jazz_bronnen.py` of de workflow. Per run: 10 nummers uit de vaste albumlijst (`ALBUM_PER_DAG`) en tot 100 uit de extra bronnen (`EXTRA_PER_DAG`, `jazz_bronnen.py`): Spotify-lijsten Jazz Hands, Jazz Intro, Rainy Day Jazz en Great Jazz Recordings; Coffee Table Jazz (Spotify-redactielijst: API geeft 404, daarom via de insluitpagina `open.spotify.com/embed/playlist/<id>`, `__NEXT_DATA__`); KMHD Portland (afspeellijst van gisteren, `kmhd.org/pf/api/v3/content/fetch/playlist`); startartiesten uit `startartiesten_jazz.txt` via Deezer (zelfde voorstel/akkoord als bij Nachtradio, in het dashboard). Extra kandidaten krijgen een ISRC via Spotify-zoeken, worden gemeten (niet gemeten = niet binnen, te wakker = 60 dagen in `afgekeurd`), zang of instrumentaal volgt uit de artiest (albumlijst) of anders `instrumentalness` vanaf 0,15 (`soort`; oude opnames scoren laag, grens bijstellen op de opgeslagen waarden), en het nummer op Tidal komt via ISRC of zoeken met de juiste artiest. Rotatie na 30 dagen, veiligheidsgrens 3.000. Jazz.fm91 (Toronto) bleek onbruikbaar: website achter Cloudflare, geen afspeellijst bij onlineradiobox, geen titels in de stream. Status in `state_jazz.json`. Sinds 8-11-2026 meet `jazz.py` elk nummer via ReccoBeats (`meet`, formule uit `rust.py`); boven `MAX_INTENSITEIT` (0,35) gaat het eruit en komt het niet binnen. Niet gemeten blijft. `workflow_dispatch` met `alleen_meten=1` toont de meting zonder iets te wijzigen. Sinds 6 december 2026: 350 nummers (was 200), elke week gaan minstens de 50 oudste eruit (`NIEUW_PER_WEEK`, daarvoor rouleerde de lijst in grote blokken), max. 20 per artiest (`MAX_PER_ARTIEST`), en `find_album` aanvaardt geen album meer van een andere artiest ("Here's to Life" gaf Sarah Morrau); nummers die niet op het juiste album staan, gaan eruit.
- `spotify_naar_tidal.yml` en `youtube_naar_tidal.yml`: handmatige hulpjes om een Spotify-lijst of een YouTube-tracklist (DJ-sets, hele YouTube-playlists) naar een Tidal-playlist over te zetten. YouTube gebruikt secret `YOUTUBE_API_KEY`.
- `probe.yml`: haalt de URL's uit `probe/urls.txt` op en commit ze in `probe/out/`. Gebruik dit om een nieuwe bron te testen: de sandbox van Claude kan veel sites niet bereiken, GitHub Actions wel. Ruim `probe/out` daarna op.
- `cleanup.yml` / `cleanup.py`: oude eenmalige opkuis, overbodig sinds `purge_unwanted`.
- Installatie: vaste versies in `requirements.txt`, pip-cache, drie pogingen bij een PyPI-hapering.

Secrets: `TIDAL_SESSION_JSON`, `TIDAL_PLAYLIST_ID`, `LASTFM_API_KEY`, `LASTFM_API_SECRET`, `LASTFM_USERNAME` (Tinselboy), `LASTFM_PASSWORD`, `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `YOUTUBE_API_KEY`. Workflow permissions staan op read and write.

Verloopt de Tidal-sessie, dan draait PJ lokaal `python setup.py` en plakt de JSON-uitvoer als nieuwe `TIDAL_SESSION_JSON`.

## Dashboard

- `docs/index.html` op GitHub Pages: https://beardape.github.io/tidal-playlist/ (`docs/jazz.html` voor Ochtendjazz).
- Leest `state.json` via raw.githubusercontent.com. Tabs: huidige playlist (met rotatiebalk), uitgerouleerd, bronnen, genres, blokkades.
- Blokkeren met één klik: het dashboard past `blokkades.txt` aan via de GitHub-API met een fine-grained token van PJ (alleen deze repo, Contents read/write), bewaard in localStorage. Die commit start meteen een run.
- Volgende run wordt berekend als de eerstvolgende 06:00 UTC.

## Nachtradio DJ (Home Assistant-app, sinds 4 december 2026)

`nachtradio_dj/` is een Home Assistant-app (add-on), geïnstalleerd via deze repo als app-repository (`repository.yaml` in de root). Ze speelt Nachtradio zonder de Tidal-playlists: leest elke 10 minuten `state.json` en `blokkades.txt` via raw.githubusercontent.com, en zet via `music_assistant.play_media` (`tidal://track/<id>`, terugval op titel + artiest) telkens 1 nummer klaar in de wachtrij van de Music Assistant-syncgroep `media_player.music_assistant_syncgroup_m2e4mmht` (niet `media_player.alle_speakers`, dat is een gewone HA-groep). Blok dag (6-20u, alle rust), avond (20-22u, rust 1-3), nacht (22-6u, rust 1-2); niets twee keer sinds 6u, zelfde artiest pas na 3 uur, langst niet gespeeld krijgt voorrang. Historiek in `/data/historiek.json` van de app. Aan/uit via helper `input_boolean.nachtradio_dj`; speelt er iets anders, dan zet de DJ zichzelf uit. Status in `sensor.nachtradio_dj` (attributen `nu`, `volgende`, `straks` = de volgende 15 geplande nummers); dashboardkaart in `homeassistant/nachtradio_dj_kaart.yaml`. Sinds 0.2.0 plant de DJ 15 nummers vooruit (elk gekozen voor het blok waarin het valt) en mengt hij zoals een radiozender: `aandeel_nieuw` (35%) komt uit wat de run de laatste 7 dagen toevoegde, de rest is gekend. PJ wil overdag alles door elkaar, rustig en stevig. Sinds 0.3.0: `rust_dagen` (5): een nummer komt liefst pas na 5 dagen terug; zijn er minder dan 5 kandidaten (vooral de nacht, rust 1-2 = ~290 nummers), dan zakt dat naar 3 dagen en daarna naar "niet vandaag". 's Ochtends speelt eerst Ochtendjazz; Indie start rond 10u (week) of 11u (weekend). Sinds 0.4.0 speelt dezelfde app ook Ochtendjazz (de Jazz DJ): schakelaar `input_boolean.jazz_dj`, sensor `sensor.jazz_dj`, leest `state_jazz.json`, zang en instrumentaal om beurten, een nummer pas na 5 dagen terug (`jazz_rust_dagen`), dezelfde artiest pas na 1 uur. Maar één DJ tegelijk: aanzetten van de ene zet de andere uit. Sinds 0.4.2 (7 december 2026): zijn er minder dan 5 nummers die 5 dagen niet speelden, dan kiest de DJ uit de 20 die het langst geleden speelden (simulatie nacht: kortste herhaling ruim 3 dagen); Sinds 0.4.3 herkent de DJ zelf een bewuste stop: valt de speler van playing naar idle terwijl er nog nummers in de wachtrij staan (en dat blijft zo bij de volgende controle), of kwam de stop van een persoon (`context.user_id`), dan gaat de DJ uit. Alleen bij een lege wachtrij (glitch) herstart hij na 15 s. Sinds 0.4.4 (8 december 2026) gelooft de DJ een stop van een persoon pas als de speler bij twee controles (~20 s) idle blijft: "Nooit meer" en "volgende" geven 1 à 3 s idle met de user_id van wie drukte, en zetten tot 0.4.3 de DJ uit (Jazz DJ 8-12 08:45, ook al bij Indie), waarna de wachtrij leegliep en het huis stil viel. **0.4.5 (8 december 2026): de stop-regel staat nu op één plek.** Er waren twee "bewuste stop"-detectoren die elkaar tegenwerkten: de DJ zelf (0.4.3) en HA-automation 1789100000002 (zet de DJ uit na 5 s idle met nummers in de wachtrij). Elke eerdere fix (0.2.2-0.2.4 op 4-12, 0.4.3 op 7-12) loste één oorzaak op en maakte de volgende: 0.4.3 voegde "stop door een persoon = meteen uit" toe tegen muziek die 's nachts terugkwam, en dat brak overslaan. Nu: alleen de DJ beslist, altijd pas na `STOP_BEVESTIG` (~20 s) stilte; 1789100000002 staat UIT. **Regel: wie de stop-logica aanpast, draait eerst `python -m unittest discover -s tests` (workflow `dj_tests.yml` doet dat bij elke push). Faalt een test, dan niet pushen.** De tests falen op 0.4.3 (3 van 8). **0.4.6 (8 december 2026):** Music Assistant meldt een pauze van de syncgroep als `idle`, niet `paused`. Een pauze van PJ (16:09) zette de DJ dus na 20 s uit; om 16:30 drukte iemand play, de 3 klaargezette nummers speelden en om 16:53 viel het huis stil. Nu onthoudt de DJ dat hij door een stop uitging (`gestopt_om`, max. `HERVAT_UREN` = 12 u): speelt de speler daarna weer een nummer dat hij zelf klaarzette, dan zet hij zijn schakelaar terug aan en vult hij verder, zonder de wachtrij te vervangen. Niet bij iets anders op de speler of als de andere DJ aan staat. Tests: 12, waarvan 2 falen op 0.4.5. Pauze herstart nooit. De nachtregel van 0.4.2 is daarmee weg. HA-automation 1789100000002 ("DJ uit als de muziek bewust stopt") gebruikte `q.items` (Jinja-dictmethode, altijd 0) en vuurde nooit; moet `q['items']` zijn. Bij een codewijziging: `version` in `nachtradio_dj/config.yaml` verhogen, anders ziet Home Assistant geen update. Pushen naar `nachtradio_dj/` start geen Nachtradio-run. Het Supervisor-token komt via `with-contenv` (s6-overlay); zonder dat krijg je 401.

## Thuis afspelen

Home Assistant speelt Nachtradio via Music Assistant op een Sonos-syncgroep ("Alle speakers"), via `script.speel_playlist` (knop "Indie") en `script.muziek_poging`. Music Assistant houdt een kopie van de playlist bij en vernieuwt die niet meteen. Hoort PJ nummers die al verwijderd zijn of nooit in de lijst stonden, vergelijk dan het aantal in Music Assistant met het aantal op Tidal (zie "Huidig in playlist" in `run.log`) en laat hem de playlist in Music Assistant vernieuwen.

Knop "Nooit meer" (Thuis-dashboard, muziekblok): slaat het nummer meteen over, zet het op de HA-takenlijst "Nooit meer" (een automation slaat nummers en artiesten van die lijst voortaan meteen over, ook zolang Music Assistant de oude playlist nog in zijn cache heeft) en stuurt de blokkade naar deze repo.

Avond en nacht: vroeger via de Tidal-lijsten Avond en Nacht, `sensor.nachtradio_nu` en de automation "Muziek - Nachtradio rustiger 's avonds". Sinds 4 december 2026 doet de Nachtradio DJ dat zelf; die lijsten worden verwijderd en de sensor en automation zijn overbodig.

## Werkwijze voor Claude

- Clone, wijzig, commit en push naar `main`. Commitberichten in het Nederlands.
- Controleer `main.py` met `python -c "import ast; ast.parse(open('main.py').read())"`. Test scrapers offline op opgehaalde pagina's voor je pusht.
- Wacht op de run en lees het resultaat uit git (`git fetch` en `git show origin/main:run.log`), niet via raw.githubusercontent.com: die cachet en toonde eerder verouderde data.
- Bij twijfel over impact van een filter: simuleer eerst op `state.json` hoeveel nummers er zouden verdwijnen en meld dat.
- Elke run voegt nieuwe nummers toe. Veel testruns na elkaar laten de playlist groeien; vermijd onnodige runs.
- Klaagt PJ over een nummer, zoek het eerst op in `state.json` en in de geschiedenis van `run.log`, zodat je weet uit welke bron het komt voor je een filter verandert.

## Geschiedenis in het kort

- Begon met Spotify-kopieën van Vuurland en Duyster; die bleken stilgevallen. Nu via relisten.be, per uitzending.
- FIP en KEXP zijn geschrapt (te rommelig of te veel rock). Ook de 24/7-zender Vuurland is geschrapt; alleen het programma telt.
- Moderat, Nils Frahm, Boards of Canada, Four Tet en Röyksopp zijn uit de seeds gehaald: hun Last.fm-verwanten waren minimal/IDM.
- Oktober 2026: 257 rocknummers van The Current, Double J en onbekende herkomst gepurged; daarna `STRICT_SOURCES` ingevoerd.
- 2 december 2026: Last.fm vraagt sinds 1 december een Pro-abonnement voor de API ("Pro Required"). Ontdekkingen en genre-tags lopen nu via Deezer en MusicBrainz (`muziekinfo.py`). De Last.fm-secrets worden niet meer gebruikt, behalve door het oude `cleanup.py`.
- 4 december 2026: zoeken op Tidal vraagt nu ook een passende titel (`title_matches`). Oudere nummers waar de titel niet klopt (12 stuks, o.a. Kygo als "Cape Forestier") worden niet weggehaald maar krijgen in `playlist_log` de echte artiest en titel van Tidal.
- 30 oktober 2026: een kinderliedjesversie van Daan's "Schipper Mag Ik Overvaren?" kwam binnen omdat de Tidal-zoekfunctie terugviel op het eerste resultaat. Nu enkel de juiste artiest, en de purge haalt verkeerde versies weg. `herstel_namen.json` was een eenmalig herstel en mag weg.
