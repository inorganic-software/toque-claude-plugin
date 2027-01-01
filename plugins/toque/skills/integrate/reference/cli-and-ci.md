# The CLI in scripts and in CI

`toque` 0.6.1 or later. `toque sms check --help`, and the help of each command, have its flags, with examples: read them
before you use one, and never guess a flag.

- The key is in `TOQUE_API_KEY`: a secret of the CI, never a flag, a file or a line of a log.
- Leave `--from` out: the messages leave from the number assigned to the service, and another one is refused.
- A command that fails writes its error on standard error, and ends with 1.
- To run a script of theirs, or a step of a workflow, against a fake of the API:
  `CLI_API_ENDPOINT=http://127.0.0.1:8080 TOQUE_API_KEY=fake sh send.sh`

## What cannot be repeated

- `toque sms send` makes another campaign each time. **When it ends with `not confirmed`, is cut, or fails with a 403
  that names a campaign, that campaign may be running.** Look for it with the command that the error gives, or with
  `toque sms list`, now and after a minute. It is sent again only if it is not there then, and a person says so.
- A list of over 200 KB is uploaded first, and the command prints its ID. That one can be repeated, for 24 hours, as it
  never makes a second campaign: `toque sms send --template message.txt --upload ID`.
- `toque sms single --to 600000001 --message "Hola"` has no key against sending twice, and `toque sms list` does not
  show its messages. If it fails for its flags, or with a 400, 401, 402, 403, 422, 429 or 503 of toque, nothing was
  sent.
  **With anything else it may have been**, also with a 503 that shows an HTML page. From 0.7.1 the error says so, and an
  older `toque` can say `Please try again later`: it is not run again, and a person looks in
  https://toque.cc/dashboard/singlesms. Where a second message matters, or nobody watches, use the API, which has a key.
- `toque sms single` writes the phone and the text in its output: in a job, `>/dev/null`. Its errors still show.
- So a send is not in a loop, in a `retry` of the CI, in a service that starts again by itself, nor in a script that
  is run again from the top. `toque sms check` and `toque sms list` can be repeated.

**A script, such as one of cron**, does the steps of the workflow below, in their order: the list, the check with its
limits, the mark, the send. There the mark is a folder: `mkdir "sent/$campaign"` with `set -e`, as `mkdir` fails when
the folder is there and the script ends. Its name is the campaign's: the day, if there is one each day.

## The customers' data

**A list of phones never goes in a repository that is public, or that may be one day.** In a private one, it is in the
history for good, in each clone and each fork: to delete one person, the history has to be written again. So, by order:

1. **The list is made in the job**, from their database, with a user that can only read, and in `$RUNNER_TEMP`. In git
   there is only the message and a sample with invented values. It is what the workflows below do. The list is not an
   artifact, nor in the cache, nor in the log.
2. In a private repository that only has campaigns, with the people that need it and no more: the template.

**The template.** For a team that wants each campaign in a pull request that another person approves, do not write that
again: https://github.com/inorganic-software/toque-campanas-plantilla (MIT, with its text in Spanish) has the check, the
approval, the mark of what was sent and the send. They create a private repository from it. One made before 2026-12-28
shows the customers' messages in its check, and downloads `toque` without looking at its checksum: the README of the
template says, at its end, which files to copy again.

## GitHub Actions

Three files, for a message in `sms/message.txt` and a sample in `sms/sample.csv`. Adapt the names to theirs.

### The client

By its version, and only if its checksum is right. The last version is the `version` of
https://storage.googleapis.com/prod-el-toque-public-assets/cli/latest/metadata.json. **If it has no `SHA256SUMS`, do
not use it**, nor an older one: say that there is no client yet that a job can check, and offer the API or
`/toque:campaign`. Look before you write the workflows:

```text
curl -fsS https://storage.googleapis.com/prod-el-toque-public-assets/cli/versions/X.Y.Z/SHA256SUMS
```

`.github/scripts/install-toque.sh`, with that version in the place of `X.Y.Z`. On an ARM machine, `linux-arm64`:

```sh
#!/bin/sh
# Puts toque in the PATH of the job, if it is the one that toque.cc published.
set -eu
version=X.Y.Z
files=https://storage.googleapis.com/prod-el-toque-public-assets/cli/versions/$version
name=toque-$version-linux-amd64
cd "$(mktemp -d)"
curl -fsS --retry 3 --fail-early -O "$files/SHA256SUMS" -O "$files/$name"
sha256sum --check --ignore-missing SHA256SUMS
mkdir bin
mv "$name" bin/toque
chmod +x bin/toque
bin/toque version
echo "$PWD/bin" >>"$GITHUB_PATH"
```

### The check, in the pull request

```yaml
name: Check the SMS campaign
on:
  pull_request:
    paths: ["sms/**"]
permissions:
  contents: read
jobs:
  check:
    # A pull request from a fork has no secrets.
    if: github.event.pull_request.head.repo.full_name == github.repository
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - run: sh .github/scripts/install-toque.sh
      - env:
          TOQUE_API_KEY: ${{ secrets.TOQUE_API_KEY }}
        run: toque sms check --no-preview --discard --template sms/message.txt --csv sms/sample.csv
```

- It sends and charges nothing. `--no-preview` leaves the messages out of the log, which more people read than the list,
  and `--discard` deletes a list of over 200 KB that was uploaded for the check.
- **Never `pull_request_target`**: it gives the key to the code of whoever opens the pull request.
- From a fork the check does not run, and GitHub shows it as skipped, not as failed. Somebody of the team reads the
  change and pushes it to a branch of the repository.
- **The key of the check can send too**, as every key. Whoever can push a branch can change the workflow in it and read
  the key: use this only where all of them could send a campaign.

### The send, when a person starts it

