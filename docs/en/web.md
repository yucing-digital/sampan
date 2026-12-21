# `sampan web`: the local web page (0.40, read-only)

`sampan web` starts a page on this machine that shows what the sampan screen shows: the sessions with their light and
context, one session's details, the dispatches, and the settings with the doctor's results. **It changes nothing.** There
is no button that sends, stops, restarts or cancels; every request but `GET` is answered 405 (the one `POST` trades the
token for a key).

## Start it

```
sampan web [--port N] [--as OWNER] [--copy]
```

- It is a person's command: stdin and stdout must be a terminal, and an agent's shell call is refused (`person.PERSON`).
- It listens on `127.0.0.1` only; the address cannot be changed. The port is any free one unless `--port` says.
- It prints one address, `http://127.0.0.1:<port>/#t=<token>`. **The address works once.** The first visit trades the token
  for a key that the page keeps in the browser tab (`sessionStorage`) and sends in a header. A second visit with any token
  ends the service: every key is dropped, the terminal says so, and you start `sampan web` again.
- `--as OWNER` says who you are: only that owner's sessions get a screen snapshot. **When the configuration has any idea of owners** (`[limits.owners]`, `[tree] owner`, or an owner in `tree.json`, or a `tree.json` that cannot be read), `--as` is required and must be one of the known owners, otherwise `sampan web` does not start. A session with no owner is nobody's, and an empty `--as` matches nothing (it fails closed). Only a machine with no idea of owners at all treats every session as yours. With `[tree] mode = "single"` the `[tree] owner` becomes the owner of **every** session, so in that mode every session is that owner's.
- `--copy` puts the address on the clipboard with `pbcopy` (stdin); `sampan web` never opens a browser, so the token does
  not appear in a process's arguments.
- A key unused for 30 minutes ends the service (the token cannot be used again either); start the page again. "登出" forgets the key in the tab.
- It does not run `migrate` and does not remove the upgrade notice (both write). If the data is not upgraded yet, the page
  shows a warning: run any other `sampan` command first.

## What is on it

| Page | Shows |
|---|---|
| Overview | every session: light, state, context against its limit (and where the limit comes from), owner, wake, and whether its sampan process is older than the installed one |
| Session | the same plus tree place, unread dispatches, its recent dispatches, and the last screen |
| Dispatches | all dispatches (text cut at 200 characters in the list, in full on one dispatch) |
| Settings and diagnostics | versions (installed, latest from the cache, the version this page was started with), profiles, old sampan processes, and the doctor's checks (read without the network) |

The page polls every 4 seconds; the server answers all tabs from one reading for 3 seconds.

### The last screen

It can hold secrets, so it is **hidden until you press the button**, and **never given for another owner's session** (the
server refuses, not only the page). "Another owner" is decided by the session's owner (`tree.json`, `[tree] owner`,
`[limits.owners]`) against `--as`.

### Old sampan processes

A running `sampan mcp serve` of another version than the installed one (from 0.45 by the start version in its heartbeat;
without such a heartbeat, one that started before the installed package was written) is shown as differing from the installed
version: type `/mcp` in that session, pick sampan, Reconnect. A session with no
`sampan mcp serve` under its pane is "no sampan process"; when `ps` or tmux cannot be read, or the install time is unknown,
it is "cannot tell". When a session has several `sampan mcp serve` processes, the latest start counts (a stale one next to a newer one does not make it stale). The processes are found in the process table; the heartbeat only says which version one started with.
An old `sampan send` or sampan screen in the same pane does not make the session old.

## What it reads, and what it never writes

Reads only: the registry, `folders.json`, `tree.json`, `wake.json`, `ctx.json`, `seen.json`, `dispatches.db`, the update
cache, the process table and tmux (`list-*`, `show-*`, `display-message`, `capture-pane`). It does not call
`dispatch.transaction`, `lights.mark_seen`, `migrate.ensure`, `machine.load_or_create` or `resources.snapshot` (they
write), and it runs every command through a runner with a list of reads (`webview.is_read`: `ps`, `sysctl -n`, `vm_stat`, read-only `tmux` sub-commands checked for every `;` segment, `launchctl print`, `git config --list`, …); anything else is refused. The diagnostics page can make the keychain ask to unlock (it looks up the login items' attributes, never the secret). It does not run `claude auth status` (it can refresh the login over the network) and says so. `dispatch.load` opens the
database read-write (there is no read-only mode in `store.py`) but does not write; SQLite may create the `-wal` and `-shm`
files beside it.

## What this does not protect

A guard against accidents, not a boundary.

- An agent with a shell can run `tmux new-window 'sampan web'`, read the address from that pane and use the page: the
  process then has no agent above it. Reading the page is all it gets in this version (nothing writes), but it reads every
  session's state and its own owner's screens.
- The address stays in the terminal's scrollback and in the browser history until it is used; same-account processes can read
  the pane. The token works once, so a used address is dead.
- Any other system account on this machine can reach `127.0.0.1`, and anyone with ssh can forward the port. The token is the
  only guard. `Host` must be a loopback name (any port, for ssh tunnels).
- Anyone who can make your browser open the address a second time (another site can navigate a tab to it) ends the service by that second redemption. It only interrupts: nothing is leaked, you start `sampan web` again.
- A browser extension can read the page. An agent that drives your logged-in browser tab gets what you get.
- `--as` is what you say you are; the server cannot tell who is in front of the browser.
- A `sampan web` left running keeps the rules of the version that started it; the settings page shows both versions.

Every response carries `Content-Security-Policy` (`script-src 'self'`, `frame-ancestors 'none'`), `X-Frame-Options`,
`nosniff`, `no-store` and `no-referrer`; all text goes into the page with `textContent`; there is no cookie.

## Development: checking the page in real Chrome

`python3 scripts/web_smoke.py [output-dir]` starts a private server on a temporary config and state (fake sessions and dispatches), then
one throw-away headless Chrome per scenario (its own profile directory and `127.0.0.1` debugging port, deleted afterwards) and takes a screenshot
of every page: the overview, a session (with "show the last screen"), the dispatch list, one dispatch, an unknown session, settings and diagnostics,
the token used a second time, and a wrong token. A page that shows an error banner, a console error or an exception fails the run. It needs Chrome
and node 22 or newer (`CHROME=<path>` names the browser) and is skipped without them; it is not part of the unit tests. `tests/test_webapp_render.py`
runs the same pages in node against a fake DOM and does not need Chrome.
