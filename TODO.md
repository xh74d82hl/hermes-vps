# TODO — open work

Canonical open-work list for this repo. `AGENTS.md` is the operating guide.

**Public repo:** counts only. No names, IBANs, merchant lists or data files.

Updated: 2026-12-24.

## In progress: audit repairs (branch `agents/audit_repair`)

- [ ] Drift check: `verify-deploy.sh` covers the agent scripts, skills, wrappers and the
      drop-in content, not only root scripts and units.
- [ ] Installers: no root command runs or writes through agent-owned paths, a skill edited
      on the box is never overwritten silently, printed hints and file modes are right.
- [ ] Monitoring: doctor checks effective settings, pending reboots and reminders without a
      job; services have a start timeout; a failed alert is retried.
- [ ] Backup: one bad database or a missing extra path no longer cancels or hides a night;
      the drill checks every dump.
- [ ] Reminders: a failed snooze keeps the alarm, `reconcile` repairs `unscheduled` rows,
      a word finds a pending reminder.
- [ ] Voice brief: refuse a source brief that is not from today, report a failed run.
- [ ] Morning brief: the prompt names the exact Google command.
- [ ] Ledger: `check` compares in-period rows too, a derived balance never verifies itself,
      read commands do not write, the daily average uses the days really covered.
- [ ] Docs: install and restore steps that work as written.

## Finance

- [ ] Classify the pending merchants (73 on 2026-12-24). About 34 can be settled from the
      name, 30 need a web search, up to 9 need the owner (personal names behind Sumup
      cannot be resolved by any database).
- [ ] The savings feed (`SVGS`) carries pocket movements, not the deposit. Map it to
      `pocket`, re-key the 8 rows already stored, restore the one October transfer whose
      two copies are both marked duplicate.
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
