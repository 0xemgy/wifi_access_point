#!/usr/bin/env bash
# Create an Alpine LXC container for the WiFi access point on a Proxmox VE host.
# Run as root on the host. Shows every change and asks before doing it (use --dry-run to only print).
#
# Example:
#   bash create-container.sh --wifi wlp3s0 --mgmt vmbr0 --uplink vmbr1 --uplink vmbr0,tag=30 \
#        --bundle /root/wap-0.1.0.tar.gz
# See docs/proxmox.md.
set -euo pipefail

VMID=""
HOSTNAME_CT="wap"
STORAGE="local-lvm"
TEMPLATE_STORAGE="local"
TEMPLATE=""
MGMT="vmbr0"
MGMT_IP="dhcp"
MGMT_GW=""
UPLINKS=()
WIFI=""
BUNDLE=""
DRY_RUN=0
ASSUME_YES=0
MEMORY=512
DISK=2

usage() {
	cat <<EOF
Usage: $0 --wifi IFNAME [options]

  --wifi IFNAME          host interface of the WiFi card (see: iw dev), e.g. wlp3s0
  --mgmt BRIDGE[,tag=N]  management network (admin web interface), default vmbr0
  --ip CIDR --gw IP      static management address (default: DHCP)
  --uplink BRIDGE[,tag=N]  additional network for SSIDs, no IP (repeatable)
  --vmid ID              container ID (default: next free ID)
  --hostname NAME        default: wap
  --storage STORAGE      root disk storage, default local-lvm
  --template-storage S   storage for container templates, default local
  --template NAME        container template (default: newest Alpine from pveam)
  --bundle FILE          release bundle (wap-<version>.tar.gz) to install after creation
  --dry-run              only print what would be done
  --yes                  do not ask for confirmation
EOF
}

while [[ $# -gt 0 ]]; do
	case "$1" in
	--wifi) WIFI="$2"; shift 2 ;;
	--mgmt) MGMT="$2"; shift 2 ;;
	--ip) MGMT_IP="$2"; shift 2 ;;
	--gw) MGMT_GW="$2"; shift 2 ;;
	--uplink) UPLINKS+=("$2"); shift 2 ;;
	--vmid) VMID="$2"; shift 2 ;;
	--hostname) HOSTNAME_CT="$2"; shift 2 ;;
	--storage) STORAGE="$2"; shift 2 ;;
	--template-storage) TEMPLATE_STORAGE="$2"; shift 2 ;;
	--template) TEMPLATE="$2"; shift 2 ;;
	--bundle) BUNDLE="$2"; shift 2 ;;
	--dry-run) DRY_RUN=1; shift ;;
	--yes) ASSUME_YES=1; shift ;;
	-h | --help) usage; exit 0 ;;
	*) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
	esac
done

die() { echo "ERROR: $*" >&2; exit 1; }
warn() { echo "WARNING: $*" >&2; }
run() {
	local out="+" a
	for a in "$@"; do
		if [[ "$a" =~ ^[A-Za-z0-9_./:=,@+-]+$ ]]; then out+=" $a"; else out+=" $(printf '%q' "$a")"; fi
	done
	echo "$out"
	if [[ $DRY_RUN -eq 0 ]]; then "$@"; fi
}

[[ -n "$WIFI" ]] || { usage >&2; die "--wifi is required"; }
[[ "$WIFI" =~ ^[a-zA-Z0-9_.-]{1,15}$ ]] || die "invalid interface name: $WIFI"
[[ -z "$BUNDLE" || -f "$BUNDLE" ]] || die "bundle not found: $BUNDLE"
if [[ $DRY_RUN -eq 0 ]]; then
	[[ $(id -u) -eq 0 ]] || die "run as root on the Proxmox host"
	command -v pct >/dev/null || die "pct not found: this must run on a Proxmox VE host"
fi

# ---------------------------------------------------------------------------- host checks

if ! command -v iw >/dev/null; then
	warn "'iw' is not installed on the host; LXC needs it to move the WiFi card (apt install iw)"
	[[ $DRY_RUN -eq 1 ]] || die "install iw first"
fi
if [[ $DRY_RUN -eq 0 && ! -e "/sys/class/net/$WIFI/phy80211" ]]; then
	die "$WIFI is not a WiFi interface on this host (see: iw dev)"
fi
for svc in NetworkManager wpa_supplicant iwd hostapd; do
	if pgrep -x "$svc" >/dev/null 2>&1; then
		warn "$svc runs on the host and may use the WiFi card; make sure it ignores $WIFI"
	fi
done

