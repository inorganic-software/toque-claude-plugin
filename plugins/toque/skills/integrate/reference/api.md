# The API in their code

The rules, for whatever language they have. The paths and the fields are in `openapi.yaml`.

## The request

- `Authorization: Bearer` and the key, from `TOQUE_API_KEY`. Without it, the program does not start.
- The phone has nine digits and begins with 6 or 7: take `+34` and the spaces off before it is stored. What is not a
  Spanish mobile is not stored as a message: somebody corrects the data.
- Leave `from` out: the messages leave from the number assigned to the service, and another one is refused.
- Wait 30 seconds or more for the answer. To stop waiting does not stop the send: it only leaves you without knowing.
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
| `answer` | The status and the `type` of the last answer, or the `messageId`, for whoever looks |

The states:

- `pending`: it has to go out, or it is not known how its request ended. It is the only state that the code asks for,
  a few times at most (6, for example), and for less than 24 hours (23, for example) from `first_try`.
- `sent`: it went out.
- `refused`: nothing went out, and the same message would be refused again. A person corrects it.
- `unconfirmed`: it may have gone out. The code never asks for it again.

**When the process dies half way**, the row says `pending` and has a `first_try`. The next turn makes the same request
with the same key, and toque answers how the first one ended, or sends it if it never arrived. When the time or the
tries are over it is `unconfirmed`, and its `answer` says why.

**When it is late**, a code or a reminder makes no sense any more. That hour is then the limit, in place of the 23. One
that was never asked for by then is `refused`, with `too late` as its answer, and one that was is `unconfirmed`.

**Somebody looks** at `refused`, `unconfirmed`, and what is `pending` for more than an hour. The code tells them where
they look already: their error tracker, an email, a page of their own. For one that is `unconfirmed`, they look for its
phone, its time and the SHA-256 of its text (`contentSha256`) in `GET /v1/toque/sms/single/history`, or in
https://toque.cc/dashboard/singlesms. If it is there as `sent` or `delivered`, it went out. If it is not there, or is
`failed` for a timeout, **that does not prove that it was not sent**: they decide, and what they send is a new row, with
a new key.

**First the commit, then the request.** An SMS that is sent inside a transaction that goes back was sent all the same,
and nothing says so.

**Without a database**, any file that outlives the process does the same work, such as one of SQLite. Without even that,
as in a function with no storage, make the key from the event, so that it is always the same one:
`uuid5(NAMESPACE_URL, "https://shop.example/order/1042/shipped")`. Tell them what is lost: an event that comes again
after 24 hours sends again, a message whose process dies is never sent if nobody calls again, and nobody can see which
ones were left in doubt.

## A single message

`POST /v1/toque/sms/single`. The `type` of an error is an address that ends in its code. **An answer with no `type` is
not the API's**: a proxy or a gateway gave it, and it says nothing of the message.

| What came back | What it means | State | The same request again, with the same key? |
|---|---|---|---|
| 200, `success: true` | It went out. `messageId` is its ID | `sent` | No |
| 200, `success: false` | An earlier request with this key failed, or nobody knows how it ended | `unconfirmed` | No |
| 400 | Nothing went out: the phone, the text or another field is wrong | `refused` | No. Once corrected, it is a new row |
| 401 | Nothing went out: the API key is wrong or revoked, and the rest would fail too. Stop, and tell somebody | `pending` | Yes, when the API key is right |
| 402 | This request sent nothing: the credits do not cover it, and what is in progress counts as spent | `pending` | Yes, later, as in an hour |
| 409 | `idempotency-key-in-progress`: the first request is still at work | `pending` | Yes, after `Retry-After`: it gets the first one's answer |
| 422 `message-refused` | Nothing went out: the operator does not take the number or the text | `refused` | No, nor with another key. Once corrected, it is a new row |
| 422 `idempotency-key-reused` | An error of the code: the key was used with another phone or text | `unconfirmed` | No, nor with another key |
| 429 | `too-many-sends`: this request sent nothing | `pending` | Yes, after `Retry-After` |
| 500 | `sms-send-failed`, or any other: it may have gone out | `unconfirmed` | No |
| 503 with a `type` | This request sent nothing: `operator-unavailable`, `credit-check-unavailable` or `idempotency-check-unavailable` | `pending` | Yes, after `Retry-After`, or a minute if it has none |
| 503 with no `type` | It is of a proxy: it may have gone out | `unconfirmed` | No |
| 504, or anything else | Any other answer, and any with no `type`: it may have gone out | `unconfirmed` | No |
| No answer: a timeout, a cut connection | It may have gone out | `pending` | Yes: the answer says how the first one ended |

- **"This request sent nothing" is of that request alone**: an earlier one of the same message may have sent it. That is
  why the key is always the same one.
