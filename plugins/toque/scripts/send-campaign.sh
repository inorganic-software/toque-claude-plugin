#!/bin/sh
# Sends the campaign of a folder to real people, once.
#
#   send-campaign.sh DIR [--upload ID] [--again]
#
# It sends DIR/message.txt to the people of DIR/recipients.csv or, with --upload, to the ones of a list that toque has
# uploaded before. --again sends a campaign that may have been sent already: it is only for the person to decide.
#
# toque.cc makes a new campaign each time that the same files are sent, so DIR/sent.txt is what stops the second one.
# It has a line for each step, with the UTC time: `sending`, written before anything is sent, and then `sent` with the
# ID of the job, `failed` when that send made none, or `not-confirmed`. A folder is open when each `sending` has its
# `failed`, as in recipients.py, and closed when anything else is there: when it cannot be told, it is not sent.
#
# It ends with 0 when it was sent, with 1 when nothing was, and with 3 when the campaign may be running.

# Bytes, not letters: the ranges in the patterns below must mean ASCII.
LC_ALL=C
export LC_ALL
# With this one, cd could enter another folder with the same name.
CDPATH=
# What is written here is only for its owner.
umask 077

DASHBOARD=https://toque.cc/dashboard/bulksms
JOB_ID='sms-bulk-[0-9a-f]{16}-[0-9a-f]{8}'

dir=
upload=
again=
above=
tmp=
locked=
locked_above=
undo=
cut=

say() { printf '%s\n' "$*" 2>/dev/null; } # nobody may be there to read it
die() {
  [ -n "$cut" ] || printf 'Error: %s\n' "$*" >&3 # whoever cut it knows why
  exit 1
}

usage() {
  printf 'Usage: send-campaign.sh DIR [--upload ID] [--again]\n' >&3
  exit 1
}

# mark STEP: add a line to sent.txt.
mark() {
  now=$(date -u +%Y-%m-%dT%H:%M:%SZ) && { printf '%s %s\n' "$now" "$1" >>"$dir/sent.txt"; } 2>/dev/null
}

unlock() {
  ( # a signal does not stop it half way
    trap '' HUP INT TERM
    [ -z "$locked" ] || rmdir "$dir/.lock"
    [ -z "$locked_above" ] || rmdir "$above/.lock"
  )
  locked=
  locked_above=
}

# shellcheck disable=SC2317,SC2329 # the trap below runs it
cleanup() {
  # Until toque starts nothing was sent, and the folder is left as open as it was.
  case $undo in
    remove) rm -f "$dir/sent.txt" ;;
    fail) mark failed ;;
  esac
  unlock
  [ -z "$tmp" ] || rm -rf "$tmp"
}
trap cleanup EXIT
# A signal ends the program that is running, and this script only takes note of it. Before the send, it ends when it
# knows what it has to undo; after it, it has to mark how the send ended.
trap 'cut=1' HUP INT PIPE TERM
# Until the send, only this script speaks, and not the shell, which tells of each program that a signal ends.
exec 3>&2 2>/dev/null

while [ $# -gt 0 ]; do
  case $1 in
    --upload)
      [ $# -ge 2 ] || usage
      upload=$2
      case $upload in
        *[!0-9a-f]*) upload= ;;
      esac
      # What was given is not shown: the address of an upload, given by mistake, is a secret.
      [ "${#upload}" -eq 32 ] || die "--upload needs the ID of the upload, 32 digits from 0 to f, as toque prints it. Nothing was sent."
      shift
      ;;
    --again) again=1 ;;
    -* | '') usage ;;
    *)
      [ -z "$dir" ] || usage
      dir=$1
      ;;
  esac
  shift
done
[ -n "$dir" ] || usage
while [ "${dir%/}" != "$dir" ] && [ "$dir" != / ]; do dir=${dir%/}; done

is_there() { [ -e "$1" ] || [ -L "$1" ]; }

# marks FILE: what this sent.txt has, if it can be read. A zero byte, which a disk can leave after a power cut and the
# shell does not see, is given as a byte 1, which no mark has.
marks() { tr '\000' '\001' 2>/dev/null <"$1"; }

# only FILE ENDS: in this sent.txt each `sending` has one of these ends after it, and there is nothing else. With
# `failed`, it is the rule of recipients.py for an open folder. For grep the file is one line, where a byte 3 is a line
# end and a byte 4 is the return that Windows puts before it; the ones that it had are a byte 1 too.
only() {
  end="$(printf '\004')?$(printf '\003')"
  marks "$1" | tr '\003\004\n\r' '\001\001\003\004' | grep -Eq "^([!-~]+ sending${end}[!-~]+ ($2)($end|\$))+\$"
}

