#!/usr/bin/env bash
# Disable root login and password auth. Run ONLY after confirming key login as ADMIN_USER works.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$HERE/vars.env"
# DESTDIR renders the file into a throwaway tree and changes nothing else (verify-deploy.sh).
DESTDIR="${DESTDIR:-}"
AK="/home/$ADMIN_USER/.ssh/authorized_keys"
[ -n "$DESTDIR" ] || [ -s "$AK" ] || { echo "no authorized_keys for $ADMIN_USER, refusing" >&2; exit 1; }

NEW="$(mktemp)"; WHOLE="$(mktemp)"
trap 'rm -f "$NEW" "$WHOLE"' EXIT
cat > "$NEW" <<EOF
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
AllowUsers $ADMIN_USER
MaxAuthTries 3
X11Forwarding no
EOF

# Tested before it goes live: a file sshd refuses would lock everyone out at its next restart.
if [ -z "$DESTDIR" ]; then
  cat "$NEW" /etc/ssh/sshd_config > "$WHOLE"
  sshd -t -f "$WHOLE" || { echo "sshd refuses this configuration. Nothing was changed." >&2; exit 1; }
fi

# 00- prefix: sshd uses the FIRST value seen, so this beats cloud-init's 50-cloud-init.conf.
mkdir -p "$DESTDIR/etc/ssh/sshd_config.d"
install -m 644 "$NEW" "$DESTDIR/etc/ssh/sshd_config.d/00-hardening.conf"
if [ -n "$DESTDIR" ]; then
  echo "rendered into $DESTDIR (no system changes)"
  exit 0
fi

systemctl reload ssh 2>/dev/null || systemctl reload sshd
echo "Hardened. KEEP this session open and test in another terminal: ssh $ADMIN_USER@<IP>"
echo "Verify: ssh -o PubkeyAuthentication=no root@<IP>  must be refused."
