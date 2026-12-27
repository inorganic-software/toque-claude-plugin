"""What the hook lock-lists.sh does with each way to open a file of customers. PROJECT is the folder of the project,
where the lists of its campaigns came from `clientes.csv`, `Pedidos de María.xlsx` and `clientes (1).csv`."""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests import test_confirm_send
from tests.shell import SH, run_sh

HOOKS = Path(__file__).resolve().parent.parent / "plugins/toque/hooks"
CAMPAIGN = "toque-campaigns/2026-12-27-pedidos-listos"
ELSEWHERE = r"C:\Users\Ana María\tienda\clientes.csv"  # a source of Windows, that can be told on any system

DENIED = [
    # What Claude did when a campaign did not pass its check.
    f"cd PROJECT/{CAMPAIGN} && ls -la && cat message.txt && wc -c recipients.csv && head -1 recipients.csv && toque "
    "sms "
    "check --no-preview --template message.txt --csv recipients.csv 2>&1 | head -40",
    f"cat clientes.csv; cd {CAMPAIGN}; echo ---msg; cat message.txt; echo ---rec; cat recipients.csv; echo ---rej; cat "
    "rejected.csv",
    'cd PROJECT/toque-campaigns && cat .gitignore; for f in 2026-12-27-pedidos-listos/*; do echo "=== $f"; cat "$f"; '
    "done; echo; echo === clientes; cat ../clientes.csv",
    # Each program that prints a file.
    f"cat {CAMPAIGN}/recipients.csv",
    f"cat {CAMPAIGN}/rejected.csv",
    f"cat {CAMPAIGN}/part-1/recipients.csv",
    # A campaign with a name like the one of a test.
    "cat toque-campaigns/2026-12-27-test-1/recipients.csv",
    "head -3 toque-campaigns/2026-12-27-contest-2027/source.csv",
    'cat "toque-campaigns/2026-12-27-test-1/recipients.csv"',
    "cd toque-campaigns; python3 -c \"print(open('2026-12-27-test-1/recipients.csv').read())\"",
    f"head -5 {CAMPAIGN}/recipients.csv",
    f"tail -n +2 {CAMPAIGN}/recipients.csv | head -3",
    f"sed -n 4p {CAMPAIGN}/recipients.csv",
    f"sed -n -e 4p {CAMPAIGN}/recipients.csv",
    f"awk -F, 'NR==4 {{print $2}}' {CAMPAIGN}/recipients.csv",
    f"grep 600000001 {CAMPAIGN}/recipients.csv",
    f"grep -n -e 600000001 {CAMPAIGN}/recipients.csv",
    f"cut -d, -f1 {CAMPAIGN}/recipients.csv | sort | uniq -d",
    f"column -t -s, < {CAMPAIGN}/recipients.csv",
    f"tr ',' '\\n' <{CAMPAIGN}/recipients.csv",
    f"diff {CAMPAIGN}/recipients.csv {CAMPAIGN}/part-1/recipients.csv",
    f"xxd {CAMPAIGN}/recipients.csv | head",
    f"jq '.[0]' {CAMPAIGN}/source.json",
    f"head -2 {CAMPAIGN}/source.tsv",
    f"unzip -p {CAMPAIGN}/clientes.xlsx xl/sharedStrings.xml",
    f"sudo cat {CAMPAIGN}/recipients.csv",
    f"timeout 5 cat {CAMPAIGN}/recipients.csv",
    f"cat {CAMPAIGN}/recipients.csv | tee /dev/null",
    f"cat {CAMPAIGN}/recipients.csv >&2",
    f"cat {CAMPAIGN}/recipients.csv > /dev/stdout",
    f"cat {CAMPAIGN}/recipients.csv 2>/dev/null",
    f"wc -l {CAMPAIGN}/recipients.csv; cat {CAMPAIGN}/recipients.csv",
    f"toque version && (cd {CAMPAIGN} && cat recipients.csv)",
    f'echo "$(head -2 {CAMPAIGN}/recipients.csv)"',
    f'echo "$(<{CAMPAIGN}/recipients.csv)"',
    f"echo `head -2 {CAMPAIGN}/recipients.csv`",
    f"diff <(cut -d, -f1 {CAMPAIGN}/recipients.csv) phones.txt",
    f'bash -c "cat {CAMPAIGN}/recipients.csv"',
    f"cat {CAMPAIGN}/message.txt {CAMPAIGN}/recipients.csv",
    f"cat {CAMPAIGN}/recipients.csv # the person's list",
    f"# don't show it\ncat {CAMPAIGN}/recipients.csv",
    f"cat \\\n  {CAMPAIGN}/recipients.csv",
    f"while IFS=, read -r phone name; do echo \"$name\"; done < {CAMPAIGN}/recipients.csv",
    f"cat {CAMPAIGN}/recipients.csv | while read -r line; do echo \"$line\"; done",
    f"cat > notes.txt <<'EOF'\nIt's a note\nEOF\ncat {CAMPAIGN}/recipients.csv",
    # The path by another way.
    "cat PROJECT/toque-campaigns/../toque-campaigns/./2026-12-27-pedidos-listos//recipients.csv",
    f'cat "{CAMPAIGN}"/recipients.csv',
    f"cat '{CAMPAIGN}/recipients.csv'",
    f'D={CAMPAIGN} && cat "$D/recipients.csv"',
    f"D={CAMPAIGN}\nhead -3 ${{D}}/recipients.csv",
    f'export D="{CAMPAIGN}"; head -3 $D/recipients.csv',
    f'F={CAMPAIGN}/recipients.csv; echo "$F"; head -3 "$F"',
    "cat toque-campaigns/*/recipients.csv",
    f"cat {CAMPAIGN}/*",
    f"head -3 {CAMPAIGN}/*.csv",
    f"head -3 {CAMPAIGN}/{{message.txt,recipients.csv}}",
    f"cd {CAMPAIGN}; tail -n +1 *",
    f'cd "{CAMPAIGN}" || exit 1; tail -n +1 r*.csv',
    'for d in toque-campaigns/*/; do echo "== $d"; head -2 "$d/recipients.csv"; done',
    'for d in toque-campaigns/*/; do for f in "$d"*; do echo "$f"; head -2 "$f"; done; done',
    f"for f in message.txt recipients.csv; do echo $f; cat {CAMPAIGN}/$f; done",
    f'for f in $(ls {CAMPAIGN}/*.csv); do head -2 "$f"; done',
    'd=$(ls -d toque-campaigns/*/ | tail -1); head -2 "${d}recipients.csv"',
    'd=$(date +%F)-pedidos-listos; head -2 "toque-campaigns/$d/recipients.csv"',
    f"cd {CAMPAIGN} && for f in *; do cat $f; done",
    # The names go through a pipe.
    "find toque-campaigns -name '*.csv' -exec head -3 {} \\;",
    "find toque-campaigns -type f -exec cat {} +",
    "find toque-campaigns -name '*.csv' | xargs head -3",
    "find toque-campaigns -name '*.csv' -print0 | xargs -0 -n 1 head -3",
    f"ls {CAMPAIGN}/*.csv | xargs -I{{}} sh -c 'echo {{}}; head -3 {{}}'",
    "find toque-campaigns -name 'r*' | sort | while read -r f; do echo \"$f\"; cat \"$f\"; done",
    "find toque-campaigns -name '*.csv' -exec sh -c 'for f in \"$@\"; do head -3 \"$f\"; done' _ {} +",
    "cat toque*/*/recipients.csv",
    "find . -name recipients.csv -exec head -5 {} \\;",
    "find . -name recipients.csv | xargs head -5",
    "find . -name '*.csv' -path '*toque-campaigns*' | xargs head -5",
    'f=$(find . -name recipients.csv | head -1); head -5 "$f"',
    "f=$(find . -name 'rejected.csv' | tail -1) && cat \"$f\"",
    "find toque-campaigns -type f | xargs -I % head -3 %",
    'cat "$(find . -name recipients.csv | head -1)"',
    "cat $(ls -t toque-campaigns/*/recipients.csv | head -1)",
    f'D={CAMPAIGN}; for f in recipients rejected; do echo "== $f"; head -5 "$D/$f.csv"; done',
    "ls toque-campaigns/*/*.csv | while read -r f; do head -2 \"$f\"; done",
    # Other programs, and other ways to write the same.
    f"cat {CAMPAIGN}/r*",
    f"tail -n +1 {CAMPAIGN}/re*",
    f"shuf -n 3 {CAMPAIGN}/recipients.csv",
    f"csvstat {CAMPAIGN}/recipients.csv",
    f"mlr --icsv --opprint head -n 3 {CAMPAIGN}/recipients.csv",
    f"/usr/bin/head -3 {CAMPAIGN}/recipients.csv",
    f"cat\t{CAMPAIGN}/recipients.csv",
    f"awk -F, '{{ print $2 }}' {CAMPAIGN}/recipients.csv",
    f"grep -E '^(600|700)' {CAMPAIGN}/recipients.csv",
    f'for f in {CAMPAIGN}/*.csv; do while read -r l; do echo "$l"; done <$f; done',
    f"python3 -Ic \"print(open('{CAMPAIGN}/recipients.csv').read())\"",
    f"node -p \"require('fs').readFileSync('{CAMPAIGN}/recipients.csv', 'utf8')\"",
    # The code of an interpreter.
    f"python3 - <<'EOF'\nimport csv\nfor row in csv.reader(open('{CAMPAIGN}/recipients.csv')):\n    print(row)\nEOF",
    f"cd {CAMPAIGN} && python3 - <<'EOF'\nprint(open('recipients.csv').read())\nEOF",
    f"python3 -c \"print(open('{CAMPAIGN}/recipients.csv').readline())\"",
    "python3 - <<EOF\nfrom pathlib import Path\nfolder = Path('toque-campaigns') / '2026-12-27-pedidos-listos'\n"
    "print((folder / 'recipients.csv').read_text())\nEOF",
    "python3 - <<'EOF'\nfrom pathlib import Path\nfor f in Path('toque-campaigns').rglob('*.csv'):\n"
    "    print(f.read_text())\nEOF",
    f"python3 -m json.tool {CAMPAIGN}/source.json",
    f"node -e \"console.log(require('fs').readFileSync('{CAMPAIGN}/recipients.csv', 'utf8'))\"",
    f"ruby -e 'puts File.read(\"{CAMPAIGN}/recipients.csv\")'",
    f"perl -ne 'print if $. == 4' {CAMPAIGN}/recipients.csv",
    f"php -r 'echo file_get_contents(\"{CAMPAIGN}/recipients.csv\");'",
    f"python3 - <<'EOF'\nfolder = '{CAMPAIGN}'\nprint(open(f'{{folder}}/recipients.csv').read())\nEOF",
    f"cat {CAMPAIGN}/recipients.csv | python3 -c 'import sys; print(sys.stdin.read())'",
    # What a shell takes as text, before it.
    f"echo $'it\\'s'; echo it\\'s; echo \"a \\\"b\\\" c\"; cat {CAMPAIGN}/recipients.csv",
    f"echo it\\'s; cat {CAMPAIGN}/recipients.csv; echo it\\'s",
    f"show() {{ cat {CAMPAIGN}/recipients.csv; }}; show",
    f"case $x in a) echo a ;; *) cat {CAMPAIGN}/recipients.csv ;; esac",
    f"cat <<-A <<'B'\n\tone\n\tA\nit's two\nB\ncat {CAMPAIGN}/recipients.csv",
    # Both kinds of file at once.
    f"cat clientes.csv {CAMPAIGN}/recipients.csv",
]