- **Never a new key for a message whose end is not known**: with a new key it is another message.
- 24 hours after the first request toque forgets the key, and the same request would send again. Before that, stop.

To many people, it is not a loop of these: from 40 in progress they are refused. It is a campaign.

## A campaign

**It has no key against sending twice**, so what is below takes its place.

1. The code makes the list each time, with a CSV library: `phone` and the columns of the template, one row for each
   phone, without those who said no. A column `Name` is `{{.Name}}` in the template: a capital, and only letters. Up to
   204800 bytes it goes in the request.
2. `POST /v1/toque/sms/bulk/check`, with the same files. It sends and charges nothing, and can be repeated. **It answers
   200 to a campaign with errors too.** Go on only if `valid` is `true`, `creditsMissing` is 0 (if not, only the first
   ones of the list would get it) and `totalMessages` is not over a maximum that the person gave: a query with an error
   can bring every customer. Ask them which `warnings` stop it: a `duplicate_phone` gets the message twice. If it does
   not go on, there is no campaign, and somebody is told.
3. A row for the campaign, before the request: a unique `name`, as `reminders 2026-12-26`, its `state`, `first_try`,
   `totalMessages`, and the `href` when it comes. The second run of the same night finds it, and stops.
4. `POST /v1/toque/sms/bulk`, once.

| What came back | What it means | State | The same request again? |
|---|---|---|---|
| 202 | It was created, and goes on by itself. Keep its `href` | `created` | No |
| 400, 401, 404, 409, 413 | Nothing was created | `refused` | No: a person corrects it first |
| 408, 429 or 503, with a `type` | Nothing was created: it was slow to arrive, or another large one is going out | `pending` | Yes, after `Retry-After` or a minute, a few times. Then it is `refused` |
| 500 with a `type` | Nothing was created | `refused` | Not by the code. A person can start it again, but not with `credit-check-failed` |
| 504 `campaign-unconfirmed` | It may be running. `Location` says where, if it is | `unconfirmed` | **No.** First, look for it |
| No answer, or any other with no `type` | It may be running | `unconfirmed` | **No.** First, look for it |

A row that is `pending`, with a `first_try` of more than ten minutes ago, is of a process that died half way: it is
`unconfirmed` too. A later one may be of another machine, which is still at work: it is left alone.

**To look for it**, now and again after a minute, as it can take that long to show:

- With a `Location`, `GET /v1/toque/sms/bulk/{bulkId}`. A 200, or a 503 `status-unavailable`: it was created. A 404,
  still after that minute: it was not, and it can be created, once more. A 500: it is not known yet.
- With none, `GET /v1/toque/sms/bulk`: one of its time (`createdAt`, and five minutes before, as two clocks do not
  agree), that no other row has, with the same `totalMessages` or with none yet. If it is there, it is that one. If it
  is not, the code leaves it `unconfirmed`, and a person decides, with https://toque.cc/dashboard/bulksms too.

To look repeats nothing, so the code can do it by itself. One night with no campaign is better than two campaigns.

**To follow it**, `GET /v1/toque/sms/bulk/{bulkId}` each minute, until `status` is `completed`, `cancelled` or `failed`.
`completed` does not say that everybody got it: tell somebody of `failedCount`, `notSentCount` and `unconfirmedCount`.
The code does not send to those again. Before the end, nobody does: the campaign is still trying. To stop it,
`POST /v1/toque/sms/bulk/{bulkId}/cancel`, which can be repeated, or the dashboard.

**Over 204800 bytes**, the list is uploaded first: `POST /v1/toque/sms/bulk/uploads` answers an `uploadId` and an
`uploadUrl`. The file is `PUT` there with no `Authorization`, and that address is a secret, which no log has. Then the
check and the campaign take `user_data_upload_id` in place of `user_data_csv`. This check answers 202, and
`GET /v1/toque/sms/bulk/check/{checkId}` says how it ended. Keep the `uploadId` in the row before the campaign is
created: **an upload makes one campaign**, so after no answer or a 504 the same request, with the same template, can be
repeated, for 24 hours from the upload. If the answer to an upload is `large-campaigns-unavailable`, make files of up to
204800 bytes, each with the row of the headers and with its own row in the database. Create one when the one before has
ended.

## An example

A single message in Python, with no library: the four states, the key and the table. It is here to see the decisions,
not to be copied into a project that has another language, another database or a queue.

