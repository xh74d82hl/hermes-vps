# AGENTS.md — hermes-vps

Operating guide for anyone (human or model) touching this server. Read it before changing
anything. It describes the machine as it is, not as it was planned.

## What this is

A self-hosted **Hermes Agent** on a Debian VPS, reachable through Telegram. This repository
holds the install and operations scripts; the agent's data lives outside it, on the box.

Open work lives in `TODO.md` (read it at session start, update it at session end).
Closed work goes to `BACKLOG.md`: one line per item, under dated headings.

- VPS: SSH alias `agent` (logs in as the admin user), agent user `hermes` (no sudo, no docker).
- Deployed copy of this repo: `/opt/hermes-vps` (git clone, pulls as the admin user).
- Public repo: `github.com/xh74d82hl/hermes-vps`. Nothing personal goes in it.

## Ground rules

1. **Ask before**: pushing, deleting or rewriting data, touching secrets, restarting services
   that carry a conversation.
2. **Secrets never travel**: not in chat, not in the repo. They live in
   `/home/hermes/.hermes/.env`, `/home/hermes/.hermes/auth.json`, `/etc/hermes-backup.env`,
   `/etc/hermes-alert.env`, `~/.hermes/enablebanking/`, and the Google JSON tokens.
3. **Backup before data changes**: `cp -p finance.db finance.db.pre-<what>-<date>` and keep it
   `0600`.
4. **Never invent**: a category without evidence, a number without a query, a "quadra" when it
   does not. Say "non verificabile" instead.
5. **After every change**: `sudo -n bash /opt/hermes-vps/scripts/doctor.sh`,
   `finance-ledger check`, `hermes cron list` (as the agent user).

## Access patterns

```bash
# run something as the agent, with the right runtime dirs. The command goes in on stdin:
# with `bash -lc '...'` the outer shell of `sudo -i` expands $variables first, to nothing
echo '<command>' | sudo -n -iu hermes env HOME=/home/hermes XDG_RUNTIME_DIR=/run/user/1001 \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1001/bus bash -l -s

# the agent's python (has the Google libraries)
/home/hermes/.local/bin/hermes-python

# deploy: push first (ask), then pull into the clone and run the matching installer
ssh agent 'cd /opt/hermes-vps && git pull --ff-only'
ssh agent 'sudo -n bash /opt/hermes-vps/scripts/install-<layer>.sh'   # or setup-backup.sh
```

Never write into the clone by hand: a dirty clone stops the next pull.

## Where things live

| Path | What |
|---|---|
| `~/.hermes/config.yaml` | model chain, display, cron |
| `~/.hermes/.env` | API keys: Telegram, Groq, Tavily… |
| `~/.hermes/auth.json` | provider credentials from `hermes auth`, incl. opencode-go (`0600`) |
| `~/.hermes/google_token.json` | Google OAuth (not env) |
| `~/.hermes/skills/productivity/{finance,intake,link-librarian,reminders,voice-brief,google-workspace}` | local skills |
| `~/.hermes/scripts/` | `finance-ledger.py`, `hermes-remind.py`, `brief-*.sh` |
| `~/.hermes/finance/finance.db` | the ledger (0600) |
| `~/.hermes/finance/preferences.md` | the user's rules for money, read by the skill |
| `~/.hermes/finance/internal.json` | own name / other banks, never committed |
| `~/.hermes/enablebanking/` | app id, private key, session |
| `/etc/hermes-backup.env` | restic, B2, heartbeat |
| `/etc/hermes-alert.env` | alert bot token |

## What runs on its own

| When | What |
|---|---|
| every 5 minutes | gateway watch: one message when it is stopped, frozen or cut off from Telegram for two checks in a row, one when it has been back for two. It restarts nothing |
| 03:30 daily | restic backup to B2, heartbeat ping |
| 07:00 daily | morning brief (mail, calendar, up to three actions) |
| 07:15 daily | the same brief rewritten for voice, sent as a voice note |
| 08:00 daily | resource guard: disk, memory, gateway, backup age, Google login, bank consent expiry. Silent unless a threshold is crossed or one of them cannot be read |
| Sat 08:30 | bank sync (Enable Banking) into the ledger |
| Mon 08:00 | finance: classify new merchants, then reconcile, review, report |
| 1st of month 09:00 | recurring charges and category anomalies |
| Sun 09:00 | health digest (doctor, cron, backups, resources, auth) |
| 15th of the month 04:30 | backup check: `restic check` downloads and verifies the whole repository. Silent when it is sound |
| quarterly, 1st 04:30 | restore drill |
| on failure of a system unit | Telegram alert with the time of the failure and the last journal lines |