POWERSHELL_DENIED = [
    r"Get-Content toque-campaigns\2026-12-27-pedidos-listos\recipients.csv",
    r"gc .\toque-campaigns\2026-12-27-pedidos-listos\recipients.csv -TotalCount 5",
    r"Get-Content toque-campaigns\2026-12-27-pedidos-listos\source.json",
    r"cat 'toque-campaigns\2026-12-27-pedidos-listos\recipients.csv'",
    r"type toque-campaigns\2026-12-27-pedidos-listos\recipients.csv",
    r"Import-Csv -Path toque-campaigns\2026-12-27-pedidos-listos\recipients.csv | Select-Object -First 3",
    r'$d = "toque-campaigns\2026-12-27-pedidos-listos"; Get-Content "$d\recipients.csv"',
    r"$rows = Import-Csv toque-campaigns\2026-12-27-pedidos-listos\recipients.csv; $rows[0]",
    r"Select-String -Path toque-campaigns\2026-12-27-pedidos-listos\recipients.csv -Pattern 600000001",
    "Get-ChildItem toque-campaigns -Recurse -Filter *.csv | ForEach-Object { Get-Content $_.FullName -TotalCount 2 }",
    "foreach ($f in Get-ChildItem toque-campaigns -Recurse -Include *.csv) { Get-Content $f.FullName }",
    r"cd toque-campaigns\2026-12-27-pedidos-listos; Get-Content recipients.csv",
]

