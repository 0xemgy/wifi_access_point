#!/bin/sh
# Remove the WiFi access point manager. Keeps configuration and data unless --purge is given.
#   sh /opt/wap/uninstall.sh [--purge]
set -eu

PURGE=0
case "${1:-}" in
--purge) PURGE=1 ;;
"") ;;
-h | --help)
	echo "Usage: $0 [--purge]   (--purge also deletes /etc/wap, /var/lib/wap and the user 'wap')"
	exit 0
	;;
*) echo "Unknown option: $1" >&2; exit 2 ;;
esac

[ "$(id -u)" -eq 0 ] || { echo "ERROR: run as root" >&2; exit 1; }

if [ -e /etc/init.d/wap-web ] || [ -e /etc/init.d/wap-helper ]; then
	for svc in wap-web wap-helper; do
		rc-service "$svc" stop >/dev/null 2>&1 || true
		rc-update del "$svc" default >/dev/null 2>&1 || true
		rm -f "/etc/init.d/$svc"
	done
fi
if [ -e /etc/systemd/system/wap-web.service ] || [ -e /etc/systemd/system/wap-helper.service ]; then
	for svc in wap-web wap-helper; do
		systemctl disable --now "$svc.service" >/dev/null 2>&1 || true
		rm -f "/etc/systemd/system/$svc.service"
	done
	systemctl daemon-reload >/dev/null 2>&1 || true
fi

rm -rf /opt/wap /run/wap
echo "Removed the application and its services."

if [ "$PURGE" -eq 1 ]; then
	rm -rf /etc/wap /var/lib/wap /root/wap-initial-password
	if id wap >/dev/null 2>&1; then
		if command -v deluser >/dev/null 2>&1 && [ -f /etc/alpine-release ]; then
			deluser wap >/dev/null 2>&1 || true
			delgroup wap >/dev/null 2>&1 || true
		else
			userdel wap >/dev/null 2>&1 || true
			groupdel wap >/dev/null 2>&1 || true
		fi
	fi
	echo "Removed configuration, data (database, secrets) and the user 'wap'."
else
	echo "Kept /etc/wap (configuration, TLS certificate) and /var/lib/wap (database, secrets)."
	echo "Run with --purge to delete them as well."
fi
echo "Note: bridges (br-*) created for WiFi networks disappear at the next container restart."
