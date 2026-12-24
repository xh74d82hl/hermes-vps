# TODO — open work

Canonical open-work list for this repo. `AGENTS.md` is the operating guide.

**Public repo:** counts only. No names, IBANs, merchant lists or data files.

Updated: 2026-12-24.

## Finance

- [ ] Classify the pending merchants (83 on 2026-12-24, 99 of 378 purchases). Some can be settled
      from the name, most need a web search, up to 9 need the owner (personal names behind
      Sumup cannot be resolved by any database).
- [ ] September 2026 stays "non verificabile": its summary was never saved. Needs the original
      PDF, then `finance-ledger backfill <pdf>`.
- [ ] `finance-ledger serve` crashes at start. Do not just repair it: it would serve the whole
      folder, `finance.db` included, to every local user. Serve only the dashboard pages, or drop
      the command with its recipes in `SETUP.md` and the finance skill.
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

- [ ] The Google skill on the box is patched (narrower scopes, Tasks and Docs commands) and
      the patch lives nowhere else. Store it here with an installer.
- [ ] The fallback model provider answered 401 on 2026-11-15 and was not tested again. If the main
      one goes down, the agent may have no model.
- [ ] `~/jobs` of the agent user is not in the backup.
- [ ] `hermes-remind list` hides `unscheduled` rows unless asked for all; `doctor.sh` reports them.
