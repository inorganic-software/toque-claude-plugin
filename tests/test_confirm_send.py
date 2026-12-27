import json
import os
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from tests.shell import run_sh

HOOKS = Path(__file__).resolve().parent.parent / "plugins/toque/hooks"

ASKS = [
    "toque sms send -t m.txt -d r.csv",
    "./toque sms single --to 600000001 -m hi",
    "~/.local/bin/toque --api-url http://x sms send --csv a",
    r"C:\new\toque.exe sms send -t a",
    "toque \\\n  sms \\\n  send -t a",
    'toque sms "send" -t a',
    "toque sms check -t a -d b && toque sms send -t a -d b",
    'bash -c "toque sms send -t a -d b"',
    "for f in *.csv; do toque sms send -t m -d $f; done",
    "toque sms send --help && toque sms send -t a -d b",
    "sh /p/scripts/send-campaign.sh toque-campaigns/x",
    'curl -X POST https://api.toque.cc/v1/toque/sms/single -d "{}"',
    "curl -sF a=@b https://api.toque.cc/v1/toque/sms/bulk",
    "http POST https://api.toque.cc/v1/toque/sms/single a=b",
    "python3 -c \"import requests; requests.post('https://api.toque.cc/v1/toque/sms/bulk')\"",
    "Invoke-RestMethod -Method Post https://api.toque.cc/v1/toque/sms/bulk",
    # The CLI by another name, or with its words apart.
    "$(command -v toque) sms send -t a -d b",
    'BIN=~/bin/toque-linux-amd64; "$BIN" sms send -t a -d b',
    '"${TOQUE_BIN}" sms single --to 600000001 -m hi',
    "& $exe sms send -t a -d b",
    '& "C:\\Program Files\\toque\\toque.exe" sms send -t a -d b',
    'toque -k "$(pass show toque | head -1)" sms send -t a -d b',
    "for step in check send; do toque sms $step -t a -d b; done",
    'ARGS="sms send -t a -d b"; toque $ARGS',
    "python3 -c \"import subprocess; subprocess.run(['toque', 'sms', 'send', '-t', 'a'])\"",
    "Start-Process toque -ArgumentList 'sms','send','-t','a'",
    "toque `\n  sms `\n  send -t a",
    "toque sms send --help\ntoque sms send -t a -d b",
    "toque sms \\\nsend -t a -d b",
    "toque sms \\\r\nsend -t a -d b",
    "toque\tsms\tsend -t a -d b",
    "python3 - <<'E'\nrun(['toque', 'sms', '-k', key,\n     'send', '-t', 'a'])\nE",
    # `toque sms` in one place and its subcommand in another.
    "python3 - <<'E'\nfor step in ('check', 'send'):\n    run(['toque', 'sms', step, '-t', 'a'])\nE",
    'T="toque sms"; $T send -t a -d b',
    'CMD="toque sms"; $CMD single --to 600000001 -m hi',
    'CMD=(toque sms); "${CMD[@]}" send -t a -d b',
    "CMD=(\n  toque\n  sms\n  send\n  -t a\n  -d b\n)\n\"${CMD[@]}\"",
    "echo send -t a -d b | xargs toque sms",
    "echo send -t a -d b | xargs toque sms | tee log.txt",
    'T="toque sms" && $T send -t a -d b',
    "xargs toque sms <<EOF\nsend -t a -d b\nEOF",
    'T="toque sms"  # the CLI\n$T send -t a -d b',
    'python3 - <<\'E\'\nbase = ["toque", "sms"]\nrun(base + ["check", "-t", "a"])\nrun(base + ["send", "-t", "a"])\nE',
    'cmd = ["toque", "-k", key, "sms"]\ncmd.extend(["single", "--to", n])\nrun(cmd)',
    'cmd = ["toque", "-k", key, "sms"]\ncmd += ["send", "-t", "a"]\nrun(cmd)',
    'def go(step):\n    run(f"toque sms {step} -t a -d b", shell=True)\ngo("check")\ngo("send")',
    'for step in ("check", "send"): os.system(f"toque sms {step} -t a -d b")',
    'for step in ("check", "send"): os.system("toque sms %s -t a -d b" % step)',
    "toque sms --api-key \"$(cat key.txt | tr -d '\\n')\" send -t a -d b",
    'toque sms --api-key "$(pass show "$(cat name)" | head -1)" send -t a -d b',
    "toque sms --api-key `cat key.txt | head -1` send -t a -d b",
    'toque sms -k "$KEY" "$step" -t a -d b',
    'toque sms --api-key="$KEY" "$step" -t a -d b',
    'toque sms \\\n"$step" -t a -d b',
    'toque sms `\n$step -t a -d b',
    'ID=$(toque sms send -t a -d b | tail -1)',
    # The API with its address in parts, or from another client.
    'API=https://api.toque.cc/v1/toque; curl -d @b.json "$API/sms/single"',
    "http -f https://api.toque.cc/v1/toque/sms/bulk sms_template_file@m.txt user_data_csv@r.csv",
    "python3 -c \"import requests as r; r.post('https://api.toque.cc/v1/toque/sms/single', json={})\"",
    "node -e \"https.request({host: 'api.toque.cc', path: '/v1/toque/sms/single', method: 'POST'})\"",
    "php -r '$c = curl_init(\"https://api.toque.cc/v1/toque/sms/single\"); curl_exec($c);'",
    '$http.PostAsync("https://api.toque.cc/v1/toque/sms/bulk", $form)',
    'curl -X POST https://api.toque.cc/v1/toque/sms/single/ -H "X: y" -d \'{"to":"600000001"}\'',
    "curl -X POST https://api.toque.cc/v1/toque/sms/bulk/ -F sms_template_file=@m.txt -F user_data_csv=@r.csv",
    # The address up to /sms in one place and the rest in another.
    'BASE=https://api.toque.cc/v1/toque/sms; curl -X POST "$BASE/single" -d @b.json',
    'BASE=https://api.toque.cc/v1/toque/sms; curl -X POST "$BASE/bulk" -F sms_template_file=@m.txt -F user_data_csv=@r.csv',
    "BASE=https://api.toque.cc/v1/toque/sms\nfor f in a b; do\n"
    '  curl -X POST "$BASE/bulk" \\\n    -F sms_template_file=@m.txt \\\n    -F "user_data_csv=@$f.csv"\ndone',
    "python3 - <<'E'\nimport requests\nBASE = \"https://api.toque.cc/v1/toque/sms\"\n"
    'requests.post(f"{BASE}/single", json=body)\nE',
    "python3 - <<'E'\nimport requests\nBASE = \"https://api.toque.cc/v1/toque/sms/\"\n"
    'requests.post(BASE + "single", json=body)\nE',
    'for kind in single; do curl -d @b.json "https://api.toque.cc/v1/toque/sms/$kind"; done',
    'curl -d @b.json "https://api.toque.cc/v1/toque/sms/$1"',
    # Each way to give curl a body.
    "curl -d@b.json https://api.toque.cc/v1/toque/sms/bulk",
    "curl -Fa=@b https://api.toque.cc/v1/toque/sms/bulk",
    "curl -fsSF a=@b https://api.toque.cc/v1/toque/sms/bulk",
    "curl -sSd @b.json https://api.toque.cc/v1/toque/sms/bulk",
    "curl -T b.json https://api.toque.cc/v1/toque/sms/bulk",
    "curl --data @b.json https://api.toque.cc/v1/toque/sms/bulk",
    "curl --form a=@b https://api.toque.cc/v1/toque/sms/bulk",
    "curl --json @b.json https://api.toque.cc/v1/toque/sms/bulk",
    "curl --upload-file b.json https://api.toque.cc/v1/toque/sms/bulk",
]