# refuse_closed FILE WHAT: say what happened, by this sent.txt, to WHAT, and what --again would do.
refuse_closed() {
  [ -z "$cut" ] || exit 1 # they may not have been read whole
  job=$(marks "$1" | sed -En "s/^[!-~]* sent ($JOB_ID).*/\1/p" | tail -n 1)
  {
    say "Error: Nothing was sent now."
    [ -z "$job" ] || say "$2 was sent already, as $job. See how it went with toque sms status --id $job"
    only "$1" "failed|sent $JOB_ID" ||
      say "A send of $2 was cut or not confirmed, so its campaign may be running. Look for it with toque sms list"
    say "The campaigns are also in $DASHBOARD"
    say_again
  } >&3
  exit 1
}

say_again() {
  if [ -n "$upload" ]; then
    say "With --again it would be sent all the same. An upload makes one campaign, however many times it is sent; but if the first send was of recipients.csv or of another upload, everybody would get the message again, and it would be charged again. That is for the person to decide."
  else
    say "With --again it would be sent all the same: everybody in the list would get the message again, and it would be charged again. That is for the person to decide."
  fi
}

# lock FOLDER: take its .lock, as build and split do, so that none of them works in it at the same time.
lock() {
  # A signal does not stop it when the folder is made and nobody knows it.
  (trap '' HUP INT TERM && mkdir "$1/.lock" 2>/dev/null) && return
  is_there "$1/.lock" ||
    die "$1 cannot be written, and without a mark in it the campaign could go out twice. Nothing was sent. Check the folder's permissions and the space of the disk."
  # What a build or a split was moving is in there.
  [ -z "$(ls -A "$1/.lock" 2>/dev/null)" ] ||
    die "$1/.lock is there, and not empty: a build or a split is at work in this campaign, or was cut and left people out. Nothing was sent. If none is at work, delete that folder and run recipients.py build again before you send it."
  die "$1/.lock is there: a build, a split or another send is at work in this campaign, or was cut. Nothing was sent. If none is at work, delete that folder and run this again."
}

# need NAME BYTES: this file of the folder has something in it, and no more than what toque takes.
need() {
  # shellcheck disable=SC2015 # any of them that is not so ends it
  [ -f "$dir/$1" ] && [ -r "$dir/$1" ] && [ -s "$dir/$1" ] ||
    die "$dir has no $1 that can be read, or it is empty. Nothing was sent."
  size=$(wc -c <"$dir/$1") || die "$dir/$1 cannot be read. Nothing was sent."
  size=$((size)) # some put spaces before it
  [ "$size" -le "$2" ] || die "$dir/$1 has $size bytes, and toque takes $2 at most. Nothing was sent."
}

[ -n "${TOQUE_API_KEY:-}" ] || die "TOQUE_API_KEY is not set, and toque needs it. Nothing was sent."
command -v toque >/dev/null 2>&1 || die "toque is not installed, or it is not in the PATH. Nothing was sent."
# An older toque says that no campaign was made also when it cannot know it. A `dev` is one that somebody built.
# With a CLI_VERSION in the environment, toque would say that one.
version=$(CLI_VERSION='' toque version 2>/dev/null | sed -n '1s/^toque version //p')
printf '%s\n' "$version" |
  grep -Eqx 'v?0\.6\.[1-9][0-9]*|v?0\.([7-9]|[1-9][0-9]+)\.[0-9]+|v?[1-9][0-9]*\.[0-9]+\.[0-9]+|dev(-.+)?' ||
  die "This toque is ${version:-of an unknown version}, and to send it has to be 0.6.1 or later. Nothing was sent. Run /toque:setup to update it."
# shellcheck disable=SC2015 # any of the two that fails ends it
real=$(cd -- "$dir" 2>/dev/null && pwd -P) && [ -r "$dir" ] ||
  die "$dir is not a folder that can be read. Nothing was sent."
