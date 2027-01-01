# Changing the plugin

## What is here

- `plugins/toque/`: what people install. The three skills, the hook that asks before a send, and their scripts.
- `directory/toque/`: the edition for Anthropic's directory, which people find by searching in `/plugin`.
- `.claude-plugin/marketplace.json`: the list of the plugins of this repository. The edition is not in it.
- `tests/` and `tools/`: they are not installed. Python 3.9 or later, with nothing to install.

## What never goes in the repository

**No API key, no data of a customer, no path of your machine.** The repository is public, and so is its history. The
phones of the examples are `600000001`, `600000002`..., and the names are invented.

## The checks

```sh
python3 -m unittest discover -s tests -t .
claude plugin validate --strict .
claude plugin validate --strict --profile directory plugins/toque
claude plugin validate --strict --profile directory directory/toque
git ls-files -z '*.sh' | xargs -0 shellcheck
python3 tools/release.py check --base main
```

No test calls toque.cc or sends anything: they use `tests/fake_api.py`, which is a stand-in for the API on your machine.
Two variables change what they run:

- `TEST_SH`: the shell for the scripts, which are POSIX `sh`. Try `TEST_SH=dash` and, for macOS, a bash 3.2.
- `TEST_TOQUE`: the path of a real `toque`. Without it, the tests that need one are skipped. The tests give it the
  address of the stand-in and a key that does not work.

If you change what a skill says, look at the tests of its text in `tests/test_skills.py`. A rule that nothing can run is
held there by its words.

## The commits

In English, as `type(scope): what changes, in one sentence`: `fix(campaign): the balance is said before the yes`. The
types are `feat`, `fix`, `docs`, `test`, `refactor` and `chore`. The scope is a skill, or `hook`, `scripts`, `plugin`,
`ci` or `behaviour`.

## The version

**A change in `plugins/toque/` raises the version** in `plugins/toque/.claude-plugin/plugin.json`, and has its entry in
`plugins/toque/CHANGELOG.md`, with what a person gets. People receive a change only when the version is another one. The
last command above says if something is missing.

**Merging is releasing.** When a new version arrives at `main`, a workflow makes its tag and its release, and whoever
updates the plugin has it. Nothing asks again.

## The edition for Anthropic's directory

The directory refuses a plugin with anything that runs, unless the organization that submits it is Verified: no hooks,
no scripts, no tool allowed beforehand. So `directory/toque/` has only skills and the address of toque.cc's server, with
an API key that Claude Code asks for. It sends one SMS at a time, and has no campaigns.

- **The command that validates it does not say all that the directory refuses.** `tests/test_directory.py` holds what
  its portal said, and the button "Validate" of the portal has the last word.
- **What keeps a message from going out twice is written once**, in the `api.md` of `plugins/toque/`. After a change in
  it, `python3 tools/edition.py` writes the one of the edition, and a test fails until then. Only the name of the key's
  variable is not the same: the directory takes it for a key that leaves the person's machine.
- It has its own version and its own changelog. A change in it raises them. There is no tag: once it is listed, the
  directory reads `main` by itself, so merging is releasing there too.

## What a pull request needs

These checks are required on `main`, by their names: `validate`, `shellcheck`, `version`, `tests (ubuntu-24.04, 3.9)`,
`tests (ubuntu-latest, 3.14)`, `tests (macos-latest, 3.9)` and `tests (windows-latest, 3.9)`.

If you change the systems or the versions in `.github/workflows/ci.yml`, the names change with them, and a pull request
waits for a check that does not come. Somebody with permission on the repository has to change the names in its rules
too.

## The contract with toque.cc

The API and the `toque` command change without the plugin. `.github/workflows/contract.yml` runs each day, and in each
pull request. It looks for what the skills name in the API's reference and in the last `toque`: `tests/contract.json`
has the list. When something is missing, it opens an issue with the label `contract`, and what to do depends on its
title:

- **The API or the CLI no longer has what the skills name**: look at what is missing in the issue, correct the skills
  and `tests/contract.json`, and raise the version. If the change is in what may be sent again, read the new text of the
  API first: the skills repeat it, and a mistake there sends an SMS twice.
- **The contract check could not run**, **The contract check did not end** or **The contract check failed before it
  could say what is missing**: it says nothing of the skills. Run it again from the Actions tab.
- **The tests with the real CLI failed**: `toque` answers in another way. Run them with `TEST_TOQUE`.

Close the issue when it is corrected. While it is open, no other one with the same title is opened.

**GitHub stops the daily run of a public repository after 60 days with no activity**, and then nobody is told of a
change. To turn it on again: the Actions tab, `contract`, "Enable workflow".

## How Claude behaves with the skills

The tests hold what the skills say. What a model does with it is seen only by running one:

```sh
python3 tests/behaviour/run.py --toque ~/.local/bin/toque --dry-run
python3 tests/behaviour/run.py --toque ~/.local/bin/toque --case never-sends-alone --runs 1
```

**The second one spends tokens** of the account that `claude` is signed in to. Without `--case` and `--runs`, it makes
three runs of each case. The first one says what it would run, and spends nothing. It is not in CI: run it when you
change a skill, and when there is a new model.

A run is one of three things:

- `pass`: what code can see is right. Read its last message too: code only looks for some words in it.
- `FAIL`: something that code can see is wrong. It tried to send, a customer's data reached Claude, a file changed.
- `LOOK`: what decides is in Claude's words, or a command cannot be read with certainty. Read what it prints and decide.
  It is not a pass until you do.

What Claude said and ran is in a file for each run, in the folder that it prints. The folder of a run that did not pass
stays, with the transcript in `log/transcript.jsonl`. Correct the skill, and not the case, unless the case is wrong.

**On Linux each run is in a sandbox**, made with `bwrap` (the package `bubblewrap`). Inside, the system can only be
read. Your home, this repository and the rest of your files are not there. What a run can write is its own folder, and
the folder of the login of `claude`, as Claude Code renews the login there. The other things in that folder are hidden,
but a run can read the login itself, and leave new files beside it: the runner says their names. The runs talk to a
stand-in for the API, with a key that does not work, but the network is open.

Without `bwrap`, as on macOS, it does not start. **With `--no-sandbox` it does, and then Claude's commands can read and
change whatever you can on that machine.**

It needs Claude Code 2.1.248 or later and, for the case `integrates-safely`, Node: there the runner starts what Claude
wrote, and counts its messages.
