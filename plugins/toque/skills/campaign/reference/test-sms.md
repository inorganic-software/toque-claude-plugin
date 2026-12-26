# A test SMS

A campaign of one row, to the person's own phone. It is a real SMS, and it costs its parts. `DIR` is the campaign's
folder. The test has a folder of its own in it, so that it does not close the campaign:

```sh
mkdir DIR/test-1 && cp DIR/message.txt DIR/test-1/message.txt
```

1. Ask for the phone. It has to be theirs, or of somebody who is waiting for the test.
2. Write `DIR/test-1/recipients.csv`: the headers that `build` printed, `phone` first, and one row with that phone, nine
   digits with no prefix, and invented values.
3. Check it as in step 5, with the two files of `DIR/test-1`. Say what it costs, and that Claude Code will ask again,
   and wait for a yes.
4. Send it as in step 7: `send-campaign.sh DIR/test-1`. It ends in the same ways.
5. They read it on the phone: who it says that it is from, the values, the links. If it does not come in some minutes,
   `toque sms status --id ID`.

If the text changes, change `DIR/message.txt`, check it in step 5 again, and make a second test in `DIR/test-2`. If it
is right, go on with step 7: the balance is another one now.
