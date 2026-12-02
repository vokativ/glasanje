# Operativni postupak za izborne adrese misija

Ovaj postupak održava javno dokazive adrese za prijave za glasanje iz inostranstva. Ne prikuplja se niti se šalje bilo kakav podatak birača, obrazac, prilog ili poruka. Dopušten je samo javni institucionalni sadržaj iz lanca MSP → država → izričito povezana misija → aktuelno izborno obaveštenje.

Za kontekst, procenu dokaza i očuvanje objavljenih primalaca prvo pročitati [AGENTS.md](../AGENTS.md). Komande ispod opisuju automatsko prikupljanje i promociju; nisu obavezan dodatni AI krug za već izričito odobrenu odluku operatera. `source-confirmed` i `operator-approved` su oba upotrebljiva izborna primaoca. Neuspeh novog pokušaja ne povlači postojeće odobrenje.

Praćenje pojedinačne već poslate prijave je odvojen javni postupak: [ručni vodič](https://korakdoglasa.org/pracenje/) i [uputstvo za korisnikovog asistenta](https://korakdoglasa.org/pracenje/agent.md). Njegovi izvori, obrasci i grane održavaju se u `content/follow-up/`, a način generisanja opisuje [arhitektura](architecture.md#follow-up-content-maintenance). Taj vodič ne pokreće crawler, ne odobrava nove primaoce i ne menja ove šeme. Korisnik može dati svom asistentu ograničenu dozvolu za privatnu prepisku; takva dozvola ne pripada ovom javnom operativnom toku. Odobrena izborna adresa misije nije dokaz prijema ili prihvatanja pojedinačne prijave.

Jedan pokretani postupak ima jednog vlasnika: zaključavanje `data/.election_contacts.lock` drži ceo tok. Ako je drugi tok aktivan, komanda se prekida; ne pokretati paralelnu kopiju. Svaki uspešan ili neuspešan prolaz ima sopstveni, nepromenljivi trag u `data/election_runs/<runId>/`.

## Uobičajeni ograničeni prolaz

Za ručno pregledana izborna obaveštenja nije potrebno prvo pokretati crawler ili praviti arhivu. Sačuvati `electionNotice` u postojećem zapisu stanice u `data/overrides.json`, pa pokrenuti `bun run build:data`. Šablon zapisa: zameniti sve vrednosti u uglastim zagradama stvarno pročitanim izvorom i stvarnim vremenom pregleda; primer nije spreman za primenu:

```json
"electionNotice": {
  "url": "<actual HTTPS notice URL>",
  "title": "<actual notice title>",
  "electionId": "<election ID, e.g. 2026-presidential>",
  "electionYear": "<election year>",
  "observedAt": "<actual ISO-8601 UTC observation time>",
  "emailStatus": "email-extracted",
  "emails": ["<submission address(es) visibly printed in the notice>"]
}
```

`emails` sadrži samo adrese za slanje zahteva koje su vidljivo ispisane u obaveštenju (nikada odredišta `mailto:` veza; kod pokvarene veze upisati vidljivu adresu i razliku zabeležiti u `_operatorNote`). Za aktuelne izbore `emails` je obavezan tačno kada je `emailStatus` `email-extracted` (inače mora biti prazan ili izostavljen); graditelj proverava ispravnost adresa. Crawler popunjava isto polje iz izdvojenih adresa obaveštenja. Javna oznaka „potvrđena adresa“ uz obaveštenje prikazuje se samo kada objavljeni primalac stanice stoji među `emails`; obaveštenje sa drugom adresom ne potvrđuje postojećeg primaoca, a promena primaoca ide isključivo kroz odobrenje opisano u nastavku. Ovo je samo veza ka objavi: ne menja `electionEmail` niti `_electionContactProvenance`. `emailStatus` opisuje izdvajanje iz teksta, a ne odobrenje primaoca. Održavana veza ima prednost nad automatski pronađenom za istu stanicu; sopstvena veza ima prednost nad vezom već razrešene pokrivajuće misije. Graditelj proverava oblik metapodataka, HTTPS URL i identitet stanice, ali ta provera nije dokaz autoriteta ili sadržaja izvora. Ne menjati godinu ili vreme pregleda bez stvarnog pregleda. Nedostajuća veza ne povlači postojeće odobrenje. Aktuelne veze čitati iz održavanih podataka; [odluke o primaocima](recipient-decisions.md) objašnjavaju izuzetke. Interna arhiva ručno pročitanih objava ostaje moguća buduća dopuna, nije uslov za čuvanje veze.

Pokrenite samo ograničeno inkrementalno otkrivanje, izvoz paketa i proveru spremnosti:

```bash
bun run contacts:run -- --election-id 2026-parliamentary
```

Ovo je bezbedna podrazumevana komanda. Ona:

1. pretražuje samo sledeći ograničeni skup domaćina i stranica (`--max-hosts 5`, `--max-pages 80`, rok 15 s), bez automatskog širenja na potpuni adresar;
2. spaja nov javni dokaz sa trajnim `data/election_candidates.json`, a stanje inkrementalnog rada čuva u `data/election_crawl_state.json`;
3. ispisuje vidljivu listu stanica kojima je potreban pregled i pravi `review-packets.json`;
4. pravi `promotion-dry-run.json` sa `eligibleStationIds`, `held` i `unchangedStationIds`.

Za ovu komandu nisu potrebne AI poverljive vrednosti i ona ne menja `data/overrides.json`. „Nema pronađenog dokaza“ nije isto što i uspešno pokrivena misija: pogledati `discovery-report.json` za neuspehe prenosa, odložene domaćine, budžetska/dubinska ograničenja i nejasne nalaze. Takav delimičan prolaz nije potvrda da je ceo adresar pregledan.

### Obaveštenje je dokaz i kada nije izdvojena adresa

Crawler čuva `notices` u trajnom `data/election_candidates.json`, nezavisno od liste kandidata. Zapis sadrži stanicu, izbor/godinu, naslov, stvarni URL obaveštenja, `sourceId`, službeni `sourceChain`, datum opažanja, tačan izborni kontekst i izdvojene e-adrese. Odgovarajući tekst i hash-evi ostaju u `sources` i kada nema kandidata. `emailStatus` razlikuje `email-extracted` od `no-email-extracted`; nijedna vrednost nije odobrenje primaoca niti tvrdnja da slika/prilog nema adresu.

`discovery-report.json` sadrži samo obaveštenja opažena u tekućem prolazu, a svaka stanica ima `noticeUrls` iz tog prolaza. Konzolni ispis navodi URL i ishod izdvajanja i upozorava kada je prikupljanje delimično. Ranije opaženo obaveštenje ostaje u trajnom artefaktu posle neuspelog ponovnog pokušaja, sa starim datumom opažanja; ne predstavlja se kao nov uspeh.

Prepoznavanje obaveštenja traži izborni naslov same stranice i kontekst ciljne godine. Kada izbor deli godinu sa drugim izborom, vrsta izbora (npr. „predsednički“) može stajati samo u naslovu, a godina u pasusu roka; druge četvorocifrene brojke (npr. poštanski broj u zajedničkom obaveštenju Kanbere i Sidneja) tada ne poništavaju obaveštenje. Lista vesti sa vezom ka izborima nije sama po sebi izborno obaveštenje. Navigacija, bočni sadržaj i podnožje ne daju adresu obaveštenja. Dugačak članak zadržava kontekst godine i kada je ona daleko iznad uputstva za slanje. Usputne veze ka slikama ne preuzimaju se kao HTML stranice; izričito zadat nepodržani `--notice-url` i dalje prijavljuje neuspeh.

Crawler sleduje veze sa početne strane misije do dubine 2 (dubina 6 u `--mode deep-retry`) samo ako putanja ili tekst veze (ćirilica se pretvara u latinicu) sadrži izbornu ili vesničku reč; veza koja je samo kartica/baner čiji tekst je sam URL čita tekst kartice (npr. baner „Predsednički izbori 2026“ ka stranici najčešćih pitanja u Beču). Veze za promenu jezika/pisma (`hreflang`) ne sleduju se jer vode na istu stranicu. Status `depth-limited` znači da je na granici dubine ostala nepregledana veza sa izbornom putanjom ili tekstom, a ne bilo koja vest.

`bun run build:data` proverava poreklo, hash teksta i vezu ka kanonskoj misiji preko postojećeg validatora izvora, pa dodaje javni `electionNotice` sa URL-om, naslovom, `electionId`, godinom, datumom opažanja, statusom izdvajanja i vidljivim adresama `emails` (izdvojene iz teksta obaveštenja). Objavljuju se samo obaveštenja čiji `electionId` odgovara `CURRENT_ELECTION_ID` (`scripts/election_contact_common.py`); starija obaveštenja iste godine (npr. parlamentarni izbori 2026) ostaju u podacima kao istorija. Održavani `electionNotice` u `data/overrides.json` mora imati `electionId`, a `electionNoticeStatus: "not-published"` mora imati `electionNoticeElectionId`; bez njih izgradnja ne uspeva. Za izbore koji dele godinu sa drugim izborima (`ELECTION_KIND_MARKERS` u `scripts/discover_election_contacts.py`) tekst obaveštenja mora izričito navesti vrstu izbora (npr. predsedničke). Bira najnovije opažanje, uz prednost varijante bez `/lat/` kada su datumi isti. Sopstveno obaveštenje stanice ima prednost; inače stanica sa već razrešenim `coveringStationId` može prikazati obaveštenje pokrivajuće misije. Sirove kandidat-adrese ne prenose se ovim putem u javni izbor primaoca.

Veza je vidljiva pri izboru predstavništva i na stranici statusa adresa. Postojeća oznaka odobrenja ostaje nepromenjena. Promena izbora zahteva usklađivanje aplikacije i izborno vezanih artefakata; staro obaveštenje ne preimenovati u obaveštenje za nove izbore.

Nasleđeni kandidat sa nepotpunim ili nevezanim dokazom nikada ne dobija paket ni autorizaciju: njegova stanica se pojavljuje kao `held` i mora se ciljano ponovo pribaviti javni izvor. Istorijski zapisi bez `sourceId` i stanice bez javnog sajta (`no-site`) ostaju evidentirani, ali ako nisu izričito izabrani ne zaustavljaju ceo prolaz niti se predstavljaju kao pokrivenost.

Po potrebi ograničite prolaz na konkretne stanice ili budžet:

```bash
bun run contacts:run -- --election-id 2026-parliamentary \
  --station st-de-emb-main --station st-de-cons-minhen --max-pages 120
```

`--station` je ponovljiv. Izričito navedena stanica može se ponovo proveriti i kada je ranije potvrđena; rutinski prolaz je ne proverava samo zato što je već potvrđena.

### Prelazak na drugi izbor

`data/election_candidates.json` i `data/election_crawl_state.json` pripadaju tačno jednom izboru; alat odbija da ih koristi za drugi (`crawl state belongs to another election…`). Pri prelasku na novi `--election-id` jednom pokrenuti prolaz sa izričitim `--roll-over`:

```bash
bun run contacts:run -- --election-id 2026-presidential --roll-over --station STATION_ID
```

Pod zaključavanjem tok premešta oba trajna zapisa drugog izbora u `data/election_archive/<raniji electionId>/` (kopija se proverava pre brisanja originala, postojeća arhivska datoteka se nikada ne prepisuje) i počinje sa praznim zapisima za novi izbor; putanje se beleže u `run.json` (`rolledOver`). Zapis koji već pripada izboru se ne dira. Graditelj čita `data/election_candidates.json` samo za `CURRENT_ELECTION_ID`, pa arhiviranje ranijeg izbora ne menja javna obaveštenja; arhiva čuva njegove izvorne snimke. Bez `--roll-over` ništa se ne premešta. Skeniranje (`scan_missing_recipients.py`) ne zahteva prelazak: u svom izolovanom direktorijumu ionako ne kopira zapise drugog izbora.

## Izričito prikupljanje službenog obaveštenja

Kada je poznat javni URL službenog izbornog obaveštenja, operater ga može dodati kao izvor kandidata pomoću ponovljivog para `--notice-url STATION_ID=HTTPS_URL`. Svaki takav par zahteva i odgovarajuću, izričito navedenu `--station`; stanica iz para mora biti u tom istom skupu. URL se normalizuje kao HTTPS, a njegov domaćin mora biti kanonska varijanta domaćina sajta te misije.

`--notice-url` je tačno ciljana akvizicija, a ne početna tačka za novo pretraživanje. Tek pošto je proverena normalna veza MSP → država → misija, tok pribavlja samo navedeno, za tu stanicu vezano obaveštenje. Ne posećuje početnu stranu, roditeljske/odredišne stranice niti potomke tog URL-a. Čuvaju se i zadati URL i konačni URL posle dopuštenih preusmerenja; zapis kandidata nosi `sourceSelection: "operator-notice"` (obično otkriven kandidat nosi `"crawled"`).

Pre bilo kakvog pribavljanja, paket izričitih obaveštenja mora proći ograničenje `--max-hosts`: broj njegovih jedinstvenih domaćina ne sme ga preći. Operater mora navesti dovoljno visok `--max-hosts`, ili skup podeliti u manje prolaze; tok ne sme menjati rutinski pokazivač domaćina niti zaobilaziti ograničenje zbog izričitog URL-a.

Za paket-only prolaz zamenite ID i URL u sledećem šablonu. Koristite godinu/ID izbora iz tekućeg skupa, ne iz starog izveštaja.

```bash
bun run contacts:run -- --election-id ELECTION_ID \
  --station STATION_ID --notice-url 'STATION_ID=HTTPS_NOTICE_URL' --max-hosts 1
```

Isti notice URL trenutno može imati samo jedan station binding po ciljanom prolazu. Za zajedničku objavu više kancelarija koristite odvojene ciljane prolaze ako su potrebni automatski paketi; ručno pročitana objava može dati zasebne održavane veze za svaku kancelariju.

Pronađene veze ka prilozima (`.doc`, `.docx` i slični formati) samo se beleže: ne preuzimaju se automatski i ne proširuju ciljani opseg. Ako je baš navedeno obaveštenje nepodržani medij koji se mora pribaviti, to je stvaran neuspeh, a ne dokaz koji se može premostiti. Izveštaj razdvaja izabrane odložene i neuspele akvizicije od ranije zadržanih kandidata; neuspešan tekući pokušaj ne sme biti prikazan kao uspešan status kandidata.

Ovo je ograničenje automatske akvizicije, ne ocena sadržaja službenog izvora. Crawler ne radi OCR slika i skeniranih PDF-ova. Kada je adresa u slici ili prilogu, otvoriti taj službeni sadržaj dostupnim alatima, vizuelno proveriti adresu i uputstvo i zabeležiti URL i mesto dokaza. Jasan vizuelni dokaz može podržati izričitu odluku operatera; ne prepravljati paket ili AI odgovor da bi izgledalo da ga je tekstualni crawler pročitao.

Ova opcija sama ne potvrđuje namenu adrese: opšti kontakt mora biti povezan sa slanjem izbornog zahteva u službenom obaveštenju. Raniji nalaz bez primaoca ili sa običnim kontaktom nije trajna presuda o toj misiji. Svaki prolaz i dalje čuva nepromenljive artefakte dokaza i snimke izvora u svom `runId` direktorijumu. Paket-only prolaz ne vrši pregled, `--apply` ni promociju i ne menja `data/overrides.json`; za automatsku promociju kandidata i dalje su potrebni redovan primarni pregled, a zatim zaseban, izričit `--apply`. Izričito autorizovana operatorska izmena je zaseban održavani put opisan ispod.

## Ciljani duboki ponovni prolaz

Za konkretne stanice iz aktuelnog izveštaja koje su dostigle ograničenje ili imale neuspeh, zamenite ID-jeve u šablonu:

```bash
bun run contacts:run -- --election-id ELECTION_ID --mode deep-retry \
  --station STATION_ID --max-pages 240
```

`--mode deep-retry` zahteva najmanje jednu izričito navedenu `--station`; ne prihvata neograničen skup stanica. Za svaku tako izabranu stanicu dubina je fiksno 6, a budžet je podrazumevano ograničen na 240 stranica kada se izostavi `--max-pages`; pozivaoci mogu navesti drugačije pozitivno ograničenje broja stranica unutar dopuštenih granica. Opseg se čuva kroz sve naredne faze: ovaj prolaz ne proširuje skup na druge stanice, ne zaobilazi ograničenje stranica i nije automatsko potpuno osvežavanje.

Svako izvršavanje dobija nov `runId` i sopstvene nepromenljive artefakte; ne prepisivati niti ručno menjati ranije artefakte. Ovaj ponovni prolaz samo prikuplja i izvozi dokaz u svom izričitom opsegu: ne daje direktnu autorizaciju i ne pokreće promociju. Pregled i `--apply` ostaju zasebne, izričite odluke prema postupku ispod.

Za bilo koju stanicu, nepodržani medij koji je izričito potreban kao ciljani dokaz ostaje neuspešna akvizicija dok se javni sadržaj iz tog izvora ne može pribaviti; režim dubokog ponavljanja ga ne može premostiti. Veze ka samo otkrivenim prilozima ne preuzimaju se automatski.

## Redovno skeniranje stanica bez izbornog primaoca

`scripts/scan_missing_recipients.py` traži nova izborna obaveštenja i adrese za slanje samo kod misija koje nemaju upotrebljivog izbornog primaoca za `CURRENT_ELECTION_ID` (`electionContactApproval` nije `source-confirmed` ni `operator-approved`). To je izviđanje, a ne pregled: ne odobrava, ne primenjuje i ne menja održavane podatke. Ne poziva `--review`, `--apply` ni `--import-reviews`, ne piše u repozitorijumske `data/` datoteke i prekida se (izlaz različit od nule) ako se `data/overrides.json` ipak promeni.

```bash
python3 scripts/scan_missing_recipients.py --select-only        # samo izbor i plan, bez mreže
python3 scripts/scan_missing_recipients.py --station STATION_ID  # jedna odgovorna misija
python3 scripts/scan_missing_recipients.py --summary out.md --json out.json
```

Izbor prati odgovornu misiju: nerezidentna stanica čija je razrešena pokrivajuća misija upotrebljiva ne smatra se nedostajućom; nerezidentna stanica razrešena na nepotvrđenu misiju skenira se preko te misije, jednom, a zavisne stanice se samo navode. Samostalni konzulati se računaju pojedinačno. Stanice bez HTTPS sajta (`no-site`) ne mogu se skenirati i izlistane su u izveštaju. Redovi sa `_excludeFromPublic` se ne uzimaju u obzir.

Skripta poziva postojeći `run_election_contacts.py` u inkrementalnom režimu sa izričitim `--station` za izabrane misije, `--max-hosts` jednakim broju domaćina u skupu i ograničenim `--max-pages` (podrazumevano 20 stranica po domaćinu, najviše 5 domaćina po pozivu; skup se deli u više poziva). Radi u izolovanom radnom direktorijumu (podrazumevano `tmp/recipient-scan/`, sa podacima i `data/election_runs/<runId>/` unutar njega); trajni `data/election_candidates.json` i `data/election_crawl_state.json` se kopiraju samo ako već pripadaju tekućem izboru i nikada se ne ažuriraju. Zbog toga zaključavanje i `runId` artefakti ne dodiruju repozitorijumske podatke.

Izveštaj (`report/summary.md` i `report/report.json`) po skeniranoj misiji navodi obaveštenja opažena u tom prolazu (URL, naslov, `emailStatus`, izdvojene adrese) i kandidate, a upoređuje ih sa stanjem pre prolaza: održavanim `electionNotice` za tekući izbor i trajnim skladištem istog izbora. Obaveštenje je `new` (nepoznat URL), `changed` (poznat URL, ali drugačiji status ili adrese) ili `known`; kandidat je `new` ili `known`. Neuspesi prenosa, ograničenja budžeta/dubine, nepokušani domaćini i stanice bez sajta navode se kao ograničenja i prolaz tada nije potpun; „ništa nije opaženo“ nije dokaz da obaveštenje ne postoji. Prolaz koji se završi vraća 0 i kada nema nalaza; nenulti izlaz označava stvarnu grešku izvršavanja (zaključan tok, pad faze, izmenjen `overrides.json`).

Nalaz je trag, a ne odobrenje: `email-extracted` ne potvrđuje primaoca, a `no-email-extracted` ne isključuje adresu u slici ili prilogu. Svaki nalaz ide redovnim putem opisanim u ovom dokumentu: ciljani prolaz, jedan primarni pregled i zaseban `--apply`, ili izričita odluka operatera sa strukturisanim poreklom. Nerezidentne zemlje se rešavaju tek posle odobrenja pokrivajuće misije.

`.github/workflows/scan-missing-recipients.yml` pokreće skeniranje na svakih 6 sati (`23 */6 * * *`) i ručno (`workflow_dispatch`), sa dozvolama `contents: read` i `issues: write` i zaštitom od preklapanja. Ne upisuje i ne šalje podatke. Otprema direktorijume prolaza i izveštaj kao artefakte, upisuje sažetak u `$GITHUB_STEP_SUMMARY`, a kada postoje novi nalazi, otvara ili dopunjuje jedno otvoreno pitanje (issue) sa oznakom `recipient-scan`; isti skup nalaza (isti `recipient-scan-fingerprint`) ne dodaje novi komentar. Raspored (`schedule`) GitHub izvršava samo sa podrazumevane grane, pa izmene radnog toka važe tek posle spajanja u nju. CI kopija nema trajno stanje između prolaza, pa nalaz koji još nije uvršten u održavane podatke ostaje „nov“ dok se ne primeni redovnim putem. Posle roka za registraciju (2026-12-05T23:00:00Z, `TARGET_DEADLINE_MS` u `src/lib/deadline.ts`) zakazana pokretanja se uredno preskaču kroz kratak prvi posao (`gate`), dok ručno pokretanje ostaje moguće.

## AI pregled i autorizacija

Kandidat može biti promovisan samo uz **jedan stvaran, dovršen primarni AI pregled** po politici `data/election_reviewers.json`. Prihvaćeni pregled mora vezati kandidata, skup kandidata za stanicu, izvor i tačne javne citate za tri stvari: aktuelni izbor, adresu za prijavu i identitet stanice. Paket i pregled sadrže stvarni identitet/odgovor poziva kada je dostupan; ne upisivati niti prepisivati ime modela koje nije stvarno prijavljeno.

Ovo pravilo važi za automatsku promociju novih kandidata. Postojeći strukturisani operator-approved put ostaje zaseban. Model treba da tumači celo obaveštenje: izborni naslov i uputstvo za slanje zahteva zajedno mogu potvrditi namenu običnog konzularnog sandučeta. Za spoljašnji harness koristiti ista pravila procene iz [AGENTS.md](../AGENTS.md) i sistemskog prompta u `request_review` u `scripts/review_election_candidates.py`; sam izvezeni paket ne sadrži taj prompt. Ne zahtevati novu izjavu o svakoj pokrivenoj državi u izbornom obaveštenju ako službena veza MSP već utvrđuje nadležnost. Ako ta veza nedostaje u AI paketu, prijaviti nedostajući dokaz u paketu, a ne proglasiti državu nepokrivenom.

`asOf` u paketu i pregledu je informativni UTC kontekst procene; nije izvorna tvrdnja niti oslabljuje vezu dokaza. Neizmenljiva veza je hash-vezana za kandidata, skup kandidata stanice, kanonski identitet, URL izvora i hash punog vidljivog teksta izvora. Promocija proverava svežinu izvora prema politici i odbija prihvaćeni pregled kada izvor podržava rok čiji je `validUntil` već prošao.

Za poziv podešene krajnje tačke koristite eksplicitno `--review`; poverljive vrednosti ostaju u lokalnom tajnom okruženju, nikada u repozitorijumu ili artefaktima:

```bash
ELECTION_AI_BASE_URL=https://example.invalid/v1 \
ELECTION_AI_API_KEY=... ELECTION_AI_MODEL=... \
  bun run contacts:run -- --election-id 2026-parliamentary --review
```

Ako se koristi odvojeni AI/harness, najpre pokrenite podrazumevanu komandu i uzmite `review-packets.json` iz ispisanog direktorijuma prolaza. Harness mora pozvati stvarni model prema formalnoj šemi odgovora iz paketa; zatim se dobijeni artefakt uvozi samo uz izričitu lokalnu potvrdu njegovog porekla:

```bash
bun run contacts:run -- --election-id 2026-parliamentary \
  --import-reviews /bezbedna/putanja/stvarni-harness-reviews.json --attest-import
```

`--attest-import` je namerna tvrdnja operatera da su pregledi prikupljeni iz stvarnih harness poziva. Nije zamena za poziv, nije način za ručno izmišljanje odobrenja i bez njega se uvoz odbija. Uvezena/pozvana evidencija se spaja sa trajnim `data/election_ai_reviews.json`; odbijeni i raniji suprotni pregledi ostaju u tragu.

Arhitekta se ne poziva rutinski. Potreban je samo kada je kandidat `needs_review`, kada postoje konkurentne adrese, promena postojeće adrese za isti izbor ili suprotan primarni nalaz. Tada arhitekta razrešava sve ranije suprotne preglede u istom vezanom skupu dokaza; ne koristi se za nedostatak izvora, nejasan opšti kontakt ili za ubrzavanje prolaza. Istorijski ljudski ledger ostaje arhivski dokaz i ne autorizuje novog kandidata.

## Promocija je posebna, eksplicitna odluka

AI pregled i primena su odvojene radnje. Najpre završite stvarni pregled ili uvezite stvarno prikupljeni, potvrđeni harness artefakt bez `--apply`. Tek zatim, u zasebnom izričitom prolazu, pokrenite primenu:

```bash
bun run contacts:run -- --election-id 2026-parliamentary --apply
```

Pre pisanja, tok uvek pravi novi dry-run. Sa `--apply` bira **samo** `eligibleStationIds` iz tog dry-runa i šalje ih promociji kao eksplicitne stanice. Zadržane stanice (`held`) ostaju nepromenjene, a ako bilo koja izabrana grupa više nije validna promocija se prekida bez delimičnog upisa. `--apply` bez ranije stvarnog pregleda ili potvrđenog `--import-reviews` se odbija. Tok nikada ne izmišlja pregled, ne premošćava neuspelu raniju fazu i ne menja override pri samom izvozu paketa.

Trajni override čuva postojeće, nevezane ključeve. Svaki korisnički autorizovan primalac ima strukturisano poreklo `_electionContactProvenance` sa `schemaVersion: 2`, `authorization: {"type":"operator"}`, `electionId` i godinom izbora, bez izmišljenih AI polja. Njegov javni status je `electionContactApproval: "operator-approved"`: upotrebljiv je izborni primalac i računa se u pokrivenost. Uži boolean `isElectionContactConfirmed` ostaje false i ne sme se tumačiti kao `unconfirmed`. Automatska promocija zadržava svaku zamenu operatorove autorizacije dok arhitekta izričito ne prihvati tu zamenu; to nije zahtev za dodatno AI odobrenje izričite operatorove izmene održavanih podataka. Staro ljudsko odobrenje i postojeća potvrda ostaju arhivirani; novi izvor dobija AI autorizaciju i njen javni dokaz. Eksplicitna deaktivacija ostaje poseban postupak promocionog alata i inkrementalno otkrivanje je ne poništava. Za povlačenje ili snižavanje objavljene pokrivenosti važi obavezno pravilo iz AGENTS.md.

Ako MSP adresar svrsta ustanovu koja nije diplomatska ili konzularna misija u odeljak ambasade, sačuvati sirovi scrape i dodati dokumentovani `_excludeFromPublic: true` override njenom stabilnom ID-ju. Builder proverava da ID zaista postoji, pa zatim uklanja taj red pre razrešavanja pokrivanja. Ovo je uska korekcija klasifikacije izvora, ne način za skrivanje nerešene misije. Trenutni primer su `st-fr-emb-main-info` i `st-nonres-mc-info`, izvedeni iz Srpskog kulturnog centra u Parizu (`info@ccserbie.com`); pravi Paris/Monako zapisi ostaju u skupu.

## Nerezidentne stanice i službeno pokrivanje MSP

Pre novog odobrenja nerezidentnog primaoca mora biti odobren izborni primalac pokrivajuće misije. Sama nadležnost iz adresara MSP, postojeća opšta e-adresa ili oznaka `ministry-coverage` ne potvrđuju izborni kontakt. Najpre evidentirati odobrenje matične misije, zatim njen odobreni primalac i dostupno izborno obaveštenje preneti na pokrivene zemlje. Ovo važi i za eksplicitne veze i override-e: odvojeno čuvanje polja ne dozvoljava nezavisno odobrenje zemlje uz nepotvrđenu matičnu misiju. Builder posle razrešavanja primalaca, pre upisa generisanih datoteka, odbija novu nedoslednost sa nepotvrđenom matičnom misijom. Nepromenjena istorijska nedoslednost iz prethodnog lokalnog kanonskog skupa daje upozorenje i ostaje sačuvana do odluke o ispravci; lokalni skup nije dokaz izvora ni produkcioni baseline. Pre objavljivanja pregledati matičnu misiju i sve zavisne zapise zajedno. Ranije objavljene nedoslednosti prijaviti sa tačnim ID-jevima i ispraviti prema pravilu očuvanja pokrivenosti iz AGENTS.md.

Prikupljanje organizovati po odgovornoj misiji: jednom pročitati obaveštenje ambasade, potvrditi primaoca, zatim obuhvatiti sve utvrđene nerezidentne zemlje. Svakoj zemlji nije potrebno zasebno izborno obaveštenje. Konzulate obrađivati kao zasebne primaoce čak i kada dele zemlju ili sajt; zajednička adresa mora proizlaziti iz uputstva. Posebna kancelarija može imati svoj primalac u zajedničkom obaveštenju, kao Malta u objavi Rima. Crawler već deli preuzimanje iste stranice preko keša, uz zasebne lance izvora po zemlji; to nije automatsko odobrenje niti pravilo da svi primaoci na sajtu imaju istu adresu. Videti [pravila za misije i izuzetke](recipient-decisions.md#covering-missions-and-separate-offices).

Službene činjenice da jedna misija pokriva nerezidentnu stanicu vode se isključivo u `data/official_coverage_relationships.json`. Datoteka ima `schemaVersion: 1`; svaka veza sadrži `coveredStationId`, `coveringStationId`, konačni `electionEmail`, `approval` i poreklo `{"kind":"ministry-coverage"}`. `approval` koristi iste tri javne vrednosti; `unconfirmed` čuva nadležnost i opšti kontakt bez odobrenja za izbore, kao kod Gruzije/Jerevana prema održavanoj odluci. To su odnosi koje je objavilo MSP, a ne lokalni ili lični override-i.

Pre izgradnje javnih podataka proverava se da je svaki `coveredStationId` jedinstven, da oba ID-ja postoje, da je `coveringStationId` rezidentna misija, da je `electionEmail` važeća e-adresa, da je `approval` poznata vrednost i da `coveredStationId` nije jednak `coveringStationId`. Neispravna ili dvosmislena službena veza prekida izgradnju; ne popravlja se nagađanjem.

Za nerezidentnu stanicu redosled razrešavanja je strogo sledeći:

1. izričiti `electionEmail` override na samoj nerezidentnoj stanici;
2. službena veza iz `official_coverage_relationships.json`;
3. tačno automatsko podudaranje domaćina i osnovne e-adrese;
4. inače nerešen sirovi zapis.

Službena veza projektuje javni identitet pokrivajuće misije — naziv, sajt i adresu — postavlja javni `coveringStationId`, a kao izborni primalac koristi `electionEmail`, `approval` i poreklo iz te veze. Izvorna e-adresa nerezidentnog zapisa ostaje sačuvana u `coverageSourceEmail` samo radi revizijskog porekla. Override-i pokrivajuće rezidentne misije primenjuju se pre te projekcije. Izričiti `electionEmail` override ili njegovo poreklo na nerezidentnoj stanici i dalje imaju prednost nad službenom vezom.

Službena veza čuva sopstvenu adresu i odobrenje; kasnija promena rezidentnog primaoca ne menja ih automatski. Pri promeni pokrivajuće misije pregledati sve zavisne države, uključujući ove veze i njihove sopstvene override-e. Poreklo `ministry-coverage` označava vrstu održavanog zapisa; za novu vezu sačuvati stvarni službeni URL/dokaz u opisu izmene ili handoff-u.

Podudaranje samo po domaćinu nikada nije pokrivanje. Automatsko razrešavanje je dopušteno samo kada se istovremeno tačno podudaraju kanonski domaćin i osnovna e-adresa; sličan domaćin, ista domena ili samo podudarna e-adresa ostavljaju zapis nerešenim. Službena veza je pravilo izbora i prikaza odobrenog primaoca, a ne automatski dokaz da je kontakt izborni.

Ručno polje `_coverageStationId` više nije dopušteno ni u jednom override-u. Izgradnja odbija svaki njegov budući unos; službenu vezu dodati ili ispraviti u `official_coverage_relationships.json` uz navedeno poreklo MSP, nikada u override-u.

## Izgradnja podataka i zasebno objavljivanje

Posle uspešnog `--apply` ili autorizovane izmene održavanih podataka, u radnoj kopiji ponovo izgradite podatke koje koristi frontend:

```bash
bun run build:data
```

Pre `bun run build` / Firebase objavljivanja obavezno izvršiti semantičko poređenje sa poslednjim stvarno objavljenim skupom prema [AGENTS.md](../AGENTS.md): adresa i nivo odobrenja po stabilnom ID-ju, uklonjene stanice, sve nerezidentne stanice i ukupan broj upotrebljivih primalaca. Uspešan build/test nije dokaz ovog poređenja; lokalni `master` nije sam po sebi potvrđen produkcioni baseline. Ako baseline nedostaje, završiti lokalni rad ali ne objavljivati.

Zatim proverite i sastavite lokalno izdanje:

```bash
bun run check
bun test
bun run build
```

Ovi koraci pripremaju i proveravaju lokalnu radnu kopiju; ne objavljuju ništa. Produkciono objavljivanje je zasebna, izričita odluka operatera prema važećoj OPERATOR politici, nakon pregleda promena i rezultata ovih koraka. Uspešan `--apply` ili `build:data` ne znači da je izmena već postavljena.

## Potpuni ciklus je odvojen

Potpuno osvežavanje je namerna, odvojena operacija; nikada nije automatski povratak iz inkrementalnog rada:

```bash
bun run contacts:full -- --election-id 2026-parliamentary
```

Ona koristi `--mode full --max-pages 3000 --max-hosts 0` i zato pravi nov `runId` i nov skup artefakata. Pregledati njegove pokazatelje pokrivenosti pre nego što se radi pregled ili promocija. Ne tumačiti raniji inkrementalni izveštaj kao dokaz potpunog ciklusa niti mešati njihove pakete i izveštaje.

## Dnevna provera odobrenih primalaca

`scripts/verify_election_recipients.py` svakog dana proverava da li je objavljeni primalac još na zvaničnom obaveštenju misije. Obuhvata svaku stanicu sa upotrebljivim izbornim primaocem (`source-confirmed` ili `operator-approved`) iz generisanog `data/missions_canonical.json`. Samo čita: ne menja `data/*.json`, `data/overrides.json`, odobrenja niti `src/data/missions.ts`, i nikada ne povlači niti snižava primaoca. Neuspešno preuzimanje, nedostajući tekst ili slika/prilog nisu dokaz da je primalac neispravan.

```bash
python3 scripts/verify_election_recipients.py --mx \
  --json tmp/recipients.json --summary tmp/recipients.md
python3 scripts/verify_election_recipients.py --station STATION_ID --limit 3
```

Svaki jedinstveni URL obaveštenja preuzima se najviše jednom (bez ponavljanja), uz razmak od najmanje 2 s između zahteva ka istom domaćinu (svi `mfa.gov.rs` poddomeni dele isti razmak) i nasumičan dodatak do 1 s, rok 20 s i isti `User-Agent` kao crawler. Nerezidentne stanice sa istim primaocem i istim obaveštenjem kao pokrivajuća misija ne preuzimaju se posebno: prijavljuju se pod matičnom misijom uz broj zavisnih stanica. Nezavisni konzulati i posebne kancelarije (npr. Malta u objavi Rima) proveravaju se pojedinačno, a deljeno obaveštenje se i tada preuzima jednom. `--station` (ponovljiv; zavisna stanica bira svoju matičnu grupu) i `--limit` služe za probne prolaze. `--mx` dodatno traži MX zapis domena primaoca (samo stdlib; informativno).

Ishodi po primaocu:

| Ishod | Značenje |
| --- | --- |
| `present` | Adresa se vidljivo nalazi u tekstu obaveštenja (bez obzira na veličinu slova). `mailto:` odredišta se proveravaju odvojeno: razlika između prikazane adrese i odredišta veze (`mailto-mismatch`) ili adresa samo u vezi (`mailto-only`) beleži se kao nesklad, a ne kao neuspeh. Nevidljivi znakovi (nulte širine, meki spojnik, oznake smera), HTML entiteti, `<wbr>`, umetnuti inline elementi i Cloudflare zaštita adrese ne sprečavaju poklapanje. Adresa napisana kao `ime [at] domen [dot] rs` važi uz nesklad `obfuscated-address`; slova koja samo liče na latinična (npr. ćirilično `о`) nikada se ne poklapaju, već se prijavljuju (`lookalike-address`, a kod nedostajuće adrese polje `lookalikeAddresses`). |
| `missing-from-notice` | Obaveštenje je ranije imalo `email-extracted` sa ovim primaocem u `emails`, a novoizdvojeni tekst ga više ne sadrži. To je pravi signal promene; izveštaj navodi i nove adrese u obaveštenju. |
| `text-unverifiable` | Sačuvano obaveštenje je `no-email-extracted` ili primalac nikada nije bio među izdvojenim adresama (slika/prilog), ili je obaveštenje slika/dokument (npr. `image/*`, Word) bez čitljivog teksta, ili strana nema dovoljno teksta; proverena je samo dostupnost. |
| `fetch-failed` | HTTP greška, istek roka, neuspelo izdvajanje teksta, odgovor koji liči na izazov protiv botova/zabranu pristupa ili X strana bez teksta objave. Ograničenje alata, ne poništenje primaoca; sam po sebi ne daje grešku zadatka. |
| `notice-gone` | HTTP 404/410, preusmeravanje na početnu stranu ili strana koja više ne pominje izbore, a primalac je ranije bio izdvojen. Upozorenje za ljudski pregled. |
| `no-notice-url` | Odobren primalac nema aktuelnu vezu ka obaveštenju (npr. odobren za raniji izbor); samo se prijavljuje. |
| `prior-election-notice` | `electionId` obaveštenja nije `CURRENT_ELECTION_ID`; proverava se samo dostupnost, bez ocene primaoca. |

Izlazni kod: `0` bez odstupanja, `2` kada postoji `missing-from-notice` ili `notice-gone` ili kada je prolaz „degradiran“ (najmanje 5 pokušanih obaveštenja, a više od polovine je `fetch-failed`: blokiran izvršilac ili ispad; izveštaj tada ima `degraded: true`), `1` za neispravan ulaz ili argumente. Markdown sažetak i JSON sadrže brojeve po ishodu i tabelu svega što nije `present`.

Tok `.github/workflows/verify-recipients.yml` pokreće proveru jednom dnevno (`schedule`) i ručno (`workflow_dispatch`), šalje izveštaje kao artefakt i u `GITHUB_STEP_SUMMARY`. Kada postoji odstupanje, otvara jedan GitHub issue sa oznakom `recipient-verification` ili dodaje komentar na već otvoren, a ako otvoreni issue već sadrži isti otisak odstupanja (`driftFingerprint` u JSON-u), ne dodaje ponovni komentar; o ishodu odlučuje operater, a izmena ide kroz uobičajeni održavani put. Tok ima samo `contents: read` i `issues: write` i nikada ne commit-uje niti push-uje. GitHub zakazani tokovi rade samo sa podrazumevane grane, pa promena rasporeda ili skripte važi tek kada je spojena na nju. Posle roka za registraciju (2026-12-05T23:00:00Z, `TARGET_DEADLINE_MS` u `src/lib/deadline.ts`) zakazana pokretanja se uredno preskaču kroz kratak prvi posao (`gate`), dok ručno pokretanje ostaje moguće.

## Artefakti, greške i čuvanje

Direktorijum jednog prolaza sadrži najmanje `candidates.json`, `discovery-report.json`, `review-packets.json` kada nema endpointa, `reviews.json` kada je pregled izvršen/uvezen, `promotion-dry-run.json` i `run.json`. `run.json` beleži izabrani režim, granice, faze, rezultat i putanje artefakata. Kandidati i pregledi se čuvaju u trajnim skladištima navedenim gore, dok se pojedinačni artefakti prolaza ne prepisuju.

Ako u izričito izabranom skupu nema stanica koje čekaju pregled, tok čuva izveštaj sa praznom listom spremnosti i `run.json`, pa preskače pregled i promociju. Tada nema novog paketa ni AI odluke; nerešene stanice izvan tog skupa ostaju u trajnoj evidenciji za naredni prolaz.

Ako otkrivanje, pregled, uvoz ili promocija vrati grešku, tok se zaustavlja i kasnije faze se ne izvršavaju. Pročitati `run.json` i odgovarajući izveštaj, ukloniti uzrok i pokrenuti nov prolaz; ne popravljati paket, kandidat ili AI odgovor ručno. Sačuvati samo javni institucionalni dokaz i ne unositi tajne u JSON ili zapis izvršavanja.

## Trenutna ograničenja automatskog pregleda

- Paketi vezuju izvore kandidata, ali ne uvoze automatski tekst nadležnosti iz `official_coverage_relationships.json`. Provera citata za teritoriju traži ime pokrivene zemlje. Ako paket nema odgovarajući izvor, koristiti održavani odnos i odobrenje matične misije; ne izmišljati citat niti ponavljati crawl istog obaveštenja očekujući sva imena zemalja.
- Validator traži tačan citat sa godinom i citat sa adresom i kontekstom prijave. Duži stvarni odlomak može zadovoljiti uslov; slika ili razdvojeni sadržaj mogu zahtevati ciljano pribavljanje. Ne slabiti proveru bez konkretnog primera kvara.
- Politika svežine za novu automatsku promociju je u `data/election_reviewers.json`. Ona ne ističe već objavljena odobrenja. Izvezeni paket nema sistemski prompt; spoljni harness mora pratiti isti `request_review` prompt i AGENTS.md.

Za ponovljivu proveru stvarnih izvora koristiti [postupak testiranja](testing.md#crawler-and-ai-review). Za objavljivanje i domene koristiti [postupak objavljivanja](deployment.md).
