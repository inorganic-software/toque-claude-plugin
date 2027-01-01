# The API in their code

The rules, for whatever language they have. The paths and the fields are in `openapi.yaml`. What to read:

- **Always**: "The request", "What the code keeps", "What sends twice by itself", "The logs".
- One SMS for each event: also "A single message", and "An example".
- One request for many people: also "A campaign". Its end is for a list of over 200 KB.

## The request

- `Authorization: Bearer` and the key. Load the real key from an environment variable. Never write it out or ask for it in chat.
- The key: the program takes off the spaces and the line end that it
  has around, and does not start with an empty one, nor with one that a header cannot have. It says so **without showing
  it**: many HTTP clients write the whole value in the error of a header that they refuse, and it ends in the log.
- The phone has nine digits and begins with 6 or 7: take `+34` and the spaces off before it is stored. What is not a
  Spanish mobile is not stored as a message: somebody corrects the data.
- Leave `from` out: the messages leave from the number assigned to the service, and another one is refused.
- The `type` of an error is an address that ends in its code. **An answer with no `type` is not the API's**: a proxy or
  a gateway gave it, and it says nothing of what became of the request. A 413 is the exception: it can have none, and
  whoever gives it did not take the request.
- Wait 30 seconds or more for the answer. To stop waiting does not stop the send: it only leaves you without knowing.
- It follows no redirect: some clients take `Authorization` to the new address. A 3xx is one more answer.
- The HTTP client repeats nothing by itself: "What sends twice by itself", below.

## What the code keeps

A row for each message, in their database. It is written in the transaction of what causes it, and before any request.

| Column | What it is |
|---|---|
| `event` | What makes it this message and no other: `order 1042 shipped`. Unique in the database, so that the event that comes twice finds its row |
| `key` | A new UUID, made with the row: the `X-Idempotency-Key` of every request of this message. No phone or other personal data in it |
| `phone`, `text` | As they are sent. After the first request they do not change |
| `state` | One of the four below |
| `first_try` | When the first request was made, written before it. toque forgets a key 24 hours after that |
| `tries`, `next_try` | How many requests, and when the next one may be made |
| `unanswered` | How many requests have no answer that says that they sent nothing: one more before each request, one less after such an answer. With 0, nothing went out |
| `answer` | The status and the `type` of the last answer, or the `messageId`, for whoever looks |

The states:

- `pending`: it has to go out, or it is not known how its request ended. It is the only state that the code asks for:
  a few times (6, for example), each one a longer time after the one before, and for less than 24 hours (23, for
  example) from `first_try`.
- `sent`: it went out.
- `refused`: nothing went out, and the code does not ask again. A person corrects what `answer` says.
- `unconfirmed`: it may have gone out, and the code never asks for it again.

**When the process dies half way**, the row says `pending` and has a `first_try`. The next turn makes the same request
with the same key, and toque answers how the first one ended, or sends it if it never arrived.

**When the time or the tries are over**, it ends. It is `refused` if `unanswered` is 0, and `unconfirmed` if not. For a
message that makes no sense after an hour, such as a code or a reminder, that hour is the time, in place of the 23.

**Somebody looks** at `refused`, `unconfirmed`, and what is `pending` for more than an hour. The code tells them where
they look already: their error tracker, an email, a page of their own. For one that is `unconfirmed`, they look for its
phone, its time and the SHA-256 of its text (`contentSha256`) in `GET /v1/toque/sms/single/history`, or in
https://toque.cc/dashboard/singlesms. If it is there as `sent` or `delivered`, it went out. If it is not there, or is
`failed` for a timeout, **that does not prove that it was not sent**, and they decide.

**It is said once, and it is not lost.** What was said goes in a table of its own, unique by what it is of (the `event`,
or the `name` and the `due`) and by what is said (`refused`, `still pending`, `no row`...). Who can write that row
tells, and who cannot says nothing. It is written in a transaction that ends when it was told: one that fails is said in
the next turn, as here twice is better than never. All that is told in one turn goes in one email, with its list.

**What a person sends again** is a new row, with a new key and an `event` of its own, such as
`order 1042 shipped, again 1`. Only what a person does writes one of those. With the same `event` nothing would be
written: the code that adds a row says when it added none.

**First the commit, then the request.** An SMS that is sent inside a transaction that goes back was sent all the same,
and nothing says so.

