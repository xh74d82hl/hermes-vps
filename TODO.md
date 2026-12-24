# TODO — open work

Canonical open-work list for this repo. `AGENTS.md` is the operating guide.

**Public repo:** counts only. No names, IBANs, merchant lists or data files.

Updated: 2026-12-24.

## In progress: follow-up (approved 2026-12-24)

- [ ] After a few quiet days (from 2026-12-28): delete the copy of Hermes 0.22.5 and the audit
      folder in `/root` on the box, and the `*.pre-*-20261224` copies of `config.yaml` and
      `cron/jobs.json` in `~/.hermes`. The copy holds credentials.

## In progress: four extras (approved 2026-12-24)

- [ ] Alert within minutes when the gateway is down or cut off from Telegram, and once when it is back.
- [ ] Monthly `restic check` that reads the stored data, with an alert when it fails.
- [ ] GitHub Actions: `make test` and shellcheck on every push.
- [ ] `approvals.mode: manual` on the box: the owner confirms risky commands, not a model.

## Finance

- [ ] Classify the pending merchants (83 on 2026-12-24, 99 of 378 purchases). Some can be settled
      from the name, most need a web search, up to 9 need the owner (personal names behind
      Sumup cannot be resolved by any database).
- [ ] September 2026 stays "non verificabile": its summary was never saved. Needs the original
      PDF, then `finance-ledger backfill <pdf>`.
- [ ] The Monday job retries the same merchants: `enrich` takes the top 15 by amount and
      nothing marks them asked. Rotate the queue.
- [ ] Feed/statement matching in the `txn` view is not strictly one to one, and
      `reconcile` can list a real second purchase as a likely duplicate. No live row is
      affected; match by id first.
- [ ] Bank consent expires **2027-04-22**. Renewal is a manual step with the
      bank; the resource guard warns 21 days before.

## Operations

- [ ] Backup: a live database emptied to 0 bytes passes the integrity check, so its empty copy
      replaces the good dump. Refuse a copy that lost all its tables.
- [ ] Resource guard: it stays silent when `df` or `free` return nothing. Report that as a fault.
- [ ] Reminders: `edge-tts` runs without a timeout, so a stuck voice service blocks the reminder.
- [ ] `verify-deploy.sh` does not cover the file that `harden-ssh.sh` writes (`doctor.sh` checks the
      effective settings).

## Hermes

- [ ] Two things written on the box are only there: the `link-librarian` skill and the finance
      reference `merchant-classification.md`. Check them for personal data, then import or leave.