```yaml
name: Send the SMS campaign
on:
  workflow_dispatch:
    inputs:
      campaign:
        description: The name of the campaign, such as rebajas-enero. The same name stops a second send
        required: true
      at_most:
        description: How many messages at most. If there are more, nothing is sent
        required: true
permissions:
  contents: write # for the mark
concurrency:
  group: sms-send
  queue: max
jobs:
  send:
    # A send that failed may have gone out, so running this job again does nothing.
    if: github.run_attempt == 1 && github.ref_name == github.event.repository.default_branch
    runs-on: ubuntu-latest
    environment: sms
    timeout-minutes: 30
    steps:
      - name: The key of the send
        env:
          TOQUE_API_KEY: ${{ secrets.TOQUE_SEND_API_KEY }}
        run: |
          [ -n "$TOQUE_API_KEY" ] || {
            echo "::error::Nothing was sent: the environment sms is not there, or has no TOQUE_SEND_API_KEY."
            exit 1
          }
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - run: sh .github/scripts/install-toque.sh
      - name: Make the list
        env:
          DATABASE_URL: ${{ secrets.SMS_DATABASE_URL }}
        run: ./scripts/sms-list.sh >"$RUNNER_TEMP/list.csv"
      - name: Check it, with its credits and its limit
        env:
          TOQUE_API_KEY: ${{ secrets.TOQUE_SEND_API_KEY }}
          AT_MOST: ${{ inputs.at_most }}
        run: |
          toque sms check --json --discard --template sms/message.txt \
            --csv "$RUNNER_TEMP/list.csv" >"$RUNNER_TEMP/check.json" || true
          jq 'del(.previews)' "$RUNNER_TEMP/check.json"
          jq --exit-status --arg at_most "$AT_MOST" \
            '.valid and .creditsMissing == 0 and .totalMessages <= ($at_most | tonumber)' \
            "$RUNNER_TEMP/check.json" || {
            echo "::error::Nothing was sent: errors in the list, credits missing, or more messages than you said."
            exit 1
          }
      - name: Mark it as sent, before it is
        env:
          GH_TOKEN: ${{ github.token }}
          CAMPAIGN: ${{ inputs.campaign }}
        run: |
          gh api "repos/$GITHUB_REPOSITORY/git/refs" \
            -f ref="refs/tags/sms/$CAMPAIGN" -f sha="$GITHUB_SHA" || {
            echo "::error::Nothing was sent now. If the reference exists, this campaign was started before and" \
              "may have gone out: look in toque sms list and in https://toque.cc/dashboard/bulksms." \
              "Do not start it with another name: everybody would get it again."
            exit 1
          }
      - name: Send it
        env:
          TOQUE_API_KEY: ${{ secrets.TOQUE_SEND_API_KEY }}
        run: |
          toque sms send --template sms/message.txt --csv "$RUNNER_TEMP/list.csv" || {
            echo "::error::This campaign may have gone out, whatever the error above suggests. Look now, and in" \
              "a minute, in toque sms list and in https://toque.cc/dashboard/bulksms." \
              "Do not start it with another name: everybody would get it again."
            exit 1
          }
```

- **The mark is a tag, `sms/<campaign>`.** It cannot be made twice, so the same campaign is not sent twice, whoever
  starts it. It is there before the send: a campaign that is marked and did not go out is better than one that went out
  twice.
- **When the send fails**, they look, as the error says. If the campaign is there, it went out. If it is not, and a
  person decides that it goes out, they delete the tag and start the workflow again, **with the same name**. With
  another one, nothing stops it.
- **The environment `sms`** is made by the person, in the Settings of the repository, before the first run: who has to
  approve (`Required reviewers`), its branch, which is only the main one, and its two secrets, `TOQUE_SEND_API_KEY` and
  `SMS_DATABASE_URL`. **They exist only in the environment**, and not in the repository: GitHub makes an environment
  that is not there, empty and open, and then the first step stops the job.
- **What the plan has, in a private repository.** Tell them which is theirs. GitHub Free has no environments: this
  workflow does not work there, and the template does. Pro and Team have the environment, its branch and its secrets,
  but not the reviewers: the job asks nobody, and what they have is who can start it, which is anybody who can write in
  the repository. For an approval, the template, which looks at it by itself. Enterprise has it all.
- A campaign that is started while another one waits, waits too (`queue: max`). Without that, GitHub cancels the one
  that was waiting.
- `at_most` is what they expect. A query that is wrong, and brings every customer, stops there.
- **What a person writes, or a branch or a title, goes in `env` and never in a `run` with `${{ }}`**: there it would be
  part of the script.
- An action is used by its commit and not by its tag, which somebody can move. Use the ones that they have already, or
  `git ls-remote --tags https://github.com/actions/checkout`.
- **A key for each system**: one for the check, one for the send, another for their application, each with its name in
  https://toque.cc/dashboard/apikeys. So one is revoked without stopping the others.

It is not started by a push nor by a schedule. For a campaign that goes out alone each night, the API and its row in the
database (`api.md`) are better than a workflow: a schedule of GitHub can be late, or not run, and nobody sees it.

## Another CI

The same, with its own names:

| | GitHub | GitLab | Jenkins, and others |
|---|---|---|---|
| The check | `pull_request` | `merge_request_event`, and not for the ones from a fork | The build of a branch |
| A person starts it | `workflow_dispatch` | `when: manual` | A job with parameters, or an `input` |
| Who approves | `environment` | A protected environment, only in Premium and Ultimate. In Free, a protected branch and its variables: who can write in it can send | Who has permission for the job |
| One at a time | `concurrency` | `resource_group` | `disableConcurrentBuilds()` |
| No second try | `github.run_attempt == 1` | `retry: 0`, and the mark | No `retry` around it, and the mark |
