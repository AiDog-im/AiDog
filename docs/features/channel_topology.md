# Channel topology check (car AA-1, 0.5.157)

**The problem this ends:** a row can read `enabled · configured` and still be
unable to work — not "we have not tried yet", but *cannot*. A Discord bot with
an empty `channel_ids` polls zero channels; a webhook pointed at
`http://` on a remote host sends every message in cleartext; an SMTP port that
disagrees with its TLS mode cannot complete a handshake; a pasted WhatsApp
display number is a `404` on every send; a signal URL pointing at another
machine contradicts the route's own documentation (a **local** daemon).

None of those need a network call, a credential, or a message. They are
decidable from this machine's own settings — and before this car, every one of
them was invisible: the row showed a green setting and the console showed
nothing.

So there is a fourth question, next to inbound health (*can we still hear?*),
the delivery record (*were we ever heard?*) and the credential check (*does the
key open the door?*):

> **Do the settings contradict themselves?**

## Where it lives

| Piece | File |
|---|---|
| the check | `Channel.topology() -> list[dict]` — one override per route; the base answers `[]` |
| the vocabulary | `TOPOLOGY_CLASSES` (module constant) |
| the view | `topology_map(settings, repo)` → `GET /api/channels` row field `topology` |
| the sentence | `web/static/app.js` `paintTopologyNotes()` + `#chanList [data-chan-topology]` |

```json
[{"class": "plaintext", "key": "channels.signal.url"},
 {"class": "daemon_remote", "key": "channels.signal.url"}]
```

A **list**, because one route can carry two independent findings on one value
(a signal URL can be cleartext *and* not local). Two fields per finding: the
class word and the settings **key**. Never a value, never a hostname, never
provider text — `topology_map()` re-checks the closed set, so a future caller
cannot smuggle a word in.

| class | means | routes |
|---|---|---|
| `no_ids` | enabled + configured, but the id list is empty — nothing will ever be polled | discord, slack, feishu |
| `plaintext` | the URL is `http` to a non-loopback host — message text crosses the network in clear | webhook, dingtalk, signal |
| `port_mismatch` | the port and the TLS mode cannot both be right | email (smtp: 25/587/2525 with ssl on, 465 with ssl off; imap: 143 under `IMAP4_SSL`) |
| `bad_phone_id` | `phone_number_id` is not all-ASCII-digits — every API path is a 404 | whatsapp |
| `daemon_remote` | the URL's host is not this machine — this route documents a **local** daemon | signal |

## Why loopback is not "plaintext"

`http://127.0.0.1:8899` is not cleartext *on the wire* — it never leaves the
machine. Reporting it would be a false positive that teaches operators to
ignore the line. So `plaintext` requires a non-empty host that is not
`localhost` / `127.0.0.0/8` / `::1`. `0.0.0.0` is a **bind** address, not a
destination, and is treated as remote — because a request to it is not local.

A scheme-less URL (`hooks.example.com/x`) is read as `http`, which is what
every HTTP client would do with it. Letting the missing scheme hide the
cleartext would be the same hole with extra steps.

## Why `daemon_remote` is a warning, not a defect

The other four classes are contradictions: the configuration cannot produce
the outcome it claims. `daemon_remote` is different — a signal-cli REST daemon
*can* be proxied from another box; it is just not what this route documents,
and it changes who can read the traffic. The console paints it `in-warn`
(amber) instead of `in-bad` (red), and any `in-bad` finding on the same route
wins.

## Why `no_ids` moved off the status note

The feishu route already had this fact, as `inbound_note` — a string that
rendered inside the status chip's `note`. Car AA-1 gave the fact a **line of
its own** (visible without hovering, and on every route that shares the
failure), so the `inbound` property stays but feishu's override is gone: one
fact, one place.

## Shape-hide

- The server omits `topology` entirely when the list is empty — the console
  never renders `topology: ` with nothing after it, and never `null`.
- The frontend hides the element unless the row carries a non-empty list, so
  "no finding" and "not computed" look the same on screen: nothing.
- A route that is **disabled** claims nothing, and a route that is **not
  configured** already says why in `note` — neither produces a topology
  finding, because "it cannot work" is not news when you have not turned it
  on. (An empty WhatsApp id is therefore *not* `bad_phone_id`: the row already
  says the setting is missing.)
- A load failure yields `{}`: honest absence beats a fabricated row.

## Honest limits

- **This is not a connectivity test.** Everything here is static. A green row
  with no findings means "the settings do not contradict themselves", not "the
  route works" — that is the credential check (X-2) and the delivery record
  (X-1), and a real send is still the only perfect proof.
- **No provider-side validation.** Discord will happily accept a
  syntactically fine channel id that names a channel the bot cannot post in;
  only a real send finds that.
- **The port/email table encodes one client's behaviour** (Python's `smtplib`
  + `IMAP4_SSL`). A route that later grows opportunistic TLS on 587 would
  make parts of it stale — the class would then be wrong in a *conservative*
  direction (reporting a mismatch that exists for our client).
- **`bad_phone_id` demands ASCII digits.** A Unicode-digit id is rejected even
  though Python's `re` would match `\d` for it — the API path is what matters,
  and that is ASCII.

## Gates

- core **+42** (`test_channel_topology`): every class on every route, the
  loopback and `https` negatives, a scheme-less URL read as `http`, `0.0.0.0`
  as a remote destination, both SMTP mismatch directions plus the IMAP
  plaintext port and a matching pair, the WhatsApp id shapes (including the
  empty id staying silent), signal's two findings on one URL *and* its
  loopback silence, `topology_map()` covering exactly the routes with findings,
  the closed set re-asserted, one broken route never hiding another's finding,
  a smuggled class and an empty key filtered out, an unreadable document
  yielding `{}`, no credential value or hostname in the payload, and **zero
  transport calls** while computing the map.
- console smoke **+5**: the field is a non-empty list of closed-set findings
  or absent (never `null`, never `[]`), a remote signal daemon reported twice
  over with its settings key, no URL/hostname in the line, the documented
  local daemon silent, and a disabled route silent.
- console UI **+12**: two findings joined with ` · ` naming their key, severity
  following the worst class, `daemon_remote` alone as a warning, an unknown
  class printed as itself plus its key (no invented sentence, no stray braces),
  an empty list rendering nothing, an absent field rendering nothing, no
  URL/hostname, the note being its own element (a row can carry both the
  credential note and this one), the zh sentence translated and substituting
  its placeholders, and a 390px phone with no horizontal scroll.
