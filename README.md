# hermes-vps

A reproducible, hardened VPS that runs a personal [Hermes Agent](https://hermes-agent.nousresearch.com)
you talk to on Telegram. Built for one tenant per box: a second VPS for family or a second
personality is the same repo with a different `vars.env`.

Tested on **Debian 13** (2 vCPU / 3.8 GB RAM / 50 GB disk). It should also work on Debian 12 and
Ubuntu 22.04+; the scripts only use `apt`, `systemd` and user services. The backup layer needs restic
0.16 or later: Debian 13 and Ubuntu 24.04 have it, Debian 12 (0.14) and Ubuntu 22.04 (0.12) need one
from [restic's own releases](https://github.com/restic/restic/releases).

## What you get

| Layer | What it does |
|---|---|
| Base OS | firewall (SSH only), fail2ban, unattended upgrades, 2 GB swap, key-only SSH, no root login |
| Accounts | `ADMIN_USER` (sudo, your SSH key) + `AGENT_USER` (no sudo, no SSH login, no docker group) |
| Agent | Hermes installed for the agent user, gateway as a systemd **user** service, survives reboot |
| Chat | Telegram bot, access controlled by pairing code (not an open bot) |
| Mail / calendar | Gmail **read-only** + Calendar **read + create events**, via your own Google OAuth client |
| Tasks / notes | Google Tasks (reminders with due dates) + notes as Google Docs, same client (optional) |
| Voice in | Whisper on Groq (free tier, no card) — you send a voice note, it gets transcribed |
| Voice out | Microsoft Edge neural voices (free, no key) — available on demand and to scheduled jobs |
| Schedule | A 07:00 daily brief (unread mail + today's calendar) delivered to Telegram |
| Backups | Optional nightly encrypted [restic](https://restic.net) backup to Backblaze B2 or any S3-compatible bucket |
| Alerts | Telegram message when a system unit fails (backup, bank sync, checks), via a dedicated bot. The gateway is a user service that systemd restarts: a check every 5 minutes says when it stays down or loses Telegram, and when it is back |
| Reminders | "Ricordami di…" → Google Calendar event or Task + a Telegram message at the right minute |
| Statements | Bank statement PDF in chat → ledger reconciled against the saldo, categories, dashboard |
### What runs on its own

| When | What | Needs |
|---|---|---|
| every 5 minutes | gateway watch: one message when the gateway is stopped, frozen or cut off from Telegram, one when it is back | none |
| 07:00 daily | morning brief (mail, calendar, up to three actions) | Google auth |
| 07:15 daily | the same brief as a Telegram voice note | edge-tts |
| 08:00 daily | resource guard: disk, memory, gateway, backup age, Google login, bank consent expiry. Silent unless a threshold is crossed | none |
| Monday 08:00 | finance: classify new merchants, then reconcile, review, report | a search key (optional) |
| 09:00 on the 1st | recurring charges and category anomalies from the ledger | none |
| Saturday 08:30 | bank sync via Enable Banking: transactions into the ledger, balances refreshed | Revolut consent (renews every ~6 months) |
| Sunday 09:00 | weekly health digest: doctor, cron, backups, resources, auth | none |
| quarterly, 1st at 04:30 | restore drill: restore the newest snapshot and verify it | restic |
| 15th of the month, 04:30 | backup check: download and verify the whole repository. Silent when it is sound | restic |
| 03:30 daily | encrypted restic backup + heartbeat ping | restic, B2 |
| on failure of a system unit | Telegram alert with the last journal lines | systemd |


## What it costs

| Item | Cost |
|---|---|
| VPS | ~€5/month, 2 vCPU / 4 GB is plenty |
| Hermes Agent | free (open source) |
| Chat model | depends on provider, e.g. `opencode-go` key with a free or cheap model |
| Speech-to-text | Groq free tier (daily minutes cap) |
| Text-to-speech | Edge TTS: free, no account |
| Backups | B2 ~$6/TB/month, or your own S3 bucket |

## Before you start

1. A fresh VPS with your **SSH public key** installed by the provider (root login by key).
2. An API key for an OpenAI-compatible chat provider (this repo was built with `opencode-go`).
3. A Telegram account, to create a bot with [@BotFather](https://t.me/BotFather) (free, 2 minutes).
4. *Optional:* a free Groq key (voice input), a Google Cloud project (mail/calendar),
   an S3-compatible bucket (backups).

## Quickstart

```bash
cp vars.example.env vars.env   # set ADMIN_USER, ADMIN_SSH_PUBKEY, AGENT_USER, TIMEZONE
rsync -a --exclude .git ./ root@<IP>:/opt/hermes-vps/
ssh root@<IP> 'cd /opt/hermes-vps && ./bootstrap.sh'

# in a NEW terminal — must work before you continue:
ssh <ADMIN_USER>@<IP>
sudo /opt/hermes-vps/scripts/harden-ssh.sh
sudo /opt/hermes-vps/scripts/install-hermes.sh
```

Keep `AGENT_USER=hermes` and the path `/opt/hermes-vps`: `resource-guard.sh`, `health-digest.sh`,
`gateway-watch.sh`, `notify.sh` and `hermes-bank-sync.service` have them written in.

Then follow **[SETUP.md](SETUP.md)** step by step: Hermes setup, Telegram, model, Google,
voice, the 07:00 job and backups. **[TROUBLESHOOTING.md](TROUBLESHOOTING.md)** collects the
traps we actually hit while building this. **[RESTORE.md](RESTORE.md)** is what you open the day the
VPS dies.

## Layout

```
bootstrap.sh              base OS: packages, users, swap, ufw, fail2ban, upgrades
vars.example.env          template for vars.env (git-ignored, holds your public key only)
scripts/harden-ssh.sh     disable root login + password auth
scripts/install-hermes.sh install Hermes for the unprivileged agent user
scripts/install-tectonic.sh  optional LaTeX engine (PDF generation)
scripts/install-voice.sh  ffmpeg + edge-tts inside the gateway's Python
scripts/setup-backup.sh   nightly restic backup to S3/B2 + systemd timer
scripts/install-alerts.sh Telegram alerts when a unit fails (dedicated bot)
scripts/install-reminders.sh  reminders that fire without the model + Calendar/Tasks mirror
scripts/install-google.sh     our copy of the Google skill: narrower scopes + Google Tasks
scripts/install-finance.sh    statement PDFs -> reconciled ledger + dashboard (Telegram upload)
scripts/install-ops.sh        gateway watch, resource guard, health digest, backup check, restore drill
scripts/doctor.sh         read-only health check of the whole box
scripts/verify-deploy.sh  installed files against this repo, exit 1 on drift
skills/                   the skills the installers copy: finance, intake, link-librarian, reminders,
                          voice-brief, google-workspace
systemd/                  services + timers: backup, backup check, bank sync, gateway watch, guard, health,
                          drill; alert template
examples/                 config snippets, venv wrapper, morning-brief prompt
tests/                    unit tests for the scripts (no root, no server)
Makefile                  `make test`; `make verify` = verify-deploy.sh, where make is installed
backup.example.env        template for /etc/hermes-backup.env
alert.example.env         template for /etc/hermes-alert.env (alert bot credentials)
SETUP.md                  the step-by-step walkthrough
TROUBLESHOOTING.md        gotchas, symptoms, fixes
RESTORE.md                recovering the agent after the box dies
AGENTS.md                 operating guide for whoever touches the running server
TODO.md                   open work
BACKLOG.md                closed work, one line per item under dated headings
```

## Security model

- SSH: keys only, no root, no passwords, `AllowUsers` limited to the admin, fail2ban on.
- The agent user is unprivileged: no sudo, no SSH login, not in the `docker` group
  (that group is root-equivalent).
- Secrets live only in `/home/<AGENT_USER>/.hermes/` (`.env`, `auth.json`, the Google JSON files,
  `enablebanking/`) and in `/etc/hermes-backup.env` and `/etc/hermes-alert.env`, all `0600`, never in
  this repo. `vars.example.env` holds a **public** key by design.
- Destructive shell commands and outbound actions stay behind Hermes' approval flow. With
  `approvals.mode: manual` (SETUP.md §4) you confirm the risky ones in chat; by default a model decides.
- `hermes send` can push a Telegram message without the model in the loop, which is what the
  scheduled jobs and any "alarm" use.

## What is not in this repo

- No `.env`, no tokens, no OAuth client secret, no private keys, no chat IDs.
- No personal data: personal projects, kept on the box under `~/jobs`, are deliberately excluded.
- `vars.env`, `jobs/` and every `*.env` except the examples are git-ignored.

## Notes

- Hermes is updated by hand with `hermes update` (steps in AGENTS.md), which overwrites anything you
  patch inside `~/.hermes/hermes-agent/`. Keep local changes in `~/.hermes/skills/` or in this repo instead.
- Verified on our box: bootstrap, harden-ssh, install-hermes, install-tectonic, Telegram gateway,
  Google OAuth (read mail, write events), Groq STT, Edge TTS, cron delivery, `hermes send`, the
  nightly B2 backup (65 runs) and the restore drill (last on 2026-12-01).

MIT licensed.
