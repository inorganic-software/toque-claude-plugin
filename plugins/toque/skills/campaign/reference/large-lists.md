# A list of over 200 KB

For when `recipients.csv` has over 204800 bytes, or a check says that it has more recipients than a campaign may have.
`DIR` is the campaign's folder.

## First, the whole list

The check of step 5 uploads it to toque, which keeps it up to 24 hours. Tell the person before you run it. It can take
some minutes: give the command up to 10. When they only want to know the cost, add `--discard`: the list is deleted when
the check ends. Without it, there is no command that deletes it later.

What it can say:

- **`Upload ID`**: the list is there, and it is one campaign. Keep the ID. In step 7, `send-campaign.sh` takes it as
  `DIR --upload ID`, and the command that the check prints is not used. If only `message.txt` changes, check it with the
  same upload:

  ```sh
  toque sms check --no-preview --template DIR/message.txt --upload ID
  ```

  If the list changes, check it again with `--csv`, which uploads the new one.
- **Errors**: the list was discarded. Correct them and check again. There are 6 of these checks an hour, 10 uploads, and
  3 lists waiting to be sent.
- **`Large Campaigns Unavailable`**, or more recipients than a campaign may have, which are 20,000 if no other limit was
  agreed: in parts.

## In parts

`recipients.py split DIR`, called as in step 4, makes `DIR/part-1`, `DIR/part-2`... Each one has its list and a copy of
`message.txt`: if the list or the message changes, split again. The whole folder cannot be sent any more, only its
parts, and each part is a campaign with an ID of its own.

1. **Check all the parts before you send any**, each with its two files. Each check compares one part with the whole
   balance, so add up the credits of all of them yourself: the balance has to cover the sum.
2. The test SMS is one, for all of them.
3. **One summary, with the total, and one yes.** Say that Claude Code will ask again at each part.
4. Send `DIR/part-1`, then `DIR/part-2`, and so on, each in a command of its own.
5. **At the first part that does not end with 0, or that they do not confirm, stop.** Say which parts went out, with
   their IDs, which did not, and which one is not known. The others wait until that one is clear, and then need a check,
   a summary and a yes. If toque refuses a part because another campaign is going out, wait until that one ends.

To follow them, to stop them and for what they cost, all the IDs count.
