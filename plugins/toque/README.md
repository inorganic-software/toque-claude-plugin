# toque

A plugin for Claude Code that works with [toque.cc](https://toque.cc), a service that sends SMS to Spanish mobiles.

- `/toque:setup`: an account, an API key and the `toque` command. The key does not pass through the conversation.
- `/toque:campaign`: an SMS campaign, from a list in Excel, CSV or a database to its last message. Claude does not need
  to see your customers' data, and the plugin locks the lists that it makes.
- `/toque:integrate`: SMS from your own code, a script or CI. In your code each message has a key, so that a request
  that is made again does not send a second one.

You can also say it in your own words, in your language: "Set up toque", "Manda un SMS a los clientes de pedidos.xlsx".

Before a command sends an SMS, Claude Code asks you: "This sends real SMS and spends credits". A hook of the plugin does
it, and not Claude. It does not see a send inside a script or a program of yours, and it does not run on Windows without
Git for Windows.

Another hook stops the ordinary ways to open the lists of your campaigns, and asks you before Claude opens the file that
one came from. It is against a slip of Claude: it does not see a script that opens them, nor a copy.

Install it with:

```text
/plugin marketplace add inorganic-software/toque-claude-plugin
/plugin install toque@inorganic
```

What it needs, which questions you can take away, what goes to Claude and what stays on your machine, and how to update
it or remove it: in
[the README of the repository](https://github.com/inorganic-software/toque-claude-plugin/blob/main/README.md), also
[in Spanish](https://github.com/inorganic-software/toque-claude-plugin/blob/main/README.es.md).
