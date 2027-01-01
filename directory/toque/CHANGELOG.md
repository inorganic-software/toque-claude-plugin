# Changelog

## 0.1.1 (2027-01-01)

- The README says what bounds the SMS that go out, which is the monthly limit of the API key, and how to make Claude
  Code ask always: in auto mode, which is how it starts, it may not.
- `/toque:sms` does not ask again for what the request has already: the phone, the text and the most credits.
- `/toque:sms` stops and tells you when it cannot know whether a message went out, and asks again if the text changes.
- The skills know the list of who said no to your messages, in https://toque.cc/dashboard/opt-outs.

## 0.1.0 (2027-01-01)

- `/toque:sms`: one SMS to a Spanish mobile, with its price before you say yes, and its delivery after.
- `/toque:integrate`: SMS from your own code with the API of toque.cc, with tests against a stand-in for it. In your
  code each message has a key, so that a request that is made again does not send a second SMS.
- The server of toque.cc (MCP), with an API key that you type in `/plugin` and that Claude Code keeps hidden.
