#!/bin/sh
# Installs standalone modot on Linux or macOS, or updates it to the latest release. Run it again to update:
#   curl -fsSL https://raw.githubusercontent.com/deucebucket/modot/main/install.sh | sh
# To go back to an older version on purpose:  ... | sh -s -- --allow-older
#
# What it checks:
# - always, that the download matches the release's SHA256SUMS.txt: it arrived whole;
# - releases from before attestations (listed in LEGACY below) install only when the download has the digest
#   written here, whatever the release says;
# - every other release, with the GitHub CLI (gh) signed in, must pass `gh attestation verify`: this repository's
#   release workflow made that file for that release's tag, on GitHub's own runners;
# - an older version than the one installed is refused, unless --allow-older is given.
# Anything else leaves the old version as it was. Where: $XDG_DATA_HOME or ~/.local/share, with the command linked
# from ~/.local/bin ($MODOT_BIN to change it).
# Everything is in one function, called on the last line: a download cut off half way runs nothing.

# Releases made before releases carried attestations, with the SHA-256 of each standalone archive. The first
# release after an attested one removes these lines in its own pull request (see docs/releasing.md).
LEGACY="
v0.5.0 modot-standalone-linux-x86_64.tar.gz f54bfa88e0b7ac6eae71722cbf77f97f087bf09e69ceadfbc543abb65c5334ee
v0.5.0 modot-standalone-linux-arm64.tar.gz e3078c5ed4dfacd71a27e1efb08003959ed4b484314266580bb740ec3326abac
v0.5.0 modot-standalone-macos-arm64.tar.gz 3c18c18bef1d2edb199612495b5d86b6308f620fa0b98221881bd653991b631f
v0.5.0 modot-standalone-windows-x86_64.zip 6e55b07bc5548d85849ecabeb2a7b9452710875ede9eb01bdcd6d778307fb9f4
"

