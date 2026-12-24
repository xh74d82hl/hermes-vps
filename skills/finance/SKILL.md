---
name: finance
description: "Estratti conto PDF: importali, riconciliali col saldo e aggiorna la dashboard. Usa quando arriva un PDF di estratto conto o l'utente dice 'estratto', 'spese', 'quanto ho speso', 'importa il conto'."
version: 1.0.0
author: Hermes VPS setup
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [Finance, Statements, PDF, Budget, Revolut]
    related_skills: [pdf]
---

# Finance

**Prima di ogni cosa leggi `~/.hermes/finance/preferences.md`** (se esiste): sono le
regole dell'utente su questo dominio. Non stanno nella memoria globale di Hermes di
proposito, cosi non entrano nelle conversazioni che non riguardano le spese.

One command does everything; **do not parse the PDF yourself and do not trust any
number you did not get from it**:

```bash
finance-ledger ingest <path-al-pdf>
```

It reads the statement, takes each amount from the running **saldo** chain (not from
a guess about columns), checks every row and every product total against the
statement's own summary, stores the transactions in `~/.hermes/finance/finance.db`,
and rewrites `~/.hermes/finance/dashboard.html`.

## When a PDF arrives in chat

Telegram saves attachments under `~/.hermes/cache/documents/` and gives you the
path. Run:

```bash
finance-ledger ingest "<the path you were given>"
```

Then reply with **at most three short lines**, built only from the JSON it prints.
No tables, no category list, no emoji: the dashboard carries the detail.

- `status: imported` → period, rows, whether it is `partial`, whether it is
  `reconciled`, and the `spend` figure. If `partial` is true, say plainly that the
  month is incomplete (e.g. "1–27 ottobre: mancano gli ultimi giorni").
- `problems` not empty → say the statement **does not add up**, quote the first
  problem, and that the totals are not to be trusted. Do not smooth it over.
- `notes` → mention only if the user asks why a number differs from the app
  (they are gross/net presentation differences that leave the balance correct).
- `status: already-imported` → you have seen this file before; give its period,
  do not re-import.
- `status: unrecognised` → say the PDF does not look like a statement and that
  nothing was saved.

**Da quando esiste il sync bancario, le fonti sono due e non dicono la stessa cosa.**

| Fonte | Cos'è | Contiene |
|---|---|---|
| estratto PDF | una **fotografia** a una data, con saldo di chiusura | i movimenti contabilizzati fino a quel giorno |
| feed Open Banking | il **flusso**, ogni sabato | anche righe arrivate dopo, trasferimenti interni con nomi inglesi (`To EUR`, `From Conto potenziato`). Le verifiche carta a 0 € non vengono salvate |

Quindi i totali di un periodo **possono legittimamente differire** dall'estratto: l'estratto non
può conoscere ciò che è arrivato dopo. Non è un errore e non va "aggiustato" a mano.

Il flag che conta è nel database, tabella `period`: `reconciled` 1 o 0 per mese, con la
base usata (`saldo`) e la data del controllo. `finance-ledger periods` lo mostra.
Vale 1 solo se le righe di ogni estratto del mese tornano e almeno un saldo dato dalla banca è
stato confrontato. Altrimenti è 0 e la nota dice perché: una differenza con la cifra esatta,
oppure "non verificabile". `reconcile` lo riscrive ogni volta, quindi un 1 può tornare 0.

Il giudice non è la somma delle uscite, è la **catena dei saldi**: chiusura dell'estratto +
movimenti successivi. Se quella quadra col saldo del conto, il periodo è sano.

Per riconciliare le due fonti:

```bash
finance-ledger reconcile
```

Le copie sono già abbinate e fuori dai totali: una riga della banca per una dell'estratto,
stesso id oppure stesso prodotto, stesso importo e data entro 2 giorni. Due acquisti uguali
restano due. Per ogni estratto `reconcile` restituisce in `unmatched` le righe che ha solo la
banca, e il saldo che risulterebbe dalla catena. **Non c'è nulla da abbinare a mano**, e
`likely_duplicates` è sempre vuoto.

