---
name: voice-brief
description: "Riscrive il brief del mattino per l'ascolto e lo manda come nota vocale. Usa quando il brief scritto è già stato consegnato e serve la versione da sentire."
version: 1.1.0
author: Hermes VPS setup
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [Voice, Brief, Telegram, TTS]
---

# Voice brief

Il brief scritto è già arrivato in chat. Questo compito produce **un'altra cosa**, non la
sua lettura: una versione pensata per essere ascoltata in macchina o mentre fai altro.

## Cosa leggere

Un solo comando, non improvvisare percorsi:

```bash
~/.hermes/scripts/brief-latest.sh
```

Stampa il testo del brief di oggi. Guarda sempre il **codice di uscita**:

- **diverso da 0**: il brief vocale è fallito. Rispondi con una sola riga in italiano che lo
  dice e spiega il motivo scritto su stderr in parole semplici, per esempio "Brief vocale non
  riuscito: il brief di oggi non è ancora arrivato." Niente `[SILENT]`, niente percorsi di
  file, e fermati.
- **0 e output vuoto**: il brief di oggi è davvero vuoto. Rispondi `[SILENT]` e fermati.

## Come riscriverla

Non riassumere: **riscrivi per l'orecchio**. Regole dure:

- **90 secondi, massimo 2 minuti.** Oltre, non lo ascolta nessuno. Circa 230 parole.
- **Niente link, niente URL, niente elenchi puntati, niente tabelle, niente markdown.**
- **Massimo tre impegni**, ognuno con l'ora detta a parole: "alle nove e mezza", non "09:30".
- **Un solo numero per frase.** "Hai due cose: la prima alle nove e mezza, la seconda alle tre."
- **Importi a parole**: "ventidue euro", non "€ 22".
- **Frasi corte.** Punti e virgole al posto di parentesi e trattini. Una idea per frase.
- **Pause vere**: metti un punto dove vuoi che respiri. Non usare puntini di sospensione.
- **Taglia l'inutile**: meteo se non cambia niente, mail promozionali, dettagli di cortesia,
  tutto ciò che non richiede un'azione oggi.
- Chiusura in una frase, senza "buona giornata" se suona finto.

Struttura che funziona: cosa c'è oggi (max 3), cosa devi fare tu, una riga di chiusura.

## Come consegnarla

Scrivi il testo riscritto in `/tmp/brief-voice.txt`, poi:

```bash
~/.hermes/scripts/brief-speak.sh /tmp/brief-voice.txt
```

**Scrivi sempre il file, a ogni esecuzione.** Lo script rifiuta un file che non è di oggi e,
dopo aver prodotto l'audio, cancella il file: riusare quello di ieri è impossibile, non basta
sperare di ricordarselo.

Stampa `MEDIA:/tmp/....ogg`. **La tua risposta finale deve essere solo quella riga**, senza
commenti prima o dopo.

Se esce con un codice diverso da 0 vale la regola di sopra: una riga in italiano, "Brief vocale
non riuscito: ..." con il motivo, mai `[SILENT]`. Se esce con 0 senza stampare niente, il file
era vuoto: riscrivilo e riprova una volta, poi trattalo come un fallimento.

Le note già in cache: il testo scritto resta in chat, il vocale è per quando non puoi leggere.