- **Every scheduled service has a start timeout**, so a hang becomes a failure and alerts: backup 2 h, backup
  check 1 h, drill 30 min, guard, health and bank sync 10 min, gateway watch 3 min.
- **An alert that cannot leave is tried again until it does**: after a minute, then up to an hour apart,
  always with the text and the time of the first try. Until then `doctor.sh` has a `WARN` for it. A
  reboot loses it, but not the failure: see the next point.
- **How each job ended is in `/var/lib/hermes-last-run/`**, one file per unit, because systemd forgets a
  failure at every reboot. The unit writes it as root when it stops (`ExecStopPost=`), and `doctor.sh`
  fails on the last bad run of backup, backup check, drill, guard, health and bank sync until a good one.
  No file yet is not a problem. The gateway watch has none: it runs again five minutes later.
- **A stuck voice service holds nothing**: edge-tts and ffmpeg have 60 s each. Then a reminder leaves as
  text with `(audio non disponibile)`, and the voice brief fails.
- **The gateway is a user service**, so `OnFailure=` does not cover it: systemd restarts it, and the
  gateway watch tells when that was not enough. It asks systemd for the unit and reads
  `~/.hermes/gateway_state.json`. "Frozen" is a file not stamped for more than ten minutes (the gateway
  does it every minute); a "connected" written by an earlier process counts as cut off. The 08:00 guard
  still reports a gateway that is not active.
- **One outage, one pair of messages**, however unstable the link. The one exception: a gateway already
  reported as cut off or frozen that then really stops is one more message.
- **What the gateway watch does not repeat, `doctor.sh` does**: a `WARN`, so in the Sunday digest too,
  for an outage open for a day or more, and for a `gateway_state.json` unreadable for a day or more,
  which is only a line in the journal and never an alert. Both are remembered in
  `/var/lib/hermes-gateway-watch/` (`outage`, `unreadable`).
- **The gateway watch leaves no trace in the journal when all is well**: `systemctl list-timers
  hermes-gateway-watch.timer` shows that it runs. Its own failures alert at most once every six
  hours for each fault (its exit status: 1 the agent cannot be asked, 3 state not writable, 4 bad news
  not delivered, 5 all-clear not delivered), those of the other units once every five minutes.
- **A lock left in the backup repository by a killed job blocks nothing**: the backup and the monthly
  check first run `restic unlock`, which removes only dead locks. Never add `--remove-all`. What only
  reads uses `--no-lock`: safe because nothing here prunes. If something ever does, take it out.
- **An emptied database does not replace its dump**: SQLite finds a file of zero bytes perfectly sound, so
  the backup also rejects a copy with no tables when the last dump has some.
- **The last good monthly check** is in `/var/lib/hermes-backup-check/last-good`; `doctor.sh` warns when
  there is none or it is 35 days old.
- **A pending reboot** (unattended upgrades) shows up as a `WARN` in `doctor.sh`, so in the Sunday
  digest too. It is not a failure: pick a quiet moment and reboot.

## Updating Hermes

By hand, and ask first: the gateway stops meanwhile. Past five to ten minutes the gateway watch says
so, and then says when it is back: expected. `updates.pre_update_backup` is off, so Hermes keeps no
copy of its own. Before a big jump, make one; as the admin:

```bash
as_agent() { echo "$1" | sudo -n -iu hermes env HOME=/home/hermes XDG_RUNTIME_DIR=/run/user/1001 \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1001/bus bash -l -s; }

# a snapshot, then a full private copy with the gateway stopped
sudo -n systemctl start hermes-backup.service
as_agent 'systemctl --user stop hermes-gateway'
B="$(sudo -n mktemp -d /var/backups/hermes-pre-update.XXXXXX)"; echo "$B"
sudo -n rsync -aHR /home/hermes/./.hermes /home/hermes/./.local/bin \
  /home/hermes/./.config/systemd/user "$B/"

as_agent 'hermes --version; hermes update --yes --no-gateway-restart; hermes --version'
as_agent 'systemctl --user start hermes-gateway'

# the update drops edge-tts from the agent's Python: put it back, then check everything
sudo -n bash /opt/hermes-vps/scripts/install-voice.sh
sudo -n bash /opt/hermes-vps/scripts/verify-deploy.sh
sudo -n bash /opt/hermes-vps/scripts/doctor.sh
as_agent 'hermes cron doctor; hermes-remind list'
```

- **`hermes update` exits 0 even when it applied nothing**: it gives up when GitHub takes more than
  60 s to answer. Only `hermes --version` tells; if it did not change, run the update again.
