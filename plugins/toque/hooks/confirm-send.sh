#!/bin/sh
# Makes Claude Code ask before a command that sends a real SMS: the CLI's `toque sms send` and `toque sms single`, the
# plugin's send-campaign.sh, and a call to the API's two paths that send.
#
# With another question, it also asks before a `toque sms` that has another address, configuration or key, or that is
# told to show the messages: a rule that allows `toque sms list *` for good lets those options in. An address of this
# machine in the environment is not another one.
#
# It reads the PreToolUse event and answers "ask", or nothing to let the command go on. A send it misses costs money and
# cannot be undone; a needless question costs a click. So when in doubt, it asks. What it cannot see is a send inside a
# file that the command runs.

# Bytes, not letters: in a UTF-8 locale, the sed and the tr of macOS stop at a byte that is not UTF-8.
LC_ALL=C
export LC_ALL

because() {
  printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"'"$1"'"}}'
  exit 0
}
ask() {
  # With a heredoc or a search, what sends may be only in the text of the command. Nobody can tell from here what the
  # command does with that text, so it asks all the same, and only the words are others. They are the ones of a send
  # when a client is run as such, out of the search, when nobody can tell, and when a tool fails.
  case $event in
    *'<<'* | *grep* | *'rg '* | *'sed -n'* | *awk*)
      rest=$(printf '%s\n' "$text" | sed -E 's/([;&|(])[[:space:]]*(e?grep|rg|sed|awk)[[:space:]][^;&|]*/\1/g')
      path='/sms/(single|bulk)'
      sends='send-campaign\.sh|(toque|\$)[^;&|]*[[:space:]]sms[[:space:]][^;&|]*(send|single)'
      sends="$sends|toque[[:space:]]+sms[[:space:]]*[;<\$]"
      # An HTTP client with one of the two paths or, whatever its address, with a body.
      client='(curl|wget|https?|xhs?|irm|iwr|Invoke-[A-Za-z]+)(\.exe)?[[:space:]]([^;&|]*[[:space:]])?'
      body='(-[A-Za-z]*[XdFT]|--(data|json|form|request|post|upload))'
      sends="$sends|${client}[^;&|]*$path|$client$body"
      # The code that an interpreter gets, in an argument or in a heredoc, and a script.
      runs='(python|node|deno|bun|ruby|php|perl)[0-9.]*[[:space:]]([^;&|]*[[:space:]])?'
      sends="$sends|$runs-[cerp][[:space:]].*$path"
      sends="$sends|python[0-9.]*[[:space:]][^;&|]*<<.*(requests\.|urllib|httpx|http\.client)"
      sends="$sends|(node|deno|bun|php|ruby)[[:space:]][^;&|]*<<.*$path|[;&][[:space:]]*(\./|(ba)?sh[[:space:]])"
      printf '%s\n' "${rest:-send-campaign.sh}" | grep -Eq "$sends"
      [ $? -ne 1 ] || because "This may send real SMS and spend credits. Nothing is sent only if the command just writes a file or searches in one. / Esto puede enviar SMS reales y gastar créditos. No se envía nada solo si el comando se limita a escribir un fichero o a buscar en él."
      ;;
  esac
  case $text in
    *send-campaign.sh*--again*)
      because "This sends the campaign again: whoever got it the first time gets a second message, and it spends credits again. Approve it only if you know how the first send ended. / Esto envía la campaña otra vez: quien ya la recibió recibe un segundo mensaje, y gasta créditos de nuevo. Apruébalo solo si sabes cómo acabó el primer envío."
      ;;
  esac
  because "This sends real SMS and spends credits. Approve it only if you have seen how many messages go out and what they cost. / Esto envía SMS reales y gasta créditos. Apruébalo solo si has visto cuántos mensajes salen y cuánto cuestan."
}
ask_of_options() {
  because "This toque command can send your API key and your list to another address, or show Claude your customers' messages. Approve it only if you know why it has that option. / Este comando de toque puede mandar tu API key y tu lista a otra dirección, o enseñarle a Claude los mensajes de tus clientes. Apruébalo solo si sabes por qué lleva esa opción."
}

event=$(cat)
[ -n "$event" ] || ask

