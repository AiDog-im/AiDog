# The house — Home Assistant (cars HOME-1 and HOME-3)

Status: shipped in car HOME-1 (0.5.181) as a reader, and car HOME-3 (0.5.181)
as the one door that can switch a light. Modules `mycore/home.py` (read only)
and `mycore/homeact.py` (the door); contract `web/server.py` (`GET /api/home`,
`GET /api/home/plans`, `POST /api/home/plans/<id>`, `settings.home.*`, the
`HA_TOKEN` slot); tools `home` (reads) and `home_action` (asks); console card
`#homeCard` (Services group, ADVANCED tier). Companion pages:
[screen_reading.md](screen_reading.md) (the other read that reaches outside the
folder), [approval_broker.md](approval_broker.md) (why acting passes a gate),
[capabilities.md](capabilities.md) (the capability snapshot).

The dog can now answer "is the front door locked?" — and it cannot lock it.
That asymmetry is the whole feature, and it survives the car that added the
switch: what the dog gained is the ability to ASK for a light, not to press
it.

## 1. Why read-only, and why `GET /api/states` only

The obvious version of this feature is a tool with two halves: read the house,
then switch the lights. The second half is why the first half is worth nothing
unaided: a language model that can call `light.turn_on` at 03:00 because a
sentence was ambiguous is not a smart home, it is an unattended switch.

So this car ships **one HTTP call**:

```
GET <base_url>/api/states
Authorization: Bearer <HA_TOKEN>
```

Home Assistant's state list is the read that answers the most questions with
the fewest promises: it is one request, it returns everything the house knows,
and it needs no per-entity configuration. Nothing else is registered — no
service call, no `POST`, no `/api/services` path, no request body anywhere in
the module. The core lane pins that against the module's **syntax tree**: it
walks every call node and refuses a `post`/`put`/`patch`/`delete`, refuses a
`data=` keyword, and refuses the string `api/services` in the source at all.

A later car may add write verbs, but it will have to put them somewhere else and
say so in a test — which is the point of writing it down as an assertion instead
of a comment. Car HOME-3 did exactly that: `mycore/homeact.py` is the door, this
file is untouched, and both gates run — `home.py` still has no write verb and
`homeact.py` is the only module in the tree that spells a service path.

## 2. What one look returns

Five fields per entity, and a count of the house rather than of the page:

| field | bound | note |
|---|---|---|
| `entity_id` | 120 chars | the stable name (`light.kitchen`) |
| `name` | 80 chars | `friendly_name`, falling back to the entity id |
| `state` | 40 chars | `on`, `21.5`, `locked` |
| `unit` | 24 chars | `°C`, `%` — empty when the hub names none |
| `changed` | 40 chars | `last_changed`, cut on the wire's own `T` |

**Attributes are never shown.** This is not modesty: a Home Assistant attribute
can carry an `entity_picture` such as `/api/camera_proxy/camera.front?token=…`,
so the attribute bag is a place where a token hides inside a "harmless" field.
The parser reads `attributes` for exactly two keys — `friendly_name` and
`unit_of_measurement` — and the lane plants a sentinel in an attribute, then
refuses it from the JSON model, on every leg (ok, unconfigured, unknown).

The bound is `max_entities` (default **60**, ceiling **200**). A house with 300
entities returns its first 60 and says so:

```
Read 60 of 300 entities. The rest are not hidden — they do not fit on one page.
```

Truncating the LIST while still counting the WHOLE house is the difference
between "your house has 60 things" (a lie) and "here are 60 of 300" (a fact).

## 3. The six states, and no seventh

`read_states()` never raises and never returns half a model. Every outcome is
one of six words, and each has a sentence:

| state | when | what a person is told |
|---|---|---|
| `off` | `settings.home.enabled` is false | nothing is read, and the product does not depend on it |
| `unconfigured` | address or slot missing | **which** part is missing, by name |
| `unauth` | 401 / 403 | `HA_TOKEN` is wrong or was revoked, and how to make a new one |
| `unreachable` | transport failure | the exception **class** only, plus what to check |
| `unknown` | a non-200, or a body that is not a state list | the code (`HTTP 500`), never a guess |
| `ok` | a list arrived | `Read N of M entities.` |