Righe in `unmatched` (movimenti interni, cose nuove) sono normali solo se `finance-ledger check`
non segnala una differenza: se la segnala, riportala con la cifra. Solo quando la differenza è
proprio l'importo di una di quelle righe, e l'utente conferma che è lo stesso movimento di una
riga dell'estratto con un'altra data:

```bash
finance-ledger reconcile-link "<id banca>" "<id estratto>"
```

La riga della banca sparisce dai totali. Se il comando rifiuta perché la riga dell'estratto è già
abbinata a un'altra, sono due movimenti diversi: non insistere.

**Due controlli, due risposte diverse.** Non sono la stessa cosa e vanno detti separatamente:

| Livello | Domanda | Campo nel JSON |
|---|---|---|
| estratto | il PDF, da solo, quadra? catena dei saldi e totali per prodotto contro il riepilogo | `reconciled` + `problems` |
| archivio | dopo il caricamento, le righe nel database per quel periodo corrispondono ai totali dell'estratto? | `archive.ok` + `archive.problems` |

Un estratto può quadrare e l'archivio no: righe duplicate, una riga persa, oppure due estratti
che coprono gli stessi giorni. In quel caso dillo con la differenza esatta e non nasconderlo;
`finance-ledger check` mostra i due livelli per ogni estratto e le note (le differenze
lordo/netto sugli interessi sono normali, non sono errori).

**"Non verificabile" non vuol dire "quadra" e non vuol dire "sbagliato"**: manca il termine di
confronto. Riportalo con queste parole, mai come saldo verificato:

- sull'archivio intero: il file è stato importato prima che il riepilogo venisse salvato. Se il
  PDF esiste ancora, `finance-ledger backfill <pdf>` lo recupera;
- su un prodotto, nelle note (`deposito: non verificabile, ...`): la banca non dà quel saldo,
  oppure è più vecchio degli ultimi movimenti.

Il **deposito** non ha un feed: la dashboard mostra la chiusura dell'ultimo estratto con "fermo
al <data>". Riportalo con quella data, mai come saldo di oggi. Il conto che la banca chiama
`SVGS` è il Pocket. `finance-ledger remap-savings` è una riparazione una tantum che lancia il
proprietario dopo una copia del database: se `bank-sync` la chiede, dillo e fermati.

After a successful import attach **two** files, each on its own line:

```
MEDIA:~/.hermes/finance/dashboard.html
MEDIA:~/.hermes/finance/dashboard-<YYYY-MM>.html
```

The first is everything, the second is the month you just imported. If the user asks for a
specific month: `finance-ledger report --month 2026-10` writes only
`~/.hermes/finance/dashboard-2026-10.html` (the complete `dashboard.html` stays as it is);
attach that file. The path is in the `dashboard` field of the JSON.

## Guardare i dati quando servono

The dashboard is a file, not a service: attach `~/.hermes/finance/dashboard.html` in chat.
Never put that folder on a port: it also holds `finance.db`.

## What the numbers mean

| Bucket | Meaning |
|---|---|
| `purchase` | actual spending, the only bucket split by category |
| `transfer` | money sent to people/accounts (excluded from spending) |
| `internal` | pocket/deposit moves inside Revolut (excluded, can be huge) |
| `income` | salary and money in |
| `refund` | reversals and refunds |

A month with a very large "out" is normal: most of it is pocket round-trips. Never report
the gross movement as spending.

## Rassegna degli abbonamenti

Quando l'utente chiede perché gli abbonamenti di un mese sono alti, non usare il solo totale ricorrente o l'anomalia di categoria come dettaglio:

