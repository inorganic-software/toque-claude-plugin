# Security

[En español](#en-español)

## If a key was exposed, revoke it first

An API key of toque.cc can send SMS and spend your credits. If somebody may have read one, revoke it now at
https://toque.cc/dashboard/apikeys, and make another. Then tell us how it happened.

## How to tell us

In private: https://github.com/inorganic-software/toque-claude-plugin/security/advisories/new. Only you and the people
who maintain this repository can see it. Please do not open an issue, which everybody can read. GitHub asks for an
account to do it.

Say what happened, the version of the plugin (`claude plugin list` shows it) and how to do it again. **Do not put in it
a key, a phone or the data of a customer**: an invented example is enough.

We answer in the same place, and we do not promise when. If a key or a campaign of yours is at risk, do not wait for us:
revoke the key, or stop the campaign at https://toque.cc/dashboard/bulksms.

## What is a problem of security here

- A send that goes out without your yes: the question before it did not come, or came for something else.
- An API key in the conversation, in a file of your project, in a log or in the history of the terminal.
- An API key or a list that goes to an address that is not the one of toque.cc.
- The data of a customer in the conversation, or in a file that git does not leave out.
- The same SMS twice, when the plugin says that it would be one.
- A `toque` that is installed without its checksum, or with one that is wrong.
- Text in a list, in the name of a column or in what a command prints that makes Claude do something.

The hook does not see a send that is inside a script or a program of yours, and it does not run on Windows without Git
for Windows, where there is no `sh`. That is known, and the [README](README.md#before-an-sms-goes-out) says it. Another
way to send that it does not see is worth telling us.

The hook that locks the lists stops the ordinary ways to open them, against a slip of Claude, and not all the ways: it
does not see a script that opens a list, nor a copy of it. The [README](README.md#what-claude-does-not-open) says what
is locked, what is asked and what is only an instruction. An ordinary way that goes through is worth telling us.

## Which versions get corrections

The last one. A correction is a new version: `claude plugin update toque@inorganic`.

## En español

Si alguien ha podido leer una API key, revócala antes que nada en https://toque.cc/dashboard/apikeys. Después
cuéntanoslo en privado, en español o en inglés, en
https://github.com/inorganic-software/toque-claude-plugin/security/advisories/new, y no en una issue. No pongas una
clave, un teléfono ni datos de un cliente.
