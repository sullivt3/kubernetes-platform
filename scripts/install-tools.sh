#!/usr/bin/env bash
# Install the pinned local tooling from scripts/tools.lock into .tools/.
#
#   bash scripts/install-tools.sh                 install or update every tool that differs from the lock
#   bash scripts/install-tools.sh kubectl helm    only the named tools
#   bash scripts/install-tools.sh --check         report installed versions against the lock; change nothing
#   bash scripts/install-tools.sh --with-deps     also create backend/.venv, run npm ci and install Playwright Chromium
#
# Every download is checked against the SHA-256 in tools.lock before anything is
# replaced. A tool that already matches the lock is left alone. Set
# KPLATFORM_TOOLS_DIR to install somewhere other than .tools/ (for example to try
# the script out), and KPLATFORM_TOOLS_LOCK to read another lock file. Works with
# the bash 3.2 that macOS ships.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCK="${KPLATFORM_TOOLS_LOCK:-$ROOT/scripts/tools.lock}"
DEST="${KPLATFORM_TOOLS_DIR:-$ROOT/.tools}"
TOOLS="python node kubectl helm age postgres-client"

CHECK=0
DEPS=0
SELECTED=""
for arg in "$@"; do
  case "$arg" in
    --check) CHECK=1 ;;
    --with-deps) DEPS=1 ;;
    -h | --help)
      sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    -*)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
    *)
      case " $TOOLS " in
        *" $arg "*) SELECTED="$SELECTED $arg" ;;
        *)
          echo "Unknown tool: $arg (known: $TOOLS)" >&2
          exit 2
          ;;
      esac
      ;;
  esac
done
[ -n "$SELECTED" ] || SELECTED="$TOOLS"

case "$(uname -s)" in
  Darwin) OS=darwin ;;
  Linux) OS=linux ;;
  *)
    echo "Unsupported OS: $(uname -s)" >&2
    exit 1
    ;;
esac
case "$(uname -m)" in
  arm64 | aarch64) ARCH=arm64 ;;
  x86_64 | amd64) ARCH=amd64 ;;
  *)
    echo "Unsupported CPU: $(uname -m)" >&2
    exit 1
    ;;
esac
PLATFORM="$OS-$ARCH"

# lock_field <tool> <field>: field 2 is the version, 4 the checksum, for this platform.
lock_field() {
  awk -v t="$1" -v p="$PLATFORM" -v f="$2" \
    '$1 == t && ($3 == p || $3 == "any") { print $f; found = 1; exit } END { if (!found) exit 1 }' "$LOCK"
}

# installed_version <tool>: the version installed in DEST, or empty.
installed_version() {
  case "$1" in
    python) [ -x "$DEST/runtime/bin/python3" ] && "$DEST/runtime/bin/python3" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' ;;
    node) [ -x "$DEST/node/bin/node" ] && "$DEST/node/bin/node" --version | sed 's/^v//' ;;
    kubectl) [ -x "$DEST/kubectl/bin/kubectl" ] && "$DEST/kubectl/bin/kubectl" version --client 2>/dev/null | sed -n 's/^Client Version: v//p' ;;
    helm) [ -x "$DEST/helm/bin/helm" ] && "$DEST/helm/bin/helm" version --template '{{.Version}}' | sed 's/^v//' ;;
    age) [ -x "$DEST/age/bin/age" ] && "$DEST/age/bin/age" --version | sed 's/^v//' ;;
    postgres-client) [ -x "$DEST/postgres-client/bin/pg_dump" ] && "$DEST/postgres-client/bin/pg_dump" --version | sed -E 's/.* ([0-9]+)\..*/\1/' ;;
  esac
  return 0
}

# wanted_version <tool>: the lock version in the form installed_version prints.
wanted_version() {
  local v
  v="$(lock_field "$1" 2)"
  echo "${v%%+*}" # python-build-standalone adds +<release> to the version
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi
}

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# fetch <tool> <url>: download to WORK/<tool>.download and verify against the lock.
fetch() {
  local tool="$1" url="$2" want got file="$WORK/$1.download"
  want="$(lock_field "$tool" 4)"
  echo "  downloading $url"
  curl -fsSL --retry 3 "$url" -o "$file"
  got="$(sha256_of "$file")"
  if [ "$got" != "$want" ]; then
    echo "  checksum mismatch for $tool: expected $want, got $got" >&2
    exit 1
  fi
}

# replace <dir> <staged dir>: swap the staged directory into DEST/<dir>.
replace() {
  mkdir -p "$DEST"
  rm -rf "$DEST/$1.previous"
  [ -e "$DEST/$1" ] && mv "$DEST/$1" "$DEST/$1.previous"
  mv "$2" "$DEST/$1"
  rm -rf "$DEST/$1.previous"
}