1. Esegui `finance-ledger insights` e `finance-ledger subscriptions`. Il primo segnala scostamenti rispetto alla media; il secondo rileva pattern ricorrenti su più periodi. Nessuno dei due, da solo, è il totale documentato del mese.
2. Esegui `finance-ledger report --month YYYY-MM` e leggi la dashboard mensile che scrive, `~/.hermes/finance/dashboard-<YYYY-MM>.html`: riporta il totale `Abbonamenti`, gli esercenti e i movimenti disponibili, e verifica se il mese o l'archivio è parziale.
3. Se gli importi o le righe non coincidono, usa `finance-ledger query` per controllare i movimenti del mese in `fact_feed`, `fact_stmt` e nella vista `txn`, filtrando acquisti e categoria; confronta date, importi, ID e esercenti senza sommare le tabelle alla cieca, perché feed bancario ed estratto possono sovrapporsi o coprire finestre diverse. Un ID identico in feed ed estratto indica lo stesso movimento anche se le date cadono in mesi diversi: riconcilialo prima di contarlo. Se il dettaglio visibile non raggiunge il totale di categoria, non inventare le righe mancanti: dichiara lo scarto e le fonti coinvolte.
4. Verifica i totali con aritmetica decimale e separa: abbonamenti identificati, addebiti ricorrenti probabili, spese con merchant non identificato e addebiti ripetuti da controllare. Un rilevatore può includere biglietti/trasporti ricorrenti e non includere servizi addebitati una sola volta nel periodo.
5. Per spiegare il rialzo, evidenzia i movimenti più grandi e gli addebiti ripetuti con date/importi; chiamali duplicati solo quando ID o altri dati forti lo confermano. La descrizione del merchant (per esempio `PayPal *Netflix`) identifica l'etichetta del pagamento, non prova che l'addebito appartenga all'account del servizio dell'utente: se mostra la cronologia fatture o pagamenti del servizio, confronta data, importo e metodo di pagamento e segnala ogni discrepanza come non verificata, senza attribuirla con certezza. Non definire un merchant come abbonamento senza evidenza.

## Merchants: search, reason, classify — but never inside the import turn

**The import turn must stay short.** Answer the import in three lines and stop. Then
hand the classification to a one-shot job, which runs in a fresh session and cannot
hold the chat hostage:

```bash
hermes cron create "in 2m" "Classifica gli esercenti pendenti con finance-ledger enrich \
e classify-batch, seguendo la skill finance. Chiedi solo cio che le evidenze non \
coprono, poi finance-ledger report." \
  --name finance-classify --skill finance --deliver telegram --repeat 1
```

Inside the job, work in **one payload, one decision**: `finance-ledger enrich --limit 15`
runs the searches and returns 15 pending merchants, each with its evidence, so a single
model call can classify them all. It goes through the whole queue: first the ones never
searched, by spend, then those whose search is the oldest, skipping those asked in the last
30 days. A search that failed is tried again at the next run:

```bash
finance-ledger enrich --limit 15
echo '[{"key":"...","category":"Svago","confidence":0.9,"source":"esempio.it"}]' \
  | finance-ledger classify-batch
```

Do not loop `search` per merchant: that is one model call each and it turns an import
into minutes of waiting.

Why: each merchant costs one model call plus one search, so classifying 25 of them
inside the chat turn means minutes of "still working" and a context that grows past
40k tokens. In a job it happens in parallel with your life, and its transcript is
thrown away afterwards.

Classify inline only when `pending` returns three merchants or fewer.

In the classification job, or inline for three merchants or fewer: you have a search
command, so there is no excuse to leave a name you could have looked up:

```bash
finance-ledger search "<nome esercente>" --limit 3   # Tavily, no browser
```

It returns title, url and snippet. Two searches are almost always enough: the name
alone, then the name plus the city.

Then:

1. **Reason from the evidence**, not from a code alone. A site that sells concert and
   club tickets is Svago; a power bank rental does not fit any category cleanly, so
   leave it unclassified.
2. **Use the exact `key` printed by `pending`** when classifying. Never build the key
   yourself, or the classification lands on nothing:
   ```bash
   finance-ledger classify --key "<key from pending>" --name "Nome leggibile" \
     --category "Svago" --source "esempio.it" --confidence 0.9 --by agent
   ```
3. **Companies with a legal form**: prefer the ATECO code when one is found, because
   it is objective:
   ```bash
   finance-ledger ateco --name "Trattoria Da Mario Srl Milano"   # -> 56.11.12 -> Bar e ristoranti
   finance-ledger classify --key "..." --ateco 56.11.12 --source "<url>"
   ```
   If the code contradicts the evidence (a real estate code for a coffee-sized charge), do
   not use it: it is a different company with the same name.
