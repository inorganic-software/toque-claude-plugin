#!/bin/sh
# Installs the `toque` command-line client for this system, and only if its checksum matches.
#
#   install-cli.sh [--dir DIR]      DIR is where `toque` goes: $HOME/.local/bin by default.
#
# It downloads the version that latest/metadata.json names, with that version's SHA256SUMS, checks the binary against
# it, runs it once, and only then puts it in DIR. Until then DIR is as it was, and if anything fails it is as it was
# again, with no new folder and no partial file. It never needs more rights than DIR gives, and never uses sudo.
#
# TOQUE_CLI_ASSETS_URL replaces the address of the files, for tests.

# Bytes, not letters: the ranges in the patterns below must mean ASCII.
LC_ALL=C
export LC_ALL

DEFAULT_URL=https://storage.googleapis.com/prod-el-toque-public-assets/cli

NL="
"
tmp=
staged=
made_dirs=
dir=
ok=

say() { printf '%s\n' "$*"; }
die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

usage() {
  printf 'Usage: install-cli.sh [--dir DIR]\n' >&2
  exit 1
}

# Everything that was made goes away unless the install finished.
# shellcheck disable=SC2317,SC2329 # the traps below run it
cleanup() {
  [ -n "$tmp" ] && rm -rf "$tmp"
  [ -n "$ok" ] && return
  [ -n "$staged" ] && rm -f "$staged"
  # The folders that this run made, the deepest first, also when mkdir made only some of them. rmdir only removes an
  # empty one.
  printf '%s' "$made_dirs" | while IFS= read -r d; do rmdir "$d" 2>/dev/null; done
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

while [ $# -gt 0 ]; do
  case $1 in
    --dir)
      # shellcheck disable=SC2015 # any of the two that is not so ends it
      [ $# -ge 2 ] && [ -n "$2" ] || usage
      dir=$2
      shift 2
      ;;
    *) usage ;;
  esac
done

if [ -z "$dir" ]; then
  [ -n "${HOME:-}" ] || die "HOME is not set. Say where to install: install-cli.sh --dir DIR"
  dir=$HOME/.local/bin
fi
# The same folder in full and without a slash at the end, so that it can be named and found in the PATH.
case $dir in
  /* | [A-Za-z]:*) ;;
  *) dir=$PWD/$dir ;;
esac
while [ "${dir%/}" != "$dir" ] && [ "$dir" != / ]; do dir=${dir%/}; done

base=${TOQUE_CLI_ASSETS_URL:-$DEFAULT_URL}
base=${base%/}
proto=
case $base in
  https://*) proto='--proto =https --proto-redir =https' ;;
  http://*) ;;
  *) die "The address of the files must start with https://, and it is $base" ;;
esac

command -v curl >/dev/null 2>&1 || die "curl is needed to download toque, and it is not installed. Install it and run this again."
if command -v sha256sum >/dev/null 2>&1; then
  sha256() { sha256sum <"$1" | cut -d ' ' -f 1; }
elif command -v shasum >/dev/null 2>&1; then
  sha256() { shasum -a 256 <"$1" | cut -d ' ' -f 1; }
else
  die "sha256sum or shasum is needed to check the download, and neither is installed."
fi

case $(uname -s) in
  Linux) os=linux ;;
  Darwin) os=darwin ;;
  MINGW* | MSYS* | CYGWIN*) os=windows ;;
  *) os=unknown ;;
esac
case $(uname -m) in
  x86_64 | amd64) arch=amd64 ;;
  arm64 | aarch64) arch=arm64 ;;
  *) arch=unknown ;;
esac
# Windows has only the amd64 binary, and an ARM machine runs it.
[ "$os" = windows ] && arch=amd64
if [ "$os" = unknown ] || [ "$arch" = unknown ]; then
  die "There is no toque for $(uname -s) $(uname -m). It exists for Linux and macOS (amd64, arm64) and Windows (amd64)."
fi
platform=$os-$arch
installed=toque
[ "$os" = windows ] && installed=toque.exe
# A .. after a folder that is not there would be checked here as one folder and made below as another.
if [ ! -d "$dir" ]; then
  case /$dir/ in
    */../*) die "The folder $dir is not there and has .. in its name. Give its full name with --dir." ;;
  esac
fi
# mv would put the binary inside a folder, or inside the one that a link leads to, and call that an install.
[ ! -d "$dir/$installed" ] || die "$dir/$installed is a folder, so toque cannot go there. Choose another folder with --dir."

tmp=$(mktemp -d "${TMPDIR:-/tmp}/toque-install.XXXXXX") || die "Could not make a temporary folder in ${TMPDIR:-/tmp}."

# fetch URL FILE: the file is there only when the answer was 200. Sets `status` to the HTTP code, 000 if none came, and
# `reason` to say it.
fetch() {
  # shellcheck disable=SC2086 # $proto is two options
  status=$(curl -sSL --retry 3 --connect-timeout 20 --max-time 600 $proto -o "$2" -w '%{http_code}' "$1") || status=000
  reason="HTTP $status"
  [ "$status" != 000 ] || reason="no answer"
  [ "$status" = 200 ] || rm -f "$2"
  [ "$status" = 200 ]
}

# The words that go in an address or a file name: nothing that could make it another one.
is_safe() {
  case $1 in
    '' | [.-]* | *[!0-9A-Za-z._-]*) return 1 ;;
  esac
}

fetch "$base/latest/metadata.json" "$tmp/metadata.json" ||
  die "Could not download $base/latest/metadata.json ($reason). Check your connection and run this again."

# The values of the metadata, one key to a line, in any order. The binaries are read only between "binaries" and its }.
json_value() { sed -n 's/^[[:space:]]*"'"$1"'"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1; }

version=$(json_value version <"$tmp/metadata.json")
is_safe "$version" || die "The version in the metadata is empty or has characters that it should not: '$version'. Nothing was installed."
name=$(sed -n '/"binaries"[[:space:]]*:/,/}/p' "$tmp/metadata.json" | json_value "$platform")
[ -n "$name" ] || die "Version $version has no binary for $platform. Nothing was installed."
is_safe "$name" || die "The binary name in the metadata is not a plain file name: '$name'. Nothing was installed."

files=$base/versions/$version
if ! fetch "$files/SHA256SUMS" "$tmp/SHA256SUMS"; then
  if [ "$status" = 404 ]; then
    die "Version $version was published without checksums, so it cannot be checked and it is not installed. A later version will have them: try again then."
  fi
  die "Could not download $files/SHA256SUMS ($reason). Check your connection and run this again."
fi

expected=
while read -r sum file || [ -n "$sum" ]; do
  file=${file#\*}
  file=${file%"$(printf '\r')"}
  if [ "$file" = "$name" ]; then
    expected=$sum
    break
  fi
done <"$tmp/SHA256SUMS"
case $expected in
  *[!0-9A-Fa-f]* | '') expected= ;;
esac
[ "${#expected}" = 64 ] || die "SHA256SUMS of version $version does not list $name. Nothing was installed."

fetch "$files/$name" "$tmp/$name" || die "Could not download $files/$name ($reason). Check your connection and run this again."
actual=$(sha256 "$tmp/$name") || die "Could not compute the checksum of $name."
expected=$(printf '%s' "$expected" | tr 'A-F' 'a-f')
if [ "$actual" != "$expected" ]; then
  die "The checksum of $name does not match: SHA256SUMS says $expected and the download is $actual. Nothing was installed. Try again, and if it fails again, do not use this file."
fi

# From here on, the folder. The binary is copied next to its final place, run once there, and moved over the old one in
# one step, so that an old toque is never replaced by half a file or by one that does not run.
top=$dir
while [ ! -d "$top" ]; do
  parent=$(dirname "$top")
  if [ "$parent" = "$top" ]; then
    made_dirs=
    die "The folder $dir cannot be made, because $top is not there. Choose another with --dir."
  fi
  made_dirs=$made_dirs$top$NL
  top=$parent
done
# Not over one that is there: on Windows, `mkdir -p missing/../projects` makes `missing` on its way.
[ -d "$dir" ] || mkdir -p "$dir" || die "Could not make the folder $dir. Choose another with --dir."
# Its full name, so that it is compared well with the PATH and named well to the user.
full=$(cd "$dir" && pwd) || die "Could not enter the folder $dir. Choose another with --dir."
dir=$full
staged=$dir/.toque-new.$$
[ "$os" = windows ] && staged=$staged.exe
if ! { cp "$tmp/$name" "$staged" && chmod 755 "$staged"; }; then
  die "Could not write in $dir. Choose another folder with --dir."
fi
output=$("$staged" version 2>&1 </dev/null) ||
  die "The download matches its checksum but does not run on this machine: $(printf '%s' "$output" | head -n 1). Nothing was installed."
first_line=$(printf '%s\n' "$output" | head -n 1)
mv -f "$staged" "$dir/$installed" || die "Could not replace $dir/$installed. If toque is running, close it and run this again."
ok=1

say "Installed toque $version in $dir/$installed"
say "$first_line"

# Is the folder one of those in the PATH? Each one is compared by its full name.
in_path() (
  IFS=:
  set -f
  for entry in $PATH; do
    [ -n "$entry" ] || continue
    [ "$(cd -- "$entry" 2>/dev/null && pwd)" = "$dir" ] && return 0
  done
  return 1
)
in_path || say "Add $dir to your PATH to run it as toque."

# A toque that comes first in the PATH and is not this one. Only a cmp that says "differ" (1) counts: no cmp, or one that
# fails, says nothing.
found=$(command -v toque 2>/dev/null)
if [ -n "$found" ] && [ "$found" != "$dir/$installed" ]; then
  cmp -s "$found" "$dir/$installed" 2>/dev/null
  if [ $? -eq 1 ]; then
    say "Another toque, $found, comes first in your PATH, so that is the one that runs. Remove it, or put $dir before it."
  fi
fi
exit 0
