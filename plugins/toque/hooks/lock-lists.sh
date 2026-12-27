#!/bin/sh
# Keeps the customers' data out of the conversation. When Claude is going to open a file of customers, it answers:
# - "deny" for a list that the plugin made: a file of data in `toque-campaigns/`, but for the ones that Claude writes;
# - "ask" for a file of the person that a list came from. `build` writes their paths in `toque-campaigns/.sources`.
#
# It is a lock against a slip of Claude, and not against somebody who wants to get round it. So it is the other way
# round from confirm-send.sh: when it cannot tell, it lets the call go on, as a hook that is in the way of ordinary work
# gets turned off. In a command it looks at names, and does not follow where a `cd` or a variable leads.

# Bytes, not letters: in a UTF-8 locale, the sed and the tr of macOS stop at a byte that is not UTF-8.
LC_ALL=C
export LC_ALL

answer() {
  printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"'"$1"'","permissionDecisionReason":"'"$2"'"}}'
  exit 0
}
deny() {
  answer deny "This file has the data of the person's customers, and what you open stays in the conversation. Without opening it: \`toque sms check --no-preview\` says which row is wrong and why, the plugin's \`recipients.py\` with \`inspect\` says the columns and the counts, and \`wc -l\` the rows. If a row has to be looked at, the person opens the file, not you. Use the skill toque:campaign, if you have not, which says how. Do not look for another way to open it."
}
ask() {
  answer ask "This can show Claude your customers' data. Say no unless you want Claude to see them. / Esto puede enseñarle a Claude los datos de tus clientes. Di que no, a no ser que quieras que los vea."
}

event=$(cat)
project=${CLAUDE_PROJECT_DIR:-.}

# Most calls end here: this runs before each file that Claude reads, in any project. A hook starts in Claude's folder.
# With a `-` before, the name is in the path of the transcript.
case $event in
  *[!-]toque-campaigns*) ;;
  *) [ -d toque-campaigns ] || [ -d "$project/toque-campaigns" ] || exit 0 ;;
esac

# Where Claude is in the project, which can have the name of the folder of the campaigns too. Both from `pwd`, as on
# Windows the project comes as C:\a, and the shell says /c/a.
here=$(pwd -P)
here=${here#"$(cd "$project" 2>/dev/null && pwd -P)"}

# Characters that no command has, in the place of: a backslash, a quote inside a text of JSON, a line end, and the two
# quotes around a word of the shell.
slash=$(printf '\001') quote=$(printf '\002') line=$(printf '\003') open=$(printf '\004') close=$(printf '\005')

event=$(printf '%s\n' "$event" | tr '\n' ' ' | sed -E '
  s/\\\\/'"$slash"'/g
  s/\\"/'"$quote"'/g
  s/"[[:space:]]*:[[:space:]]*"/":"/g
')

# field NAME: a text of the event, as it is.
field() {
  case $event in *"\"$1\":\""*) ;; *) return ;; esac
  value=${event#*"\"$1\":\""}
  printf '%s\n' "${value%%\"*}" | sed -E '
    s/\\n/'"$line"'/g
    s/\\t/ /g
    s/\\u0026/\&/g
  '
}

# Windows writes a path with another slash, and does not tell the case, as macOS.
same_form() { tr "${slash}\\\\A-Z" '//a-z'; }
# form PATH: a path to compare, with no slash at the end.
form() { printf '%s\n' "$1" | same_form | sed 's|//*$||'; }

# sources: the paths in the notes of the project, and of the folder of campaigns where Claude is, one in each line. Only
# the last ones, some 200.
sources() {
  for folder in "$project" "${PWD%/toque-campaigns*}"; do
    [ ! -f "$folder/toque-campaigns/.sources" ] || tail -c 20000 "$folder/toque-campaigns/.sources" 2>/dev/null
  done | tr -d '\r' | same_form
}

data='\.(csv|tsv|json|jsonl|ndjson|xlsx)'

# --- `Read` and `Grep`: the path ---

# look PATH: a file, or what a search opens in a folder.
look() {
  path=$1
  case $path in /* | ?:*) ;; *) path=$(field cwd)/$path ;; esac
  path=$(form "$path")
  sources | grep -qxF -e "$path" && ask
  case $path in */toque-campaigns/*) ;; *) return ;; esac
  # In a project with this name, only what is in its own `toque-campaigns/` is of a campaign.
  grep -qx '\*' "$project/.gitignore" 2>/dev/null || path=${path#"$(form "$project")"}
  case $path in
    */toque-campaigns/*/test-[0-9]*/* | */sample.csv) ;;
    */toque-campaigns/*) printf '%s\n' "$path" | grep -Eq "($data|/\*+|[{][^/]*(csv|tsv|json|xlsx)[^/]*})\$" && deny ;;
  esac
}

case $event in
  *'"tool_name":"Read"'*)
    look "$(field file_path)"
    ;;
  *'"tool_name":"Grep"'*)
    path=$(field path) glob=$(field glob) mode=$(field output_mode)
    [ "$mode" != count ] || exit 0
    case $glob in
      *recipients.csv | *rejected.csv) deny ;;
      \*.csv | \*\*/\*.csv | *"{"*csv*"}") # in all the project, the lists too
        case $(form "$path") in '' | . | "$(form "$project")") deny ;; esac
        ;;
    esac
    case $mode:${path##*[/"$slash"]} in
      *:*?.*) look "$path" ;;
      content:*) look "${path:-.}/${glob:-*}" ;;
    esac
    ;;
