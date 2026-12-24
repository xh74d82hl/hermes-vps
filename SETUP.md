# SETUP — from a fresh VPS to a talking agent

Every command below is something we actually ran, in this order, on Debian 13. Replace
`<IP>`, `<ADMIN_USER>`, `<AGENT_USER>` (default `hermes`) and `<CHAT_ID>` with your values.

Two rules for the whole document:

- **Never paste a secret into a chat, a shell history or a file in this repo.** Use the
  `read -rsp` recipe in §4/§6.
- Run agent-side commands as the agent user, with its runtime dir, or the user service is
  invisible to you:

```bash
sudo -iu <AGENT_USER> env HOME=/home/<AGENT_USER> XDG_RUNTIME_DIR=/run/user/$(id -u <AGENT_USER>) bash -l
```

---

## 1. Base VPS (~10 min)

On your laptop, in the repo:

```bash
cp vars.example.env vars.env
$EDITOR vars.env        # ADMIN_USER, ADMIN_SSH_PUBKEY (a PUBLIC key), AGENT_USER, TIMEZONE
rsync -a --exclude .git ./ root@<IP>:/opt/hermes-vps/     # vars.env goes too: bootstrap.sh needs it
ssh root@<IP> 'cd /opt/hermes-vps && ./bootstrap.sh'
```

Keep `AGENT_USER=hermes` and the path `/opt/hermes-vps`: `resource-guard.sh`, `health-digest.sh`,
`gateway-watch.sh`, `notify.sh` and `hermes-bank-sync.service` have them written in. To update the box with `git pull`
later, put a git clone there instead of this copy (see RESTORE.md).

`bootstrap.sh` is idempotent. It installs packages, creates the admin user with your key and
passwordless sudo, creates the agent user with **no** sudo/SSH, enables linger for its user
services, adds swap, enables ufw (deny in, SSH only), fail2ban and unattended upgrades.

Verify, **in a new terminal**:

```bash
ssh <ADMIN_USER>@<IP>          # must work, by key
sudo ufw status                # only 22/tcp
free -h                        # swap present
sudo fail2ban-client status sshd
```

Only now lock SSH down:

```bash
sudo /opt/hermes-vps/scripts/harden-ssh.sh
```

Verify from another terminal: `ssh -o PubkeyAuthentication=no root@<IP>` must be refused.
The script tests the whole configuration first: if `sshd` refuses it, nothing changes.

> The repo lives in `/opt/hermes-vps` and is readable by the admin user — that is how you run
> the next scripts without copying files around.

---

## 2. Hermes Agent (~10 min)

```bash
sudo /opt/hermes-vps/scripts/install-hermes.sh
```

The script downloads the installer, prints its SHA256 so you can glance at it, then runs it
non-interactively **as the agent user**. Then switch to that user and finish configuration:

```bash
sudo -iu <AGENT_USER> env XDG_RUNTIME_DIR=/run/user/$(id -u <AGENT_USER>) bash -l
hermes setup              # provider + model
hermes auth add <provider> --type api-key   # hidden prompt, e.g. opencode-go
hermes gateway install    # creates the systemd USER service
systemctl --user status hermes-gateway
```

Check that it comes back after a reboot (`sudo reboot`, then `systemctl --user status
hermes-gateway` again — linger was enabled in step 1).

Provider keys live in `~/.hermes/auth.json` (managed by `hermes auth`), other secrets in
`~/.hermes/.env`; both `0600`. Keep them that way:

```bash
ls -l ~/.hermes/.env ~/.hermes/auth.json   # -rw------- 
```

---

## 3. Chat model

`hermes setup` writes a `model:` block into `~/.hermes/config.yaml`. The shape is one primary and a
list of fallbacks, tried in order. Ours, as an example rather than the only choice:

```yaml
model:
  default: "gpt-6-luna"
  provider: "openai-codex"

fallback_providers:
  - provider: "opencode-go"
    model: "deepseek-v4.1-flash"
```

Every provider in the chain needs its own credential: `hermes auth list` shows which ones have it.
With `opencode-go` as the primary, the `model:` block also carries
`base_url: "https://opencode.ai/zen/go/v1"`.

One more setting in the same file, before you schedule anything:

```yaml
cron:
  wrap_response: false
```

Otherwise every scheduled message arrives with a header that contains the job name, and the name of
a reminder job contains its id.

