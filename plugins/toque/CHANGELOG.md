# Changelog

## 0.2.4 (2027-01-01)

- `/toque:campaign` no longer says that nothing was sent when the account was suspended while the campaign was being
  created. That campaign exists and may have sent messages, and the plugin let you send the folder again.
- `/toque:integrate` says the same of the code that it writes: a 403 that gives the address of a campaign is looked for.
- The skills know the list of who said no to your messages, in https://toque.cc/dashboard/opt-outs. Your campaigns leave
  those numbers out.

## 0.2.3 (2027-01-01)

- `/toque:integrate` knows the 403 of toque.cc: an API key that has spent its credits of the month or that may not start
  campaigns, and a suspended account. Your code waits with that message, or refuses the campaign, and tells somebody. Up
  to now it left them as ones that may have gone out. It never sent one twice.

## 0.2.2 (2026-12-28)

- `/toque:integrate` knows that a 413 to a single SMS, which toque.cc answers since today to a request of over 16 KB,
  says that nothing went out: your code marks that message as refused, and not as one that may have been sent.

## 0.2.1 (2026-12-27)

- `/toque:integrate` knows what `toque` 0.7.1 says when a single SMS may have gone out, and that the template for
  campaigns in GitHub now looks at the checksum of `toque` and does not show your customers' messages in its check.

## 0.2.0 (2026-12-27)

- `/toque:setup`: from no account to a `toque` command that works. You store the API key in your own terminal, and it
  does not pass through the conversation.
- `/toque:campaign`: an SMS campaign from an Excel file, a CSV, a JSON or a database. Claude writes the message with you
  and says what it costs before you decide. It works with the names of the columns and the counts of your list, and not
  with the data of your customers. It also follows a campaign, stops it, and does not repeat one that may have gone out.
- `/toque:integrate`: SMS from your own code with the API, or from a script or CI with the `toque` command, with tests
  against a stand-in for the API. In your code each message has a key, so that a request that is made again does not
  send a second SMS.
- Claude Code asks you before a command that sends an SMS, and before a `toque` command that has another address or
  another key, or with an option that shows the messages. It does not see a send inside a script or a program of yours.
- Against a slip of Claude, the plugin stops the ordinary ways to open the lists of your campaigns, in
  `toque-campaigns/`, and Claude Code asks you before the file that a list came from is opened. It does not see a script
  that opens them, nor a copy.
- It needs Claude Code 2.1.211 or later and, for campaigns, Python 3.9 or later and `toque` 0.6.1 or later.

## 0.1.0 (2026-12-26)

- First release: an empty plugin, with no skills yet.
