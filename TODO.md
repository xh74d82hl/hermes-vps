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
| Mondays, after the 08:00 finance report | Say what the shops are that no search can explain (up to 9, mostly personal names behind Sumup) | Ask the bot "quali esercenti non riesci a classificare?" and answer in chat |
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

## In progress: sweep of this list (approved 2026-12-24)

- [ ] Alerts: try again when an alert cannot be delivered.
- [ ] `doctor.sh`: remember a job that failed before a reboot.
- [ ] Backup: refuse the copy of a live database that lost all its tables.
- [ ] Resource guard: report `df` or `free` returning nothing.
- [ ] Reminders and voice brief: a time limit on `edge-tts`.
- [ ] `verify-deploy.sh`: cover the file that `harden-ssh.sh` writes.
- [ ] Finance: `enrich` goes through the whole queue instead of the same top 15.
- [ ] Finance: match feed and statement rows one to one. The Monday job marks the "likely duplicates"
      by itself, so a real second purchase could disappear.
- [ ] Skills: import `link-librarian` without the author's name. `merchant-classification.md` stays on
      the box: it is about the owner's own shops.

## Finance

- [ ] Classify the pending merchants (83 on 2026-12-24, 99 of 378 purchases). Most need a web search:
      the Monday job does 15 a week.
