#!/usr/bin/env bash
# Build the release bundle dist/wap-<version>.tar.gz (run on Linux from the repository root).
#
# Prerequisites: the web interface is built (frontend/dist), Python 3.12+ with pip.
# The bundle contains the application wheel plus pre-built wheels of all dependencies for
# CPython 3.12-3.14 on x86_64 (glibc: Debian; musl: Alpine), so installation needs no compiler
# and no internet access for Python packages.
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON=${PYTHON:-python3}
VERSION=${1:-$($PYTHON -c "import tomllib; print(tomllib.load(open('backend/pyproject.toml', 'rb'))['project']['version'])")}
NAME="wap-$VERSION"
OUT="dist/$NAME"

[[ -f frontend/dist/index.html ]] || { echo "frontend/dist missing: run 'npm ci && npm run build' in frontend/" >&2; exit 1; }

rm -rf "$OUT" "dist/$NAME.tar.gz" "dist/$NAME.tar.gz.sha256"
mkdir -p "$OUT/wheels" "$OUT/frontend"
cp -R deploy proxmox docs README.md "$OUT/"
cp -R frontend/dist "$OUT/frontend/dist"
[[ -f TEST_REPORT.md ]] && cp TEST_REPORT.md "$OUT/"
echo "$VERSION" >"$OUT/VERSION"

echo "==> building the application wheel"
$PYTHON -m pip wheel --quiet --no-deps --wheel-dir "$OUT/wheels" ./backend
APP_WHEEL=$(find "$OUT/wheels" -name 'wap-*.whl' | head -n 1)

echo "==> downloading dependency wheels"
for py in 3.12 3.13 3.14; do
	for platform in "manylinux_2_28_x86_64 manylinux_2_17_x86_64 manylinux2014_x86_64" "musllinux_1_2_x86_64 musllinux_1_1_x86_64"; do
		args=()
		for p in $platform; do args+=(--platform "$p"); done
		$PYTHON -m pip download --quiet --only-binary=:all: --implementation cp --python-version "$py" \
			"${args[@]}" --dest "$OUT/wheels" "$APP_WHEEL"
	done
done

# shellcheck disable=SC2094  # SHA256SUMS itself is excluded from the list
(cd "$OUT" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum >SHA256SUMS)
tar -C dist -czf "dist/$NAME.tar.gz" "$NAME"
(cd dist && sha256sum "$NAME.tar.gz" >"$NAME.tar.gz.sha256")
echo "==> dist/$NAME.tar.gz ($(du -h "dist/$NAME.tar.gz" | cut -f1), $(find "$OUT/wheels" -name '*.whl' | wc -l) wheels)"