**Without a database**, any file that outlives the process does the same work, such as one of SQLite. Without even that,
as in a function with no storage, make the key from the event, so that it is always the same one:
`uuid5(NAMESPACE_URL, "https://shop.example/order/1042/shipped")`. Tell them what is lost: an event that comes again
after 24 hours sends again, a message whose process dies is never sent if nobody calls again, and nobody can see which
ones were left in doubt.

## A single message

`POST /v1/toque/sms/single`.

| What came back | What it means | State | The same request again, with the same key? |
|---|---|---|---|
| 200, `success: true` | It went out. `messageId` is its ID | `sent` | No |
| 200, `success: false` | An earlier request with this key failed, or nobody knows how it ended | `unconfirmed` | No |
| 400 | Nothing went out: the phone, the text or another field is wrong | `refused` | No. Once corrected, it is a new row |
| 401 | This request sent nothing: the API key is wrong or revoked, and the rest would fail too. Stop, and tell somebody | `pending` | Yes, when the API key is right. It does not count in `tries` |
| 402 | This request sent nothing: the credits do not cover it, and what is in progress counts as spent | `pending` | Yes, each hour, as long as the key lasts. It does not count in `tries` |
| 403 with a `type` | This request sent nothing. `api-key-limit-reached`: the message does not fit in the credits that its API key has left this month, until the 1st (UTC) or until somebody raises its limit on the page of keys. `account-suspended`: they write to info@toque.cc. Tell somebody at the first one | `pending` | Yes, each hour, as long as the key lasts. It does not count in `tries` |
| 409 | `idempotency-key-in-progress`: the first request is still at work | `pending` | Yes, after `Retry-After`: it gets the first one's answer |
| 413, with a `type` or with none | Nothing went out: the request is over 16 KB, far more than a message can take | `refused` | No. Once corrected, it is a new row |
| 422 `message-refused` | Nothing went out: the operator does not take the number or the text | `refused` | No, nor with another key. Once corrected, it is a new row |
| 422 `idempotency-key-reused` | An error of the code: the key was used with another phone or text | `unconfirmed` | No, nor with another key |
| 429 | `too-many-sends`: this request sent nothing | `pending` | Yes, after `Retry-After` |
| 500 | `sms-send-failed`, or any other: it may have gone out | `unconfirmed` | No |
| 503 with a `type` | This request sent nothing: `operator-unavailable`, `credit-check-unavailable` or `idempotency-check-unavailable` | `pending` | Yes, after `Retry-After`, or a minute if it has none |
| 503 with no `type` | It is of a proxy: it may have gone out | `unconfirmed` | No |
| 504, or anything else | Any other answer, a redirect, and any with no `type`: it may have gone out | `unconfirmed` | No |
| No answer: a timeout, a cut connection | It may have gone out | `pending` | Yes: the answer says how the first one ended |

- **"This request sent nothing" is of that request alone**: an earlier one of the same message may have sent it. That is
  why the key is always the same one.
- **Never a new key for a message whose end is not known**: with a new key it is another message.
- 24 hours after the first request toque forgets the key, and the same request would send again. Before that, stop.

An answer that has something odd, such as a `Retry-After` that is not a number, is one more case of the table: it does
not stop the messages behind it.

To many people, it is not a loop of these: from 40 in progress they are refused. It is a campaign.

## A campaign

**It has no key against sending twice**, so its row takes that place. **The code never creates it again after a 504 or
after no answer**: it looks for it, and if it is not there a person decides. It has a cost, and you tell them: a
campaign of the night that a 504 stopped waits until somebody comes. It is cheaper than two. Only one from an upload is
asked for again, at the end, as it cannot be two.

| State | What it means |
|---|---|
| `pending` | Nothing is out. It can go from `next_try` on |
| `sending` | One process has it, and its request may be out |
| `created` | It was created, at its `href` |
| `refused` | Nothing was created, and the code does not try again |
| `unconfirmed` | Nobody knows, and the code does not ask again |

The cron of the night, and then a timer each minute as the one of the messages, do this:

1. **The row is written first**, `pending`, with a unique `name` such as `reminders 2026-12-26`, and its time, `due`. If
   it is there, nothing is written, and its state says what comes next. **Only the cron writes it**: a timer that did
   would write the one of tomorrow at midnight, and it would go out then. The cron can run again, and has to when the
   database was down: the row stops the second one. A row that is still `pending` when it makes no sense any more, as
   the one of last night, is `refused`.
2. The code makes the list, with a CSV library: `phone` and the columns of the template, one row for each phone, without
   those who said no. A column `Name` is `{{.Name}}` in the template: a capital, and only letters. Up to 204800 bytes it
   goes in the request.
