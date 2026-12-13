# TODO — open work

Canonical open-work list for this repo. `AGENTS.md` is the operating guide.

**Public repo:** counts only. No names, IBANs, merchant lists or data files.

Updated: 2026-12-13.

## Finance

- [ ] Classify the 31 pending merchants. Six of them need the owner's knowledge
      (personal names behind Sumup cannot be resolved by any database); the rest
      can be settled from trade names, ATECO codes or a web search.
- [ ] Migrate older bar rows to `Aperitivi e serate`. The category is new
      (2026-12-13) and existing rows were not reclassified.
- [ ] Bank consent expires **2027-04-22**. Renewal is a manual step with the
      bank; the resource guard warns 21 days before.

## Backup

- [x] `vars.env` (`/opt/hermes-vps/vars.env`) is per-box and git-ignored; it was
      **not** covered by the nightly restic run. Done 2026-12-13: listed in
      `BACKUP_EXTRA_PATHS` and verified with `restic ls latest`
      (`/opt/hermes-vps/vars.env` present).
      Gotcha found while doing it: `setup-backup.sh` **expands**
      `BACKUP_EXTRA_PATHS` when it generates `/usr/local/sbin/hermes-backup`, so
      editing `vars.env` alone does nothing — re-run the script. The deployed
      copy had also drifted (a hardcoded extra path, no `EXTRA_PATHS` support);
      it is regenerated from the repo now.
- [x] Optional: also back up `/etc/systemd/system/hermes-*` and
      `/usr/local/sbin/hermes-*`. They are regenerable from this repo, so this
      only buys drift detection, not recovery. Done 2026-12-13: instead of
      backing them up, `sudo make verify` now compares them with the repo
      (verbatim scripts + units by sha256, `hermes-backup` by rendering into a
      temp `DESTDIR`). Verified both ways: an appended comment reports DRIFT and
      exits 1, re-installing from the repo returns to 0.

## Docs

- [ ] **Commit the 2026-12-08 voice-brief work that is already live**: the
      uncommitted diff in `scripts/brief-latest.sh`, `scripts/brief-speak.sh`,
      `skills/voice-brief/SKILL.md` is byte-identical to what runs on the box
      (verified by sha256 against `~/.hermes/scripts/` and
      `~/.hermes/skills/productivity/voice-brief/`), but the repo commit is
      still the old version. Losing it would mean losing the stale-brief guard.
- [ ] `AGENTS.md` → "Current state (2026-11-09)" is a dated snapshot. Either
      refresh the numbers or replace them with a pointer to this file.
- [ ] **After pushing this branch**, reconcile the deploy clone at
      `/opt/hermes-vps` (it received `setup-backup.sh` and two new files by
      hand): `git checkout -- scripts/setup-backup.sh`, `rm -f Makefile
      scripts/verify-deploy.sh`, `git pull`, then `sudo make verify` → `no
      drift`. Leave the three files the owner is still editing alone.