Notes that cost us time:

- `model.default` (not `model.name`). `hermes config check` validates the file — run it after
  every edit.
- A cheap model is fine for chat but noticeably weaker at multi-step tool use; keep a stronger
  one as primary and the cheap one as fallback (or vice versa).
- An `opencode-go` key is a credential, not an env var: add it with
  `hermes auth add opencode-go --type api-key`, which stores it in `~/.hermes/auth.json`.
  Do not put it back into `.env`; the pool reads it from `auth.json` and `hermes auth list`
  shows its health.
- Test a model without touching the gateway:

```bash
hermes -z "Reply with exactly: model ok"
hermes -z "Rispondi solo: funziona" --provider opencode-go -m deepseek-v4.1-flash   # a fallback, by name
```

- Model changes are read per turn, but `model.provider`/`base_url` changes want a gateway
  restart: `hermes gateway restart`.

---

## 4. Telegram (~5 min)

1. In Telegram, talk to [@BotFather](https://t.me/BotFather): `/newbot`, pick a name and a
   username, copy the token (`123456789:AA...`).
2. Store the token **without putting it in your shell history**:

```bash
sudo -iu <AGENT_USER> bash -s <<'EOF'
read -rsp 'Telegram bot token: ' T </dev/tty; echo    # /dev/tty: stdin is this heredoc
cp -a ~/.hermes/.env ~/.hermes/.env.bak.$(date +%s)
if grep -q '^TELEGRAM_BOT_TOKEN=' ~/.hermes/.env; then
  sed -i "s|^TELEGRAM_BOT_TOKEN=.*|TELEGRAM_BOT_TOKEN=$T|" ~/.hermes/.env
else
  printf 'TELEGRAM_BOT_TOKEN=%s\n' "$T" >> ~/.hermes/.env
fi
chmod 600 ~/.hermes/.env; echo saved
EOF
```

3. Restart and DM the bot (`/start`). The bot refuses unknown users by default: it answers with
   a **pairing code**. Approve it:

```bash
hermes pairing list                 # shows the pending request + your Telegram user id
hermes pairing approve telegram <code>
```

4. Optional: make that chat the default delivery target so `--deliver telegram` (no chat id)
   works. Either `/set-home` inside the chat, or `hermes send --list telegram` to read the id.

5. Verify delivery without involving the model:

```bash
hermes send -t telegram:<CHAT_ID> "delivery test $(date '+%H:%M')"
```

6. Decide who approves risky commands. By default (`smart`) a model does, and asks you only when in
   doubt. To confirm each one yourself in chat, add this to `~/.hermes/config.yaml` (also in
   `examples/config.snippets.yaml`):

```yaml
approvals:
  mode: manual
```

   Answer **once** rather than **always**: "always" on an inline script also allows later ones, which
   you have not read. Scheduled jobs are not affected: nobody is there to answer, so they follow
   `cron_mode`, which is `deny` by default.

---

## 5. Gmail + Calendar (~20 min, optional)

This uses **your own** OAuth client, so no third-party app ever holds your mail. Scopes we
grant: `gmail.readonly`, `calendar.readonly`, `calendar.events` — read mail, read calendars,
create/modify events. With these, nothing can send or delete mail. Tasks and notes are covered at
the end of this section, if you want them.

### Our own copy of the Google skill

`skills/google-workspace` is the Hermes skill with our changes, and `install-google.sh` installs it:

- **Narrower scopes.** The stock skill asks for `gmail.send`, `gmail.modify`, full `drive`, `contacts`
  and `spreadsheets`. Ours asks only for the scopes in this section.
- **Google Tasks.** The stock skill has no `tasks` commands, and `hermes-remind` needs them.
- **Hermes 1.x no longer bundles the skill**: there it is an optional one. Do not install the stock
  copy over ours.

Your own rules go in `references/personal.md`, beside the installed skill: what the brief should look
at, what the agent may write without asking. The skill reads that file first and it wins over the
general text. It exists only on the box: git ignores it, `install-google.sh` and `verify-deploy.sh`
leave it alone, and the nightly backup saves it with the rest of `~/.hermes`.

### Steps

1. <https://console.cloud.google.com> → new project (e.g. `hermes-agent`).
2. **APIs & Services → Library**: enable **Gmail API** and **Google Calendar API**.
3. **OAuth consent screen**: User type *External*, app name `hermes`, your address as support
   contact, and add **yourself** as a test user.
   Scopes: `.../auth/gmail.readonly`, `.../auth/calendar.readonly`, `.../auth/calendar.events`, plus
   the three under *Tasks and notes* if you want them.
4. **Credentials → Create credentials → OAuth client ID → Desktop app** → download the JSON.
5. Install the `hermes-python` wrapper, which finds the interpreter that has the Google libraries
   (`install-reminders.sh` in §9 installs it too):

```bash
# as the agent user
install -D -m 755 /opt/hermes-vps/examples/hermes-python ~/.local/bin/hermes-python
~/.local/bin/hermes-python -c 'print("ok")'   # if no venv has the libraries, it prints the install command
```

   Then the skill:

```bash
# as the admin
sudo bash /opt/hermes-vps/scripts/install-google.sh
```

   A new Hermes 1.x has no copy of the skill, so that is all. If the installer stops with
   `edited on the box`, another copy is already there: the stock one, or one with your own edits. Look
   at the difference with the command it prints, then replace it with
   `sudo env FORCE=1 bash /opt/hermes-vps/scripts/install-google.sh`.

   Then copy the JSON to the VPS and register it (the file is a credential: `0600`):

```bash
# on the laptop
scp ~/Downloads/client_secret_*.json <ADMIN_USER>@<IP>:gs.json

# on the VPS, as the admin: full paths, because here ~ is the admin's home
sudo install -m 600 -o <AGENT_USER> -g <AGENT_USER> ~/gs.json /home/<AGENT_USER>/gs.json && rm ~/gs.json
sudo -u <AGENT_USER> env HOME=/home/<AGENT_USER> /home/<AGENT_USER>/.local/bin/hermes-python \
  /home/<AGENT_USER>/.hermes/skills/productivity/google-workspace/scripts/setup.py \
  --client-secret /home/<AGENT_USER>/gs.json
sudo rm /home/<AGENT_USER>/gs.json
```

6. Authorize and verify:

```bash
# as the agent user
~/.local/bin/hermes-python ~/.hermes/skills/productivity/google-workspace/scripts/setup.py --auth-url
# open the URL, approve, copy the code, then:
~/.local/bin/hermes-python ~/.hermes/skills/productivity/google-workspace/scripts/setup.py --auth-code <CODE>
~/.local/bin/hermes-python ~/.hermes/skills/productivity/google-workspace/scripts/setup.py --check        # AUTHENTICATED
~/.local/bin/hermes-python ~/.hermes/skills/productivity/google-workspace/scripts/setup.py --check-live   # LIVE_CHECK_OK
```

   The consent page lists all six scopes. If you do not want tasks and notes, untick those three:
   `--check` then says `AUTHENTICATED (partial)`, which still counts as valid.

7. **Publish the app** (OAuth consent screen → *Publish app*). While the app stays in
   *Testing*, Google expires the refresh token after **7 days** and you re-authorize weekly.
   Publishing with restricted scopes keeps showing an "unverified app" warning — acceptable for
   personal use; full verification (CASA review) is only needed to distribute it publicly.
8. **Turn the hosted connectors off.** Hermes 1.x brings its own app connectors (through Nous Portal)
   and a `connections` toolset, both on by default. The agent then asks the hosted Google Calendar,
   which is not linked, instead of this skill: it says the calendar is not connected, or finds
   "0 events" in a full week. The setting alone is not enough, the toolset has to go too. In
   `~/.hermes/config.yaml` (inside `tools:` if it is already there):

```yaml
tools:
  connectors:
    enabled: false
```

```bash
# as the agent user
hermes config check
hermes tools disable connections --platform telegram
hermes tools disable connections --platform cli
hermes gateway restart
```

9. Enable the skill and try it in chat: *"what's on my calendar tomorrow"*, *"add lunch with
   Anna on Friday at 13:00"*, *"any unread mail from my bank?"*. Then ask *"how many events do I have
   in the next 7 days, today included?"*: the answer must be the number this prints.

```bash
~/.local/bin/hermes-python ~/.hermes/skills/productivity/google-workspace/scripts/google_api.py \
  calendar list --calendar all --start "$(date +%F)" --end "$(date -d '7 days' +%F)" | jq length
```

### Tasks and notes (optional)

Mail and calendar are enough for the daily brief. If you also want the agent to manage reminders
and notes, add three scopes and switch on three APIs. Both steps are required: a scope lets the
agent ask, the API lets Google answer.

1. **Enable the APIs** — <https://console.cloud.google.com/apis/library>, press **Enable** on each:
   - Google Tasks API
   - Google Docs API
   - Google Drive API

2. **Add the scopes** to the consent screen of step 3 above (the skill already asks for them):

   ```
   https://www.googleapis.com/auth/tasks
   https://www.googleapis.com/auth/documents
   https://www.googleapis.com/auth/drive.file
   ```

3. **Authorize again** (steps 6–7). The consent screen re-asks for the permissions you already
   granted; that is how Google refreshes the grant.

4. **Use it**:

   ```bash
   GAPI="$HOME/.local/bin/hermes-python $HOME/.hermes/skills/productivity/google-workspace/scripts/google_api.py"
   $GAPI tasks lists                                     # your task lists
   $GAPI tasks list                                      # open tasks
   $GAPI tasks create --title "Call the accountant" --due 2026-11-02
   $GAPI tasks complete TASK_ID
   $GAPI docs create --title "Note: tax 2026" --body "first line"
   $GAPI docs append DOC_ID --text "follow-up"
   $GAPI drive search "name contains 'Note:'" --raw-query
   ```

The due date is `YYYY-MM-DD`; Tasks keeps no hour, so anything that must ring at one is a reminder
(§9). Notes are ordinary Google Docs, titled `Note: ...` so a search finds
them. Google Keep has no API for personal accounts and cannot be used.

The `drive.file` scope only exposes files the agent created itself, so a search never finds your
existing documents. The `documents` scope is wider: the agent can read and edit any Doc whose link it
is given. Untick it on the consent page if you do not want that.

The two files that matter afterwards:

| Path | What |
|---|---|
| `~/.hermes/google_client_secret.json` | the OAuth client (`0600`) |
| `~/.hermes/google_token.json` | the live grant + refresh token (`0600`) |

Deleting the client **in the console** breaks the grant. Deleting the JSON you downloaded on
your laptop is harmless — the VPS copy is the one in use.

---

## 6. Voice (~15 min, optional)

Speech in uses Groq's Whisper endpoint (free tier, no card). Speech out uses Microsoft Edge
neural voices (free, no account). `ffmpeg` is only there to repackage MP3 into the Ogg/Opus a
Telegram *voice bubble* requires.

1. Install the OS + Python pieces:

```bash
sudo /opt/hermes-vps/scripts/install-voice.sh
```

It installs `ffmpeg`, then `edge-tts` into the interpreter the gateway actually runs (the
`~/.hermes/tools/python-*/` one, **not** the system Python).

2. Groq key (free): <https://console.groq.com> → API Keys → create. Store it like the Telegram
   token, with `GROQ_API_KEY` instead of `TELEGRAM_BOT_TOKEN`.

3. Add the config (see `examples/config.snippets.yaml`):

```yaml
stt:
  enabled: true
  provider: "groq"
  language: "it"          # or "" for auto-detect

tts:
  provider: "edge"
  edge:
    voice: "it-IT-ElsaNeural"

voice:
  auto_tts: false         # no automatic voice replies; opt in per chat with /voice
```

4. Enable the toolsets for Telegram and restart:

```bash
hermes tools enable stt tts --platform telegram
hermes config check
hermes gateway restart
```

5. Send the bot a voice note. Expected: it transcribes and answers **in text**.

### The three voice modes

| Command (in the chat) | Behaviour |
|---|---|
| *(default)* | voice in → text out |
| `/voice on` | voice in → voice out, text stays text |
| `/voice tts` | everything gets a voice reply ("show" mode) |
| `/voice off` | back to text only |

`auto_tts: false` plus an empty `~/.hermes/gateway_voice_mode.json` means *nothing* is voiced
unless you ask. This matters: with `auto_tts: true` the gateway ends up voicing typed messages
too, which is how we got doubled voice+text replies.

### Voice on demand, and for scheduled jobs

Any job or script can push a voice note, independent of chat mode:

```bash
P="$(printf '%s\n' ~/.hermes/tools/python-*/bin/python3 | sort -V | tail -n 1)"   # the newest
"$P" -m edge_tts --voice it-IT-ElsaNeural --text "Buongiorno." --write-media /tmp/a.mp3
ffmpeg -y -loglevel error -i /tmp/a.mp3 -c:a libopus -b:a 48k /tmp/a.ogg
hermes send -t telegram:<CHAT_ID> "MEDIA:/tmp/a.ogg"
```

That is also the whole recipe for an alarm clock: cron + the three lines above, no model call.
(Telegram voice notes notify but don't auto-play; a *ringing* alarm needs a real phone call.)

### Voice gotchas

- Latency per turn is roughly `STT 1–2 s + model 2–5 s + TTS 1–2 s` — walkie-talkie, not a call.
- `whisper-large-v3-turbo` is fast but invents words on quiet/mumbly audio;
  `whisper-large-v3` (`stt.groq.model`) is ~1–2 s slower and noticeably more accurate. Keep the
  `language` hint set; auto-detect misreads short clips.
- Cloud STT uploads your audio to Groq, and TTS sends reply text to Microsoft. Self-hosting both
  is possible (faster-whisper + Piper) at the cost of CPU/RAM — a 2 vCPU box can only afford
  `base`/`small`.

---

## 7. The 07:00 brief (~5 min)

A cron job inside Hermes, delivered to Telegram, using the Google skill:

```bash
hermes cron create "0 7 * * *" "$(cat /opt/hermes-vps/examples/morning-brief.md)" \
  --name morning-brief \
  --deliver telegram:<CHAT_ID> \
  --skill google-workspace
```

No `--model`: the job then follows the main model and its fallbacks (§3). A pinned one has none.

Then:

```bash
hermes cron list                 # schedule, next run, delivery target, last result
hermes cron run <id>             # run it on the next scheduler tick
hermes cron runs <id>            # history, ok/failed
```

The other three jobs, once their layers are installed (`brief-voice` needs §6 and §9, the finance
ones need §10). `--deliver telegram` without a chat id needs the home chat of §4, step 4:

```bash
# the same brief, rewritten for listening and sent as a voice note
hermes cron create "15 7 * * *" \
  "Esegui la skill voice-brief sull'ultimo brief del mattino e rispondi solo con quello che la skill prescrive." \
  --name brief-voice --skill voice-brief --deliver telegram

# Monday: classify the new merchants, then reconcile, review, report
hermes cron create "0 8 * * 1" \
  "Esegui finance-ledger literals, poi classifica i nuovi esercenti con finance-ledger enrich --limit 15 e classify-batch, poi esegui sempre finance-ledger reconcile, review e report. Chiudi con tre righe: quanti aperti, quanto non classificato, esito della riconciliazione." \
  --name finance-weekly --skill finance --deliver telegram

# 1st of the month: recurring charges and anomalies. No model: the script's output is the message,
# the text is only a description
hermes cron create "0 9 1 * *" "Addebiti ricorrenti e anomalie di categoria" \
  --name finance-insights --no-agent --script finance-insights.sh --deliver telegram
```

`brief-voice` reads the output of the job named `morning-brief`: keep that name.

Notes:

- Delivery is independent of chat sessions: a `/clear` or a new session does not change where
  the job posts. Hard-coding `telegram:<CHAT_ID>` is more predictable than `--deliver origin`.
- If the job needs a voice note, drop `--deliver` text output and add a `--script` that writes
  the audio and calls `hermes send ... MEDIA:` (see §6).
- Posting a message and you typing at the same second is fine — two separate chat messages.

---

## 8. Backups (~10 min, optional but recommended)

Restic, client-side encrypted, to Backblaze B2 or any S3-compatible bucket (Hetzner, Wasabi,
Cloudflare R2, MinIO, real AWS S3).

It needs restic 0.16 or later (`restic version`); `setup-backup.sh` stops before writing anything if it
is older. Debian 13 and Ubuntu 24.04 have it. On Debian 12 and Ubuntu 22.04 install one from
[restic's own releases](https://github.com/restic/restic/releases).

1. Create a **private** bucket and an application key limited to that bucket (read/write;
   delete permission optional).
2. On the VPS:

```bash
sudo cp /opt/hermes-vps/backup.example.env /etc/hermes-backup.env
sudo chmod 600 /etc/hermes-backup.env
sudo nano /etc/hermes-backup.env        # repository URL, key id, app key, restic passphrase
sudo /opt/hermes-vps/scripts/setup-backup.sh
```

The script writes `/usr/local/sbin/hermes-backup`, dumps live SQLite databases safely, and
installs a nightly timer at 03:30 with a random delay. The unit caps a run at `TimeoutStartSec=2h`:
a unit that hangs on a dead network never fails, so it would never alert either.

Every run saves the agent's `~/.hermes` and, when it exists, its `~/jobs` folder. A box without
`~/jobs` is normal: no failure, no alert.

Extra paths come from `BACKUP_EXTRA_PATHS` in `vars.env` and are **expanded into the
generated script** at that moment, so editing `vars.env` alone changes nothing: re-run
`scripts/setup-backup.sh`. The per-box `vars.env` sits outside `~/.hermes`; list it in
`BACKUP_EXTRA_PATHS` as `/opt/hermes-vps/vars.env` if you want it recoverable. Use full paths: the
script runs as root, so `~` is root's home. A listed path that does not exist makes the run fail
and alert, after everything else has been saved.

3. Verify:

```bash
sudo systemctl start hermes-backup.service
sudo systemctl status hermes-backup.service
sudo bash -c 'set -a; . /etc/hermes-backup.env; set +a; restic snapshots'
systemctl list-timers | grep hermes-backup
```

4. Close the one hole the server cannot close by itself — **a dead VPS sends no alert**.
   Create a free check at [healthchecks.io](https://healthchecks.io) (20 checks, no card), set
   its period to 1 day and a grace of 2 hours, enable the email and/or Telegram integration, then
   put its ping URL in `/etc/hermes-backup.env`:

   ```bash
   sudo nano /etc/hermes-backup.env      # HEARTBEAT_URL=https://hc-ping.com/<uuid>
   ```

   The backup now pings `/start` when it begins, the bare URL on success and `/fail` on error.
   If none arrives, the external service tells you — exactly the case the local alert channel
   cannot cover. It is one `curl`: no model, no tokens.

5. Do one **test restore** into a private directory before you trust it (the first commands of
   *Restore everything* in RESTORE.md). After that the quarterly drill does it for you, and a monthly
   check reads the whole repository: both come with `install-ops.sh` (§11).

> `RESTIC_PASSWORD` is the only key to the backup. Lose it and the data is gone forever.
> Store it in your password manager, not only on the VPS.
> Read the whole `/etc/hermes-backup.env` once in your own terminal and store it there, never through a chat or an agent session.

Repository URL examples:

| Provider | `RESTIC_REPOSITORY` |
|---|---|
| Backblaze B2 | `s3:https://s3.eu-central-003.backblazeb2.com/YOUR-BUCKET/hermes` |
| Hetzner | `s3:https://nbg1.your-objectstorage.com/YOUR-BUCKET/hermes` |
| Cloudflare R2 | `s3:https://<account>.r2.cloudflarestorage.com/YOUR-BUCKET/hermes` |
| AWS S3 | `s3:s3.eu-south-1.amazonaws.com/YOUR-BUCKET/hermes` |

---

## 9. Reminders (~10 min, optional)

"Remind me to call the dentist tomorrow at 9" should ask once if the time is missing, land
somewhere you can see it, and actually fire. Three things have to agree, so one command writes all
three:

| Part | What it is | Why |
|---|---|---|
| clock | a `hermes cron` **one-shot** job, `--no-agent` | fires without the model, so a reminder survives an expired login or an empty quota |
| mirror | Google **Calendar** event (with a real popup reminder) when it has a time, Google **Task** when it only has a day | the phone rings from Calendar; Tasks is the list |
| ledger | `~/.hermes/reminders.db` | so `done` / `snooze` / `rm` act on all three: `snooze` moves the event and the Task's date, `rm` deletes both, `done` completes the Task and deletes an event still in the future |

The split is not a preference. The Google Tasks API stores **the date only** — it discards the
time and has no reminder field — so a Task can never ring at 15:30. A Calendar event can.

```bash
sudo bash /opt/hermes-vps/scripts/install-reminders.sh
```

That installs `/usr/local/bin/hermes-remind`, the CLI at `~/.hermes/scripts/hermes-remind.py`,
`~/.local/bin/hermes-python`, the `reminders` skill that teaches the agent to ask instead of
guessing, and the scripts and skill of the voice brief.

`--at` takes an ISO timestamp, which `date -Iseconds` prints, or `in 20m` / `in 2h` / `in 1d`:

```bash
hermes-remind new --text "chiamare il dentista" --at "$(date -d 'tomorrow 09:00' -Iseconds)"
hermes-remind new --text "rinnovare il passaporto" --at "$(date -d '09:00 7 days' -Iseconds)" --mirror task
hermes-remind new --text "togliere la pasta" --at "in 9m" --mirror none --voice
hermes-remind list
hermes-remind snooze dentista 1h     # a word from the text, or the r-xxxx id from the list
hermes-remind done dentista
```

Verify with a real one, two minutes out — and then restart the gateway before it fires, to see the
late path:

```bash
hermes-remind new --text "prova" --at "in 2m" --mirror none
hermes gateway restart          # or stop, wait past the time, start
hermes-remind list              # the row goes pending → fired
hermes cron list                # the job is named remind:r-xxxx
```

What it does not do: recurring reminders (`hermes cron create "every monday 9am"` instead), and
phone calls — a Telegram bot can only send a message or a voice note.

## 10. Statements (optional)

Send a bank statement PDF to the bot and get a reconciled ledger plus a dashboard. The
import is idempotent (same file twice changes nothing) and refuses to lie: every amount
is taken from the running **saldo** chain, not from a guess about columns, and a
statement that does not add up is stored as unreconciled instead of producing
confident wrong totals.

```bash
sudo apt-get install -y poppler-utils      # pdftotext
sudo bash /opt/hermes-vps/scripts/install-finance.sh
```

It also installs the skills for what arrives in the chat: `intake` for documents and `link-librarian` for
links to keep.

Then just send the PDF in chat. The reply is three lines (period, reconciled, spend);
the merchant classification runs in a separate one-shot job so the chat does not sit
there for minutes.

```bash
finance-ledger list                 # statements imported, with reconcile status
finance-ledger report               # rebuild the dashboard
finance-ledger pending              # merchants not classified yet
finance-ledger enrich --limit 15    # pending + web evidence, a different batch each time
finance-ledger known                # export what is already decided
```

The dashboard is a local file, never exposed: the agent attaches `dashboard.html` in chat, or you copy it:
`ssh agent 'sudo -n cat /home/hermes/.hermes/finance/dashboard.html' > dashboard.html`

**Merchant research needs a search key.** Brave's free tier is gone; Tavily gives 1.000
credits a month without a card. Put `TAVILY_API_KEY=` in `/home/<agent>/.hermes/.env`.
With a key, a company's ATECO code is looked up and mapped to a category (47.11 ->
Spesa, 56.x -> Bar e ristoranti, 47.26 -> Smoking); without one, only names whose trade
is in the name are classified and the rest stay open.

Data stays on the box, 0600, in `/home/<agent>/.hermes/finance/`: `finance.db`,
`known-merchants.md`, `preferences.md` (domain rules read by the skill) and
`internal.json` (your own name and other banks, so their transfers count as internal;
keep it out of the repo).

Optional, the bank feed: with an Enable Banking application (free in restricted mode) you
can pull transactions weekly instead of waiting for a statement. It gives date, amount,
merchant and the same transaction UUID the PDF prints, so most rows match on their own,
and the others by amount and date, one to one. `finance-ledger reconcile` lists what only the bank has. It does **not** give the time of day or the bank's
own category: Revolut leaves both fields empty. `finance-ledger bank-auth` prints the consent
link, `finance-ledger bank-session <code>` stores it, `finance-ledger bank-sync` pulls. The
consent lasts about six months and the daily guard warns three weeks before it expires.

Limits: the parser understands Revolut's Italian statement layout. Other banks need
their own parser. Partial months are flagged, pocket/deposit moves are excluded from
spending, and a category is only assigned with evidence.

## 11. Failure alerts (~5 min, optional)

systemd can run a script when a unit fails, which is how you learn that a backup died without
checking the box every morning. The sender is plain `curl` against the Telegram Bot API, not
`hermes send`: when something is broken, the gateway may be part of what is broken.

Use a **dedicated bot** so alerts land in their own chat, can be muted separately, and survive the
main bot being reconfigured or revoked.

1. Telegram → **@BotFather** → `/newbot`, username ending in `bot`. Copy the token, then **press
   Start** in the new bot's chat (a bot cannot message you first).
2. Install the units:

   ```bash
   sudo /opt/hermes-vps/scripts/install-alerts.sh
   ```

   It installs `/usr/local/sbin/hermes-alert`, the `hermes-alert@.service` template, and a drop-in
   that makes `hermes-backup.service` call it on failure.

3. Fill in the credentials — `0600 root:root`, never in this repo:

   ```bash
   sudo nano /etc/hermes-alert.env     # ALERT_BOT_TOKEN, ALERT_CHAT_ID (your numeric user id)
   ```

4. Test both paths. First the sender, then a unit that really fails:

   ```bash
   sudo hermes-alert hermes-backup.service
   cat > /tmp/alert-test.service <<'EOF'
   [Unit]
   OnFailure=hermes-alert@%n.service
   [Service]
   ExecStart=/bin/false
   EOF
   sudo cp /tmp/alert-test.service /etc/systemd/system/ && sudo systemctl daemon-reload
   sudo systemctl start alert-test.service; sleep 5
   journalctl -u 'hermes-alert@*' -n 10 --no-pager
   sudo rm /etc/systemd/system/alert-test.service && sudo systemctl daemon-reload
   ```

   Two messages should arrive in the new bot's chat. The second one proves the `OnFailure` hook, not
   just the script.

What this covers: a failed system unit, with the time and the last 8 journal lines, deduplicated to one message
per unit per 5 minutes (for the gateway watch, which runs every 5 minutes, one per fault per 6 hours).
When Telegram cannot be reached, systemd tries again until the message leaves, at most an hour apart; `doctor.sh`
shows what is still waiting.
What it does not cover: the gateway, a user service, which has the watch below; and the VPS being dead, or the
timer never firing — for that, have the backup ping an external heartbeat service on success and
alert on silence.

The checks are one installer: the gateway watch every 5 minutes, the daily guard, the weekly health
digest, the monthly backup check and the quarterly restore drill.

```bash
sudo bash /opt/hermes-vps/scripts/install-ops.sh
```

The gateway watch writes to the agent's own chat: one message when the gateway is stopped, or running
but frozen or cut off from Telegram, for two checks in a row, and one when it has been back for two. To
see both, stop the gateway, wait for the message (up to ten minutes), then start it again and wait as
long:

```bash
sudo -iu <AGENT_USER> env XDG_RUNTIME_DIR=/run/user/$(id -u <AGENT_USER>) systemctl --user stop hermes-gateway
sudo -iu <AGENT_USER> env XDG_RUNTIME_DIR=/run/user/$(id -u <AGENT_USER>) systemctl --user start hermes-gateway
```

Where backups are configured, run the full check once now: until the first good one, `doctor.sh` warns
that the repository was never verified.

```bash
sudo systemctl start hermes-backup-check.service
```

## 12. Final checklist

```bash
sudo /opt/hermes-vps/scripts/doctor.sh
```

…covers the same things by hand:

- [ ] `ssh -o PubkeyAuthentication=no root@<IP>` refused; `ufw status` = SSH only
- [ ] reboot → `systemctl --user status hermes-gateway` is `active (running)`
- [ ] Telegram text round-trip works
- [ ] voice note → transcribed, answered in text
- [ ] `hermes send -t telegram:<CHAT_ID> "test"` works with no model involved
- [ ] `hermes cron list` shows `morning-brief`, next run 07:00, last run `ok`
- [ ] `hermes pairing list` shows only you
- [ ] `restic snapshots` shows a snapshot; test restore succeeded
- [ ] a failing unit produces a Telegram alert, and so does a gateway left stopped (section 11)
- [ ] a statement PDF sent in chat imports, reconciles and renders a dashboard
- [ ] `hermes-remind new --text "prova" --at "in 2m"` arrives, and `hermes-remind done <id>` clears it
- [ ] `~/.hermes/.env`, `google_token.json`, `/etc/hermes-backup.env` are all `0600`

---

## 13. Order of operations that avoids pain

1. Base OS + hardening **before** installing anything that runs as a service.
2. Hermes + gateway **before** Telegram/Google/voice: every later step is "edit config, restart,
   test in chat".
3. Telegram early — it is your only feedback channel for the rest.
4. Google last among the "online" pieces: it has the most clicks and a 7-day trap if you forget
   to publish the app.
5. Backups after everything works, then never touch the box without checking `restic snapshots`
   the day after.