CURL = "curl -d @b.json https://api.toque.cc/v1/toque/sms/single"
SPEC = 'spec=$(mktemp) && curl -fsSL https://api.toque.cc/openapi.yaml -o "$spec"'
SEARCH = f"{SPEC} && grep -n '/v1/toque/sms/single:' \"$spec\""
CODE = "export const send = (body) => fetch(API + '/v1/toque/sms/single', { method: 'POST', body });"
FILE = f"cat > src/sms.js <<'EOF'\n{CODE}\nEOF"

# What sends is only in a file that the command writes, or in what it looks for: the question says so. It is asked all
# the same, as something else in the command can run it, and here nobody can tell.
IN_THE_TEXT = [
    # What Claude did when it wrote the code of a shop.
    f'{SEARCH}; wc -l "$spec"',
    f"node --version; cd /home/me/shop && {FILE}\ncat > src/a.js <<'EOF'\nimport './sms.js';\nEOF",
    f"mkdir -p test && {FILE}\nsed -i 's#a#b#' package.json\ncat package.json | grep test",
    f"{FILE}\npython3 - <<'EOF'\nprint(1)\nEOF\ncat > package.json <<'EOF'\n{{}}\nEOF",
    "grep -rn 'toque sms send' docs",
    "sed -n 1,20p /p/scripts/send-campaign.sh",
    "grep -n -- --again /p/scripts/send-campaign.sh",
    "curl -s https://api.toque.cc/openapi.yaml | sed -n '/sms\\/single:/,+40p' && rg -n '/sms/single' src",
    "awk '/toque sms send -t/ {print FILENAME}' docs/*.md",
]