4. **Spesa means supermarkets and food shops.** A generic shop is Shopping.
5. **Processors are not shops.** `Paypal *paga in 3 rate`, Klarna, Scalapay, Soisy are
   payment methods, not merchants: they go to **Pagamenti a rate**, which keeps them
   visible as money spent without pretending you shopped at PayPal.
6. **A name is not proof.** "Bar X" does not mean it is a bar: many Italian bars are
   also tabaccherie, and a tabaccheria that sells coffee stays a tabaccheria.
   - name with `tabaccheria`, `tabacchi`, `tobacco`, `smoking`, `sigarette` ->
     **Smoking**, and this wins over the bar rule.
   - ATECO `47.26` (tobacco retail) -> **Smoking**; `56.3` (bars) -> Bar e ristoranti.
     When both fit, the code decides.
   - no code and no evidence: leave it unclassified instead of calling it a bar.
7. **Ask the user only when the evidence is absent or contradictory**, five at most,
   with movements and total: first those with a `searched_at` in `pending`, which a search
   has already failed to explain. Mark them asked with `finance-ledger mark-asked <key>`
   (one or more keys, as printed by `pending`). Personal names behind card processors,
   generic terminals: those are theirs to answer.
8. Never invent. `Da classificare` is an honest state; a wrong category poisons every
   following month.

## Manutenzione

| Comando | Quando |
|---|---|
| `finance-ledger review` | esercenti classificati ma mai confermati (fiducia < 0.9), con importi. È il debito di precisione da smaltire |
| `finance-ledger audit --sample 20` | campione casuale di acquisti classificati, da controllare a occhio. Correggi con `classify`, poi dichiara quante erano sbagliate |
| `finance-ledger repair` | righe con bucket e categoria incoerenti, e prelievi contanti da mostrare come `Contanti` |
| `finance-ledger check` | i due livelli di riconciliazione, estratto e archivio |

Categorie valide: Spesa, Bar e ristoranti, Trasporti, Casa e bollette,
Salute, Shopping, Abbigliamento, Casa e arredamento, Elettronica, Abbonamenti, Viaggi,
Svago, Aperitivi e serate, Smoking, Pagamenti a rate, Contanti, Regali,
Tasse e burocrazia, Investimenti, Entrate, Rimborsi, Trasferimenti.

`Spesa` resta solo supermercati e alimentari. Un negozio di vestiti è `Abbigliamento`,
il bricolage è `Casa e arredamento`, l'elettronica è `Elettronica`. Il contante
prelevato è `Contanti`: è denaro uscito, ma non è un negozio.

## Quando l'utente dice qualcosa di durevole

Due destinazioni diverse, e vanno scelte bene:

| Cosa dice | Dove finisce | Comando |
|---|---|---|
| "quella è una ferramenta", "quel sito vende biglietti" | fatto su un esercente, vale per sempre | `finance-ledger classify ...` |
| "la Spesa solo per i supermercati", "non mostrarmi i pocket" | regola di questo dominio | aggiungi una riga a `~/.hermes/finance/preferences.md` |
| "rispondi sempre in italiano", "niente emoji" | preferenza trasversale | tool `memory` |

Regola: **una correzione su un esercente non è una preferenza**, e viceversa. E una
regola sulle spese non va nella memoria globale: la memoria entra nel prompt di ogni
conversazione, quindi la pagherebbero anche le chat che non c'entrano.

Dopo aver salvato, conferma in una riga ("annotato: Spesa solo per i supermercati") e
continua: `preferences.md` viene letto all'inizio di ogni turno, quindi vale subito.

Se una preferenza contraddice una regola di questa skill, la preferenza vince: aggiorna
il comportamento e dillo all'utente.

## Other commands

```bash
finance-ledger report              # rebuild the dashboard without importing
finance-ledger report --month YYYY-MM   # only dashboard-YYYY-MM.html
finance-ledger list                # statements imported, with reconcile status
finance-ledger pending             # merchants to identify
```
