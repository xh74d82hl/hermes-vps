# RESTORE — getting your agent back after the box dies

**Essential, cannot be recreated:** `RESTIC_PASSWORD`, from your password manager. Without it
every snapshot is noise.

**Needed, but you can recreate it** by logging in to the storage provider:

- the application key (`keyID` + `applicationKey`): make a new one if the old one is lost
- the repository URL: bucket and region are visible there

**Not needed to recover data, only convenient.** These live in `/etc`, which is not in the snapshot:

- the alert bot token: @BotFather shows it again under `/mybots`; the chat id is your Telegram
  user id
- the heartbeat URL: it is in the heartbeat service's dashboard

Everything else is reproducible from this repo and the snapshot.

While the box is alive, read `/etc/hermes-backup.env` once in your own terminal (`sudo cat`) and
store the whole file in the password manager: it holds the passphrase, the key, the repository URL
and the heartbeat URL. Never pass it through a chat or an agent session.

## On a fresh VPS

As root on the new box, get the repo as a **git clone** (later updates arrive with `git pull`). On Debian
12 and Ubuntu 22.04 the packaged restic is too old for `setup-backup.sh`, which needs 0.16: take one from
[restic's own releases](https://github.com/restic/restic/releases).

```bash
ssh root@<IP>
apt-get update && apt-get install -y git restic
git clone https://github.com/xh74d82hl/hermes-vps.git /opt/hermes-vps

# the backup credentials: an empty 0600 file first, then the lines below
install -m 600 /dev/null /etc/hermes-backup.env
nano /etc/hermes-backup.env
```

```
RESTIC_PASSWORD=<from your password manager>
AWS_ACCESS_KEY_ID=<B2 keyID>
AWS_SECRET_ACCESS_KEY=<B2 applicationKey>
RESTIC_REPOSITORY=s3:https://s3.<REGION>.backblazeb2.com/<BUCKET>/hermes
HEARTBEAT_URL=<ping URL, or leave it empty>
```

```bash
# what is in there?
bash -c 'set -a; . /etc/hermes-backup.env; set +a; restic snapshots'
```

`restic snapshots` lists one line per night. Pick the last good one (or a specific id) and use it
instead of `latest` below if you need to.

`bootstrap.sh` needs `vars.env`, which is not in git. If `BACKUP_EXTRA_PATHS` listed it, it is in
the snapshot; otherwise this opens the example for you to fill in:

```bash
cd /opt/hermes-vps
bash -c 'set -a; . /etc/hermes-backup.env; set +a; restic dump latest /opt/hermes-vps/vars.env' > vars.env \
  || { cp vars.example.env vars.env; nano vars.env; }
cat vars.env
```

Then the base box:

```bash
./bootstrap.sh
chown -R <ADMIN_USER>:<ADMIN_USER> /opt/hermes-vps     # the admin runs `git pull` here
```

In a **new terminal**, as the admin. The login must work before root is locked out:

```bash
ssh <ADMIN_USER>@<IP>
sudo /opt/hermes-vps/scripts/harden-ssh.sh

# Hermes itself is downloaded, not restored. Press Enter when the script waits.
sudo /opt/hermes-vps/scripts/install-hermes.sh
sudo -iu <AGENT_USER> env XDG_RUNTIME_DIR=/run/user/$(id -u <AGENT_USER>) hermes gateway install
```

Skip `hermes setup`: the configuration comes back with the snapshot.

## Restore everything

As the admin, in one terminal (`$R` is used until the end):

```bash
# private and owned by root: the snapshot holds every token the agent has
R="$(sudo mktemp -d)"; echo "$R"
sudo bash -c 'set -a; . /etc/hermes-backup.env; set +a; restic restore latest --target "$1"' _ "$R"
```

The tree comes back as `$R/home/<AGENT_USER>/.hermes/...`, which is deliberate: you inspect it
(`sudo ls -la "$R/home/<AGENT_USER>/.hermes"`) before anything overwrites a live directory.

```bash
# Hermes must not be running while you swap its home
sudo -iu <AGENT_USER> env XDG_RUNTIME_DIR=/run/user/$(id -u <AGENT_USER>) systemctl --user stop hermes-gateway
sudo rsync -a "$R/home/<AGENT_USER>/.hermes/" /home/<AGENT_USER>/.hermes/
sudo chown -R <AGENT_USER>:<AGENT_USER> /home/<AGENT_USER>/.hermes
```

**The databases are not in that tree.** State, sessions, reminders and the ledger are saved as
dumps, so put each one back before starting the gateway:

```bash
A=<AGENT_USER>
for pair in \
  state:state shared-state:shared-state kanban:kanban projects:projects reminders:reminders \
  cron_deliveries:cron/deliveries cron_executions:cron/executions cron_notepad:cron/notepad \
  finance_finance:finance/finance
do
  src="$R/var/backups/hermes-dbs/${pair%%:*}.db.dump"
  dst="/home/$A/.hermes/${pair#*:}.db"
  if ! sudo test -s "$src"; then echo "MISSING from this snapshot: $src"; continue; fi
  if [ "$(sudo sqlite3 "$src" 'pragma integrity_check;')" != ok ]; then echo "DAMAGED: $src"; continue; fi
  sudo install -m 600 -o "$A" -g "$A" "$src" "$dst"
  sudo rm -f "$dst-wal" "$dst-shm"      # leftovers of the empty database they replace
  echo "restored $dst"
done
sudo ls "$R/var/backups/hermes-dbs"     # a dump that is not in the list above needs its own line
```

The agent's work folder, if this snapshot has one:

```bash
if sudo test -d "$R/home/<AGENT_USER>/jobs"; then
  sudo rsync -a "$R/home/<AGENT_USER>/jobs/" /home/<AGENT_USER>/jobs/
  sudo chown -R <AGENT_USER>:<AGENT_USER> /home/<AGENT_USER>/jobs
fi
```

Copy back whatever else `BACKUP_EXTRA_PATHS` listed (it is under `$R` with its full path): a listed
path that does not exist makes the nightly backup fail. Then start the gateway:

```bash
sudo -iu <AGENT_USER> env XDG_RUNTIME_DIR=/run/user/$(id -u <AGENT_USER>) systemctl --user start hermes-gateway
```

## Reinstall the layers

The cron jobs are already back: they live in `~/.hermes/cron/jobs.json`. What is missing is what
sits outside `~/.hermes`: units, timers, wrappers, OS packages. Do this **after** the data is back,
or the backup timer saves an empty agent as the new `latest`.

```bash
# the Google libraries for hermes-python (~/.hermes/installs is not in the snapshot)
sudo -iu <AGENT_USER> bash -s <<'EOF'
UV="$(printf '%s\n' ~/.hermes/tools/uv-*/uv | sort -V | tail -n 1)"
for p in ~/.hermes/installs/*/environments/*/venv/bin/python3; do
  "$UV" pip install --python "$p" google-api-python-client google-auth-oauthlib
done
EOF

cd /opt/hermes-vps/scripts
sudo bash setup-backup.sh
sudo bash install-alerts.sh
sudo nano /etc/hermes-alert.env             # ALERT_BOT_TOKEN, ALERT_CHAT_ID
sudo bash install-ops.sh
sudo bash install-reminders.sh              # also hermes-python and the voice brief
sudo bash install-google.sh                 # our copy of the Google skill
sudo apt-get install -y poppler-utils       # pdftotext, for the statements
sudo bash install-finance.sh
sudo bash install-voice.sh                  # ffmpeg + edge-tts
sudo bash install-tectonic.sh               # optional LaTeX engine, only if you used it
```

An installer refuses to overwrite a skill that was edited on the box. If the repo version is the one
you want, run it again as `sudo env FORCE=1 bash install-….sh`.

Then let the machine judge itself:

```bash
sudo bash doctor.sh
sudo bash verify-deploy.sh                  # installed files against this repo
```

When both are clean, delete the copy, which still holds every token:

```bash
sudo rm -rf "$R"
```

## Restore one file

```bash
R="$(sudo mktemp -d)"
sudo bash -c 'set -a; . /etc/hermes-backup.env; set +a
  restic restore latest --target "$1" --include /home/<AGENT_USER>/.hermes/config.yaml' _ "$R"
sudo find "$R" -type f                      # copy it back, then: sudo rm -rf "$R"
```

## Restore a database

The live SQLite files are excluded (a copy of a running DB is a corrupt DB). The backup stores
WAL-safe dumps instead, one per database, named `<name>.db.dump`; a database in a subdirectory
carries it in the name (`cron/deliveries.db` becomes `cron_deliveries.db.dump`):

```bash
R="$(sudo mktemp -d)"
sudo bash -c 'set -a; . /etc/hermes-backup.env; set +a; umask 077
  restic dump latest /var/backups/hermes-dbs/state.db.dump > "$1/state.db"' _ "$R"
sudo sqlite3 "$R/state.db" 'pragma integrity_check;'
```

Put it back only with the gateway stopped, owned by the agent and `0600`, then delete the old
`-wal`/`-shm` files: the stop, `install`, `rm` and start commands are in *Restore everything*.

## What is in a snapshot

| Path | Contents |
|---|---|
| `/home/<AGENT_USER>/.hermes/` | config, `.env`, skills, memory, cron jobs, tokens |
| `/home/<AGENT_USER>/jobs/` | the agent's work folder, when it exists. `*.db` files in it are **not** saved: only the databases under `.hermes/` are dumped |
| `/var/backups/hermes-dbs/` | consistent `.db.dump` copies of every SQLite database under `.hermes/`, sessions included |
| `BACKUP_EXTRA_PATHS` from `vars.env` | whatever else you listed (e.g. `/opt/hermes-vps/vars.env`) |

A database that cannot be copied, or whose copy fails its integrity check or has lost all its tables, keeps its last good dump.
That night's alert names the database and the date of the dump the snapshot carries.

Not included: `hermes-agent/` (source, re-downloaded), `tools/` and `installs/` (runtimes),
`logs/`, the caches, and the two `/etc/hermes-*.env` files. That is why a snapshot is ~107 MB
instead of ~1 GB.

## Taking a snapshot before risky work

```bash
sudo systemctl start hermes-backup.service     # 10-25 seconds
sudo bash -c 'set -a; . /etc/hermes-backup.env; set +a; restic snapshots'
```

## Is the repository still sound?

`hermes-backup-check.timer` asks on the 15th of every month: `restic check --read-data` downloads the
whole repository (about 400 MB) and verifies every byte against bit rot. It says nothing when all is
well; a failure arrives as a Telegram alert. To ask now, for example before risky work:

```bash
sudo systemctl start hermes-backup-check.service; echo $?         # 0 = sound
sudo journalctl -u hermes-backup-check.service -n 30 --no-pager   # otherwise, what restic said
sudo systemctl list-timers 'hermes-backup*'
```

A check stopped by its time limit (1 h) fails too, and says how far it got. The time of the last good one
is in `/var/lib/hermes-backup-check/last-good`: `doctor.sh` warns when it is 35 days old.

If a command here says that the repository is already locked and no backup or check is running, a killed
one left its lock: `restic unlock` removes it, and only locks that are dead. The nightly backup does the
same by itself.

If it names damaged packs, delete nothing by hand: restic prints the repair commands and the guide to
read before running them.