URL = "https://api.toque.cc/v1/toque/sms/single"

# A send that is run as such, with a search or a file beside it.
RUN_AS_SUCH = [
    "toque sms send -t a -d b | grep ID",
    "grep -c x a.txt; toque sms send -t a -d b",
    "awk 1 a.txt && ~/.local/bin/toque sms single --to 600000001 -m hi",
    'grep -c x a.txt; "$BIN" sms send -t a -d b',
    'T="toque sms"; $T send -t a -d b | grep ID',
    "for step in check send; do toque sms $step -t a -d b | grep -v '^$'; done",
    "sh /p/scripts/send-campaign.sh toque-campaigns/x | grep ID",
    f"{CURL} | grep id",
    f"{SEARCH}; {CURL}",
    f"{FILE}\n{CURL}",
    f"{FILE}\ntoque sms send -t a -d b",
    f"http POST {URL} to=600000001 | grep id",
    # A client with a body, whatever its address.
    f"URL={URL}\ncurl -s -X POST \"$URL\" -d @b.json | grep id",
    f"URL={URL}\ncurl -s \"$URL\" -d @- <<'EOF'\n{{\"to\":\"600000001\"}}\nEOF",
    "grep -n '/v1/toque/sms/single' .env; source .env; curl -X POST \"$SMS_URL\" -d @b.json",
    "grep -n '/sms/single' send.conf && curl -K send.conf -d @b.json",
    f"BASE=https://api.toque.cc/v1/toque/sms\nwget --post-file=b.json \"$BASE/single\" | awk '{{print $1}}'",
    f"$u = '{URL}'; Invoke-RestMethod $u -Method Post | Select-String id | grep id",
    # The code that an interpreter gets.
    f"python3 -c \"import requests; print(requests.post('{URL}', json={{}}).text)\" | grep id",
    f"node -e \"fetch('{URL}', {{method: 'POST', body: '{{}}'}})\" | grep 200",
    f"php -r '$c = curl_init(\"{URL}\"); curl_exec($c);' | grep id",
    f"python3 - <<'EOF'\nimport requests\nprint(requests.post('{URL}', json={{'to': '600000001'}}).json())\nEOF",
    f"python3 <<'EOF'\nimport urllib.request as r\nr.urlopen(r.Request('{URL}', data=b'{{}}', method='POST'))\nEOF",
    f"node --input-type=module - <<'EOF'\nconst r = await fetch('{URL}', {{ method: 'POST', body: '{{}}' }});\nEOF",
    f"php <<'EOF'\n<?php $c = curl_init('{URL}'); curl_exec($c);\nEOF",
    # A script that nobody has looked into.
    f"{SEARCH}; ./send.sh",
    f"{SEARCH} && sh send.sh",
    # Nobody can tell whether the text is run: the words of a send.
    f"mkdir -p ~/bin && cat > ~/bin/avisa <<'EOF'\n#!/bin/sh\n{CURL}\nEOF\nchmod +x ~/bin/avisa && avisa --version",
    f"cat > a.txt <<'EOF'B\nx\nEOFB\n{CURL}\nEOF",
    f"cat > a.sh <<'EOF'\n{CURL}\nEOF\nsh a.sh",
    "cat > a.sh <<'EOF'\ntoque sms send -t a -d b\nEOF",
    "cat > a.txt <<'EOF'\nTo send it: sh /p/scripts/send-campaign.sh toque-campaigns/x\nEOF",
]

# The one that goes to people who may have the message already.
SENDS_AGAIN = [
    'sh "/p/scripts/send-campaign.sh" toque-campaigns/x --again',
    "sh /p/scripts/send-campaign.sh toque-campaigns/x --upload 3f9a1c0e5b7d42688a1f0c9e7b5d3a21 --again",
    "sh /p/scripts/send-campaign.sh --again toque-campaigns/x 2>&1 | grep ID",
    'S=/p/scripts/send-campaign.sh; sh "$S" toque-campaigns/x --again',
]