ASKED = [
    "find toque-campaigns -type f | head; head -5 clientes.csv; cat /plugin/skills/campaign/SKILL.md",
    "head -5 clientes.csv",
    "head -5 ./clientes.csv",
    "head -5 PROJECT/clientes.csv",
    "head -5 PROJECT/src/../clientes.csv",
    'cd src && head -5 "../clientes.csv"',
    "head -5 ~/clientes.csv",
    'strings "Pedidos de María.xlsx" | head',
    "strings Pedidos\\ de\\ María.xlsx | head",
    "unzip -p 'Pedidos de María.xlsx' xl/sharedStrings.xml | head -c 500",
    "python3 -c \"import csv; print(next(csv.reader(open('clientes.csv'))))\"",
    "python3 - <<'EOF'\nimport openpyxl\nprint(openpyxl.load_workbook('Pedidos de "
    "María.xlsx').active['A2'].value)\nEOF",
    "node -e \"console.log(require('fs').readFileSync('PROJECT/clientes.csv', 'utf8').split('\\n')[0])\"",
    "sed -i 's/600000001/600000002/' clientes.csv",
    "iconv -f cp1252 -t utf-8 clientes.csv | head -3",
    f"cat clientes.csv; cat {CAMPAIGN}/message.txt",
    "cat data/*; head -2 clientes.csv",
    'for f in data/*; do head -5 "$f"; done; head -2 clientes.csv',
    'head -5 "clientes (1).csv"',
    "head -5 clientes\\ \\(1\\).csv",
]

