#!/bin/bash
# Run with sudo. Removes the "GSN Kiosk" session and restores the files that install_kiosk_session.sh changed.
set -e
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
USERNAME="${SUDO_USER:-phoenix}"
rm -f /usr/share/xsessions/gsn-kiosk.desktop
for f in "/var/lib/AccountsService/users/$USERNAME" /etc/gdm3/custom.conf; do
  if [ -f "$f.gsn-backup" ]; then cp -p "$f.gsn-backup" "$f" && rm "$f.gsn-backup" && echo "restored $f"; fi
done
f="/var/lib/AccountsService/users/$USERNAME"
[ -f "$f" ] && sed -i '/^Session=gsn-kiosk/d;/^XSession=gsn-kiosk/d' "$f"
echo "GSN Kiosk session removed."
