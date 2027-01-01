# toque.cc: SMS to Spanish mobiles

Send an SMS from Claude, or put SMS in your own code, with [toque.cc](https://toque.cc), a service that sends SMS to
Spanish mobile numbers. Claude says what a message costs before you decide, sends it once, and tells you whether it was
delivered.

## What you can ask

- "Send an SMS to 600000001: your appointment is tomorrow at 10:00. Clínica Sol."
- "Manda un SMS a 600000001 y dime cuánto cuesta antes."
- "Was the SMS that you sent before delivered? How many credits do I have left?"
- "When an order ships, our shop has to send an SMS to the customer. Write it, with its tests."

## What it has

- `/toque:sms`: one SMS to one person, with its price first and its delivery after.
- `/toque:integrate`: SMS from your own code, with the API. Each message has a key, so that a request that is made again
  does not send a second SMS, and the tests run against a stand-in that sends nothing.
- The server of toque.cc (MCP), at `https://api.toque.cc/mcp`: `get_sms_price`, `send_sms`, `get_sms_status` and
  `get_balance`.

It has no hooks, no scripts and no programs: the plugin itself runs nothing on your machine.

## Before the first SMS

toque.cc is for companies and professionals, freelancers included.

1. Create an account at https://toque.cc/auth/signup, and buy credits at https://toque.cc/dashboard/billing. Each part
   of an SMS costs one credit.
2. Make an API key for Claude alone at https://toque.cc/dashboard/apikeys, and **give it a monthly credit limit**. It is
   the only thing that bounds what can be spent with that key.
3. Once the plugin is installed, type the key in `/plugin`: the installed ones, `toque`, "Configure options". Claude
   Code keeps it hidden. Never paste it in a conversation.
4. So that Claude Code asks you before each SMS, whatever its mode: in `/permissions`, add the rule
   `mcp__plugin_toque_toque__send_sms` to the ones that ask.

To write code with `/toque:integrate` you need none of this.

## What is sent, and where

- To `api.toque.cc`, with your API key: the text that you ask the price of, the phone and the text of the message that
  you send, or the ID of the one that you ask about. Nothing else of your conversation or your files.
- `/toque:integrate` reads the public reference of the API, `https://api.toque.cc/openapi.yaml`.
- toque.cc keeps the record of each message, with its phone, for 12 months from its last change. Its
  [privacy policy](https://toque.cc/privacidad) and its [terms](https://toque.cc/condiciones) are in Spanish.

## Keep in mind

- **Every SMS is real**, costs credits and cannot be taken back. Claude is told to ask you before each one, and that is
  an instruction, not a barrier. Claude Code starts in auto mode, where it may not ask you itself: the rule of step 4
  makes it ask. The monthly limit of the key is what bounds the rest.
- It sends one message at a time. For a campaign to many people, use https://toque.cc/dashboard/bulksms, or the
  [complete plugin](https://github.com/inorganic-software/toque-claude-plugin), which also works with your lists and the
  `toque` command. Both have the name `toque`: have only one of them installed.
- For an offer or a promotion, Spanish law asks for consent, and for a way to say no in each message. The plugin does
  not look at the list of who said no: see https://toque.cc/dashboard/opt-outs.

## Help

- A question about toque.cc, your account or your credits: info@toque.cc
- A problem with the plugin: https://github.com/inorganic-software/toque-claude-plugin/issues
- A problem of security, in private: https://github.com/inorganic-software/toque-claude-plugin/security/advisories/new
