#!/usr/bin/env bash
# Proxmox hookscript (fallback method): moves a WiFi card into the container after it started.
#
# Use this only if the primary method (lxc.net.N.type: phys in the container config) does not work.
#   1. cp wap-wifi-hook.sh /var/lib/vz/snippets/ && chmod +x /var/lib/vz/snippets/wap-wifi-hook.sh
#   2. echo "<vmid> <permanent MAC of the WiFi card>" >> /etc/wap-wifi-hook.conf
#      (MAC: cat /sys/class/ieee80211/phy*/macaddress, or run host-check.sh)
#   3. pct set <vmid> --hookscript local:snippets/wap-wifi-hook.sh
# The card returns to the host automatically when the container stops.
set -euo pipefail

vmid="${1:?vmid missing}"
phase="${2:?phase missing}"
CONF=/etc/wap-wifi-hook.conf

[[ "$phase" == "post-start" ]] || exit 0
mac=$(awk -v id="$vmid" '$1 == id { print tolower($2) }' "$CONF" 2>/dev/null | head -n 1)
if [[ -z "$mac" ]]; then
	echo "wap-wifi-hook: no entry for container $vmid in $CONF" >&2
	exit 0
fi

phy=""
for p in /sys/class/ieee80211/*; do
	[[ -e "$p/macaddress" ]] || continue
	if [[ "$(tr '[:upper:]' '[:lower:]' <"$p/macaddress")" == "$mac" ]]; then
		phy=$(basename "$p")
		break
	fi
done
if [[ -z "$phy" ]]; then
	echo "wap-wifi-hook: WiFi card $mac not found on the host (already in a container?)" >&2
	exit 0
fi

pid=""
for _ in $(seq 1 20); do
	pid=$(lxc-info -n "$vmid" -p -H 2>/dev/null || true)
	[[ -n "$pid" ]] && break
	sleep 0.5
done
[[ -n "$pid" ]] || { echo "wap-wifi-hook: container $vmid has no init process" >&2; exit 1; }

iw phy "$phy" set netns "$pid"
echo "wap-wifi-hook: moved $phy ($mac) into container $vmid"
