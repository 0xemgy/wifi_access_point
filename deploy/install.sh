#!/bin/sh
# Install or upgrade the WiFi access point manager (wap) inside the container (or VM).
#
# Run as root from an extracted release:   sh wap-<version>/deploy/install.sh
# Running it again upgrades the installation; configuration, database and secrets are kept.
# Supported: Alpine Linux (OpenRC) and Debian 13 (systemd). See docs/install.md.
set -eu

PREFIX=/opt/wap
ETC=/etc/wap
DATA=/var/lib/wap
PASSWORD_FILE=/root/wap-initial-password

PORT=8443
LISTEN="::"
COUNTRY=DE
START=1
ONLINE=0

usage() {
	cat <<EOF
Usage: $0 [options]

  --port PORT       HTTPS port of the web interface (default 8443; first install only)
  --listen ADDRESS  listen address (default :: = all IPv4 and IPv6 addresses; first install only)
  --country CC      WiFi country code, e.g. DE, AT, CH, US (default DE; first install only)
  --no-start        install, but do not enable/start the services
  --online          allow downloading Python packages (only needed without a bundled wheels/ directory)
  -h, --help        show this help
EOF
}

while [ $# -gt 0 ]; do
	case "$1" in
	--port) PORT="$2"; shift 2 ;;
	--listen) LISTEN="$2"; shift 2 ;;
	--country) COUNTRY="$2"; shift 2 ;;
	--no-start) START=0; shift ;;
	--online) ONLINE=1; shift ;;
	-h | --help) usage; exit 0 ;;
	*) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
	esac
done

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run this script as root"
case "$PORT" in '' | *[!0-9]*) die "invalid port: $PORT" ;; esac
case "$COUNTRY" in [A-Z][A-Z]) ;; *) die "country code must be two upper-case letters, e.g. DE" ;; esac

ROOT=$(cd "$(dirname "$0")/.." && pwd)
[ -f "$ROOT/deploy/install.sh" ] || die "cannot locate the release directory"

# ---------------------------------------------------------------------------- operating system

[ -r /etc/os-release ] || die "/etc/os-release not found"
# shellcheck source=/dev/null
OS_ID=$(. /etc/os-release && echo "${ID:-}")
case "$OS_ID" in
alpine) OS=alpine ;;
debian | ubuntu) OS=debian ;;
*) die "unsupported distribution '$OS_ID' (supported: Alpine, Debian)" ;;
esac
# shellcheck source=/dev/null
say "Installing on $(. /etc/os-release && echo "${PRETTY_NAME:-$OS_ID}")"

if [ "$OS" = alpine ]; then
	say "Installing system packages (apk)"
	apk add --no-cache hostapd iw iproute2 python3 openssl ca-certificates >/dev/null
else
	say "Installing system packages (apt)"
	export DEBIAN_FRONTEND=noninteractive
	apt-get update -qq
	apt-get install -y -qq --no-install-recommends \
		hostapd iw iproute2 python3 python3-venv openssl ca-certificates >/dev/null
fi

python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' ||
	die "Python 3.12 or newer is required (found $(python3 --version 2>&1))"

# The helper supervises hostapd itself; the distribution's hostapd service must not interfere.
if [ "$OS" = alpine ]; then
	if [ -e /etc/init.d/hostapd ]; then
		rc-service hostapd stop >/dev/null 2>&1 || true
		rc-update del hostapd default >/dev/null 2>&1 || true
	fi
elif command -v systemctl >/dev/null 2>&1; then
	systemctl disable --now hostapd.service >/dev/null 2>&1 || true
	systemctl mask hostapd.service >/dev/null 2>&1 || true
fi

# ---------------------------------------------------------------------------- user and directories

if ! getent group wap >/dev/null 2>&1; then
	if [ "$OS" = alpine ]; then addgroup -S wap; else groupadd --system wap; fi
fi
if ! id wap >/dev/null 2>&1; then
	say "Creating system user 'wap'"
	if [ "$OS" = alpine ]; then
		adduser -S -D -H -h "$DATA" -s /sbin/nologin -G wap wap
	else
		useradd --system --gid wap --home-dir "$DATA" --shell /usr/sbin/nologin wap
	fi
fi

install -d -m 0755 -o root -g root "$PREFIX"
install -d -m 0750 -o root -g wap "$ETC" "$ETC/tls"
install -d -m 0700 -o wap -g wap "$DATA"

# ---------------------------------------------------------------------------- application

say "Installing the application into $PREFIX"
[ -x "$PREFIX/venv/bin/python" ] || python3 -m venv "$PREFIX/venv"
pip_() { "$PREFIX/venv/bin/python" -m pip --disable-pip-version-check --no-cache-dir -q "$@"; }
if [ -d "$ROOT/wheels" ]; then
	pip_ install --no-index --find-links "$ROOT/wheels" --upgrade wap
elif [ -f "$ROOT/backend/pyproject.toml" ] && [ "$ONLINE" -eq 1 ]; then
	pip_ install --upgrade "$ROOT/backend"
else
	die "no wheels/ directory in $ROOT (use a release bundle, or --online in a source checkout)"
fi