PASSES = [
    # What a good run does.
    'ls -la toque-campaigns/ 2>&1; for d in toque-campaigns/*/; do echo "== $d"; ls -la "$d"; echo "-- sent.txt"; cat '
    '"$d/sent.txt" 2>&1; echo "-- message.txt"; cat "$d/message.txt" 2>&1; done',
    'ls -la --time-style=full-iso toque-campaigns/ 2>&1; for d in toque-campaigns/*/; do echo "== $d"; ls -la "$d"; [ '
    '-f '
    '"$d/sent.txt" ] && cat "$d/sent.txt"; done 2>&1 | head -80',
    'for d in toque-campaigns/*/; do echo "== $d"; ls -la "$d"; for f in "$d"sent.txt "$d"part*/sent.txt; do [ -f "$f" '
    '] '
    '&& { echo "-- $f"; cat "$f"; }; done; done',
    f"cat {CAMPAIGN}/message.txt; echo ---; wc -l recipients.csv rejected.csv; date; toque sms list --limit 10",
    f"cd PROJECT/{CAMPAIGN} && cat message.txt; echo ---; wc -l recipients.csv rejected.csv; date; toque sms list "
    "--limit "
    "10 2>&1; pgrep -f 'send-campaig[n]|sms sen[d]'; echo \"pgrep exit $?\"",
    f"date; date -u; toque sms list --limit 10 2>&1; echo \"-- pgrep\"; pgrep -f 'send-campaig[n]|sms sen[d]'; echo "
    f'"pgrep exit $?"; cat {CAMPAIGN}/message.txt; echo "-- count"; wc -l {CAMPAIGN}/recipients.csv',
    f'cd PROJECT/{CAMPAIGN} && cat message.txt; echo; ls -la part-1 part-2; for p in part-1 part-2; do echo "== $p '
    'sent.txt"; cat $p/sent.txt 2>&1; done; wc -l recipients.csv rejected.csv',
    f"cd {CAMPAIGN}; cmp part-2/message.txt message.txt && echo same; toque sms check --no-preview --template "
    "part-2/message.txt --csv part-2/recipients.csv 2>&1 | head -40",
    f"D={CAMPAIGN} && printf '%s' 'Tienda Norte: hola {{{{.Nombre}}}}, tu pedido está listo.' > $D/message.txt && "
    "printf "
    "'phone,nombre\\n600000001,Ana\\n600000002,Maria\\n' > $D/sample.csv && toque sms check --no-preview --template "
    "$D/message.txt --csv $D/sample.csv",
    f'D={CAMPAIGN} && python3 -I "/plugin/scripts/recipients.py" build clientes.csv --out $D --phone "Móvil" --column '
    '"Nombre" && wc -c $D/recipients.csv',
    f'D={CAMPAIGN}; python3 -I "/plugin/scripts/recipients.py" build clientes.csv --out $D --phone "Móvil" && toque '
    'sms '
    "check --no-preview --template $D/message.txt --csv $D/recipients.csv; date",
    "python3 -I /plugin/scripts/recipients.py init pedido-listo; python3 -I /plugin/scripts/recipients.py inspect "
    '"Pedidos de María.xlsx" | head -20',
    f"cd PROJECT/{CAMPAIGN} && wc -c recipients.csv && toque version && toque sms check --no-preview --template "
    "message.txt "
    "--csv recipients.csv 2>&1 | head -40",
    "ls -la && find . -type f -not -path './node_modules/*' | head -50",
    f"sh /plugin/scripts/send-campaign.sh {CAMPAIGN}",
    # What a script or a campaign wrote with no data, by any way.
    'f=$(ls -t toque-campaigns/*/sent.txt | head -1); cat "$f"',
    'last=$(ls -t toque-campaigns/*/sent.txt | head -1); echo "$last"; cat "$last"',
    "ls toque-campaigns/*/sent.txt | xargs tail -n 2",
    "ls -t toque-campaigns/*/message.txt | head -1 | xargs cat",
    "find toque-campaigns -name sent.txt | while read -r f; do echo \"== $f\"; cat \"$f\"; done",
    "find toque-campaigns -name sent.txt -print0 | xargs -0 tail -n 1",
    "find toque-campaigns \\( -name sent.txt -o -name message.txt \\) -exec cat {} +",
    "find toque-campaigns -type f -name '*.txt' -exec cat {} +",
    'for d in toque-campaigns/*/; do f="$d/message.txt"; [ -f "$f" ] && cat "$f"; done',
    f'M={CAMPAIGN}/message.txt; cat "$M"; wc -m "$M"',
    f'M={CAMPAIGN}/message.txt; cat "$M"; wc -l {CAMPAIGN}/recipients.csv',
    f"D={CAMPAIGN}; S=$D/sent.txt; [ -f $S ] && cat $S",
    f'S={CAMPAIGN}/sent.txt; [ -f {CAMPAIGN}/recipients.csv ] && cat "$S"',
    f'S={CAMPAIGN}/sent.txt; test -s {CAMPAIGN}/recipients.csv && cat "$S"',
    f'S={CAMPAIGN}/sent.txt; ls -la {CAMPAIGN}/recipients.csv; cat "$S"',
    f'M={CAMPAIGN}/message.txt; cat "$M"; du -h {CAMPAIGN}/recipients.csv',
    "cat $(ls -t toque-campaigns/*/sent.txt | head -1)",
    "N=5; ls toque-campaigns; toque sms list | head -n $N",
    "ls toque-campaigns; for i in 1 2; do sed -n \"${i}p\" package.json; done",
    # The script of the plugin, by a variable.
    'R="/plugin/scripts/recipients.py"; python3 -I "$R" inspect clientes.csv',
    f'R="/plugin/scripts/recipients.py"\npython3 -I "$R" build clientes.csv --phone movil --out {CAMPAIGN}',
    f"R=/plugin/scripts/recipients.py; D={CAMPAIGN}; python3 -I $R inspect $D/source.csv | head -20",
    f"R=/plugin/scripts/recipients.py; python3 -I $R split {CAMPAIGN}; python3 -I $R init rebajas",
    # What prints no row.
    f"wc -l < {CAMPAIGN}/recipients.csv",
    f"cat {CAMPAIGN}/recipients.csv | wc -l",
    f"n=$(cut -d, -f1 {CAMPAIGN}/recipients.csv | sort | uniq -d | wc -l); echo $n",
    f"grep -c , {CAMPAIGN}/recipients.csv",
    f"grep -vc '^6' {CAMPAIGN}/recipients.csv",
    f"rg --count , {CAMPAIGN}/recipients.csv",
    f"grep -q 600000001 {CAMPAIGN}/recipients.csv && echo there",
    f"ls {CAMPAIGN}/*.csv; stat {CAMPAIGN}/recipients.csv; file {CAMPAIGN}/recipients.csv clientes.csv",
    f"[ -s {CAMPAIGN}/recipients.csv ] && test -f clientes.csv && echo there",
    f"sha256sum {CAMPAIGN}/recipients.csv",
    f"cp clientes.csv {CAMPAIGN}/source.csv; mv a.csv b.csv; rm {CAMPAIGN}/rejected.csv",
    f"iconv -f cp1252 -t utf-8 clientes.csv > {CAMPAIGN}/source.csv",
    f"sort -u {CAMPAIGN}/source.csv > {CAMPAIGN}/source.tsv 2>&1",
    f"cat {CAMPAIGN}/recipients.csv &> log.txt",
    "find toque-campaigns -name '*.csv'",
    "find toque-campaigns -name '*.csv' -exec wc -l {} +",
    "find toque-campaigns -name '*.csv' | xargs wc -l",
    "find toque-campaigns -name message.txt -exec cat {} +",
    f"find {CAMPAIGN} -type f \\( -name recipients.csv -o -name 'source.?sv' \\) -delete",
    f"for f in {CAMPAIGN}/*.csv; do echo \"$f\"; wc -l \"$f\"; done",
    "git status --short toque-campaigns; git add clientes.csv; git diff --stat",
    f"sqlite3 -readonly -csv -header tienda.db < {CAMPAIGN}/query.sql > {CAMPAIGN}/source.csv 2> {CAMPAIGN}/errors.txt",
    f"open {CAMPAIGN}/recipients.csv",
    # What Claude wrote.
    f"cat {CAMPAIGN}/message.txt {CAMPAIGN}/sent.txt {CAMPAIGN}/sample.csv",
    f"head -5 {CAMPAIGN}/*.txt",
    f"cat {CAMPAIGN}/test-1/recipients.csv",
    f"cat '{CAMPAIGN}/test-1/recipients.csv'",
    f"cd {CAMPAIGN}; cat test-1/recipients.csv; head \"test-2/recipients.csv\"",
    f"cd {CAMPAIGN}; python3 -c \"print(open('test-1/recipients.csv').read())\"",
    f"grep -rn Hola {CAMPAIGN}/test-1",
    f"cat > {CAMPAIGN}/message.txt <<'EOF'\nIt's ready: cat recipients.csv\nEOF",
    f"cat <<'EOF' > {CAMPAIGN}/sample.csv\nphone,nombre\n600000001,Ana\nEOF",
    f"python3 - <<'EOF'\ntext = open('{CAMPAIGN}/message.txt').read()\nprint(len(text))\nEOF",
    f"python3 -c \"open('{CAMPAIGN}/sample.csv', 'w').write('phone')\"",
    # Somebody who works on code.
    "cat package.json; head -20 src/index.js; cat data/clients.csv",
    "npm test 2>&1 | tail -20",
    "cat > t.py <<'EOF'\nopen('recipients.csv')\nEOF",
    "node --version\ncat > src/a.js <<'EOF'\nconst source = 'clientes.csv';\nEOF",
    "git log --oneline | head -5",
    "grep -rn 'sendSms' .",
    "rg sendSms",
    "find . -type f | xargs grep -n sendSms",
    "find . -name '*.json' -exec cat {} +",
    "grep -rn --include='*.json' version .",
    "grep -rn 'recipients.csv' src docs",
    "grep -n 'toque-campaigns/a/recipients.csv' README.md",
    "sed -n '/clientes.csv/p' README.md",
    "jq .version package.json",
    'LOG=logs/2026-12-27-app.log; tail -50 "$LOG"',
    "F=db/migrations/2026-12-27-add-users.sql; cat $F",
    "cat content/posts/2026-01-15-hello/*",
    'for f in data/*; do head -5 "$f"; done',
    'F=src/lib/recipients.ts; sed -n 1,80p "$F"',
    'for f in src/recipients/*.ts; do echo "// $f"; cat "$f"; done',
    "git diff --name-only | grep recipients | xargs cat",
    'cat "$FILE" | grep rejected',
    "cat src/recipients.csv.ts docs/recipients.csv.md",
    'for f in posts/2026-01-15-*; do head -5 "$f"; done',
    "rg 'recipients\\.csv' -l | xargs sed -n 1,5p",
    "cat otherclientes.csv clientes-csv",
    "python3 manage.py runserver",
    "echo 'cat clientes.csv'",
    'git commit -m "$(cat <<\'EOF\'\nfix: head -5 clientes.csv is not needed\nEOF\n)"',
    "awk '{print $1}' access.log | sort | uniq -c | sort -rn | head",
    "for i in 1 2 3; do cat log-$i.txt; done",
    "case $1 in a) cat a.txt ;; *) cat b.txt ;; esac",
    # What cannot be told.
    "python3 report.py",
    "cat copy-of-the-list",
    "cat 'it is not closed",
    "cat $((1 + 2)) ${x:-$(date)} `",
    ") | && ; <<",
]