The reason string is deliberately narrow: an exception class (`URLError`) or an
HTTP status (`HTTP 401`) — never an exception message, because a message can
carry the address, the port, or part of a header. A `403` is the same answer as
a `401`, since from a person's side they are the same problem.

`unconfigured` names BOTH missing parts when both are missing, and only the slot
when the address is already there. A person who typed the address should not be
told to type it again.

## 4. The token is a slot, not a setting

`HA_TOKEN` lives in `secrets.env` like every other credential: presence only,
never a setting value, never in a settings backup, never printed. The module
reads it through the same `env → store` seam as the rest of the product, and the
core lane walks every state with a sentinel token and refuses that sentinel from
the JSON:

- it appears in exactly one place — the `Authorization` header — and in no other
  header;
- it is in no model on any leg, including the failure legs.

One token feeds two readers: this card, and the SENSE board's `home` source
(`sniff.srcTokenPh`). That is why the slot is filed under **Connections** rather
than on the card: a credential that appears on two surfaces should be entered
once.

## 5. The console is a reader

`GET /api/home` (tokenless, like every read) returns the read model; there is
**no write route** — `POST /api/home` is a 404, and the frontend lane asserts
the page never tries. Writing the settings block is the ordinary
`POST /api/settings` with a `home` key, validated by the module's own grammar:

- an address must be `http://…` or `https://…`, with a host, **no userinfo**
  (`http://user:pw@host` is refused — a password in a URL is a password in a
  settings file), and no query string;
- a trailing slash is removed, an interior path is kept (`https://ha.local/ha`);
- an empty address is legal and means "not set yet";
- `max_entities` must be a whole number in `1…200` (a bool is not a number).

## 6. The card

`#homeCard` sits in the settings grid immediately before the Bot card, in the
Services group and behind ADVANCED. It shows:

- the switch (ships **off**, with the sentence that says what off means);
- the address box (placeholder `http://homeassistant.local:8123`);
- `READ AGAIN` — one explicit re-read, because a card that polls a house every
  ten seconds is a card that keeps a stranger's LAN busy while nobody looks;
- the state line, in red when it is a refusal;
- one row per entity (name, entity id, state + unit, `changed …`);
- one drift row when the SENSE board is configured against a DIFFERENT house.

Two behaviours worth naming:

**Unsaved is not armed.** Moving the switch paints `Not saved yet — press Save,
then READ AGAIN` and does not claim a read happened. The product's rule is that
a control which changes nothing must say nothing changed.

**A save keeps the bound it cannot show.** The card saves `max_entities`
from memory rather than omitting it: a partial patch would let a save made on
the address field silently re-clamp a bound the person set another day.

## 6.1 The dog can read it too (car HOME-2)

The card is for a person. The `home` tool is for the dog: "how is the house?"
answered in one call instead of a screenshot round trip.

| Thing | Value |
|---|---|
| Gate | `settings home.enabled` — the SAME switch as the card, ships off |
| Credential | the SAME `HA_TOKEN` slot |
| Request | the SAME one `GET /api/states`; the tool adds no second path |
| Rows printed | `limit`, default 20, clamped to the stored `max_entities` |
| Filter | `match`, case-insensitive, on entity id and display name |

Four behaviours, each a refusal rather than a guess:

**Off is the module's answer, not the tool's.** `home.tool_report()` raises
`HomeOff` before any socket opens, and the tool renders it as
`ERROR: the house is off — reading it is the owner's decision: turn on 'let the
dog read my home's state' in Settings → Home, then save. Nothing was read.` A
skill, a subagent or a future surface inherits the refusal by importing the
module; there is no second door to forget to lock.

**A filter that matches nothing is a sentence.** `no entity matches 'garage' —
57 entities were read, none by that name` is a different fact from an empty
house, and the answer says which one it is.

**A cut list says it was cut.** `only 20 rows are printed — ask again with a
larger limit or a narrower match`, next to the page's own `20 of 57`.

