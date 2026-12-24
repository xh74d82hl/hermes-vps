# TODO — open work

Canonical open-work list for this repo. `AGENTS.md` is the operating guide.

**Public repo:** counts only. No names, IBANs, merchant lists or data files.

Updated: 2026-12-24.

## In progress: follow-up (approved 2026-12-24)

- [ ] Remove `finance-ledger serve` and its recipes in `SETUP.md` and the finance skill.
- [ ] Back up `~/jobs` of the agent user.
- [ ] Store the patched Google skill here, with an installer.
- [ ] Test the fallback model provider.
- [ ] Update Hermes from 0.22.5 to the current stable: backup first, then re-check edited skills,
      edge-tts, reminders and the briefs.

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
- [ ] Migrate older bar rows to `Aperitivi e serate` (category added 2026-11-09): 61
      merchants, 103 rows. No objective rule can split them, so it is the owner's call.
- [ ] Bank consent expires **2027-04-22**. Renewal is a manual step with the
      bank; the resource guard warns 21 days before.

## Hermes

- [ ] Two things written on the box are only there: the `link-librarian` skill and the finance
      reference `merchant-classification.md`. Check them for personal data, then import or leave.
- [ ] `hermes-remind list` hides `unscheduled` rows unless asked for all; `doctor.sh` reports them.