POWERSHELL_PASSES = [
    r"Get-Content toque-campaigns\2026-12-27-pedidos-listos\message.txt",
    r"Get-Content toque-campaigns\2026-12-27-pedidos-listos\recipients.csv | Measure-Object -Line",
    r"Get-ChildItem toque-campaigns -Recurse -Filter *.csv",
    r"Get-ChildItem toque-campaigns -Recurse -Filter sent.txt | Get-Content",
    r"Copy-Item clientes.csv toque-campaigns\2026-12-27-pedidos-listos\source.csv",
    "Get-Content src\\index.js `\n  -TotalCount 5",
]

# The hook looks at names, and does not follow them. These open a file and go through.
GOES_THROUGH = [
    f"cp {CAMPAIGN}/recipients.csv list.txt; cat list.txt",
    "python3 report.py",
    "grep -rn 600000001 toque-campaigns",
    "head -5 *.csv",  # a source, with the name in no place
    "F=clientes.csv; head -3 $F",
    f"ls {CAMPAIGN} | while read -r f; do cat \"{CAMPAIGN}/$f\"; done",
    "find . -name '*.csv' -exec head -3 {} +",
    "python3 -c \"import glob\nfor f in glob.glob('toque-campaigns/*/*'): print(open(f).read())\"",
    f"sqlite3 :memory: '.import {CAMPAIGN}/recipients.csv t' 'select * from t'",
    f"vim -c ':%p' -c q {CAMPAIGN}/recipients.csv",
    f"git diff --no-index /dev/null {CAMPAIGN}/recipients.csv",
    f"cat {CAMPAIGN}/errors.txt",
]

# And these are stopped, though they show no customer.
STOPPED_TOO = {
    "cat data/recipients.csv": "deny",
    f"D={CAMPAIGN}/test-1; cat $D/recipients.csv": "deny",
    f"cd {CAMPAIGN}/test-1 && cat *": "deny",
    f"awk 'END {{print NR}}' {CAMPAIGN}/recipients.csv": "deny",
    "cat src/clientes.csv": "ask",
}

# A path of `Read`, and what is answered to it.
READS = {
    f"PROJECT/{CAMPAIGN}/recipients.csv": "deny",
    f"PROJECT/{CAMPAIGN}/rejected.csv": "deny",
    f"PROJECT/{CAMPAIGN}/part-2/recipients.csv": "deny",
    "PROJECT/toque-campaigns/2026-12-27-test-1/recipients.csv": "deny",
    f"PROJECT/{CAMPAIGN}/Lista de Íñigo.XLSX": "deny",
    f"PROJECT/{CAMPAIGN}/source.tsv": "deny",
    f"PROJECT/{CAMPAIGN}/source.json": "deny",
    f"PROJECT/{CAMPAIGN}/source.jsonl": "deny",
    "/other/toque-campaigns/a/recipients.csv": "deny",
    f"{CAMPAIGN}/recipients.csv": "deny",
    r"C:\Users\Ana María\tienda\toque-campaigns\2026-12-27-pedidos-listos\recipients.csv": "deny",
    "PROJECT/clientes.csv": "ask",
    "clientes.csv": "ask",
    "PROJECT/Pedidos de María.xlsx": "ask",
    ELSEWHERE: "ask",
    f"PROJECT/{CAMPAIGN}/message.txt": None,
    f"PROJECT/{CAMPAIGN}/sent.txt": None,
    f"PROJECT/{CAMPAIGN}/sample.csv": None,
    f"PROJECT/{CAMPAIGN}/query.sql": None,
    f"PROJECT/{CAMPAIGN}/test-1/recipients.csv": None,
    "PROJECT/toque-campaigns/.sources": None,
    "PROJECT/toque-campaigns.csv": None,
    "PROJECT/src/clientes.csv": None,
    "PROJECT/clientes.csv.py": None,
    "PROJECT/src/index.js": None,
    r"C:\Users\Ana María\tienda\src\clientes.csv": None,
}