**The bound is the person's.** `limit=999` cannot read past `max_entities`:
the number a person saved is the ceiling, not a suggestion.

## 6.2 The dog may ASK, and only you may press (car HOME-3)

"Turn the kitchen light on" is the sentence this product could not answer. The
bad answer is a tool that calls `light.turn_on` — a model that switches a light
because a sentence was ambiguous is an unattended switch with a chat window.
The answer this car ships is the one the product already uses for money
(`mycore/exchanges.py`) and for settings (`mycore/agentplan.py`): a plan, an
owner's decision, and an executor that only the console can call.

```
model:  POST nothing ──────────────► prepare()   files a request, 180 s
                                                (state/home/plans.json)
console: the card paints the request
human:  presses DO IT ─────────────► decide(approve)   records consent
console: same gesture, same request ► execute()          reads, calls, reports
```

**The whitelist is closed and small**: three domains × three services.

| Allowed | Never |
|---|---|
| `light` · `switch` · `fan` | `lock`, `cover`, `climate`, `script`, `scene` |
| `turn_on` · `turn_off` · `toggle` | `unlock`, `set_temperature`, `open_cover`, anything else |

A lock is not a light: the day this door can open the front door is a decision
with its own car, not a row in a dictionary. The refusal names the list this
door really has — `this door only touches light, switch, fan — 'lock' is not one
of them` — because an honest "not that" beats a 400 from a hub nobody can read.

**One request body, one key**: `{"entity_id": "…"}`, and the value came out of
the module's own parser (`domain.object_id`, lowercased, `[a-z0-9_]` only, at
most 120 characters). No attribute, no brightness, no colour, no free-form
service name, no JSON from a model.

**Execution is fail-closed, in this order** (each step can stop the whole
thing):

1. the plan exists and is `approved` — not pending, not already done;
2. it has not outlived its 180 s window;
3. the settings still allow it, and the machine still has an address and a
   token;
4. **read the entity now** and record `from_state` on the plan — what the house
   was doing when it changed; a 404 here is `stale` (the thing you approved is
   gone, and nothing is sent);
5. `POST <base>/api/services/<domain>/<service>` with that one key;
6. read it back and report `to_state`. A failed read-back does not undo the
   call: the hub already accepted it, and the sentence says which half is
   unknown.

The plan row is re-validated at step 1 like any other stored record: a
hand-edited `plans.json` is not a credential.

**One approval is one use.** Answering closes the plan (`done` / `failed` /
`expired` / `stale` / `rejected` / `withdrawn`) — an approved plan left sitting
in the store is an action somebody else could fire later. A retry is a new
request. At most four requests wait at once; asking twice for the same thing is
one request, and the model can withdraw its own ask but never answer it.

**The eight words, and no ninth.** A person reads one word and each word has
its own sentence in both packs (`home.act.*`):

| Word | Means |
|---|---|
| `ok` | the hub accepted the call; `from` and `to` are recorded |
| `off` | the house is switched off in Settings — nothing was sent |
| `unconfigured` | no address, or no `HA_TOKEN` — nothing was sent |
| `unauth` | the hub refused the token (401/403) — nothing was sent |
| `unreachable` | this machine could not reach the hub (the exception CLASS is named, never the URL, never the token) |
| `refused` | something said no — this door's gate, or the hub (the sentence says which); the action did not happen |
| `expired` | the request outlived its window; the house was not touched |
| `stale` | the entity is gone; nothing was sent |

**The model has no approval path.** The `home_action` tool's whole verb set is
`request | status | withdraw`; there is no approve verb, no execute verb, and no
shell command that approves (`python3 -m mycore.homeact` is read-only on
purpose). `decide()` and `execute()` are reachable only from the console route
behind the Bearer `WEB_TOKEN` — a model holds no token, so it holds no button.
The core lane pins the tool's schema to exactly those three verbs.