# The people of a part are also in the list of the folder above it. For some disks, PART-1 is part-1.
case ${real##*/} in
  [Pp][Aa][Rr][Tt]-*) above=${real%/*} ;;
esac

# With the lock, no other program changes the folder until the mark is there.
if [ -n "$above" ]; then
  lock "$above"
  locked_above=1
fi
lock "$dir"
locked=1
need message.txt 5120
[ -n "$upload" ] || need recipients.csv 16777216
for part in "$dir"/part-*; do
  [ ! -d "$part" ] ||
    die "$dir is split in parts, which have all the people of its list. Nothing was sent. Send each part, from $dir/part-1 on, and not the whole."
done
first=1
! is_there "$dir/sent.txt" || first=
if [ -z "$again" ]; then
  if [ -n "$above" ] && is_there "$above/sent.txt" && ! only "$above/sent.txt" failed; then
    refuse_closed "$above/sent.txt" "$above, which has the people of this part,"
  fi
  if [ -z "$first" ] && ! only "$dir/sent.txt" failed; then
    refuse_closed "$dir/sent.txt" "$dir"
  fi
fi
tmp=$(mktemp -d "${TMPDIR:-/tmp}/toque-send.XXXXXX" 2>/dev/null) ||
  die "A temporary folder cannot be made in ${TMPDIR:-/tmp}. Nothing was sent."

if [ -n "$first" ]; then
  # With set -C only one run can make it.
  (trap '' HUP INT TERM && set -C && : >"$dir/sent.txt") 2>/dev/null ||
    die "$dir/sent.txt could not be made now: another program may have begun to send this campaign. Nothing was sent."
  undo=remove
elif [ -n "$(marks "$dir/sent.txt" | tail -c 1)" ]; then
  { echo >>"$dir/sent.txt"; } 2>/dev/null
fi
mark sending ||
  die "$dir/sent.txt cannot be written, and without a mark in it the campaign could go out twice. Nothing was sent. Check its permissions and the space of the disk."
undo=fail
# So that a power cut does not lose the mark. Not every system has it, and some take no name.
sync "$dir/sent.txt" 2>/dev/null || sync 2>/dev/null
unlock
[ -z "$cut" ] || exit 1
undo=
exec 2>&3 3>&-

if [ -n "$upload" ]; then
  set -- --upload "$upload"
else
  set -- --csv "$dir/recipients.csv"
fi
# What toque says is shown as it comes and kept, to know how it ended. When nobody reads the output any more, tee goes
# on, and so does toque.
{
  toque sms send --template "$dir/message.txt" "$@"
  say $? >"$tmp/code"
} 2>&1 | (
  trap '' PIPE
  tee "$tmp/shown"
)

# no_upload: no list went in an upload, by --upload or by toque itself, which says so. When it cannot be told, it is not.
no_upload() {
  [ -z "$upload" ] &&
    said=$(sed -n -e '/^Template: /d' -e '/^CSV: /d' -e '/[Uu]pload/p' "$tmp/shown") && [ -z "$said" ]
}

code=$(cat "$tmp/code" 2>/dev/null)
job=$(sed -En "s/^Job ID: ($JOB_ID)[[:space:]]*\$/\1/p" "$tmp/shown" | tail -n 1)
error=$(sed -n '/^Error: /{p;q;}' "$tmp/shown")
ended=not-confirmed
case $code:$job:$error in
  0:?*:*) ended="sent $job" ;;
  # A 403 that names a campaign: it was created, and its account was suspended meanwhile. It may have sent messages.
  "1::Error: failed to create bulk SMS job: API error (HTTP 403)"*sms-bulk-*) ;;
  # An upload that somebody gives may be refused because it has a campaign.
  "1::Error: failed to create bulk SMS job: "*) [ -n "$upload" ] || ended=failed ;;
  # toque repeats the request of an upload, and the one before may have made the campaign.
  "1::Error: authentication failed - check your API key") no_upload && ended=failed ;;
  # The shell could not run it.
  126:: | 127::) ended=failed ;;
esac
mark "$ended" ||
  say "$dir/sent.txt cannot be written: it says that the campaign may have been sent, and not how it ended." >&2

say
case $ended in
  sent*)
    say "Sent: $job"
    say "Follow it in $DASHBOARD"
    exit 0
    ;;
  failed)
    say "Nothing was sent now: this run made no campaign, and the error above says why." >&2
    exit 1
    ;;
esac
{
  say "${error:+The error above is from toque itself. }From here it cannot be told whether the campaign was made, so it may be running."
  say "Look for it now, and again in a minute, with toque sms list, or in $DASHBOARD"
  say_again
} >&2
exit 3
