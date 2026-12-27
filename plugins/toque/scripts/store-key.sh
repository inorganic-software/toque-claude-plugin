#!/bin/sh
# Asks for the API key of toque.cc in your terminal, without showing it, and stores it for you only.
#
#   store-key.sh
#
# The key goes in ~/.config/toque/env, which no other user can read, and the profile of your shell gets one line that
# loads it, as TOQUE_API_KEY, in each new terminal. Nothing else is changed, and nothing goes out of your machine. With
# a new key, run it again: the old one stays until the new one is written whole.
#
# It takes the key only from a terminal. Not from an argument, which `ps` shows and the history of the shell keeps, and
# not when Claude runs it, or you do with a `!`, as then the key would be in the conversation.
#
# It ends with 0 when the key was stored, and with another number when it was not.

# With `sh -x`, the key would be on the screen.
set +x
# Bytes, not letters: the ranges in the patterns below must mean ASCII.
LC_ALL=C
export LC_ALL
# What is written here is only for its owner.
umask 077

DASHBOARD=https://toque.cc/dashboard/apikeys
file=${HOME:-}/.config/toque/env
line='[ ! -r ~/.config/toque/env ] || . ~/.config/toque/env'

saved=
new=

say() { printf '%s\n' "$*"; }
die() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

# shellcheck disable=SC2317,SC2329 # the trap below runs it
cleanup() {
  trap '' HUP INT TERM
  [ -z "$saved" ] || stty "$saved" </dev/tty 2>/dev/null
  [ -z "$new" ] || rm -f "$new"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'say; exit 130' INT
trap 'say; exit 143' TERM
# With a Ctrl-Z it would stop, and after `fg` some shells give back a terminal that shows what is typed. A Ctrl-\ would
# end it with no time to give the terminal back.
trap '' QUIT TSTP

[ $# -eq 0 ] || die "This takes nothing after its name. If it was the API key, it is in the history of your terminal now: revoke it at $DASHBOARD and make another."
[ -n "${HOME:-}" ] || die "HOME is not set, so there is no place to store the key."
alone="The API key is asked for only in a terminal of your own, outside Claude Code, so that it is not in the conversation. Nothing was changed."
if [ ! -t 0 ] || [ ! -t 1 ] || ! (: </dev/tty) 2>/dev/null; then
  die "$alone Open a terminal, and paste the same line there."
fi
if [ -n "${CLAUDE_CODE_CHILD_SESSION:-}" ]; then
  die "$alone This one was opened by Claude, or from something that Claude opened, as a tmux or an editor, and it counts as Claude's. Open one from your system, and paste the same line there."
fi
# On macOS, sudo keeps the home of the person. In a container, root may be the only one, in a home of its own.
if [ "$(id -u)" = 0 ] && [ -z "$(find "$HOME/." -prune -user 0 2>/dev/null)" ]; then
  die "This runs as root, and $HOME is of another user, who could not read the key. Nothing was changed. Run the same line without sudo."
fi
if ! { saved=$(stty -g </dev/tty) && stty -echo </dev/tty; }; then
  die "This terminal cannot hide what is typed, so the key is not asked for."
fi

# The shell that ran this or, if that is none of these three, the one of a new terminal.
for shell in "$(ps -o comm= -p "$PPID" 2>/dev/null)" "${SHELL:-}"; do
  shell=${shell##*/}
  shell=${shell#-}
  case $shell in bash | fish | zsh) break ;; esac
done

# folder_of SHELL DEFAULT ARGUMENTS: the folder of its profile, that the shell itself says in the last line, as its own
# files may print something before. .zshenv can choose one that this script does not see.
folder_of() {
  folder=$2
  answer=$(shift 2 && "$@" </dev/null 2>/dev/null | tail -n 1)
  case $answer in /*) folder=$answer ;; esac
}

# The files that a new terminal reads.
# shellcheck disable=SC2016 # the $ is for zsh and for fish
case $shell in
  bash)
    # At login it reads only the first one that is there. A new .bash_profile would hide the .profile.
    for login in .bash_profile .bash_login .profile; do
      [ ! -r "$HOME/$login" ] || break
    done
    set -- "$HOME/.bashrc" "$HOME/$login"
    ;;
  fish)
    folder_of fish "${XDG_CONFIG_HOME:-$HOME/.config}/fish" fish --no-config -c 'printf "\n%s\n" $__fish_config_dir'
    set -- "$folder/config.fish"
    line='[ ! -r ~/.config/toque/env ] || source ~/.config/toque/env'
    ;;
  zsh)
    folder_of zsh "${ZDOTDIR:-$HOME}" zsh -c 'printf "\n%s\n" "${ZDOTDIR:-$HOME}"'
    set -- "$folder/.zshrc"
    ;;
esac

# If one of these is exported, the programs that run from here on would get the key in it.
unset key written
while :; do
  printf 'Paste the API key, then Enter. Nothing shows. Ctrl-C stops: '
  read -r key </dev/tty || {
    say
    die "No key came. Nothing was changed."
  }
  say
  while :; do
    case $key in
      [[:space:]]*) key=${key#?} ;;
      *[[:space:]]) key=${key%?} ;;
      *) break ;;
    esac
  done
  case $key in
    *[!0-9A-Za-z._-]*) ;;
    *) [ "${#key}" -lt 100 ] || [ "${#key}" -gt 1000 ] || break ;;
  esac
  say "Not an API key (${#key} characters). Nothing was changed."
done

# From here on, no signal leaves it half done.
trap '' HUP INT TERM

could_not() { die "Could not write $file. $1 If a key was there, it is as it was."; }

if ! { mkdir -p "${file%/*}" && new=$(mktemp "$file.XXXXXX"); }; then
  could_not "The error above says why."
fi
# echo is a part of every sh, so the key is not an argument of a program. And it goes in a subshell whose output is the
# file until it ends: when the disk is full, the sh of macOS keeps what it could not write, and writes it later wherever
# its output leads by then. Here, that would be the screen.
(exec >"$new" && echo "export TOQUE_API_KEY=$key") 2>/dev/null
read -r written <"$new"
[ "$written" = "export TOQUE_API_KEY=$key" ] || could_not "The disk may be full."
# A link may lead to a folder that is in git, so the file takes its place. mv would put it inside a folder.
if [ -L "$file" ]; then
  rm -f "$file"
elif [ -d "$file" ]; then
  could_not "A folder is in its place."
fi
mv -f "$new" "$file" || could_not "The error above says why."
new=

loaded=
for profile in "$@"; do
  mkdir -p "${profile%/*}" 2>/dev/null
  if grep -qxF -e "$line" "$profile" 2>/dev/null || (exec >>"$profile" && printf '\n%s\n' "$line") 2>/dev/null; then
    loaded=$loaded${loaded:+ and }$profile
  else
    say "Could not write in $profile. Add this line to it:"
    say "$line"
  fi
done
if [ $# -eq 0 ]; then
  say "To have the key in each new terminal, add this line to the profile of your shell:"
  say "$line"
fi
say "Stored in $file, which only you can read.${loaded:+ New terminals load it from $loaded.}"
say "Now start Claude Code in a new terminal: the ones that are open do not have the key."
exit 0
