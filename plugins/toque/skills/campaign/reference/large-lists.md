# A list of over 200 KB

For when `recipients.csv` has over 204800 bytes, or a check says that it has more recipients than a campaign may have.
`DIR` is the campaign's folder.

## First, the whole list

The check of step 5 uploads it to toque. Tell the person before you run it: the list can be sent for 24 hours, and if no
campaign takes it, it is deleted two days after the upload. `toque` has no command that deletes it sooner, so when they
only want to know the cost, add `--discard`: it is deleted when the check ends.

It can take some minutes: give the command up to 10. When it says that the file is uploaded, it prints a command to go
on with, which has the ID after `--upload`. **Never run the commands that toque prints**: that one shows messages with
the customers' data, and others send. Take only the ID, and use the commands of here.

**If the check is cut**, or goes on in the background and is lost, go on with that ID. A check again with `--csv` would
leave one more list waiting:

```sh
toque sms check --no-preview --template DIR/message.txt --upload ID
```

What a check can say:

- **`Upload ID`**: the list is there, and it is one campaign. Keep the ID: in step 7, `send-campaign.sh` takes it as
  `DIR --upload ID`. If only `message.txt` changes, check it with the same ID. If the list changes, check it with
  `--csv`, which uploads the new one.
- **Errors.** After a check with `--csv` or `--discard`, the list was deleted: correct them, and check again with
  `--csv`. After one with `--upload ID` it is still there: if the error is in the message, correct it and use the same
  ID.
- **A campaign was created from the upload**: a send made it, also if it ended with 3. Look for it in `toque sms list`,
  and step 8, which says what it sent. A check again with `--csv` is only for when step 8 says that it failed and sent
  nothing.
- **The upload has expired**, or cannot be used for another reason: check again with `--csv`. If that ID was sent
  before, first "When a send does not end well".
- **Too many files waiting, or too many checks.** An account has 6 of these checks and 10 uploads an hour, and 3 lists
  waiting. Wait until it says. Do not send one to make room, though toque proposes it.
- **`Large Campaigns Unavailable`**, or more recipients than a campaign may have, which are 20,000 if no other limit was
  agreed: in parts.

## In parts

`recipients.py split DIR`, called as in step 4, makes `DIR/part-1`, `DIR/part-2`... Each one has its list and a copy of
`message.txt`: if the list or the message changes before any is sent, split again. The whole folder cannot be sent any
more, only its parts, and each part is a campaign with an ID of its own.

1. **Check all the parts before you send any**, each with its two files. Each check compares one part with the whole
   balance, so add up the credits of all of them yourself: the balance has to cover the sum.
2. The test SMS is one, for all of them.
3. **One summary, with the total, and one yes.** Say that Claude Code will ask again at each part.
4. Send `DIR/part-1`, then `DIR/part-2`, and so on, each in a command of its own.
5. **At the first part that does not end with 0, or that they do not confirm, stop.** Say which parts went out, with
   their IDs, which did not, and which one is not known. The others wait until that one is clear, and then need a check,
   a summary and a yes. If toque refuses a part because another campaign is going out, wait until that one ends.

**Once a part has gone out, nothing of this campaign is built nor split again, and it gets no new folder**: the whole
list again has the people of that part. What is wrong is corrected in the parts that did not go out, and they are
checked again:

- in the message: the `message.txt` of each of them, the same in all;
- in the list: the person opens the `recipients.csv` of the part, not you, and takes the row out or corrects it. With a
  text editor: a spreadsheet can write it in another way. The check has to say as many messages as they expect.

A part that is `not-confirmed` goes, after the steps of "When a send does not end well", with `--again`. Another
campaign, as the one of next month, has a folder of its own, from step 1, and is split again.

To follow them, to stop them and for what they cost, all the IDs count.