install_modot() {
  set -eu
  allow_older=""
  for word in "$@"; do
    case "$word" in
      --allow-older) allow_older=yes ;;
      *) echo "modot: the installer takes only --allow-older, not $word." >&2; return 1 ;;
    esac
  done
  repository=deucebucket/modot
  github="${MODOT_GITHUB:-https://github.com}"
  gh="${MODOT_GH:-gh}"
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) system=linux-x86_64 ;;
    Linux-aarch64 | Linux-arm64) system=linux-arm64 ;;
    Darwin-arm64) system=macos-arm64 ;;
    *)
      echo "modot: there is no standalone version for $(uname -s) $(uname -m). The add-on works with your own Godot:" >&2
      echo "  https://github.com/$repository#add-on" >&2
      return 1 ;;
  esac
  name="modot-standalone-$system"
  archive="$name.tar.gz"
  data="${XDG_DATA_HOME:-$HOME/.local/share}"
  bin="${MODOT_BIN:-$HOME/.local/bin}"
  mkdir -p "$data" "$bin"
  work=$(mktemp -d "$data/.modot-install.XXXXXX")  # beside the target, so the swap is a rename
  trap 'rm -rf "$work"' EXIT

  fail() { echo "modot: $1 Nothing was installed; any older version is as it was." >&2; exit 1; }
  fetch() {
    if command -v curl >/dev/null 2>&1; then curl -fsSL "$1" -o "$2"
    elif command -v wget >/dev/null 2>&1; then wget -q "$1" -O "$2"
    else fail "Needs curl or wget to download."
    fi
  }
  sha256() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
    else shasum -a 256 "$1" | cut -d' ' -f1
    fi
  }
  # "modot 1.2.3, ..." -> 1.2.3
  version_of() { echo "$1" | sed -n 's/^modot \([0-9][0-9.]*\).*/\1/p' | head -n 1; }
  # Whether version $1 is older than $2, number by number.
  older() {
    awk -v a="$1" -v b="$2" 'BEGIN { n = split(a, x, "."); m = split(b, y, "."); if (m > n) n = m
      for (i = 1; i <= n; i++) { if (x[i] + 0 < y[i] + 0) exit 0; if (x[i] + 0 > y[i] + 0) exit 1 }; exit 1 }'
  }

  # The latest release's tag comes first, so everything downloaded, and what is checked, is of that one release.
  # With gh signed in, gh says it; otherwise the address github.com/.../releases/latest leads to does.
  tag=""
  attest=""
  if ! command -v "$gh" >/dev/null 2>&1; then
    proof="checksum only; install gh (https://cli.github.com) to check who made it"
  elif ! "$gh" auth status >/dev/null 2>&1; then
    proof="checksum only; sign gh in (gh auth login) to check who made it"
  else
    attest=yes
    tag=$("$gh" release view --repo "$repository" --json tagName --jq .tagName) || fail "gh could not find the latest release."
  fi
  if [ -z "$tag" ]; then
    latest="$github/$repository/releases/latest"
    if command -v curl >/dev/null 2>&1; then where=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "$latest" || true)
    else where=$(wget -S --spider --max-redirect=0 "$latest" 2>&1 | sed -n 's/^ *Location: *//p' | tail -n 1)
    fi
    tag=$(echo "$where" | sed -n 's|.*/releases/tag/\([^/?#]*\).*|\1|p' | tr -d '\r')
  fi
  [ -n "$tag" ] || fail "Could not find which release is the latest at $github/$repository/releases/latest."
  release="$github/$repository/releases/download/$tag"

  fetch "$release/SHA256SUMS.txt" "$work/SHA256SUMS.txt" || fail "Could not download $release/SHA256SUMS.txt."
  fetch "$release/$archive" "$work/$archive" || fail "Could not download $release/$archive."
  wanted=$(awk -v file="$archive" '$2 == file || $2 == "*" file { print $1 }' "$work/SHA256SUMS.txt")
  [ -n "$wanted" ] || fail "SHA256SUMS.txt doesn't list $archive."
  got=$(sha256 "$work/$archive")
  [ "$got" = "$wanted" ] || fail "$archive doesn't match SHA256SUMS.txt (expected $wanted, got $got): changed or damaged on the way."
  pinned=$(echo "$LEGACY" | awk -v tag="$tag" -v file="$archive" '$1 == tag && $2 == file { print $3 }')
  if [ -n "$pinned" ]; then
    [ "$got" = "$pinned" ] || fail "$archive of $tag doesn't have the digest this installer knows for it (expected $pinned, got $got)."
    proof="the digest this installer knows for $tag, which is from before releases were attested"
  elif [ -n "$attest" ]; then
      "$gh" attestation verify "$work/$archive" --repo "$repository" \
          --signer-workflow "$repository/.github/workflows/engine.yml" --source-ref "refs/tags/$tag" \
          --deny-self-hosted-runners >"$work/attestation" 2>&1 \
        || fail "$archive has no valid attestation from $repository's release workflow for $tag: $(tail -n 3 "$work/attestation")"
      proof="checksum and attestation of $repository's release workflow for $tag"
  fi

  mkdir "$work/new"
  tar -xzf "$work/$archive" -C "$work/new" || fail "Could not unpack $archive."
  [ -x "$work/new/$name/modot" ] || fail "$archive has no $name/modot in it."
  now=$("$work/new/$name/modot" --version) || fail "The downloaded modot doesn't start here."
  before=""
  if [ -x "$data/$name/modot" ]; then before=$("$data/$name/modot" --version 2>/dev/null || true); fi
  old=$(version_of "$before")
  new=$(version_of "$now")
  if [ -n "$old" ] && [ -n "$new" ] && older "$new" "$old" && [ -z "$allow_older" ]; then
    fail "The release offers modot $new, older than the $old installed. To go back on purpose, give --allow-older (curl ... | sh -s -- --allow-older)."
  fi
  if [ -d "$data/$name" ]; then mv "$data/$name" "$work/old"; fi
  mv "$work/new/$name" "$data/$name"
  ln -sf "$data/$name/modot" "$bin/modot"

  if [ -n "$before" ] && [ "$before" != "$now" ]; then echo "Updated: $before"; echo "     to: $now"
  elif [ -n "$before" ]; then echo "Already the latest: $now"
  else echo "Installed: $now"
  fi
  echo "Checked: $proof"
  case ":$PATH:" in
    *":$bin:"*) ;;
    *) echo "Add $bin to your PATH, in ~/.zshrc or ~/.bashrc: export PATH=\"$bin:\$PATH\"" ;;
  esac
}

install_modot "$@"