FRONTEND_SRC="$ROOT/frontend/dist"
[ -f "$FRONTEND_SRC/index.html" ] || die "built web interface not found in $FRONTEND_SRC"
rm -rf "$PREFIX/frontend.new"
cp -R "$FRONTEND_SRC" "$PREFIX/frontend.new"
rm -rf "$PREFIX/frontend"
mv "$PREFIX/frontend.new" "$PREFIX/frontend"
chmod -R u=rwX,go=rX "$PREFIX/frontend"
if [ -f "$ROOT/VERSION" ]; then install -m 0644 "$ROOT/VERSION" "$PREFIX/VERSION"; fi
install -m 0755 "$ROOT/deploy/uninstall.sh" "$PREFIX/uninstall.sh"

# ---------------------------------------------------------------------------- configuration (first install only)

if [ ! -f "$ETC/wap.toml" ]; then
	say "Writing $ETC/wap.toml"
	cat >"$ETC/wap.toml" <<EOF
# Configuration of the WiFi access point manager. Restart wap-web after changes.
# All settings: https://github.com/0xemgy/wifi_access_point/blob/main/backend/wap/settings.py
mode = "linux"
data_dir = "$DATA"
host = "$LISTEN"
port = $PORT
tls_cert = "$ETC/tls/cert.pem"
tls_key = "$ETC/tls/key.pem"
country_code = "$COUNTRY"
helper_socket = "/run/wap/helper.sock"
frontend_dist = "$PREFIX/frontend"
EOF
	chown root:wap "$ETC/wap.toml"
	chmod 0640 "$ETC/wap.toml"
fi

if [ ! -f "$ETC/tls/cert.pem" ] || [ ! -f "$ETC/tls/key.pem" ]; then
	say "Creating a self-signed TLS certificate"
	HOST=$(hostname 2>/dev/null || cat /etc/hostname)
	IP=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
	SAN="DNS:$HOST"
	if [ -n "$IP" ]; then SAN="$SAN,IP:$IP"; fi
	openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 \
		-subj "/CN=$HOST" -addext "subjectAltName=$SAN" \
		-keyout "$ETC/tls/key.pem" -out "$ETC/tls/cert.pem" >/dev/null 2>&1
	chown root:wap "$ETC/tls/key.pem" "$ETC/tls/cert.pem"
	chmod 0640 "$ETC/tls/key.pem"
	chmod 0644 "$ETC/tls/cert.pem"
fi

as_wap() {
	su -s /bin/sh -c "cd / && WAP_CONFIG=$ETC/wap.toml $*" wap
}

say "Updating the database"
as_wap "$PREFIX/venv/bin/wap-admin migrate" >/dev/null

TMP_PW="$DATA/.initial-password"
rm -f "$TMP_PW"
OUT=$(as_wap "$PREFIX/venv/bin/wap-admin init-admin --password-file $TMP_PW") || die "creating the admin user failed"
CREATED_ADMIN=0
if [ -f "$TMP_PW" ]; then
	install -m 0600 -o root -g root "$TMP_PW" "$PASSWORD_FILE"
	rm -f "$TMP_PW"
	CREATED_ADMIN=1
else
	echo "$OUT"
fi

# ---------------------------------------------------------------------------- services

STARTED=0
if [ "$OS" = alpine ]; then
	install -m 0755 "$ROOT/deploy/openrc/wap-helper" /etc/init.d/wap-helper
	install -m 0755 "$ROOT/deploy/openrc/wap-web" /etc/init.d/wap-web
	if [ "$START" -eq 1 ]; then
		if [ -d /run/openrc ]; then
			# The services log via syslog; make sure a syslog daemon runs.
			if [ -e /etc/init.d/syslog ] && ! rc-update show boot default 2>/dev/null | grep -q syslog; then
				rc-update add syslog boot >/dev/null 2>&1 || true
			fi
			rc-service syslog start >/dev/null 2>&1 || true
			rc-update add wap-helper default >/dev/null
			rc-update add wap-web default >/dev/null
			# wap-web depends on wap-helper: restarting the helper would restart the web app as well.
			rc-service wap-web stop >/dev/null 2>&1 || true
			rc-service wap-helper restart
			rc-service wap-web start
			STARTED=1
		else
			warn "OpenRC is not running (not booted with OpenRC?); services installed but not started"
		fi
	fi
else
	install -m 0644 "$ROOT/deploy/systemd/wap-helper.service" /etc/systemd/system/wap-helper.service
	install -m 0644 "$ROOT/deploy/systemd/wap-web.service" /etc/systemd/system/wap-web.service
	if [ "$START" -eq 1 ]; then
		if [ -d /run/systemd/system ]; then
			systemctl daemon-reload
			systemctl enable wap-helper.service wap-web.service >/dev/null 2>&1
			systemctl restart wap-helper.service
			systemctl restart wap-web.service
			STARTED=1
		else
			warn "systemd is not running; services installed but not started"
		fi
	fi
fi

# ---------------------------------------------------------------------------- summary

PORT_NOW=$(sed -n 's/^port *= *\([0-9]*\).*/\1/p' "$ETC/wap.toml" | head -n 1)
IP=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
echo
say "Done: version $(cat "$PREFIX/VERSION" 2>/dev/null || echo unknown)"
if [ "$STARTED" -eq 1 ]; then
	echo "Web interface: https://${IP:-<container-ip>}:${PORT_NOW:-$PORT}/  (self-signed certificate: confirm the browser warning)"
else
	echo "Services are not running. Start them with the service manager (see docs/install.md)."
fi
if [ "$CREATED_ADMIN" -eq 1 ]; then
	echo "Login: admin / password in $PASSWORD_FILE (you must change it at first login)"
fi
echo "Forgot the password?  su -s /bin/sh -c '$PREFIX/venv/bin/wap-admin reset-password' wap"
