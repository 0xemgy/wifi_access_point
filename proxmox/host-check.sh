#!/usr/bin/env bash
# Read-only check of the Proxmox host for the WiFi access point. Changes nothing.
#   bash host-check.sh > host-check.txt     (send host-check.txt to the developer)
set -uo pipefail

section() { printf '\n===== %s =====\n' "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }

section "System"
uname -a
[[ -r /etc/os-release ]] && grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release
have pveversion && pveversion

section "WiFi hardware (PCI/USB)"
if have lspci; then lspci -nnk | grep -i -A3 -E 'network|wireless|wi-fi|802\.11' || echo "no PCI WiFi device found"; fi
if have lsusb; then lsusb | grep -i -E 'wireless|wlan|802\.11|wifi' || echo "no USB WiFi device recognised by name"; fi

section "Wireless devices (phy) and interfaces"
if ! have iw; then
	echo "MISSING: 'iw' is not installed on the host. Install it: apt install iw"
	echo "(Proxmox/LXC needs it to move the WiFi card into the container.)"
else
	for phy in /sys/class/ieee80211/*; do
		[[ -e "$phy" ]] || { echo "no wireless phy found (driver missing or card in a container/VM)"; break; }
		name=$(basename "$phy")
		driver=$(basename "$(readlink -f "$phy/device/driver")" 2>/dev/null)
		echo "$name: permanent MAC $(cat "$phy/macaddress"), driver ${driver:-?}, interfaces: $(find "$phy/device/net" -mindepth 1 -maxdepth 1 -printf '%f ' 2>/dev/null)"
	done
	iw dev
fi

section "Access point capabilities (iw list, summary)"
if have iw; then
	iw list | grep -E 'Wiphy|Supported interface modes' -A12 | grep -E 'Wiphy|\* AP$|\* managed$'
	iw list | grep -A4 'valid interface combinations'
fi

section "Regulatory domain"
# Full output: Intel (iwlwifi) and some other cards add a per-card "phy#N (self-managed)" block after the global one.
if have iw; then iw reg get; fi
grep -rs ieee80211_regdom /etc/modprobe.d/ || echo "no ieee80211_regdom option set in /etc/modprobe.d/"

section "Programs that might use the WiFi card on the host (must not)"
for svc in NetworkManager wpa_supplicant hostapd iwd; do
	if pgrep -x "$svc" >/dev/null 2>&1; then echo "RUNNING: $svc"; else echo "not running: $svc"; fi
done

section "Network bridges (vmbr) and VLAN awareness"
if have bridge; then bridge -d link show 2>/dev/null | grep -E 'master vmbr' | head -n 20; fi
for br in /sys/class/net/vmbr*; do
	[[ -e "$br" ]] || continue
	echo "$(basename "$br"): vlan_filtering=$(cat "$br/bridge/vlan_filtering" 2>/dev/null)"
done

section "IOMMU (only relevant for the VM alternative)"
if compgen -G '/sys/kernel/iommu_groups/*' >/dev/null; then echo "IOMMU enabled"; else echo "IOMMU not enabled"; fi

section "Full iw list (for the developer)"
if have iw; then iw list; fi
