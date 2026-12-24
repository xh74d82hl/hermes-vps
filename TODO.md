# TODO — open work

Canonical open-work list for this repo. `AGENTS.md` is the operating guide.

**Public repo:** counts only. No names, IBANs, merchant lists or data files.

Updated: 2026-12-24.

## For the owner: what only you can do, and when

An agent reads this first: bring up what is due, and do not do it without the owner's word.

| When | What | How |
|---|---|---|
| Fri 2026-12-25, after 07:15 | Look at the morning brief (07:00) and its voice note (07:15): first day with the new text | If one is missing or they disagree, tell the agent |
| From Mon 2026-12-28 | Allow the deletion of the old copies, if the bot has behaved since the update | Say "delete the old copies". The agent finds the list below |
| Any time, a few at a time | Say what the 42 shops are that two searches could not explain (46 of 378 purchases, 40 shops seen only once, 6 behind Sumup) | Ask the bot "quali esercenti non riesci a classificare?" and answer in chat. "Non lo so" is fine: they stay "Da classificare" |
| No deadline | Find the September 2026 statement PDF: the same file sent to the bot at the time, a new export does not work | Send it to the bot with "backfill di settembre". Without it September stays "non verificabile", and nothing else suffers |
| 2027-04-01 to 2027-04-21 | Renew the bank consent, which expires on **2027-04-22**. The 08:00 guard writes every day from 21 days before | Ask the bot for `finance-ledger bank-auth`, open the link, approve at the bank, give the code back for `bank-session` |
| When the Sunday digest says a reboot is pending | Pick a quiet moment | Tell the agent to reboot |

Nothing to do, only to expect: backup check on 2027-01-15 at 04:30 (silent when good), restore drill
on 2027-03-01 at 04:30 (always sends its result).

### The old copies (agent, once the owner agrees)

- [ ] On the box: `/root/hermes-audit-20261224` (Hermes 0.22.5 and the audit folder, **holds
      credentials**) and the `*.pre-*-20261224` copies of `config.yaml` and `cron/jobs.json` in
      `~/.hermes`. Keep the `finance.db.pre-*` copies.
- [ ] On the laptop: `hermes-vps-old-history-20261224.bundle`, next to this clone, and the local
      branch `backup/local-main-pre-sync`. Both hold personal data: never push them.

## Nothing else is open

Everything an agent could do from this list was done on 2026-12-24. What the Monday job cannot
classify by itself ends up in the first table.