```python
import json
import os
import time
import uuid
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, urlopen

URL = os.environ.get("TOQUE_API_URL", "https://api.toque.cc") + "/v1/toque/sms/single"
HEADERS = {"Authorization": "Bearer " + os.environ["TOQUE_API_KEY"], "Content-Type": "application/json"}
TIMEOUT, WAIT, TRIES, LAST = 30, 60, 6, 23 * 3600  # seconds, but for the tries
TABLE = """CREATE TABLE IF NOT EXISTS sms (event TEXT PRIMARY KEY, key TEXT, phone TEXT, text TEXT,
    state TEXT DEFAULT 'pending', first_try REAL, next_try REAL DEFAULT 0, tries INTEGER DEFAULT 0, answer TEXT)"""


def add(db, event, phone, text):
    """Called in the transaction of the event. The same event again adds nothing."""
    db.execute("INSERT OR IGNORE INTO sms (event, key, phone, text) VALUES (?, ?, ?, ?)",
               (event, str(uuid.uuid4()), phone, text))


def send_pending(db):
    """Called each minute, by one timer or by several: one request for each message whose time has come."""
    now = time.time()
    for event, key, phone, text, first, tries, answer in db.execute(
            "SELECT event, key, phone, text, first_try, tries, answer FROM sms"
            " WHERE state = 'pending' AND next_try <= ?", (now,)).fetchall():
        state, wait = "unconfirmed", 0
        if tries < TRIES and now - (first or now) < LAST:
            db.execute("UPDATE sms SET first_try = COALESCE(first_try, ?), tries = tries + 1 WHERE event = ?",
                       (now, event))
            db.commit()  # it is on disk before the request
            state, answer, wait = ask(key, phone, text)
        db.execute("UPDATE sms SET state = ?, answer = ?, next_try = ? WHERE event = ? AND state = 'pending'",
                   (state, answer, now + wait, event))
        db.commit()
        if state == "pending" and answer.startswith("401"):
            raise RuntimeError("toque refuses the API key: nothing goes out until somebody changes it")


def ask(key, phone, text):
    """The state that an answer leaves, the answer for whoever looks, and the seconds until the next request."""
    request = Request(URL, json.dumps({"phoneNumber": phone, "message": text}).encode(),
                      {**HEADERS, "X-Idempotency-Key": key})
    try:
        try:
            response = urlopen(request, timeout=TIMEOUT)
        except HTTPError as error:
            response = error
        with response:
            status, after, body = response.status, response.headers["Retry-After"], response.read()
    except (HTTPException, OSError):
        return "pending", "no answer", WAIT
    try:
        body = json.loads(body)
        code = body.get("type", "").rsplit("/", 1)[-1]
    except (AttributeError, ValueError):
        body, code = {}, ""
    if status == 200 and body.get("success") is True:
        return "sent", body["messageId"], 0
    answer = f"{status} {code}"
    if code and status in (401, 402):
        return "pending", answer, 3600
    if code and status in (409, 429, 503):
        return "pending", answer, int(after or WAIT)
    if code and status == 400 or code == "message-refused":
        return "refused", answer, 0
    return "unconfirmed", answer, 0
```

## What sends twice by itself

Look for each of these in their project. It sends twice, and nobody wrote that it should:

| What there is | What it does | What to do |
|---|---|---|
| **A queue that runs a job again**: Sidekiq, 25 times if nobody says otherwise; Celery with `autoretry_for` or `acks_late`; BullMQ with `attempts`, or a job that it takes for stalled; Laravel with `tries`, or a `retry_after` shorter than the job; SQS, which can give a message twice | The job runs again, also when it had sent | The job gets the `event`, never makes the key, and does what the row says. With `sent`, `refused` or `unconfirmed` it ends well and does nothing. With `pending` it comes back at `next_try`, or a timer takes it. A campaign's job is not repeated by the queue |
| **An HTTP client that repeats**: `Retry` of `urllib3`, `axios-retry`, `go-retryablehttp`, a middleware of Guzzle, `retryOnConnectionFailure` of OkHttp, a `@retry` over the function, a proxy or a service mesh on the way out | It repeats what the table says not to | Turn it off for toque: the code follows the table. In Go, `net/http` itself repeats a POST that has an `X-Idempotency-Key` when its connection is cut: that is right for a message, and it is why a campaign must not have that header |
| **An event that comes twice**: a webhook, a double click, a page that is sent again | Two messages for one thing | The `event` is the thing, as `order 1042 shipped`, and not the ID of the request nor the time. What stops the second is the unique column, and not a look before the insert |
| **The same cron in two machines**, or a Job of Kubernetes, which starts again 6 times if nobody says otherwise | Two campaigns | The row with the unique name of that night, before the request. `backoffLimit: 0` in the Job |
| **A transaction that is repeated** or goes back | The request is made again, or nobody knows of it | The row inside, the request after the commit |

## The logs

A line has the `event`, the state, the status and the `type`, and the ID: the `messageId`, or the campaign's. **Not the
phone, the text, the key**, the `previews` of a check nor an `uploadUrl`. Look also at what writes by itself: the error
of an HTTP client often has the whole request in it, `Authorization` included, and an error tracker takes the variables
of the function. Write the status and the `type`, not the error.