3. `POST /v1/toque/sms/bulk/check`, with the same files. It sends and charges nothing, and can be repeated. **It answers
   200 to a campaign with errors too.** It goes on only if `valid` is `true`, `creditsMissing` is 0 (if not, only the
   first ones of the list would get it) and `totalMessages` is not over a maximum that the person gave: a query with an
   error can bring every customer. Ask them which `warnings` stop it: a `duplicate_phone` gets the message twice. If it
   does not go on, it is `refused`. With no answer, a 408, a 429 or a 5xx, the check is made again in a minute. With any
   other, as the 401 of a key that was revoked, the campaign is `refused` at once.
4. **One process takes the row**, with the first of these. **Who changes no row stops**: another one has it. So does
   who gets an error.

   ```sql
   UPDATE campaigns SET state = 'sending', asked_at = :now, next_try = :now + 600, tries = tries + 1,
     messages = :messages, upload_id = :upload, href = NULL
     WHERE name = :name AND state = 'pending' AND next_try <= :now;
   -- What a person does to send it, once they have looked:
   UPDATE campaigns SET state = 'pending', due = :now, next_try = :now, tries = 0, upload_id = NULL
     WHERE name = :name AND state = 'unconfirmed';
   ```

   The new `due` is what makes it another try: it is not too late for it, and if it fails too, that is said again.

5. After the commit, `POST /v1/toque/sms/bulk`, once, on a new connection, and with a limit of time well under those 600
   seconds. What came back goes in its `answer`, for whoever looks, and changes the row only if it is still `sending`,
   but for a 202, which is always written:

| What came back | What it means | State | The same request again? |
|---|---|---|---|
| 202 | It was created, and goes on by itself. Keep its `href` | `created` | No |
| 400, 401, 404, 409, 413, or a 403 with no `Location` | Nothing was created. That 403 is `api-key-limited`, an API key that may not start campaigns, `api-key-limit-reached` or `account-suspended` | `refused` | No: a person corrects it first |
| 408, 429 or 503, with a `type` | Nothing was created: it was slow to arrive, or another large one is going out | `pending` | Yes, from step 2, when `Retry-After` says, or in a minute. After a few times, it is `refused` |
| 500 with a `type` | Nothing was created | `refused` | No. A person can start it again, but not with `credit-check-failed` |
| 504 `campaign-unconfirmed`, or a 403 with a `Location` | It may be running, at its `Location`, which goes in `href`. With the 403 it was created, and the account was suspended meanwhile | `sending` | No: in a minute, it is looked for |
| No answer, or any other with no `type` | It may be running | `sending` | No: in a minute, it is looked for |

A person who has corrected one that was `refused` puts it back in `pending` in the same way.

**Somebody is told** of each one that is `refused` or `unconfirmed`, with its `answer`; of one that was only found in
the list, with its `href`; of one that an hour after its `due` is still `pending` or `sending`; and of a night that an
hour after its time has no row. The timer says it, from what it reads in the table and by the rule of the messages, so
that it is said also when the process that changed the row died after that. Without this, nobody knows that it did not
go out. Of one that is still `pending` or `sending`, say also that the code goes on: nobody sends it in another way
meanwhile.

**To look for it.** The timer takes each row in `sending` whose `next_try` has come: that minute after the request, or
the 600 seconds of a process that died. It creates nothing, and a row in `sending` never goes back to `pending` by
itself. With an `href`, `GET /v1/toque/sms/bulk/{bulkId}`. With none, `GET /v1/toque/sms/bulk`, where it can be the one
that no other row has, with a `createdAt` from five minutes before `asked_at` on, as two clocks do not agree, and with
the same `totalMessages` or with none yet.

| What the look finds | State |
|---|---|
| Its `href`: 200, or a 503 `status-unavailable` | `created` |
| Its `href`: 404 | `unconfirmed` |
| No `href`, and one in the list that can be this one | `created`, with that `href`, and `found in the list` in its `answer`. Another system of the same account can have made that one, and then this one did not go out: so somebody is told |
| No `href`, and none in the list | `unconfirmed` |
| Any other answer, or none | `sending`: nothing is known yet, and it looks again in a minute |

Whoever gets an `unconfirmed` looks in https://toque.cc/dashboard/bulksms before they send it: what is not there now can
have been late to show.

**To follow it**, `GET /v1/toque/sms/bulk/{bulkId}` each minute, until `status` is `completed`, `cancelled` or `failed`.
`completed` does not say that everybody got it: tell somebody of `failedCount`, `notSentCount` and `unconfirmedCount`.
The code does not send to those again. Before the end, nobody does: the campaign is still trying. To stop it,
`POST /v1/toque/sms/bulk/{bulkId}/cancel`, which can be repeated, or the dashboard.