- The copy holds every token: delete it (`sudo rm -rf "$B"`) after a few quiet days.
- An update can add default plugins (qqbot, weixin, the mobile connector). Once removed with
  `hermes plugins remove`, they stay away.
- An update can also turn the hosted connectors back on, or add similar tools, and the agent then
  leaves our Google skill for them. Check that `hermes tools list --platform telegram` does not show
  `connections` as enabled; the fix is in SETUP.md section 5, step 8.
- At start Hermes warns that SSH password login is enabled. It is a false alarm as long as
  `sudo sshd -T` says `passwordauthentication no`, which `doctor.sh` checks.

## Message formats and the metrics behind them

These are deliberate; reverting them has bitten us.

- **Reminder output** is human, and no id ever goes in chat. `new` prints
  `Domani 09:00 — chiamare il dentista`, `fire` prints `Promemoria 09:00 — <testo>`,
  `done` prints `fatto: <testo>`, `snooze` prints `posticipato a <quando>: <testo>`,
  `rm` prints `annullato: <testo>`. A refused calendar/task copy is one clean
  `Attenzione: ...` line, never the raw exception. Ids live in `hermes-remind list`,
  and `done` / `snooze` / `rm` resolve a distinctive word from the text. `--json`
  keeps the machine-readable result for scripts.
- **Gateway memory** is `RssAnon` from `/proc/<MainPID>/status`, not systemd's
  `MemoryCurrent`. `MemoryCurrent` is cgroup `memory.current`: it also counts reclaimable
  file cache, which added ~460 MB on top of a ~590 MB process and tripped the 700 MB
  threshold every week. Post-restart baseline: ~266 MB on 2026-12-07, after ~22 days at
  ~590 MB (~14 MB/day), so growth from that baseline is what to watch. `free -m`
  available is the second check.
- **Cron health** is the exit status of `hermes cron doctor` (0 healthy, 1 issues). Do not
  grep its output: the healthy line is "✓ Cron doctor found no issues", so the word
  "issues" is not a failure.

## Finance

### Two sources, not one

| Source | Nature | Contains |
|---|---|---|
| statement PDF | a **snapshot** with a closing balance | transactions booked up to that day |
| bank feed (PSD2) | the **flow**, weekly | later rows, internal transfers with English names. Card checks at 0 € are not stored |

Period totals **legitimately differ** between the two. The referee is the **balance chain**:
statement closing + later movements must equal the account balance. Never "fix" totals to make
them match. The deposit has no feed, so there is no balance to compare its chain with: `check`
calls it "non verificabile".

### Schema

| Object | Role |
|---|---|
| `fact_stmt` | statement rows, immutable |
| `fact_feed` | bank rows, pending included |
| `product_cover` | how far each product is covered by a statement |
| `feed_match` | which feed row is a copy of which statement row, one to one. Computed in one place (`matches()`) and refreshed by every command that changes rows; a change made by hand is picked up by the next command |
| `period` | `reconciled` 0/1 per month, basis (`saldo`), date. 1 only when a real balance and the in-period rows both hold; it goes back to 0 when they do not |
| `txn` | **view** joining both: statement rows, plus the feed rows that are not in `feed_match`. Two identical purchases stay two |
| `txn_v1` | the old mixed table, kept as a safety net |
| `merchant` | the only place a category lives; the view reads it from here |

### Commands

```bash
finance-ledger ingest <pdf>          # parse, reconcile the file, merge, rebuild dashboards
finance-ledger report                # dashboard.html + one page per month
finance-ledger report --month 2026-10   # only that month, into dashboard-2026-10.html
finance-ledger check                 # level 1 (file) and level 2 (archive/balance) per statement
finance-ledger periods               # the per-month reconciled flag
finance-ledger reconcile             # statement vs feed: leftovers, balance chain; writes the flag
finance-ledger reconcile-link <api_id> <stmt_id>   # one movement with two dates, confirmed by the user
finance-ledger pending | review | audit | known    # classification work
finance-ledger enrich --limit 15     # pending merchants with search evidence: never searched first, then the oldest
finance-ledger classify --key K [--ateco 47.11] [--category C] [--source S] [--confidence F]
finance-ledger classify-batch        # JSON on stdin
finance-ledger literals              # classify what the trade name says outright
finance-ledger repair                # bucket/category inconsistencies, cash withdrawals
finance-ledger query "<select>"      # read-only SQL for ad-hoc questions
finance-ledger bank-sync [--days N]  # pull the feed
finance-ledger account-label "Conto potenziato"
finance-ledger detect <file>         # statement or generic document?
```