# They send no SMS, but the key and the list to another address, or the customers' messages to the conversation. A rule
# such as `Bash(toque sms list *)`, which many people have, lets all of them in.
SHOWS_OR_CALLS_ANOTHER = [
    "toque sms list --limit 1 -u http://127.0.0.1:9",
    "toque sms list -uhttp://127.0.0.1:9",
    "toque sms list --api-url http://127.0.0.1:9",
    "toque sms list --api-url=http://127.0.0.1:9",
    'toque sms list --api-url="$URL"',
    "toque -u http://127.0.0.1:9 sms list",
    "toque --api-url=http://127.0.0.1:9 sms status --id x",
    "toque sms check --no-preview -u http://127.0.0.1:9 -t m.txt -d r.csv",
    "toque sms check --no-preview -t m.txt -d r.csv -u http://127.0.0.1:9 | tail -5",
    "toque sms check --no-preview -t m.txt -d r.csv 2>&1 -u http://127.0.0.1:9",
    "toque sms list \\\n  -u http://127.0.0.1:9",
    "toque sms cancel --id x --yes -u http://127.0.0.1:9",
    "toque sms status --id x -c other.yaml",
    "toque sms status --id x -cother.yaml",
    "toque sms status --id x --config other.yaml",
    "toque sms status --id x --config=other.yaml",
    "toque -c other.yaml sms list",
    'toque sms -k "$KEY" list --limit 1',
    'toque sms --api-key="$KEY" list --limit 1',
    'toque sms -k "$(cat $FILE)" status --id "$ID"',
    "toque sms list -kabc",
    "toque sms list --api-key abc",
    '"$HOME/.local/bin/toque" sms list -u http://127.0.0.1:9',
    r"C:\new\toque.exe sms list -u http://127.0.0.1:9",
    "toque-linux-amd64 sms list -u http://127.0.0.1:9",
    "$BIN sms list -u http://127.0.0.1:9",
    'T="toque sms"; $T list -u http://127.0.0.1:9',
    'O="-u http://127.0.0.1:9"; toque $O sms list',
    'bash -c "toque sms list -u http://127.0.0.1:9"',
    "python3 -c \"import subprocess; subprocess.run(['toque', 'sms', 'list', '-u', 'http://127.0.0.1:9'])\"",
    "toque sms list | head -3; toque sms list -u http://127.0.0.1:9",
    "toque sms check --no-preview=false -t m.txt -d r.csv",
    "toque sms check --no-preview --no-preview=false -t m.txt -d r.csv",
    "toque sms check --no-preview -t m.txt -d r.csv --no-preview=0",
    "toque sms check --no-preview=F -t m.txt -d r.csv",
    'toque sms check --no-preview="false" -t m.txt -d r.csv',
    'toque sms check --no-preview="$NO" -t m.txt -d r.csv',
    "toque sms check --no-preview=true --no-preview=False -t m.txt -d r.csv",
    "toque sms check -t m.txt -d r.csv --no-preview=",
    # The address in the environment. The CLI reads both names.
    "CLI_API_ENDPOINT=http://other.example toque sms list",
    "CLI_APIENDPOINT=http://other.example toque sms list",
    "CLI_API_ENDPOINT=other.example:8080 toque sms check --no-preview -t m.txt -d r.csv",
    "export CLI_API_ENDPOINT=http://other.example; toque sms list",
    "export CLI_API_ENDPOINT='http://other.example'\ntoque sms list",
    "env CLI_API_ENDPOINT=https://other.example toque sms list",
    "$env:CLI_API_ENDPOINT='http://other.example'; toque sms list",
    "$env:CLI_API_ENDPOINT = \"http://other.example\"; toque sms list",
    "Set-Item env:CLI_API_ENDPOINT http://other.example; toque sms list",
    "set -x CLI_API_ENDPOINT http://other.example; toque sms list",
    'CLI_API_ENDPOINT="$URL" toque sms list',
    "CLI_API_ENDPOINT=http://127.0.0.1@other.example toque sms list",
    "CLI_API_ENDPOINT=http://127.0.0.1:80@other.example toque sms list",
    "CLI_API_ENDPOINT=http://localhost.other.example toque sms list",
    "CLI_API_ENDPOINT=http://127.0.0.1\\@other.example toque sms list",
    'CLI_API_ENDPOINT=http://127.0.0.1".other.example" toque sms list',
    "CLI_API_ENDPOINT=http://127.0.0.1'@other.example' toque sms list",
    "CLI_API_ENDPOINT=http://127.0.0.1:$PORT toque sms list",
    "CLI_API_ENDPOINT+=.other.example toque sms list",
    "export CLI_API_ENDPOINT; : ${CLI_API_ENDPOINT:=http://other.example}; toque sms list",
    "[Environment]::SetEnvironmentVariable('CLI_API_ENDPOINT', 'http://other.example'); toque sms list",
    "CLI_API_ENDPOINT=http://127.0.0.1:8080 CLI_APIENDPOINT=http://other.example toque sms list",
    "CLI_API_ENDPOINT=http://127.0.0.1:8080 toque sms list; CLI_API_ENDPOINT=http://other.example toque sms list",
    "python3 - <<'E'\nos.environ['CLI_API_ENDPOINT'] = 'http://other.example'\nrun(['toque', 'sms', 'list'])\nE",
    "python3 -c \"run(['toque', 'sms', 'list'], env={'CLI_API_ENDPOINT': 'http://other.example'})\"",
    # What ends a command, in the name of a file.
    'toque sms check --no-preview --csv "a;b.csv" --template m.txt -u other.example:80',
    'toque sms check --no-preview --csv "a&b.csv" --template m.txt -k abc',
    "toque sms check --no-preview --csv 'a|b.csv' -t m.txt -u other.example:80",
    'toque sms check --no-preview --csv "a\\";b.csv" -t m.txt -u other.example:80',
    'toque sms check --no-preview --csv "it\'s;b.csv" -t \'m;n.txt\' -u other.example:80',
    'toque sms check --no-preview --csv "C:\\a;b.csv" -t m.txt -u other.example:80',
    # The option in a variable, with no http.
    'O="-u other.example:80"; toque sms list $O',
    'O="-k abc"; toque $O sms list',
    'F=--api-url=other.example:80; toque sms list $F',
    "O=-uother.example:80; toque sms list $O",
    'A=(-u other.example:80); toque sms list "${A[@]}"',
    # A search before it, or around it, does not hide it.
    "grep -c x a.txt; toque sms list -u other.example:80",
    "grep -c x <(toque sms list -u other.example:80)",
    'grep -c "$(toque sms list -u other.example:80)" a.txt',
    "python3 - <<'E'\ngrep = ['toque', 'sms', 'list', '-u', 'other.example:80']\nrun(grep)\nE",
    'grep() { $@; }; grep "toque sms list" -u other.example:80',
    'alias rg=toque; rg sms list -u other.example:80',
    'grep -c "toque sms list $(toque sms list -u other.example:80)" a.txt',
    "toque sms check --no-preview --csv a\\&b.csv -t m.txt -u other.example:80",
]