# as_text EVENT: the text that the patterns below can read. The first sed takes JSON away:
# - a backslash becomes a line end, which JSON cannot have inside a string, so that what is left are JSON's own escapes;
# - a line end becomes `;`, as it ends a command, except after a backslash or a backtick;
# - the fields that are not the command go away, and the quotes around the others become `;`.
# The shell's quotes become spaces, and `...` becomes $(...).
# The second sed takes away what sends nothing, `send --help` and the options of a filter such as `| cut -d, -f1`, and
# gives two lines: one with each $(...) as one word, and one with it as a command of its own.
# shellcheck disable=SC2016 # the $ and the ` are for sed
as_text() {
  printf '%s\n' "$1" | tr '\n' ' ' |
    sed -E '
      s/\\\\/\
/g
      s/\\"/ /g
      s/\\r//g
      s/(\n|`)[[:space:]]*\\n/ /g
      s/`([^`]*)`/\$(\1)/g
      s/\\n/;/g
      s/\\t/ /g
      s/\\u00(26|3[bB])/;/g
      s/"(cwd|description|transcript_path)"[[:space:]]*:[[:space:]]*"[^"]*"//g
      s/"/;/g
    ' |
    tr "\n'\`" '   ' |
    sed -E '
      s/[[:space:]](send|single)[[:space:]]+(--help|-h)([[:space:];&|)])/ help\3/g
      s/\|[[:space:]]*(awk|cut|grep|tr)([[:space:]]+-[^[:space:];&|]*)+/|/g
      h
      s/\$\(/;/g
      x
      s/\$\([^()]*\)/$x/g
      s/\$\([^()]*\)/$x/g
      G
    '
}
text=$(as_text "$event")

# Most commands end here. No text at all means that a tool above failed.
case $text in
  '') ask ;;
  *[sS][mM][sS]* | *send-campaign.sh*) ;;
  *) exit 0 ;;
esac

# has [-i] PATTERN: only grep's "no match" is a no, so a grep that fails ends in a question.
has() {
  printf '%s' "$text" | grep -Eq "$@"
  [ $? -ne 1 ]
}

has 'send-campaign\.sh' && ask

# The text starts and ends with JSON's braces, so no pattern needs ^ or $.

# `sms` as a word, the options that may follow it, each with its value, and the end of a word.
sms='[^a-z/_-]sms'
options='([[:space:]]+-[^[:space:]=]+(=[[:space:]]*|[[:space:]]+)[^[:space:];&|]+)*'
word_end='[[:space:];&|)]'

# The CLI by its name, or in a variable: $BIN sms send.
cli=
if has -i 'toque' || has -i '\$\{?[a-z_][a-z0-9_]*\}?[[:space:]]+sms[[:space:]]'; then
  cli=1
  # toque sms send, toque sms -k x send, ['toque', 'sms', 'send']
  has -i "$sms"'[[:space:]]([^;&|]*[[:space:]])?(send|single)'"$word_end" && ask
  # The subcommand in a variable: toque sms -k "$KEY" "$step"
  has -i "$sms$options"'[[:space:]]+\$' && ask
  # The subcommand in another place, so that `sms` ends a command, a string or a list, or a placeholder follows it:
  # T="toque sms"; $T send, base = ['toque', 'sms'], f"toque sms {step}"
  has -i "$sms$options"'[[:space:])]*[];&|,#<{%]' && has -i '[^a-z0-9._/-](send|single)'"$word_end" && ask
fi

# A path alone may be a search, as in grep -rn "/sms/single" src: it counts next to a sign of a call.
calls_an_api() {
  # https://api.toque.cc/v1/toque/sms, $API/sms
  has -i '(://|\$)[^[:space:]]*/sms[^a-z0-9_-]' ||
    # curl api.toque.cc/v1/toque/sms/single
    has -i '[[:space:];&|(/](curl|wget|xh|https?)(\.exe)?[[:space:]]' ||
    # irm api.toque.cc/v1/toque/sms/single -Method Post
    has -i '[[:space:];&|(/](iwr|irm|invoke-webrequest|invoke-restmethod)[[:space:]]' ||
    # fetch(API + '/sms/single', ...)
    has -i 'fetch\(|axios|https?\.(client|request)' ||
    # requests.request('POST', API + '/sms/single')
    has -i 'requests|httpx|urllib|\.post'
}

# A GET of the bulk path lists the campaigns, so that path counts next to a sign of a body.
has_a_body() {
  # -X POST, requests.post, wget --post-file
  has -i 'post' ||
    # http -f URL sms_template_file@m.txt
    has 'sms_template_file' ||
    # curl --data @b, and with the value against the option: curl -d@b
    has '[[:space:]](-d|-F|--data|--form|--json|--upload-file)' ||
    # curl -T b, and after other letters: curl -sF a=@b
    has '[[:space:]]-[a-zA-Z]{0,4}[dFT][[:space:]]'
}

# The end of a path: what follows is not more of it, as in /bulk/check or /bulk/$ID/cancel, but for a last slash.
path_end='([^/a-z0-9._-]|/[^/a-z0-9._{$<-])'

