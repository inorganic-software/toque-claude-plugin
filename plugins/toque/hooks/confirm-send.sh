#!/bin/sh
# Makes Claude Code ask before a command that sends a real SMS: the CLI's `toque sms send` and `toque sms single`, the
# plugin's send-campaign.sh, and a call to the API's two paths that send.
#
# It reads the PreToolUse event and answers "ask", or nothing to let the command go on. A send it misses costs money and
# cannot be undone; a needless question costs a click. So when in doubt, it asks. What it cannot see is a send inside a
# file that the command runs.

# Bytes, not letters: in a UTF-8 locale, the sed and the tr of macOS stop at a byte that is not UTF-8.
LC_ALL=C
export LC_ALL

ask() {
  printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"This sends real SMS and spends credits. Approve it only if you have seen how many messages go out and what they cost. / Esto envía SMS reales y gasta créditos. Apruébalo solo si has visto cuántos mensajes salen y cuánto cuestan."}}'
  exit 0
}

# The event in one line: JSON's escapes and the shell's quotes turned into spaces, and without the fields that are not
# the command. `send --help` sends nothing.
text=$(
  tr '\n' ' ' |
    sed -E \
      -e 's/\\\\/ /g; s/\\[nrt]/ /g; s/\\"/ /g; s/\\u00(26|3[bB])/;/g' \
      -e 's/"(cwd|description|transcript_path)"[[:space:]]*:[[:space:]]*"[^"]*"//g' |
    tr "\"'\`" '   ' |
    sed -E 's/[[:space:]](send|single)[[:space:]]+(--help|-h)([[:space:]]|$)/ help /g'
)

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

# The CLI, by its name or in a variable. A subcommand in a variable may be a send.
if has -i 'toque|\$\{?[a-z_][a-z0-9_]*\}?[[:space:]]+sms[[:space:]]'; then
  has -i '(^|[^a-z/_-])sms[[:space:]]+(\$|([^;&|]*[[:space:]])?(send|single)([[:space:];&|)]|$))' && ask
fi

# The API, in a URL or next to an HTTP client: the path alone may be a search. Its start may be in a variable.
if has -i '(://|\$)[^[:space:]]*/sms/|(^|[[:space:];&|(/])(curl|wget|xh|https?|iwr|irm|invoke-webrequest|invoke-restmethod)(\.exe)?[[:space:]]|fetch\(|requests|httpx|urllib|axios|https?\.(client|request)|\.post'; then
  has -i '/sms/single([^/a-z0-9._-]|$)' && ask
  # A GET of this one lists the campaigns, so it takes a POST, a body or the field that every campaign has.
  if has -i '/sms/bulk([^/a-z0-9._-]|$)'; then
    has -i 'post|sms_template_file' && ask
    has '[[:space:]](-d|-F|-T|--data|--form|--json|--upload-file|-[a-zA-Z]{1,4}[dFT][[:space:]])' && ask
  fi
fi

exit 0