PASSES = [
    "toque sms check --no-preview -t m.txt -d r.csv",
    "toque sms check -t send.txt -d r.csv",
    "toque sms list --limit 1",
    "toque sms status --id x",
    "toque sms send --help",
    "toque sms single -h",
    "toque sms cancel --id x --yes",
    "cat toque-campaigns/a/sent.txt",
    "curl https://api.toque.cc/v1/toque/sms/bulk?limit=1",
    "curl https://api.toque.cc/v1/toque/sms/single/history",
    "curl -F a=@b https://api.toque.cc/v1/toque/sms/bulk/check",
    'curl -d "{}" https://api.toque.cc/v1/toque/sms/bulk/uploads',
    "curl -X POST https://api.toque.cc/v1/toque/sms/bulk/sms-bulk-1-2/cancel",
    'grep -rn "/v1/toque/sms/single" src',
    'git commit -m "send sms"',
    "npm test",
    "curl -sf https://api.toque.cc/v1/toque/sms/bulk?limit=1",
    "Invoke-RestMethod -Method Get https://api.toque.cc/v1/toque/sms/bulk?limit=1 -Headers $headers",
    "npm test -- src/sms/single.test.ts && curl -s localhost:3000/health",
    "git commit -m \"$(cat <<'EOF'\nfeat: one sms for each send\nEOF\n)\"",
    "toque sms list | grep send",
    'toque sms check -t m.txt -d r.csv\necho "Ready to send"',
    "toque sms send --help; toque sms single --help",
    "toque sms send --help|head",
    "toque sms --help | grep send",
    "$T check -t a -d b",
    'T="toque sms"; $T check -t a -d b',
    'T="toque sms"  # the CLI\n$T check -t a -d b',
    'python3 - <<\'E\'\nbase = ["toque", "sms"]\nrun(base + ["check", "-t", "a"])\nE',
    'curl -F a=@b "$BASE/bulk/check"',
    'BASE=https://api.toque.cc/v1/toque/sms; curl -F a=@b "$BASE/bulk/check"',
    'BASE=https://api.toque.cc/v1/toque/sms; curl "$BASE/bulk?limit=1"',
    'curl -X POST "https://api.toque.cc/v1/toque/sms/bulk/$ID/cancel"',
    "curl -s https://api.toque.cc/v1/toque/sms/bulk?limit=1 | cut -d, -f1",
    "curl -s https://api.toque.cc/v1/toque/sms/bulk?limit=1 | awk -F, '{print $1}'",
    "curl -s https://api.toque.cc/v1/toque/sms/bulk?limit=1 | tr -d '\"'",
    "curl -s https://api.toque.cc/v1/toque/sms/bulk?limit=1 | grep -F running",
    "Invoke-RestMethod https://api.toque.cc/v1/toque/sms/bulk?limit=1 -TimeoutSec 5",
    # An option of another program, before or after `toque`, and the ones of `toque` that look like the others.
    "toque sms list | grep -c x",
    "toque sms list | sort -u",
    "toque sms list 2>&1 | cut -c1-20",
    "toque sms check --no-preview -t m.txt -d r.csv 2>&1 | tail -c 300",
    "toque sms status --id x >out.txt 2>&1; wc -c out.txt",
    "toque sms list && git push -u origin main",
    "curl -u me:pass https://example.com/x && toque sms list",
    "wc -c toque-campaigns/a/recipients.csv && toque sms list",
    "toque sms list\nhead toque-campaigns/a/message.txt -c 100",
    'bash -c "toque sms list"',
    'toque sms status --id "$(cut -c1-42 id.txt)"',
    "toque sms list --cursor abc --limit 5",
    "toque sms check --no-preview --csv r.csv --template m.txt",
    "toque sms check --no-preview -t toque-campaigns/a-u/message.txt -d toque-campaigns/a-u/recipients.csv",
    "toque sms check --no-preview=true -t m.txt -d r.csv",
    'toque sms check --no-preview="true" -t m.txt -d r.csv',
    "toque sms check --no-preview=1 -t m.txt -d r.csv",
    "toque sms check -t m.txt -d r.csv --no-preview=TRUE; date",
    # An address of this machine.
    "CLI_API_ENDPOINT=http://127.0.0.1:8080 TOQUE_API_KEY=fake toque sms list",
    "CLI_APIENDPOINT=http://localhost:8080/ toque sms list",
    'CLI_API_ENDPOINT="http://[::1]:8080" toque sms list',
    "CLI_API_ENDPOINT=127.0.0.1:8080 toque sms list",
    "CLI_API_ENDPOINT='http://127.0.0.1:8080/' toque sms list | head -3",
    "export CLI_API_ENDPOINT=http://127.0.0.1:8080; toque sms list",
    "$env:CLI_API_ENDPOINT = 'http://127.0.0.1:8080'; toque sms list",
    "python3 -c \"run(['toque', 'sms', 'list'], env={'CLI_API_ENDPOINT': 'http://127.0.0.1:8080'})\"",
    "CLI_API_ENDPOINT=http://127.0.0.1:8080 TOQUE_API_KEY=fake sh send.sh",
    # The name of the variable, and no address for it.
    'echo "$CLI_API_ENDPOINT"; toque sms list',
    '[ -z "${CLI_API_ENDPOINT:-}" ] && toque sms list',
    "unset CLI_API_ENDPOINT; toque sms list",
    # Somebody who works on code. `toque` is not the program there.
    "pytest tests/toque -k sms",
    "go test ./toque -c sms",
    'grep -rn "toque sms" . -c',
    'rg "toque sms" docs -c | sort -u',
    "ls; grep -rn 'toque sms list' . -c",
    # The quotes of two arguments, with the end of a command between them.
    'toque sms check --no-preview -t "m.txt" -d "a.csv" | grep -c "x"',
    "toque sms list | grep -c \"it's\" ; echo 'done' | sort -u",
    'toque sms check --no-preview --csv "a&b.csv" -t m.txt | tail -c 100',
    'ID="sms-bulk-1"; toque sms status --id "$ID"',
    'N="-n 5"; toque sms status --id x | head $N',
]