Commands that read (`check`, `periods`, `pending`, `review`, `audit`, `list`, `insights`, `query`)
do not write to the ledger, except once after an upgrade or a change made by hand, to put schema and
`feed_match` right.

A feed row is a copy of a statement row when the id is the same, or else when product and amount are
the same and the dates are at most 2 days apart: the most pairs, then the nearest dates. A row marked
`duplicate` uses up a statement row only if its note names it.

### Classification policy

- **Only with evidence**: name that states the trade, chain rule, ATECO code, or a web search.
  Otherwise it stays `Da classificare`. A wrong category poisons every later month.
- `Spesa` = supermarkets and food shops (ATECO 47.11, 47.2x). A generic shop is `Shopping`.
- `Smoking` for tabaccheria/tabacchi/47.26 — it wins over the bar rule.
- `Pagamenti a rate` for PayPal pay-in-3, Klarna, Scalapay: payment methods, not shops.
- `Contanti` for cash withdrawals.
- `Aperitivi e serate` for nights out and alcohol, distinct from `Bar e ristoranti` (lunches). The
  category dates from 2026-11-09: older bar rows are still under `Bar e ristoranti`.
- Chains are decided by name (Conad, Lidl, Eni, Trenitalia, Netflix, Zara, Ikea, Unieuro…).
- Personal names behind Sumup cannot be resolved by any database: ask the user, once.

### Known limits, measured not assumed

- Revolut PSD2 returns **no time of day and no merchant category**: 0 of 200 rows measured,
  `transaction_date` and `merchant_category_code` always null, `transaction_id` null too. Do
  not promise time-based rules.
- The bank exposes two accounts: `CACC` (the main account) and `SVGS`. `SVGS` is the **Pocket**,
  not the deposit: its rows carry the same transaction UUIDs as the statement's Pocket rows, and
  its zero balance is correct.
- The deposit has no feed at all. Its balance is known only from the last statement closing: it is
  shown as `fermo al <date>` and `check` never verifies it.
- The statement parser understands Revolut's Italian layout only.
- Scanned PDFs are not readable: OCR of a phone photo returns noise. Ask for a screenshot.

### Current state

Run `finance-ledger check`, `finance-ledger periods` and `finance-ledger pending` as the agent.
Open work is in `TODO.md`. No amounts here: this repo is public.

## How to resume with no context

Steps 1-2 as the admin; steps 3-4 as the agent, because `/home/hermes` is `0700`.

1. `cd /opt/hermes-vps && git pull --ff-only`
2. `sudo -n bash scripts/doctor.sh` — the machine's own verdict.
3. The ledger, in one go:

   ```bash
   echo 'for c in check periods pending review; do echo "== $c"; finance-ledger $c; done' |
     sudo -n -iu hermes env HOME=/home/hermes bash -l -s
   ```

4. The skill and the user's rules for money:

   ```bash
   echo 'cat ~/.hermes/skills/productivity/finance/SKILL.md ~/.hermes/finance/preferences.md' |
     sudo -n -iu hermes env HOME=/home/hermes bash -l -s
   ```

5. Ask the user what changed since the `Updated:` date in `TODO.md`; do not guess.

## Conventions in this repo

- Scripts are bash or python3 stdlib only; no new dependencies without a reason.
- Every install script is idempotent and lives in `scripts/install-*.sh`.
- Systemd units go in `systemd/`, timers enabled by the installer, failures wired to
  `hermes-alert@%n.service`.
- **Edit the repo, then run the installer; never edit `/usr/local/sbin/hermes-*`
  or `/etc/systemd/system/hermes-*` on the box.**
  `sudo bash /opt/hermes-vps/scripts/verify-deploy.sh` compares every file and directory
  the installers write, and the files `bootstrap.sh` keeps in `/etc`, with what this repo would
  install, and exits 1 on drift. (`make verify` is the
  same check, but the server has no `make`.)
- **Root never writes below the agent's home**: the agent decides what a path there means, and a
  planted link would send the write into the system. Installers use `agent_dir` and `agent_file`
  from `scripts/install-agent-files.sh`, which write as the agent.
- An installer refuses to overwrite a skill that was edited on the box. Bring the edit into
  the repo, or re-run it with `sudo env FORCE=1 bash …` to discard it.
- `setup-backup.sh` expands `BACKUP_EXTRA_PATHS` when it writes
  `/usr/local/sbin/hermes-backup`: after editing `vars.env`, re-run the script or
  `verify-deploy.sh` will report drift.
- Comments explain **why**, one line. The code shows what.
- The public repo carries no names, IBANs, merchant lists or data files.
