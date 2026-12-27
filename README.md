# toque for Claude Code

[En español](README.es.md)

A plugin for [Claude Code](https://code.claude.com/docs/en/overview) that works with [toque.cc](https://toque.cc), a
service that sends SMS to Spanish mobiles. You say what you want, and Claude does the steps with you:

- **An SMS campaign.** It takes your list from an Excel file, a CSV or a database, writes the message with you, tells
  you what it costs, sends it when you say yes, and follows it.
- **SMS from your own system.** It writes the code that calls the API of toque.cc, or a script or a CI job, with its
  tests.
- **Getting started.** An account, an API key, and the `toque` command.

## Install it

In Claude Code, one line and then the other:

```text
/plugin marketplace add inorganic-software/toque-claude-plugin
/plugin install toque@inorganic
```

The first line adds this repository as a marketplace, which is where Claude Code installs plugins from, with the name
`inorganic`. The second installs the plugin. If Claude Code shows its details, choose to install it for you.

You can do the same in a terminal, with `claude plugin marketplace add inorganic-software/toque-claude-plugin` and
`claude plugin install toque@inorganic`.

## What you can say

| To | Say, for example | Or type |
|---|---|---|
| Start with toque.cc | "Set up toque" | `/toque:setup` |
| Send a campaign | "Send an SMS to the customers in orders.xlsx: their order is ready" | `/toque:campaign` |
| Send SMS from your code | "When an order is ready, our shop has to send the customer an SMS" | `/toque:integrate` |

Start with the first one if you do not have an account at toque.cc yet. Later you can also ask "How is the campaign
going?", or say "Stop it".

## What you need

- **Claude Code** 2.1.211 or later. In a terminal, `claude --version` tells you which one you have. In an earlier one,
  the question before a send may not come when Claude Code works in auto mode.
- **Git**, which Claude Code uses to download the plugin. On Windows,
  [Git for Windows](https://git-scm.com/downloads/win): campaigns, the question before a send and the lock on your lists
  also need the shell that comes with it.
- **An account at toque.cc**, with credits: each part of an SMS costs one, for each person. To write and test the code
  of your system you do not need it yet.
- **For campaigns**, Python 3.9 or later, which reads your list, and the `toque` command, 0.6.1 or later. `/toque:setup`
  installs `toque`, for your user only, after it asks you.

## Before an SMS goes out

1. Claude checks the campaign with toque.cc, which sends nothing, and tells you how many messages there are, how many
   credits they cost and what your balance is.
2. It shows you a summary, and waits until you say yes.
3. Claude Code asks you again: "This sends real SMS and spends credits". Only if you approve it does the campaign go
   out.

The third question does not depend on Claude. A hook of the plugin, which is a small program that Claude Code runs
before each command, asks it whenever a command is going to send. It asks also if you told Claude not to ask. That is on
purpose: an SMS that was sent cannot be taken back. When what sends may be only in the text of a command, as when Claude
writes the code of your system, the question begins with "This may send real SMS and spend credits". If a campaign may
have gone out already, it is another one: "This sends the campaign again".

**What the hook does not see.** That question does not come for:

- A send inside a script or a program of yours, such as your tests or your application.
- A send with a program whose name does not have `toque` in it, such as a copy of the command with another name.
- Any send on Windows without Git for Windows: there is no `sh` there to ask it.

When Claude works on your code, the plugin tells it to run that code with a key that does not work and an address of
your own machine.

## Fewer questions

Claude Code also asks before other commands. What a skill of the plugin allows ends with your next message, so in a
campaign, which is a conversation, it asks at almost every step.

You can allow these four for good, as they send no SMS. The first three check a campaign, list your campaigns and say
how one is going. The last one reads your list, and says the names of its columns, how many rows it has and which ones
have a problem. Write them in `~/.claude/settings.json` or, one by one, in `/permissions`:

```json
{
  "permissions": {
    "allow": [
      "Bash(toque sms check --no-preview *)",
      "Bash(toque sms list *)",
      "Bash(toque sms status *)",
      "Bash(python3 -I \"PATH/scripts/recipients.py\" *)"
    ]
  }
}
```

- Copy the first one whole. Without `--no-preview`, a check shows Claude the first messages, with your customers' data.
- If one of the first three has another address, another configuration or another key, or an option that shows the
  messages, the hook asks you all the same: it could send your API key and your list to somebody else.
- The first row of your list has to be the names of its columns. That row is what the last one shows, and with a
  customer in it, it can show their data.
- In the last one, `PATH` is the folder of the plugin, as you see it when Claude Code asks about that command. It has
  the version in it, so it changes with each update, and Claude Code asks again until you correct it.

**Never allow `send-campaign.sh`**, which is what sends, nor a rule that has it inside, such as all that starts with
`sh`.

## Your data

| What | Where it goes |
|---|---|
| What you write, the text of the message, the names of the columns of your list, how many rows it has | To Claude, as the rest of what you do in Claude Code |
| Your list of customers | It stays in your project, in `toque-campaigns/`, which git leaves out. It goes to toque.cc with the message, to check it and to send it. One of over 200 KB is uploaded before that and, if no campaign uses it, deleted two days after. The next section says what keeps Claude from opening it |
| The phone for a test SMS, if you want one | To Claude and to toque.cc |
| Your API key | It stays on your machine, and `toque` or your code gives it to toque.cc. The plugin tells Claude not to ask for it and not to read it |

- When a campaign ends, Claude offers to delete the lists that it made.
- The plugin collects nothing: it sends nobody any data on how you use it.
- `toque` is another program, with
  [terms of its own](https://storage.googleapis.com/prod-el-toque-public-assets/cli/latest/CLI-TERMS.txt). When it
  fails, it sends toque.cc a report of the error, with the command and your system in it, and with the phones, the
  messages and the keys taken out.

## What Claude does not open

Claude does not need to see the data of your customers, and what it opens stays in the conversation. Another hook of the
plugin looks at each file that Claude is going to read, and at each command, before it runs:

| File | What happens |
|---|---|
| The lists that the plugin made in `toque-campaigns/`, and any other `.csv`, `.tsv`, `.json` or `.xlsx` there, but for the examples and the tests that Claude writes | They are locked. Claude gets a no, and what it can use instead. You can open them |
| Your own file, once a list has come from it | Claude Code asks you: "This can show Claude your customers' data". Say no, unless you want Claude to see them |
| Your own file before that, the errors of a database, and what `toque` prints: phones with `toque sms messages`, and messages with a check without `--no-preview` | It is only an instruction: the plugin tells Claude not to open them, and not to ask `toque` for that |

It is a lock against a slip of Claude, and not against somebody who wants to get round it. The hook looks at the names
in a command and does not follow them: it does not see a script that opens the file, a copy with another name, or a
search in a whole folder, such as `grep -r`. And it does not run on Windows without Git for Windows.

The plugin writes the path of each file of yours in `toque-campaigns/.sources`. If you do not want the question for one
of them, take its line out. The next list that comes from it writes it again.

## Updates

Claude Code does not update by itself the plugins of a marketplace like this one, unless you turn it on: type `/plugin`,
go to **Marketplaces**, choose `inorganic` and turn on auto-update.

By hand, in a terminal: `claude plugin update toque@inorganic`. The new version works when you open Claude Code again,
or type `/reload-plugins`. The [changelog](plugins/toque/CHANGELOG.md) says what is new.

To stay on one version, add this repository with its tag, which is in its
[releases](https://github.com/inorganic-software/toque-claude-plugin/releases):
`/plugin marketplace add inorganic-software/toque-claude-plugin#toque--v0.2.0`. If you had added it without a tag,
remove it first, as below. That uninstalls the plugin too, so install it again after you add the tag.

## Remove it

```text
claude plugin uninstall toque@inorganic
claude plugin marketplace remove inorganic
```

This does not touch what is not the plugin:

- your lists, in the `toque-campaigns/` of each project;
- the `toque` command, in `~/.local/bin`;
- your API key, in `~/.config/toque/env` or, on Windows, in the `TOQUE_API_KEY` of your user. Revoke it at
  https://toque.cc/dashboard/apikeys if you are not going to use it.

## Limits

- toque.cc sends only to Spanish mobiles. It does not schedule a campaign, and it does not read replies: whoever does
  not want more messages needs another way to tell you.
- For an offer or a promotion, Spanish law asks for consent, and for a way to say no in each message. The plugin reminds
  you, and does not check it. That is not legal advice.
- Claude can be wrong. Read the summary before you say yes: the message, how many people, and what it costs.
- What nobody has tried yet: a campaign to real phones, a list of over 200 KB, Windows, macOS, and a list from
  MariaDB, BigQuery or SQL Server.

## Help

- Something does not work, or you miss something:
  [open an issue](https://github.com/inorganic-software/toque-claude-plugin/issues). Do not put an API key or a
  customer's data in it.
- A problem of security: [SECURITY.md](SECURITY.md).
- You want to change the plugin: [CONTRIBUTING.md](CONTRIBUTING.md).

The plugin has the [MIT license](LICENSE).