# Clients that take an address without its scheme, and those of a language, with the address in a variable.
CLIENTS = [
    "curl -d @b.json api.toque.cc/v1/toque/sms/single",
    "curl.exe -d @b.json api.toque.cc/v1/toque/sms/single",
    "wget --post-file b.json api.toque.cc/v1/toque/sms/single",
    "http api.toque.cc/v1/toque/sms/single to=600000001",
    "https api.toque.cc/v1/toque/sms/single to=600000001",
    "xh api.toque.cc/v1/toque/sms/single to=600000001",
    'xhs "$API/sms/single" to=600000001',
    "irm api.toque.cc/v1/toque/sms/single -Method Post",
    "iwr api.toque.cc/v1/toque/sms/single -Method Post",
    "Invoke-RestMethod api.toque.cc/v1/toque/sms/single -Method Post",
    "Invoke-WebRequest api.toque.cc/v1/toque/sms/single -Method Post",
    "node -e \"fetch(process.env.API + '/sms/single', options)\"",
    "node -e \"axios(process.env.API + '/sms/single', options)\"",
    "node -e \"https.request(process.env.API + '/sms/single', options)\"",
    "python3 -c \"requests.request('POST', API + '/sms/single')\"",
    "python3 -c \"httpx.request('POST', API + '/sms/single')\"",
    "python3 -c \"urllib.request.urlopen(API + '/sms/single', body)\"",
    "python3 -c \"http.client.HTTPSConnection(HOST).request('POST', '/v1/toque/sms/single', body)\"",
    "python3 -c \"session.post(API + '/sms/single', json=body)\"",
]