esac

# --- A command: the names in it ---

command=$(field command)
[ -n "$command" ] || exit 0

# The names of the sources, as a pattern. In the command, a space or a bracket can have a backslash before it.
# shellcheck disable=SC2016 # the $ is for sed
own=$(sources | sed '
  s|.*/||
  /^$/d
  s/[][\.*^${}?+|]/\\&/g
  s/[ ()]/.?./g
' | tr '\n' '|')
own=${own%|}

# What has no name of these ends here.
printf '%s\n' "$here $command" | grep -Eqi "recipients|rejected|toque-campaigns${own:+|$own}" || exit 0

runs_code='(python|py|node|deno|bun|ruby|perl|php)[0-9.]*'
word_start='(^|[^A-Za-z0-9_.-])'
reads='cat|tac|head|tail|less|more|bat|sed|awk|[efz]?grep|rg|cut|sort|uniq|shuf|nl|od|xxd|hexdump|strings|column|paste'
reads="$reads|tr|iconv|diff|comm|join|fold|jq|csv[a-z]+|mlr|unzip -p|done|read|mapfile|$runs_code"
reads="$reads|get-content|gc|type|import-csv|select-string"
word_end="([^A-Za-z0-9_.-]|\$)"
written='(message\.txt|sent\.txt|sample\.csv|\.md)' # by Claude, or by the plugin with no data

# A quoted text that has a sign of the shell is no name of a file, but for "$(...)", which is a command, and for the
# text that `sh -c` runs. Without those, each line is a command with its pipe.
marked=$(printf '%s\n' "$command" | sed -E "
  s/$slash$quote|$slash'//g
  s/$slash($line|\$)/ /g
  s/${slash}[ ()]/_/g
  s/$slash/\\//g
  s/$quote/\"/g
  s/\"([^\"]*)\"|'([^']*)'/$open\\1\\2$close/g
  s/$open([^$close]*(\\\$\\(|\`)[^$close]*)$close/\\1/g
  s/sh -l?c $open([^$close]*)$close/$line\\1/g
")

# The code of an interpreter, in quotes or in the lines after it.
code=$(printf '%s\n' "$marked" |
  grep -Eo "$word_start$runs_code( -[^ $line]+)* (-[A-Za-z]*[cerp] ${open}[^$close]*|[^;&|$line]*<<.*)")

# Then one simple command in each line, from its program on. Not the ones that write to a file, nor a pipe that ends in
# a count, nor the script of the plugin, which shows no row. Of a search, not its pattern.
commands=$(
  printf '%s\n' "$marked" | sed -E "
    :name
    s/(${open}[^;&|()<>$line$close]*)[()]([^;&|<>$line$close]*$data$close)/\\1_\\2/
    t name
    s/${open}[^$close]*([;&|()<>$line]|[{] )[^$close]*$close/_/g
    s/&>/>/g
    s/[0-9]*>&[0-9-]+|[2-9]>+ *[^ ;&|)]+|>+ *\/dev\/(std|tty)[^ ;&|)]*//g
    s/[;&()\`$line]|[{] | [}]| -exec(dir)? /$line/g
  " | tr "$line" '\n' | sed -E '
    />/d
    /recipients\.py|'"$word_start$runs_code"'( -[^ ]+)* [^ ]+ +(inspect|build|split|init)( |$)/d
    /\| *(wc|[Mm]easure-[Oo]bject|[efz]?grep( -[^ ]+)* -[a-zA-Z]*c)[^|]*$/d
  ' | tr '|' '\n' | sed -E "
    s/^ *((do|then|else|if|elif|while|until|!|time|sudo|env|command|timeout [0-9]+|[$]?[A-Za-z_]+ ?=[^ ]*) +)*//
    s/^xargs( -[^ ]+( [0-9%{}]+)?)* +(.*)/\\3 {}/
    s/^</cat /
    s/<+/ /g
    s|^[^ ]*/||
    / -i?(name|path) /!s|^(find [^ ]*toque-campaigns[^ ]*)|\\1/*|
    /^([efz]?grep|rg)( .*)? (-[a-zA-Z]*[clq][a-zA-Z]*|--count)( |\$)/d
    s/^(([efz]?grep|rg|sed|awk|jq)( -[^ ]+)*) +(${open}[^$close]*$close|[^ ]+)/\\1/
  "
)
opens=$(
  {
    printf '%s\n' "$commands" | grep -Ei "^($reads)( |\$)"
    printf '%s\n' "$code"
  } | sed -E "s/(^|[ '\"(\/$open])test-[0-9]+\/[^ '\"]*|[^ '\"(]*$written$word_end/ /g"
)

# has PATTERN: in what is opened. An error of a tool is a no, as anything that cannot be told.
has() { printf '%s\n' "$opens" | grep -Eqi -e "$1"; }

has "(recipients|rejected)\.csv$word_end" && deny
has "toque-campaigns[^ ]*/[^ ]*$data$word_end" && deny

# A `*` that ends a path, when the command is about the campaigns: cat 2027-01-15-enero/*
star='(^|[ /'$open$close'])(r[a-z]*)?\*('$close'| |$)|\*[^ /]*'$data'('$close'| |$)'
case $here$command in
  *toque-campaigns*) has "$star" && deny ;;
  *) star='recipients\.csv' ;;
esac

# A variable alone, a $(...), or what comes by a pipe, when something in the command gives it a name that can be a list:
# f=$(find . -name recipients.csv); head "$f". Not what only counts, looks or moves files.
if has "(^|[ /$open])([\$][{]?[A-Za-z_]*[}]?(\.FullName|$data)?|[{][}])($close| |\$)"; then
  printf '%s\n' "$commands" | grep -Ev '^(wc|toque|stat|file|du|test|\[|ls -[a-zA-Z]*l[a-zA-Z]*|cp|mv|rm|git) ' |
    grep -Eqi "(recipients|rejected)\.csv|^for .* (recipients|rejected)( |\$)|$star" && deny
fi

[ -n "$own" ] && has "$word_start($own)$word_end" && ask
exit 0