if calls_an_api; then
  # curl -d @b "$API/sms/single"
  has -i '/sms/single'"$path_end" && ask
  # curl -F a=@b "$API/sms/bulk"
  has -i '/sms/bulk'"$path_end" && has_a_body && ask
  # curl -d @b "$API/sms/$kind"
  has -i '/sms/[{$]' && has_a_body && ask
  # The address up to /sms in one place and the rest in another: BASE=https://.../sms; curl -d @b "$BASE/single"
  if has -i '/sms/?[^/a-z0-9._-]'; then
    has -i '[^a-z0-9._-]single'"$path_end" && ask
    has -i '[^a-z0-9._-]bulk'"$path_end" && has_a_body && ask
  fi
fi

# No send. What is left is what the other question is for.
[ -n "$cli" ] || exit 0

# The event again, while the shell's quotes can be told: \" and '. Without the address in the environment when it is of
# this machine, and without the pattern of a search: in grep "toque sms" . -c, toque does not run.
name='CLI_API_?ENDPOINT'
quote='(\\"|'"'"')?'
here='(https?://)?(127\.0\.0\.1|localhost|\[::1\])(:[0-9]+)?(/[^[:space:]"'"'"'\;&|)]*)?'
end='([[:space:]";,&|)}]|\\[nrt])'
search='((\\n|[[:space:]";&|(])(grep|egrep|rg)([[:space:]]+-[a-zA-Z-]+)*[[:space:]]+)'
event=$(
  printf '%s\n' "$event" | tr '\n' ' ' | sed -E '
    s#'"$name$quote"'[]}]?[[:space:]]*[=:,]?[[:space:]]*'"$quote$here$quote$end"'# \8#g
    /alias|function|\(\)/!{
      s#'"$search"'\\"toque sms[^\\"$`]*\\"#\1word#g
      s#'"$search"\''toque sms[^\\"'\'']*'\''#\1word#g
    }
  '
)

# What does not end a command, as `2>&1`, and the --no-preview that is true.
plain='
  s/[0-9]*[<>]&[0-9-]*|&>>?/ /g
  s/--no-preview=[[:space:]]*(1|[tT]|true|True|TRUE)([[:space:];&|)])/ \2/g
'
text=$(as_text "$event" | sed -E "$plain")
[ -n "$text" ] || ask_of_options
has -e '--no-preview=' && ask_of_options

# CLI_API_ENDPOINT=http://..., $env:CLI_API_ENDPOINT = '...', os.environ['CLI_API_ENDPOINT'] = '...', and what sets it
# with no sign: set -x CLI_API_ENDPOINT http://... A name after a $ is only read.
has -i '[^a-z_{$]'"$name"'[])}[:space:]]*[+=:,][[:space:]=]*[^[:space:];&|]' && ask_of_options
has -i '\{'"$name"':?=' && ask_of_options
has -i '[;&|[:space:]](set|setx|set-item)[[:space:]][^;&|]*'"$name"'[[:space:]]+[^[:space:];&|]' && ask_of_options

# In the same command: after `sms`, or between `toque` and it, with its value. After a `|` or before `toque`, they are
# of another program.
option='[[:space:]](-[uck]|--(api-url|api-key|config)[[:space:]=;&|)])'
valued='[[:space:]](-[uck]|--(api-url|api-key|config))([^[:space:]]+|[[:space:]]+[^[:space:]]+)'
has_an_option() {
  has -i "$sms"'([[:space:]][^;&|]*)?'"$option" ||
    has -i 'toque[^;&|]*'"$valued"'[^;&|]*[[:space:]]sms'"$word_end"
}
has_an_option && ask_of_options
# In a variable: O="-u other:80"; toque $O sms list
has -i -e '(-u|--api-url)[[:space:]=]*https?:' && ask_of_options
has -i '=[[:space:]]*\(?[[:space:]]*(-[uck]|--(api-url|api-key|config)[[:space:]=])' &&
  has -i '(toque|sms)[[:space:]][^;&|]*\$' && ask_of_options

# And with each argument in quotes as one word: a `;` in the name of a file, --csv "a;b.csv" -u other:80, ends nothing.
event=$(
  printf '%s\n' "$event" | sed -E '
    s/\\"([^"\\]|\\[^"]|\\\\\\")*\\"|'"'"'([^'"'"'"\\]|\\.)*'"'"'/ word /g
    s/\\\\[;&|]/x/g
  '
)
text=$(as_text "$event" | sed -E "$plain")
[ -n "$text" ] || ask_of_options
has_an_option && ask_of_options

exit 0