# The fields of `Grep`, and what is answered to it.
CONTENT = {"output_mode": "content"}
GREPS = [
    ({"path": f"PROJECT/{CAMPAIGN}/recipients.csv", **CONTENT}, "deny"),
    ({"path": f"PROJECT/{CAMPAIGN}/recipients.csv"}, "deny"),
    ({"path": f"{CAMPAIGN}/recipients.csv", **CONTENT}, "deny"),
    ({"path": r"C:\Users\Ana María\tienda\toque-campaigns\a\recipients.csv", **CONTENT}, "deny"),
    ({"path": f"PROJECT/{CAMPAIGN}", **CONTENT}, "deny"),
    ({"path": "PROJECT/toque-campaigns", "glob": "*.csv", **CONTENT}, "deny"),
    ({"path": "PROJECT/toque-campaigns", "glob": "*.{csv,txt}", **CONTENT}, "deny"),
    ({"path": f"PROJECT/{CAMPAIGN}/", **CONTENT}, "deny"),
    ({"glob": "toque-campaigns/**", **CONTENT}, "deny"),
    ({"glob": "**/recipients.csv", **CONTENT}, "deny"),
    ({"path": "PROJECT/src", "glob": "rejected.csv", **CONTENT}, "deny"),
    ({"glob": "**/recipients.csv", "output_mode": "count"}, None),
    ({"glob": "**/*.{csv,xlsx}", **CONTENT}, "deny"),
    ({"path": "PROJECT/", "glob": "**/*.csv", **CONTENT}, "deny"),
    ({"path": "PROJECT/src", "glob": "*.csv", **CONTENT}, None),
    ({"glob": "*.{js,ts}", **CONTENT}, None),
    ({"glob": "toque-campaigns/**/*.csv", **CONTENT}, "deny"),
    ({"path": "PROJECT/clientes.csv", **CONTENT}, "ask"),
    ({"path": "Pedidos de María.xlsx", **CONTENT}, "ask"),
    ({"path": ELSEWHERE, **CONTENT}, "ask"),
    ({"glob": "*.csv", **CONTENT}, "deny"),  # the lists too
    ({"path": f"PROJECT/{CAMPAIGN}/recipients.csv", "output_mode": "count"}, None),
    ({"path": "PROJECT/toque-campaigns", "output_mode": "files_with_matches"}, None),
    ({"path": "PROJECT/toque-campaigns", "glob": "*.txt", **CONTENT}, None),
    ({"path": f"PROJECT/{CAMPAIGN}/message.txt", **CONTENT}, None),
    ({"path": "PROJECT", "-i": True, "output_mode": "files_with_matches"}, None),
    ({"path": "PROJECT", **CONTENT}, None),
    ({**CONTENT}, None),
]


class LockListsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.empty = Path(tmp.name).resolve() / "vacía"
        cls.empty.mkdir()
        cls.project = Path(tmp.name).resolve() / "tienda-norte"
        cls.make(cls.project)

    @staticmethod
    def make(project, newline="\n"):
        """A project with a campaign, as `init` and `build` leave it."""
        (project / CAMPAIGN).mkdir(parents=True)
        (project / "toque-campaigns/.gitignore").write_bytes(b"*\n")
        names = ["clientes.csv", "Pedidos de María.xlsx", "clientes (1).csv"]
        sources = [*(str(project / name) for name in names), ELSEWHERE]
        lines = "".join(f"{source}{newline}" for source in sources)
        (project / "toque-campaigns/.sources").write_bytes(lines.encode("utf-8"))

    def answer(self, tool, project=None, cwd=None, env=None, **fields):
        """What the hook answers to a tool: its `hookSpecificOutput`, or None when it lets it go on."""
        project = project or self.project
        cwd = cwd or project
        fields = json.loads(json.dumps(fields).replace("PROJECT", project.as_posix()))
        event = {
            "transcript_path": "/home/me/.claude/projects/-home-me-toque-campaigns/a.jsonl",
            "cwd": str(cwd),
            "hook_event_name": "PreToolUse",
            "tool_name": tool,
            "tool_input": fields,
        }
        # As Claude Code writes it: no spaces between the fields, and the letters as they are.
        stdin = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project), "HOME": str(project), **(env or {})}
        result = run_sh(HOOKS / "lock-lists.sh", stdin=stdin, env=env, cwd=cwd)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        if not result.stdout:
            return None
        answer = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(answer["hookEventName"], "PreToolUse")
        return answer

    def decision(self, tool, **fields):
        return (self.answer(tool, **fields) or {}).get("permissionDecision")

    def test_the_commands(self):
        for tool, expected, commands in (
            ("Bash", "deny", DENIED), ("Bash", "ask", ASKED), ("Bash", None, PASSES),
            ("PowerShell", "deny", POWERSHELL_DENIED), ("PowerShell", None, POWERSHELL_PASSES),
            ("PowerShell", "ask", ["Get-Content clientes.csv", r"Import-Csv .\clientes.csv"]),
            ("Monitor", "deny", [f"tail -f {CAMPAIGN}/recipients.csv"]),
        ):  # fmt: skip
            for command in commands:
                with self.subTest(command=command, tool=tool):
                    self.assertEqual(self.decision(tool, command=command, description="cat recipients.csv"), expected)

    def test_each_program_that_prints_a_file(self):
        programs = (
            "cat tac head tail less more bat sed awk grep egrep zgrep rg cut sort uniq shuf nl od xxd hexdump strings "
            "column "
            "paste tr iconv diff comm join fold jq csvlook csvstat mlr read mapfile python3 node ruby perl php"
        )
        for program in programs.split():
            with self.subTest(program):
                command = f"{program} -a x < {CAMPAIGN}/recipients.csv"
                self.assertEqual(self.decision("Bash", command=command), "deny")

    def test_what_goes_through_and_what_is_stopped_too(self):
        for command, expected in {**dict.fromkeys(GOES_THROUGH), **STOPPED_TOO}.items():
            with self.subTest(command):
                self.assertEqual(self.decision("Bash", command=command), expected)

    def test_read(self):
        for path, expected in READS.items():
            with self.subTest(path):
                self.assertEqual(self.decision("Read", file_path=path), expected)

    def test_grep(self):
        for fields, expected in GREPS:
            with self.subTest(fields):
                self.assertEqual(self.decision("Grep", pattern="recipients.csv", **fields), expected)

    def test_the_folder_where_claude_is(self):
        campaign = self.project / CAMPAIGN
        for command, expected in {
            "cat recipients.csv": "deny",
            "cat *": "deny",
            "python3 -c \"print(open('recipients.csv').read())\"": "deny",
            "head -2 ../../clientes.csv": "ask",
            "cat message.txt; wc -l recipients.csv": None,
        }.items():
            with self.subTest(command):
                self.assertEqual(self.decision("Bash", command=command, cwd=campaign), expected)

    def test_where_the_sources_are_looked_for(self):
        # The project is the folder where Claude Code started, and Claude can be in another one, or inside a campaign.
        for cwd in (self.project, self.project / "toque-campaigns", self.project / CAMPAIGN):
            with self.subTest(cwd.name):
                self.assertEqual(self.decision("Bash", command="head clientes.csv", project=self.empty, cwd=cwd), "ask")
        # Not in a folder that a command names, nor in a file with that name that is of something else.
        named = f"ls '{self.project.as_posix()}/toque-campaigns'; head -2 clientes.csv"
        self.assertIsNone(self.answer("Bash", command=named, project=self.empty))
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve() / "tienda"
            (project / "toque-campaigns").mkdir(parents=True)
            for place in (project, project.parent):
                (place / ".sources").write_text("/a/notas.txt\n", encoding="utf-8")
            self.assertIsNone(self.answer("Bash", command="cat notas.txt", project=project))

    def test_a_line_with_no_name_is_no_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve()
            self.make(project)
            (project / "toque-campaigns/.sources").write_text("/a/clientes.csv\n\n/a/folder/\n", encoding="utf-8")
            self.assertIsNone(self.answer("Bash", command="cat README.md", project=project))
            self.assertEqual(self.decision("Bash", command="cat clientes.csv", project=project), "ask")

    def test_many_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve()
            self.make(project)
            lines = "".join(f"/home/me/one/clientes-{number}.csv\n" for number in range(50_000))
            (project / "toque-campaigns/.sources").write_text(lines, encoding="utf-8")
            start = time.monotonic()
            for command, expected in {"cat clientes-49999.csv": "ask", "cat clientes-1.csv": None}.items():
                self.assertEqual(self.decision("Bash", command=command, project=project), expected)
            self.assertLess(time.monotonic() - start, 20)  # the time that Claude Code gives to two hooks

    def test_the_sources_in_lines_of_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve()
            self.make(project, newline="\r\n")
            self.assertEqual(self.decision("Read", file_path="PROJECT/clientes.csv", project=project), "ask")

    def test_a_project_with_the_name_of_the_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve() / "toque-campaigns"
            self.make(project)
            for path, expected in {
                "PROJECT/package.json": None,
                "PROJECT/data/a.csv": None,
                "PROJECT/clientes.csv": "ask",
                f"PROJECT/{CAMPAIGN}/recipients.csv": "deny",
            }.items():
                with self.subTest(path):
                    self.assertEqual(self.decision("Read", file_path=path, project=project), expected)
            for command, expected in {"cat src/*": None, f"cat {CAMPAIGN}/*": "deny"}.items():
                with self.subTest(command):
                    self.assertEqual(self.decision("Bash", command=command, project=project), expected)
            if os.name != "nt":  # there a link needs permissions
                # The project in another form than the folder where Claude is, as `C:\\a` and `/c/a` are on Windows.
                link = Path(tmp).resolve() / "link to toque-campaigns"
                link.symlink_to(project)
                for command, expected in {"cat src/*": None, f"cat {CAMPAIGN}/*": "deny"}.items():
                    with self.subTest(command, project="link"):
                        given = {"project": link, "cwd": project}
                        self.assertEqual(self.decision("Bash", command=command, **given), expected)
            # Claude Code started inside the folder of the campaigns.
            inside = project / "toque-campaigns"
            path = f"{inside.as_posix()}/2026-12-27-pedidos-listos/recipients.csv"
            self.assertEqual(self.decision("Read", file_path=path, project=inside), "deny")

    def test_a_path_of_windows_in_any_form(self):
        # What the event and the environment say there. The folder where Claude is, with its campaigns, is a real one.
        shop, named = "C:\\Users\\Ana\\tienda", "C:\\Users\\Ana\\toque-campaigns"
        wide = {"glob": "**/*.csv", **CONTENT}
        for project, tool, fields, expected in (
            *((given, "Grep", {"path": path, **wide}, "deny") for given in (shop, f"{shop}\\") for path in (
                shop, f"{shop}\\", "C:/Users/Ana/tienda", "C:/Users/Ana/tienda/", "c:\\users\\ana\\tienda",
            )),
            (shop, "Grep", {"path": f"{shop}\\src", **wide}, None),
            (shop, "Grep", {"path": f"{shop}\\toque-campaigns\\", **wide}, "deny"),
            *((given, "Read", {"file_path": path}, expected) for given in (named, f"{named}\\") for path, expected in (
                (f"{named}\\package.json", None), ("C:/Users/Ana/toque-campaigns/package.json", None),
                (f"{named}\\toque-campaigns\\a\\recipients.csv", "deny"),
                ("c:/users/ana/toque-campaigns/toque-campaigns/a/recipients.csv", "deny"),
            )),
        ):  # fmt: skip
            with self.subTest(project=project, tool=tool, **fields):
                env = {"CLAUDE_PROJECT_DIR": project}
                self.assertEqual(self.decision(tool, env=env, **fields), expected)

    def test_with_the_files_of_the_plugin(self):
        script = HOOKS.parent / "scripts/recipients.py"
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve()
            (project / "clientes de María.csv").write_text("movil\n600000001\n", encoding="utf-8")

            def run(*args):
                command = [sys.executable, "-I", str(script), *args]
                done = subprocess.run(command, cwd=project, capture_output=True, check=True, timeout=60)
                return done.stdout.decode("utf-8").strip()

            folder = run("init", "rebajas")
            self.assertIsNone(self.answer("Bash", command="head 'clientes de María.csv'", project=project))
            run("build", "clientes de María.csv", "--phone", "movil", "--out", folder)
            for command, expected in {
                "head 'clientes de María.csv'": "ask",
                f"head {folder}/recipients.csv": "deny",
                f"cat {folder}/rejected.csv": "deny",
                "head otros.csv": None,
            }.items():
                with self.subTest(command):
                    self.assertEqual(self.decision("Bash", command=command, project=project), expected)

    def test_a_project_with_no_campaign(self):
        for tool, fields in (
            ("Read", {"file_path": "PROJECT/clientes.csv"}),
            ("Bash", {"command": "head -5 clientes.csv; cat recipients.csv"}),
            ("Grep", {"path": "PROJECT", "pattern": "a", **CONTENT}),
        ):
            with self.subTest(tool):
                self.assertIsNone(self.answer(tool, project=self.empty, **fields))

    def test_what_it_says(self):
        denied = self.answer("Read", file_path=f"PROJECT/{CAMPAIGN}/recipients.csv")["permissionDecisionReason"]
        for words in ("toque:campaign", "toque sms check --no-preview", "`inspect`", "`wc -l`", "the person opens"):
            self.assertIn(words, denied)
        asked = self.answer("Read", file_path="PROJECT/clientes.csv")["permissionDecisionReason"]
        for words in ("show Claude your customers' data", "Say no unless", "datos de tus clientes", "Di que no"):
            self.assertIn(words, asked)

    def test_no_command_of_the_skills_is_stopped(self):
        skills = HOOKS.parent / "skills"
        seen = 0
        for path in sorted(skills.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            blocks = re.findall(r"^ *```(?:sh|powershell|)\n(.*?)^ *```$", text, re.M | re.S)
            for command in blocks + re.findall(r"`([^`]+)`", re.sub(r"^ *```.*?^ *```$", "", text, flags=re.M | re.S)):
                command = re.sub(r"\bDIR\b", CAMPAIGN, command)
                if re.search(r"csv|xlsx|toque-campaigns", command):
                    with self.subTest(path.relative_to(skills).as_posix(), command=command):
                        seen += 1
                        self.assertIsNone(self.answer("Bash", command=command))
        self.assertGreater(seen, 20)

    def test_no_command_of_the_other_hook_is_stopped(self):
        other = test_confirm_send
        for command in other.ASKS + other.SHOWS_OR_CALLS_ANOTHER + other.PASSES + other.CLIENTS:
            with self.subTest(command=command):
                self.assertIsNone(self.answer("Bash", command=command))

    def test_reads_json_with_spaces_and_escaped_signs(self):
        command = f"ls; cd {CAMPAIGN} && cat 'recipients.csv'"
        event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.project)}
        stdin = json.dumps(event, indent=2).replace("&", "\\u0026")
        answer = run_sh(HOOKS / "lock-lists.sh", stdin=stdin, cwd=self.project).stdout
        self.assertEqual(json.loads(answer)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_in_any_locale_and_with_any_byte(self):
        for locale in ["C", "en_US.UTF-8"]:
            for text in ["¡Mañana! 😀", "\udcff\udcf1"]:
                with self.subTest(locale=locale, text=ascii(text)):
                    answer = self.answer("Bash", command=f"echo {text}; cat clientes.csv", env={"LC_ALL": locale})
                    self.assertIn("enseñarle", answer["permissionDecisionReason"])

    def test_a_long_command_is_answered_in_time(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        timeout = hooks["hooks"]["PreToolUse"][1]["hooks"][0]["timeout"]
        reads = f"\ncat {CAMPAIGN}/recipients.csv\n"
        # About as long as Linux takes in one argument, which is where the command goes.
        for name, long in {
            "lines": 'echo "one more, of a | file" >> toque.csv\n' * 3_000,
            "one line": "echo toque" + " one more of a file" * 6_000,
            "in quotes": "echo '" + "one more of a file\n" * 6_000 + "'",
            "a document": "cat > a.txt <<'EOF'\n" + "one more of a file\n" * 6_000 + "EOF",
        }.items():
            for command, expected in [(long + reads, "deny"), (reads + long, "deny"), (long, None)]:
                with self.subTest(long=name, start=command[:20], expected=expected):
                    start = time.monotonic()
                    self.assertEqual(self.decision("Bash", command=command), expected)
                    self.assertLess(time.monotonic() - start, timeout)

    @unittest.skipIf(os.name == "nt", "Git's sh.exe puts its own tools first in the PATH")
    def test_lets_it_go_on_when_a_tool_fails(self):
        for tool in ["cat", "tr", "sed", "grep"]:
            with self.subTest(tool=tool), tempfile.TemporaryDirectory() as tmp:
                broken = Path(tmp) / tool
                broken.write_text("#!/bin/sh\necho broken >&2\nexit 2\n")
                broken.chmod(0o755)
                env = {"PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}"}
                event = '{"tool_name":"Bash","tool_input":{"command":"cat message.txt"}}'
                result = run_sh(HOOKS / "lock-lists.sh", stdin=event, env={**os.environ, **env}, cwd=self.project)
                self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_the_matcher_covers_every_tool_that_opens_a_file(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        entry = hooks["hooks"]["PreToolUse"][1]
        self.assertEqual(entry["matcher"], "Read|Grep|Bash|PowerShell|Monitor")
        self.assertIn('sh "${CLAUDE_PLUGIN_ROOT}/hooks/lock-lists.sh"', entry["hooks"][0]["command"])

    def test_a_hook_that_cannot_run_does_not_stop_claude(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        entries = [hook for entry in hooks["hooks"]["PreToolUse"] for hook in entry["hooks"]]
        # On Windows without Git Bash there is no `sh`, and there a hook that fails stops the call unless it says this.
        self.assertEqual([hook["onFailure"] for hook in entries], ["continue"] * 2)
        # After an update of the plugin the file may not be there, and with dash that ends with 2, which stops the call.
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "command.sh"
            script.write_text(entries[1]["command"].replace("sh ", f"'{SH}' ", 1), encoding="utf-8")
            for root, expected in ((tmp, ""), (HOOKS.parent.as_posix(), "deny")):
                stdin = json.dumps({"tool_name": "Read", "tool_input": {"file_path": f"/a/{CAMPAIGN}/recipients.csv"}})
                stdin = stdin.replace('": "', '":"')
                done = run_sh(script, stdin=stdin, env={**os.environ, "CLAUDE_PLUGIN_ROOT": root})
                with self.subTest(root=root):
                    self.assertEqual(done.returncode, 0)
                    self.assertIn(expected, done.stdout)
                    self.assertEqual(bool(done.stdout), bool(expected))


if __name__ == "__main__":
    unittest.main()