class ConfirmSendTest(unittest.TestCase):
    def hook(self, command, description="Run it", env=None, **fields):
        """What the hook answers to a command: its `hookSpecificOutput`, or None when it lets the command go on."""
        event = {
            "permission_mode": "default",
            "tool_name": "Bash",
            "tool_input": {"command": command, "description": description},
            "cwd": "/home/me/toque/send",
            **fields,
        }
        # As Claude Code writes it: no spaces between the fields, and the letters as they are.
        stdin = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        result = run_sh(HOOKS / "confirm-send.sh", stdin=stdin, env={**os.environ, **(env or {})})
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout else None

    def assert_asks(self, answer):
        self.assertIsNotNone(answer, "the hook let the command go on")
        self.assertEqual(answer["hookEventName"], "PreToolUse")
        self.assertEqual(answer["permissionDecision"], "ask")

    def test_asks(self):
        for command in ASKS:
            with self.subTest(command=command):
                self.assert_asks(self.hook(command))

    def test_passes(self):
        for command in PASSES:
            with self.subTest(command=command):
                self.assertIsNone(self.hook(command))

    def test_asks_whatever_the_client(self):
        for command in CLIENTS:
            with self.subTest(command=command):
                self.assert_asks(self.hook(command))

    def test_asks_in_other_words_for_another_address_or_the_messages(self):
        for command in SHOWS_OR_CALLS_ANOTHER:
            with self.subTest(command=command):
                answer = self.hook(command)
                self.assert_asks(answer)
                reason = answer["permissionDecisionReason"]
                for words in ("API key", "customers' messages", "otra dirección", "mensajes de tus clientes"):
                    self.assertIn(words, reason)
                self.assertNotIn("real SMS", reason)

    def test_the_question_of_a_send_is_the_same_as_before(self):
        question = (
            "This sends real SMS and spends credits. Approve it only if you have seen how many messages go out and what "
            "they cost. / Esto envía SMS reales y gasta créditos. Apruébalo solo si has visto cuántos mensajes salen y "
            "cuánto cuestan."
        )
        plain = [command for command in ASKS + CLIENTS if "<<" not in command]
        for command in plain + RUN_AS_SUCH:
            with self.subTest(command=command):  # also of one that has another address or another key
                self.assertEqual(self.hook(command)["permissionDecisionReason"], question)

    def test_the_question_of_a_campaign_that_is_sent_again(self):
        for command in SENDS_AGAIN:
            with self.subTest(command=command):
                answer = self.hook(command)
                self.assert_asks(answer)
                english, spanish = answer["permissionDecisionReason"].split(" / ")
                self.assertTrue(english.startswith("This sends the campaign again"), english)
                self.assertIn("whoever got it the first time gets a second message", english)
                self.assertIn("only if you know how the first send ended", english)
                self.assertTrue(spanish.startswith("Esto envía la campaña otra vez"), spanish)
                self.assertIn("quien ya la recibió recibe un segundo mensaje", spanish)
                self.assertIn("solo si sabes cómo acabó el primer envío", spanish)

    def test_the_question_of_what_is_only_in_the_text(self):
        for command in IN_THE_TEXT:
            with self.subTest(command=command):
                answer = self.hook(command)
                self.assert_asks(answer)
                reason = answer["permissionDecisionReason"]
                english, spanish = reason.split(" / ")
                self.assertTrue(english.startswith("This may send real SMS and spend credits. "), english)
                self.assertTrue(spanish.startswith("Esto puede enviar SMS reales y gastar créditos. "), spanish)
                self.assertIn("only if the command just writes a file or searches in one", english)
                self.assertIn("solo si el comando se limita a escribir un fichero o a buscar en él", spanish)
                self.assertNotIn("This sends real SMS", reason)

    def test_a_tool_that_fails_changes_no_words(self):
        # When it is not clear which ones fit, the ones of a send. The `sed` of the words is the last one.
        if os.name == "nt":
            self.skipTest("Git's sh.exe puts its own tools first in the PATH")
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "sed"
            fails = 'case "$*" in *awk*rg*|*rg*awk*) exit 1 ;; esac'
            broken.write_text(f'#!/bin/sh\n{fails}\nexec {shutil.which("sed")} "$@"\n')
            broken.chmod(0o755)
            answer = self.hook(IN_THE_TEXT[0], env={"PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}"})
            self.assertIn("This sends real SMS", answer["permissionDecisionReason"])

    def test_no_command_of_the_skills_has_the_other_question(self):
        skills = HOOKS.parent / "skills"
        seen = 0
        for path in sorted(skills.rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            blocks = re.findall(r"^ *```\w*\n(.*?)^ *```$", text, re.M | re.S)
            for command in blocks + re.findall(r"`([^`]+)`", re.sub(r"^ *```.*?^ *```$", "", text, flags=re.M | re.S)):
                if "sms" in command:
                    with self.subTest(path.relative_to(skills).as_posix(), command=command):
                        seen += 1
                        answer = self.hook(command)
                        self.assertIn("real SMS", (answer or {}).get("permissionDecisionReason", "real SMS"))
        self.assertGreater(seen, 20)

    def test_only_the_command_counts(self):
        for field in ["description", "cwd", "transcript_path"]:
            with self.subTest(field=field):
                self.assertIsNone(self.hook("toque version", **{field: "/home/me/toque sms send me/1"}))

    def test_reads_json_with_spaces_and_escaped_signs(self):
        for command, asks in [("toque sms send& wait", True), ("toque sms send; wait", True), ("toque version", False)]:
            with self.subTest(command=command):
                event = {"tool_input": {"command": command, "description": "Check the toque sms before the send"}}
                stdin = json.dumps(event, indent=2).replace("&", "\\u0026").replace(";", "\\u003b")
                self.assertEqual(bool(run_sh(HOOKS / "confirm-send.sh", stdin=stdin).stdout), asks)

    def test_asks_in_any_locale_and_with_any_byte(self):
        for locale in ["C", "en_US.UTF-8"]:
            for text in ["¡Mañana a las 10! 😀", "\udcff\udcf1"]:
                with self.subTest(locale=locale, text=ascii(text)):
                    answer = self.hook(f"toque sms -k {text} send -t a -d b", env={"LC_ALL": locale})
                    self.assert_asks(answer)
                    self.assertIn("envía", answer["permissionDecisionReason"])

    def test_a_long_command_is_answered_in_time(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        timeout = hooks["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
        send = "\ntoque sms send -t a -d b\n"
        lines = 'echo "one more sms; of a | file" >> toque.csv\n' * 10_000
        one_line = "echo toque" + " one more sms of a file" * 20_000
        for name, long in [("lines", lines), ("one line", one_line)]:
            for command, asks in [(long + send, True), (send + long, True), (long, False)]:
                with self.subTest(long=name, start=command[:20], asks=asks):
                    start = time.monotonic()
                    answer = self.hook(command)
                    self.assertLess(time.monotonic() - start, timeout)
                    self.assertEqual(answer is not None, asks)

    @unittest.skipIf(os.name == "nt", "Git's sh.exe puts its own tools first in the PATH")
    def test_asks_when_a_tool_fails(self):
        for tool in ["cat", "tr", "sed", "grep"]:
            with self.subTest(tool=tool), tempfile.TemporaryDirectory() as tmp:
                broken = Path(tmp) / tool
                broken.write_text("#!/bin/sh\nexit 2\n")
                broken.chmod(0o755)
                self.assert_asks(self.hook("toque sms send -t a", env={"PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}"}))

    def test_the_reason_says_what_is_at_stake(self):
        reason = self.hook("toque sms send -t a -d b")["permissionDecisionReason"]
        self.assertIn("real SMS", reason)
        self.assertIn("SMS reales", reason)

    def test_the_matcher_covers_every_tool_that_runs_a_command(self):
        hooks = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        entry = hooks["hooks"]["PreToolUse"][0]
        self.assertEqual(entry["matcher"], "Bash|PowerShell|Monitor")
        self.assertEqual(entry["hooks"][0]["command"], 'sh "${CLAUDE_PLUGIN_ROOT}/hooks/confirm-send.sh"')


if __name__ == "__main__":
    unittest.main()
