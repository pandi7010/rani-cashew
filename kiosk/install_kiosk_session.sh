#!/bin/bash
# Run with sudo.   sudo kiosk/install_kiosk_session.sh [--default] [--autologin]
# Installs the "GSN Kiosk" session into the login screen (a new entry next to "Ubuntu"; "Ubuntu" stays as it is and is the way back).
#   --default    make "GSN Kiosk" the session of user phoenix (AccountsService)
#   --autologin  also log in phoenix without a password at boot (GDM). Anyone at the keyboard then gets the kiosk without a password.
# Every changed system file is first copied to <file>.gsn-backup. kiosk/uninstall_kiosk_session.sh puts everything back.
set -e
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USERNAME="${SUDO_USER:-phoenix}"
install -m 644 "$DIR/gsn-kiosk.desktop" /usr/share/xsessions/gsn-kiosk.desktop
echo "installed /usr/share/xsessions/gsn-kiosk.desktop"
for arg in "$@"; do
  case "$arg" in
    --default)
      f="/var/lib/AccountsService/users/$USERNAME"
      [ -f "$f" ] && [ ! -f "$f.gsn-backup" ] && cp -p "$f" "$f.gsn-backup"
      touch "$f"; grep -q '^\[User\]' "$f" || echo "[User]" >> "$f"
      sed -i '/^Session=/d;/^XSession=/d' "$f"
      sed -i '/^\[User\]/a Session=gsn-kiosk\nXSession=gsn-kiosk' "$f"
      echo "default session of $USERNAME = gsn-kiosk";;
    --autologin)
      f=/etc/gdm3/custom.conf
      [ ! -f "$f.gsn-backup" ] && cp -p "$f" "$f.gsn-backup"
      sed -i '/^AutomaticLoginEnable/d;/^AutomaticLogin=/d;/^#\s*AutomaticLoginEnable/d;/^#\s*AutomaticLogin\s*=/d' "$f"
      sed -i "/^\[daemon\]/a AutomaticLoginEnable=true\nAutomaticLogin=$USERNAME" "$f"
      echo "automatic login of $USERNAME enabled";;
    *) echo "unknown option $arg"; exit 1;;
  esac
done
echo "Done. Log out; on the login screen click the gear (next to the password) and choose \"GSN Kiosk\"."