**Over 204800 bytes**, the list is uploaded first: `POST /v1/toque/sms/bulk/uploads` answers an `uploadId` and an
`uploadUrl`. The file is `PUT` there with no `Authorization`, and that address is a secret, which no log has. Then the
check and the campaign take `user_data_upload_id` in place of `user_data_csv`. This check answers 202, and
`GET /v1/toque/sms/bulk/check/{checkId}` says how it ended. What the upload answers is read as what the check answers:
it is made again in a minute, or the campaign is `refused`. The `uploadId` goes in the row as soon as the file is there,
and a check that has to be made again takes the same one: an account can have only 3 files that wait for a campaign.

**An upload makes one campaign**, however many times it is asked for. So a row in `sending` with an `upload_id` is not
looked for: the timer makes the same request, with the same upload and the same template, until it has a 202. It never
makes another upload, as what a repeat answers is only of the repeat: "nothing was created" can come after a request
that did create it. This table takes the place of the one above:

| With an upload, what came back | The first request | One that repeats it |
|---|---|---|
| 202 | `created` | `created` |
| 408, 429, 503, 504, a 403 with a `Location`, no answer, or any with no `type` | `sending`: the same request again, when `Retry-After` says or in a minute | `sending`: the same |
| Any other | `refused` | `unconfirmed`, and never `refused`: an earlier one may have created it |

It stops 23 hours after `asked_at`, as toque forgets an upload in 24, or when the campaign makes no sense any more, if
that comes before. Then it is looked for, as the others.

**In parts**, if the answer to an upload is `large-campaigns-unavailable`: files of up to 204800 bytes, each with the
row of the headers. **The parts are fixed, and written in one transaction, before the first one is created**: each has
its row (`reminders 2026-12-26, part 1 of 3`) with its own list, which is not made again. With another query in the
middle, or half of the parts, somebody would be in two of them or in none. One is created when the one before has ended.

## An example

A single message in Python, with no library: the row, the four states and the table. It is here to see the decisions,
not to be copied into a project that has another language, another database or a queue.

```python
import json
import os
import re
import time
import uuid
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

URL = os.environ.get("TOQUE_API_URL", "https://api.toque.cc") + "/v1/toque/sms/single"
KEY = "YOUR_API_KEY"
if not re.fullmatch("[!-~]+", KEY):
    raise SystemExit("The API key is empty, or has something that a key does not have")
HEADERS = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}
TIMEOUT, MINUTE, HOUR, TRIES = 30, 60, 3600, 6
TABLE = """CREATE TABLE IF NOT EXISTS sms (event TEXT PRIMARY KEY, key TEXT, phone TEXT, text TEXT,
    state TEXT DEFAULT 'pending', first_try REAL, next_try REAL DEFAULT 0, tries INTEGER DEFAULT 0,
    unanswered INTEGER DEFAULT 0, answer TEXT)"""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def add(db, event, phone, text):
    """Called in the transaction of the event. False if the event had its row already, and nothing was added."""
    return db.execute("INSERT OR IGNORE INTO sms (event, key, phone, text) VALUES (?, ?, ?, ?)",
                      (event, str(uuid.uuid4()), phone, text)).rowcount == 1


def send_pending(db):
    """Called each minute, by one timer or by several: one request for each message whose time has come."""
    now = time.time()
    for event, key, phone, text, first, tries in db.execute(
            "SELECT event, key, phone, text, first_try, tries FROM sms"
            " WHERE state = 'pending' AND next_try <= ?", (now,)).fetchall():
        if tries >= TRIES or now - (first or now) >= 23 * HOUR:
            db.execute("UPDATE sms SET state = CASE unanswered WHEN 0 THEN 'refused' ELSE 'unconfirmed' END"
                       " WHERE event = ? AND state = 'pending'", (event,))
            db.commit()
            continue
        db.execute("UPDATE sms SET first_try = COALESCE(first_try, ?), tries = tries + 1,"
                   " unanswered = unanswered + 1 WHERE event = ?", (now, event))
        db.commit()  # it is on disk before the request
        state, answer, wait = ask(key, phone, text)
        nothing = state == "pending" and answer != "no answer"  # this request, for sure, sent nothing
        free = nothing and answer[:3] in ("401", "402", "403")  # and it is no fault of the message
        db.execute("UPDATE sms SET state = ?, answer = ?, next_try = ?, tries = tries - ?, unanswered = unanswered - ?"
                   " WHERE event = ? AND state = 'pending'",
                   (state, answer, now + max(wait, MINUTE * 2 ** tries), free, nothing, event))
        db.commit()
        if nothing and answer.startswith("401"):
            raise RuntimeError("toque refuses the API key: nothing goes out until somebody changes it")


def ask(key, phone, text):
    """The state that an answer leaves, the answer for whoever looks, and the seconds that it asks to wait."""
    request = Request(URL, json.dumps({"phoneNumber": phone, "message": text}).encode(),
                      {**HEADERS, "X-Idempotency-Key": key})
    try:
        try:
            response = build_opener(NoRedirect).open(request, timeout=TIMEOUT)
        except HTTPError as error:
            response = error
        with response:
            status, after, body = response.status, response.headers["Retry-After"] or "", response.read()
    except (HTTPException, OSError):
        return "pending", "no answer", 0
    try:
        body = json.loads(body)
        code = body.get("type", "").rsplit("/", 1)[-1]
    except (AttributeError, ValueError):
        body, code = {}, ""
    if status == 200 and body.get("success") is True:
        return "sent", str(body.get("messageId")), 0
    answer = f"{status} {code}"
    if code and status in (401, 402, 403):
        return "pending", answer, HOUR
    if code and status in (409, 429, 503):
        return "pending", answer, min(int(after), HOUR) if after.isdecimal() else 0
    if code and status == 400 or status == 413 or code == "message-refused":
        return "refused", answer, 0
    return "unconfirmed", answer, 0
```

