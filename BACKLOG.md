# BACKLOG — closed work

One line per item. Open work is in `TODO.md`. Counts only: this repo is public.

## 2026-12-24

- Audit and repair of the box: monitoring, backup, installers and drift check, reminders, voice and
  morning brief, ledger checks, docs. Ledger data corrected (8 bank rows moved to the Pocket, 1
  transfer restored, 5 ids cleaned): October and November reconcile. Fail2ban bans again, kernel
  updated, start at boot tested, restore drill passed (run by hand, so it is not in the journal of
  the drill timer). Branch `agents/audit_repair`.
- Hermes updated from 0.22.5 to 1.1.0 after a rehearsal on an isolated copy. The Google skill is no
  longer bundled upstream and now lives here with its installer. Fallback provider tested: it answers.
- `~/jobs` is in the backup, `finance-ledger serve` is gone, and installers write below the agent's
  home only as the agent.
- Morning brief: one command reads every calendar, and the text fits a personal account. The hosted
  connectors of Hermes 1.x are off: the agent asked those about the calendar instead of our skill.
- Older bar rows stay under `Bar e ristoranti`: owner's decision.
- Second review passed. Its findings are fixed: shop categories that contradicted the policy, a voice
  brief that stayed silent on a fault, missing tests, wrong lines in the docs.
- Public history rewritten without personal data and force-pushed; box and local clone follow it.
- Gateway watch every five minutes (one message when it is out, one when it is back), monthly
  `restic check --read-data`, tests and shellcheck on GitHub, `approvals.mode: manual` on the box.
- Third review: a monthly check that is killed no longer blocks the nightly backups (dead locks are
  cleared first, read-only jobs ignore locks). The gateway watch sees a frozen gateway, sends one pair
  of messages however unstable the link, and `doctor.sh` tells what the watch cannot. The monthly check
  remembers its last good run. `approvals.mode` and the oldest restic that works (0.16) are documented.
- Sweep of the open list. Alerts are tried again until delivered, `doctor.sh` remembers failures across
  reboots, an emptied database cannot replace its dump, the guard reports what it cannot read, a stuck
  voice service holds nothing, `verify-deploy.sh` covers the SSH hardening. `link-librarian` is in the
  repo; `merchant-classification.md` stays on the box because it is about the owner's own shops.
- Ledger: bank and statement rows matched one to one in one place (`feed_match`; no row or total changed
  on the live data) and `enrich` goes through the whole queue. Pending merchants from 83 to 42,
  unclassified purchases from 99 to 46 of 378; an independent second look put 4 doubtful ones back.