install_tool() {
  local tool="$1" version stage="$WORK/stage-$1"
  version="$(lock_field "$tool" 2)"
  mkdir -p "$stage"
  case "$tool" in
    python)
      local target
      case "$PLATFORM" in
        darwin-arm64) target=aarch64-apple-darwin ;;
        darwin-amd64) target=x86_64-apple-darwin ;;
        linux-amd64) target=x86_64-unknown-linux-gnu ;;
        linux-arm64) target=aarch64-unknown-linux-gnu ;;
      esac
      fetch python "https://github.com/astral-sh/python-build-standalone/releases/download/${version#*+}/cpython-${version%%+*}%2B${version#*+}-$target-install_only.tar.gz"
      tar -xzf "$WORK/python.download" -C "$stage" --strip-components=1
      replace runtime "$stage"
      ;;
    node)
      local arch=$ARCH
      [ "$arch" = amd64 ] && arch=x64
      fetch node "https://nodejs.org/dist/v$version/node-v$version-$OS-$arch.tar.gz"
      tar -xzf "$WORK/node.download" -C "$stage" --strip-components=1
      replace node "$stage"
      ;;
    kubectl)
      fetch kubectl "https://dl.k8s.io/release/v$version/bin/$OS/$ARCH/kubectl"
      mkdir -p "$stage/bin"
      mv "$WORK/kubectl.download" "$stage/bin/kubectl"
      chmod +x "$stage/bin/kubectl"
      replace kubectl "$stage"
      ;;
    helm)
      fetch helm "https://get.helm.sh/helm-v$version-$PLATFORM.tar.gz"
      mkdir -p "$stage/bin"
      tar -xzf "$WORK/helm.download" -C "$stage/bin" --strip-components=1 "$PLATFORM/helm"
      replace helm "$stage"
      ;;
    age)
      fetch age "https://github.com/FiloSottile/age/releases/download/v$version/age-v$version-$PLATFORM.tar.gz"
      mkdir -p "$stage/bin"
      tar -xzf "$WORK/age.download" -C "$stage/bin" --strip-components=1 age/age age/age-keygen
      replace age "$stage"
      ;;
    postgres-client)
      local bindir=""
      if [ "$OS" = darwin ]; then
        command -v brew >/dev/null 2>&1 || {
          echo "  Homebrew is needed for the PostgreSQL $version client on macOS" >&2
          exit 1
        }
        brew list --versions "postgresql@$version" >/dev/null 2>&1 || brew install "postgresql@$version"
        bindir="$(brew --prefix "postgresql@$version")/bin"
      elif [ -x "/usr/lib/postgresql/$version/bin/pg_dump" ]; then
        bindir="/usr/lib/postgresql/$version/bin"
      elif [ -x "/usr/pgsql-$version/bin/pg_dump" ]; then
        bindir="/usr/pgsql-$version/bin"
      else
        echo "  Install the PostgreSQL $version client (Debian/Ubuntu: postgresql-client-$version; Fedora/RHEL: postgresql$version), then rerun" >&2
        exit 1
      fi
      mkdir -p "$stage/bin"
      local b
      for b in psql pg_dump pg_restore pg_dumpall pg_isready; do ln -s "$bindir/$b" "$stage/bin/$b"; done
      replace postgres-client "$stage"
      ;;
  esac
}

echo "Platform $PLATFORM; tools directory $DEST"
mismatched=0
for tool in $SELECTED; do
  want="$(wanted_version "$tool")" || {
    echo "$tool: no entry for $PLATFORM in tools.lock" >&2
    exit 1
  }
  have="$(installed_version "$tool")"
  if [ "$have" = "$want" ]; then
    echo "$tool $want: installed"
    continue
  fi
  if [ "$CHECK" = 1 ]; then
    echo "$tool: want $want, have ${have:-none}"
    mismatched=1
    continue
  fi
  echo "$tool: installing $want (have ${have:-none})"
  install_tool "$tool"
  have="$(installed_version "$tool")"
  if [ "$have" != "$want" ]; then
    echo "$tool: installed, but it reports ${have:-nothing} instead of $want" >&2
    exit 1
  fi
done

if [ "$CHECK" = 1 ]; then
  exit "$mismatched"
fi

if [ "$DEPS" = 1 ]; then
  export PATH="$DEST/node/bin:$PATH"
  venv="$ROOT/backend/.venv"
  want_py="$(wanted_version python)"
  if [ ! -x "$venv/bin/python" ] || [ "$("$venv/bin/python" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')" != "$want_py" ]; then
    echo "backend/.venv: creating with Python $want_py"
    rm -rf "$venv"
    "$DEST/runtime/bin/python3" -m venv "$venv"
  fi
  echo "backend/.venv: installing backend[dev,browser]"
  "$venv/bin/python" -m pip install -q --upgrade pip
  (cd "$ROOT/backend" && "$venv/bin/python" -m pip install -q -e '.[dev,browser]')
  "$venv/bin/python" -m pip check
  echo "frontend: npm ci"
  (cd "$ROOT/frontend" && npm ci --no-audit --no-fund)
  echo "Playwright: installing Chromium"
  PLAYWRIGHT_BROWSERS_PATH="$DEST/playwright-browsers" "$venv/bin/playwright" install chromium
fi
echo "Done."