Load the real key from an environment variable. Never write it out or ask for it in chat.

## What sends twice by itself

Look for each of these in their project. It sends twice, and nobody wrote that it should:

| What there is | What it does | What to do |
|---|---|---|
| **A queue that runs a job again**: Sidekiq, 25 times if nobody says otherwise; Celery with `autoretry_for` or `acks_late`; BullMQ with `attempts`, or a job that it takes for stalled; Laravel with `tries`, or a `retry_after` shorter than the job; SQS, which can give a message twice | The job runs again, also when it had sent | The job gets the `event`, never makes the key, and does what the row says. With `sent`, `refused` or `unconfirmed` it ends well and does nothing. With `pending` it comes back at `next_try`, or a timer takes it. The job of a campaign is a turn of its timer, so it can be repeated too |
| **An HTTP client that repeats, because somebody asked it to**: `Retry` of `urllib3`, `axios-retry`, `go-retryablehttp`, a middleware of Guzzle, a `@retry` over the function, a proxy or a service mesh on the way out | It repeats what the table says not to | Turn it off for toque: the code follows the table |
| **One that repeats and nobody asked**, when the connection is cut: see below | Two POST for one call. A message has its key. A campaign has nothing | The campaign goes on a new connection, with the options of below, and with the test |
| **An event that comes twice**: a webhook, a double click, a page that is sent again | Two messages for one thing | The `event` is the thing, as `order 1042 shipped`, and not the ID of the request nor the time. What stops the second is the unique column, and not a look before the insert |
| **The same cron in two machines**, or a Job of Kubernetes, which starts again 6 times if nobody says otherwise | Two campaigns | The row with the unique name of that night, before the request. With it, let the job start again: it is what writes the row when the database was down |
| **A transaction that is repeated** or goes back | The request is made again, or nobody knows of it | The row inside, the request after the commit |

**A POST that the client repeats by itself.** The server takes it, closes with no answer, and the client sends it again:

- PHP, and whatever is made on curl (libcurl) in any language: on a connection that was used before, which is what "the
  check, then the campaign" does with one handle. `CURLOPT_FRESH_CONNECT` for the campaign.
- Java, `HttpURLConnection`: on a new connection too. `-Dsun.net.http.retryPost=false`, or `java.net.http.HttpClient`,
  which sends one.
- Go, `net/http`: if the request has an `X-Idempotency-Key`. A campaign never has that header.
- OkHttp: `retryOnConnectionFailure(false)`.

**In any language, a test says it**: a server of the test that answers one request and leaves the connection open, then
takes the request and closes with no answer, and counts. With the same client, it has to count one.

## The logs

A line has the `event`, the state, the status and the `type`, and the ID: the `messageId`, or the campaign's. **Not the
phone, the text, the key**, the `previews` of a check nor an `uploadUrl`. Look also at what writes by itself: the error
of an HTTP client often has the whole request in it, `Authorization` included, and an error tracker takes the variables
of the function. Write the status and the `type`, not the error.