net_opts() { # BRIDGE[,tag=N] -> bridge=BRIDGE[,tag=N]
	local spec="$1" bridge="${1%%,*}" rest=""
	[[ "$bridge" =~ ^[a-zA-Z0-9_.-]+$ ]] || die "invalid bridge: $bridge"
	[[ "$spec" == *,* ]] && rest=",${spec#*,}"
	[[ -z "$rest" || "$rest" =~ ^,tag=[0-9]{1,4}$ ]] || die "invalid network option: $spec (use BRIDGE or BRIDGE,tag=N)"
	echo "bridge=$bridge$rest"
}

# ---------------------------------------------------------------------------- container settings

if [[ -z "$VMID" ]]; then
	if [[ $DRY_RUN -eq 1 ]]; then VMID=999; else VMID=$(pvesh get /cluster/nextid); fi
fi
[[ "$VMID" =~ ^[0-9]+$ ]] || die "invalid vmid: $VMID"

if [[ -z "$TEMPLATE" ]]; then
	if [[ $DRY_RUN -eq 1 ]]; then
		TEMPLATE="alpine-3.22-default_20250617_amd64.tar.xz"
	else
		pveam update >/dev/null || warn "pveam update failed; using the cached template list"
		TEMPLATE=$(pveam available --section system | awk '{print $2}' | grep -E '^alpine-3\.[0-9]+-default' | sort -V | tail -n 1)
		[[ -n "$TEMPLATE" ]] || die "no Alpine template found (pveam available --section system)"
	fi
fi

mgmt_net="name=eth0,$(net_opts "$MGMT"),firewall=0"
if [[ "$MGMT_IP" == "dhcp" ]]; then
	mgmt_net+=",ip=dhcp"
else
	[[ -n "$MGMT_GW" ]] || die "--ip needs --gw"
	mgmt_net+=",ip=$MGMT_IP,gw=$MGMT_GW"
fi
NETS=(--net0 "$mgmt_net")
i=1
for up in "${UPLINKS[@]}"; do
	NETS+=("--net$i" "name=eth$i,$(net_opts "$up"),ip=manual,firewall=0")
	i=$((i + 1))
done

cat <<EOF

Container $VMID ($HOSTNAME_CT), template $TEMPLATE
  management: eth0 -> $MGMT ($MGMT_IP)
$(for ((n = 0; n < ${#UPLINKS[@]}; n++)); do echo "  uplink:     eth$((n + 1)) -> ${UPLINKS[$n]} (no IP)"; done)
  WiFi card:  $WIFI moves into the container (same name) while it runs
  unprivileged, ${MEMORY} MB RAM, ${DISK} GB disk on $STORAGE, starts on boot
EOF
if [[ $ASSUME_YES -eq 0 && $DRY_RUN -eq 0 ]]; then
	read -r -p "Create this container? [y/N] " answer
	[[ "$answer" =~ ^[yY] ]] || die "aborted"
fi

# ---------------------------------------------------------------------------- create

if [[ $DRY_RUN -eq 0 ]] && ! pveam list "$TEMPLATE_STORAGE" | grep -q "$TEMPLATE"; then
	run pveam download "$TEMPLATE_STORAGE" "$TEMPLATE"
fi
run pct create "$VMID" "$TEMPLATE_STORAGE:vztmpl/$TEMPLATE" \
	--hostname "$HOSTNAME_CT" --unprivileged 1 --features nesting=1 --onboot 1 \
	--cores 1 --memory "$MEMORY" --swap 256 --rootfs "$STORAGE:$DISK" "${NETS[@]}"

CONF="/etc/pve/lxc/$VMID.conf"
PHYS="lxc.net.10.type: phys
lxc.net.10.link: $WIFI
lxc.net.10.name: $WIFI
lxc.net.10.flags: up"
echo "+ append to $CONF:"
while IFS= read -r line; do echo "    $line"; done <<<"$PHYS"
if [[ $DRY_RUN -eq 0 ]]; then printf '%s\n' "$PHYS" >>"$CONF"; fi

run pct start "$VMID"

if [[ -n "$BUNDLE" ]]; then
	if [[ $DRY_RUN -eq 0 ]]; then
		echo "waiting for the container network ..."
		for _ in $(seq 1 30); do
			pct exec "$VMID" -- sh -c 'ip -4 route show default | grep -q default' && break
			sleep 2
		done
	fi
	run pct push "$VMID" "$BUNDLE" /root/wap-bundle.tar.gz
	run pct exec "$VMID" -- sh -c 'cd /root && rm -rf wap-[0-9]* && tar -xzf wap-bundle.tar.gz && sh wap-[0-9]*/deploy/install.sh'
	echo "Initial admin password: pct exec $VMID -- cat /root/wap-initial-password"
else
	echo "Next: copy the release bundle into the container and run deploy/install.sh (docs/install.md)."
fi
echo "Done. Console: pct enter $VMID"