**The console never sends anything itself.** The page paints the queue from
`GET /api/home/plans` (tokenless read) and answers with
`POST /api/home/plans/<id>` (`{"action": "approve" | "reject"}`); the server
understands both verbs, does the work on approve, and answers the plan's own
result model. Nothing in `app.js` builds a service path — the action is the
server's. That is also why `POST /api/home` still 404s: there is no bare write
route to reach for.

**The card names the entity the way the hub named it.** The friendly name comes
from the list the card already painted; the plan itself carries only the entity
id it was validated from, so a model cannot type a label a person will read.
An empty queue is a sentence (`Nothing is waiting — the dog has not asked to
switch anything.`) rather than a blank, and both buttons go inert while the
request is in flight.

## 7. Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **5985/5985** ·
  `python3 tests/web_console_p3.py` → **1293/1293** ·
  `python3 tests/frontend_touch4.py` → **1374/1374** · locale packs **3373**
  keys per pack.
- **Car HOME-3 lanes**: core `homeact:` (**54** legs — the closed whitelist
  walked pair by pair, the plan store's window and cap, the model's two verbs
  and its missing approve verb, the fail-closed order from unapproved through
  expired/off/unconfigured/unauth/unreachable/stale/refused to a happy path of
  exactly three calls, one approval as one use, the sentinel token refused from
  every model, and the source gates above) · smoke **+12** (`GET
  /api/home/plans` tokenless with its own limits and no address/token, 401
  without the Bearer, 404/400/409 by name, an approve against an off house
  answering `off` with "Nothing was sent" and closing `failed`, a reject
  closing the ask, and `POST /api/home/plans` not a route) · frontend
  **HD-1…HD-8** (the empty queue sentence, the row naming the hub's own entity
  name, both buttons in the reader's words, NO and DO IT each posting exactly
  one decision with the token and no service call, the server's word painted in
  red, zero page errors).

The lanes: core `home:` (47 legs — the settings grammar, the address grammar,
the bound, off dialling nothing, unconfigured naming both missing parts, one GET
with the token in one header, the five fields and the name fallback, the
attribute sentinel and the token refused from every model, the honest count on a
truncated page, a total parser, 401/403 as one answer, an exception class rather
than a message, `HTTP 500` as its own word, a login page read as "not a state
list", the six-word vocabulary, `x of y` in the CLI, the SENSE drift hint, and
the source scan proving there is no write verb, no request body, no service
path and one `attributes` read; and the eleven HOME-2 legs — the catalog entry
and its READ-ONLY sentence, the exact `limit`/`match` schema, off refusing with
no request, the refusal naming Settings rather than an error code, one GET and
one row per entity, no token or attribute in the answer, `match` on id and
name, the no-match sentence, the ceiling and the fallback, and the same refusal
through the registry); smoke +10 (the tokenless read model, off by
default with no rows, the settings block, an accepted address normalised, a
login-in-URL refused, an unknown field and a bound each refused by name, a live
read against a dead port answering a STATE instead of a 500, the house back off,
and `POST /api/home` not a route); frontend HB-1…HB-19 (the card in a real
browser, en and zh: placement before the Bot card, the off sentence with zero
rows, `not saved yet`, READ AGAIN writing nothing, one save carrying the
remembered bound, `x of y`, one row per entity, the same-house drift row, the
truncated sentence, the unreachable/refused/unconfigured/unknown faces in red
with the right noun in each, a bad address refused before any request, and zero
page errors).

## 8. Not in this car
- **Any write verb outside this door**: no script, no scene, no lock/unlock, no
  thermostat, no cover, no free-form service name, no attributes in a call, no
  second endpoint. Widening the whitelist is a ruling, not a setting, and the
  core lane refuses anything else by name.
- **A write the model can carry out alone**: the tool asks, the person presses.
  There is no `approve` verb in the schema and no CLI that decides.
- **Attributes**: entities, not their attribute bags.
- **Polling or a watcher**: a read happens when a person presses READ AGAIN or a
  turn asks. No 10-second timer, no event subscription, no history query.
- **Cloud**: nothing leaves the LAN. The base URL is used as typed; there is no
  relay and no account.
- **Multiple houses**: one address. A second house is a second install, or a
  later car with its own block.
