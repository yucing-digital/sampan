# Architecture

sampan manages "one tmux session = one Claude Code or Codex agent". It remembers which conversation each session runs
so it can put it back after the agent exits or the machine reboots. Python 3.11+, standard library only.

## Layers

Checked against the imports: interfaces import actions, actions import detection and the registry, and actions may import
each other (`session_run` uses `save`, `adopt` uses `restore`). Detection is not fully below the registry: `observe.py` and
`status.py` also read `registry.py`, and `observe.py` reads the hook files through `hook.py`, but only to read.
What does not happen: nothing in detection, the registry or the leaf modules imports an action that changes things
(`save`, `restore`, `session_run`, `adopt`, `init`) or an interface (`cli`, `ui`, `doctor`).

1. **Detection** (read-only; turns the outside world into plain data)
   - `resources.py` (the machine's memory, swap, load: one sampler `snapshot`, one `classify` that decides the red memory light; `resources.json` keeps the previous reading), `tmux.py` (panes), `procs.py` (process tree, environments), `observe.py` (one consistent snapshot of both),
     `claude_state.py` / `codex_state.py` (which conversation a process is in; context use; last activity), `codex_subagent.py` (which Codex threads are review subagents and who their parent is; the heal `sampan save` applies),
     `other_agents.py` (0.47: is this process Antigravity CLI, Gemini CLI or Copilot CLI; for `lookup_caller` and the session count only),
     `screens.py` (every Claude / Codex screen marker and prompt parser lives here and only here),
     `status.py` (the `State` enum and `StatusRow` shown to the user).
2. **Registry** (the only durable state)
   - `registry.py` reads and writes `registry.json`; `dispatch.py` stores dispatch records (the `messages` table of `dispatches.db`, its own lock `dispatches.lock`, `outbox/`) on top of `store.py` (opens the sqlite database, the schema, ids); `deliveries.py` (deliveries and reply parts), `doorbell.py` (the one-line doorbell, rings), `inbox.py` (what `inbox_take` and `reply` do) and `heartbeat.py` (which `sampan mcp serve` serves which conversation) keep the rest of the message store; `migrate_017.py` moves `dispatches.json` in and back out; `folders.py` keeps the session folders (`folders.json`, the registry lock; display only, pure tree edits); `tree.py` keeps `tree.json` (owner and parent of each session by registry `id`, its lock `tree.lock`, backups, the effective owner; display only in 0.36); `config.py` reads `config.toml` (`[tree]` and `[notify.<owner>]` included); `fsutil.py` does atomic writes;
     `clock.py` stores times in UTC and formats them in local time.
3. **Actions** (change things, always on explicit command)
   - `save.py`, `restore.py`, `session_run.py` (new / stop / move / rename), `restart.py` (plan and run a restart: stop the idle ones, reattach in the background), `adopt.py`, `launch.py`, `prompts.py`
     (answering startup prompts through a `Relay`), `deliver.py` (paste a dispatch, or a group of them, into an empty Claude prompt, or `codex queue`), `limits.py` (the session limit: `count`, the pure `decide`, reservations under `limits.lock`, `check` / `Gate` that every way of starting an agent calls, candidates, `report` for status / doctor / MCP), `send_restore.py` (pure judging of `send --restore`: the phases a stopped target goes through before its message is delivered, the places held at once, the failure reasons; send.py claims a phase inside the dispatches lock and does the launch and the Remote Control reset after it is released), `send.py` (who the caller is: `lookup_caller`, process tree → tmux pane → registry row; submit a dispatch, advance it queued → sent → done / failed inside the dispatch lock — written as sent before any key, so at most once — read the reply, notify the caller of the result; `sampan send` / `sampan dispatches [show|cancel|resend|search|inbox]`), `plugins.py` (read-only status and `sync` for scripts), `pins.py` (0.48: where a marketplace should be, from `[pins]`, `known_marketplaces.json` and `settings.json`; `kept_ref` is the one place that decides what a missing `[pins]` line means), `pin_move.py` (moves a marketplace to a ref and undoes a failed move), `plugin_content.py` (an installed plugin's files against the clone; which plugins a pin does not hold), `upstream.py` (read-only git questions for `sync --dry-run` and tags), `plugin_view.py` / `marketplace_view.py` (what the plugin screen shows: rows, cards, save previews; pure), `plugin_apply.py` (runs the `claude plugin` commands of a save, backs up and edits the config, restarts the sessions of chosen profiles), `config_edit.py` (byte-preserving edits of `config.toml`), `actionlog.py` (appends action messages to `actions.log`), `treecmd.py` (`sampan tree show|parent|owner|root`: the checks, the person-only guard, the parent `new_session` records), `notify.py` (the `[notify.<owner>]` command run without a shell and `sampan notify test|list`, `notify.json`), `ctxcheck.py` (how big a session's conversation is, for `restore_problem`), `ctxguard.py` (0.39: the size check before a send, `judge`, the upstream of a send over its limit and telling it), `ctxstore.py` (`ctx.json`: a person's per-session limit and label, `ctx.lock`), `ctxcmd.py` (`sampan ctx role|limit|show`), `envstore.py` (0.43: `env/<registry id>.json`, the environment a person gave one session, only `GH_CONFIG_DIR`; `value_problem` checks a value on the disk, `launch_env` reads and checks a record again at every launch and raises `EnvProblem`, `problem` / `problems` ask without raising; the launch paths ask before they stop or create anything, `steps.launch_cmd` raises as the last guard; its lock `env.lock` is a leaf lock) and `envcmd.py` (`sampan env set|unset|show`), `catalog.py` (0.44: `services.json`, the service directory: which session offers what; its lock `services.lock`, a leaf lock; reads `tree.json` to refuse a session with others under it; nothing in it starts, stops or approves anything, and it is not `service.py`, the unit of `connect install`) and `catalogcmd.py` (`sampan service add|list|show|remove`), `roles.py` (0.42: the role source folder, the checks of a role file, the approved copies `roles/<sha>.md`, `definitions.json`, the guide line; `send.py` puts it in front of a message and writes `role_sid` after the send, outside the dispatches lock) and `definitionscmd.py` (`sampan definitions list|show|approve`), `ctxalerts.py` (`ctx-alerts.json`: what the upstream is told, a leaf lock `ctx-alerts.lock`: nothing else is taken, run or logged inside it), `folder_cmd.py` (`sampan folder …`, and keeping `folders.json` in step with rename / forget), `profile_ops.py` (profile list / rename / disable / enable / forget / add and the `[codex]` conversion; edits `config.toml` and the registry), `statusline_setup.py` (wraps / unwraps the `statusLine` command in a profile's `settings.json`), `hook.py`, `launchd.py`, `init.py`, `update.py`.
4. **Interfaces**
   - `cli.py` (argparse and dispatch, exit codes), `ui/` (curses screen), `doctor.py` (diagnostics).
   - `mcp_reload.py` (0.46, off by default: `[mcp] reload`) lets an idle `mcp serve` replace itself with the new code by `exec` (`LineReader`: stdin with a buffer of our own; `Reload`: when, the check of the new version in a child (`sampan mcp reload-check`, hidden), the handover in `SAMPAN_MCP_HANDOVER`; the swap is only done by the main loop, between two requests, holding `Server.round_lock`);
   - `mcp_server.py` is `sampan mcp serve`: newline-delimited JSON-RPC over stdio (stdout carries only protocol messages), the tools (list_services, send, send_batch, new_session, dispatch_result, cancel_dispatch, resend, folder_move, list_sessions, and `inbox_take` / `reply` for the receiving end) on top of `send.py` and `session_run.cmd_new`, approval through the agent's own permission prompt (`[mcp] confirm`: `requiresUserInteraction` for Claude Code, `approval_mode = "prompt"` in Codex's `config.toml` via `codex_approval.py`; fail closed for other clients), who the caller is (`identify_caller`: `send.lookup_caller`, never the terminal), a background thread advancing the caller's dispatches, and the heartbeat it writes for senders; every child gets stdin from `/dev/null`.
   - `usage.py` is the quota reader plus the `sampan statusline` command that Claude Code runs on every refresh (light imports only): it stores the status-line JSON's rate limits and reads Codex's from the newest rollout; the ui shows them as account lines.
   - `ui/resource_bar.py` is the line at the right end of the list's separator (`gauge`, pure) and the `ResourceWatcher` thread that reads the machine for it.
   - `ui/` is split into `text`, `state`, `cards`, `render`, `tree` (the session rows and folders as one list; pure), `screen` (the thin curses adapter),
     `actions` (the main loop and question flows), `folder_actions` (the folder keys' question flows), `dirpick`, and `plugin_state` / `plugin_actions` (the plugin
     screen's state machines, its question flows including the restart offer, and its `--plain` flow), and `profile_actions` (the accounts screen and the account lines on the main list), and `dispatch_watch` (the background thread that advances dispatches while the screen is open, the summary line and the `D` list's cells and cursor).

All external programs (`tmux`, `ps`, `lsof`, `claude`, `launchctl`, `git`, `uv`) go through one injected `run(args)`
callable (`runner.py`). That is what makes the suite fast and safe: tests pass a `FakeRunner`.

The hub (`hub/`, the `sampan hub` side on a hub host): `core.py` (machines, envelopes, who is calling), `people.py` (people, the usage notice), `schema.py` (database version 2, the migration only `hub serve` runs, the version 1 revoke), `auth.py` (token to `Principal`), `server.py` (HTTP). On the client, `login.py` signs a person in (configure, device flow, notice, refresh tokens, logout) and gives the connector its transport. Everything both ends must compute the same way (origin, bound key, commit, machine code, notice rules) is in `hubproto.py`.

## Invariants

- One agent per tmux session. A session with more than one agent is not saved, restored, stopped or moved.
- Resume never starts a new conversation in place of the recorded one. If it cannot be found, the session is skipped.
- sampan presses no key the user did not choose. The exceptions are `sampan move` pressing "trust" when the prompt's
  path is exactly the destination, and delivering a dispatch the user sent (`sampan send` from a terminal) or approved through the agent's own
  permission prompt (the MCP tools), together with its completion notice, and the one-line doorbell for a dispatch already approved — and only into an empty prompt. A dispatch sent with restore (the user's own flag, or the MCP parameter approved through the agent's permission prompt) may also start its stopped target's agent with the launch line of `restore` and run the Remote Control reset after it (never a trust prompt answer, never more than 2 targets at once, never a retired one). With `profile` it first changes the registry row to that profile and moves the transcript (`session_run.rehome_stopped`, the part of `switch` for a stopped session), only for a stopped, active Claude session. A prompt that cannot be read gets no keys.
- A `sampan mcp serve` swaps itself to new code (0.46) only on its main thread, between two requests, with no tool call, no watcher round, no unread input and no live message of its session, only for Claude Code and only to a newer version whose `reload-check` passed; a failure before the exec leaves it running, and the new process takes a handover only if it names its own pid.
- A command under an agent is never a person's: `lookup_caller` knows Claude, Codex and, by name only, Antigravity CLI, Gemini CLI and Copilot CLI (`other_agents.py`, which also says why the Antigravity desktop app's terminal counts as a person). `ASKING_CLIENTS` takes a client only when it was seen to ask at every call; `antigravity-client` was seen not to.
- A launch line never carries a credential. It is typed into a pane, so it is on the screen, in the shell's history and in `ps`. `launch.shell_command` refuses any variable but the folder ones in `LINE_ENV` (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `GH_CONFIG_DIR`); the login of a new kind of agent belongs in a folder too.
- `save` (and so the schedule) never restores, starts, moves or stops anything.
- The registry never deletes a row by itself; only `sampan forget` or `X` in the ui (which asks first) removes one.
  A session whose tmux is gone becomes "stopped", not removed. If tmux itself cannot be read, the state is "unknown",
  never "stopped".
- Every write is atomic, and the previous registry is copied to `history/` first when a session really changed (not just `seen_at`, `pid`, `server`). Everything written under the
  state dir is private (files `600`, directories `700`, whatever the umask; best-effort where chmod is refused), and the
  launchd job runs with `Umask` `077` so its logs there are private too.
- No telemetry; the only network use is the version-tag check and what the user asks for: `U` / `sampan update`, and in the plugin screen `r`, `u`, `U` and a confirmed save (opening the screen reads only local files).

## Registry versions

From 0.45 a row key or header key of `registry.json` that sampan does not know is kept (`Row.extra` for a row) and written
back, so a newer version can add a field without breaking the processes of 0.45 or later that are still running (0.44 and older still refuse it). Such an older sampan
keeps the value but neither maintains it (after a `/clear` or a switch it can be stale) nor obeys it. So:

- A field that only describes or remembers something may be added without raising `VERSION`, if a stale value is harmless.
- **A field that restricts** (forbids, locks, never stop, never start) **must raise `VERSION`**, so that an older sampan
  refuses the file instead of ignoring the restriction. The same for a change of what an existing field means.
- 0.44 and older refuse a file with a row key they do not know (nothing is overwritten); a header key they do not know
  they ignore, and drop on their next write.

From 0.47 a row whose `agent` is a name sampan does not know is not a `Row`: `load_rows` leaves it out, so no action can reach it, `load_foreign` gives it to what only shows or must not take its id for a leftover, and `write_rows` writes it back as it was. `VERSION` stays 3: 0.47 writes nothing new, and an unknown agent is not a restriction that an older sampan could break, since 0.47 and later cannot act on such a row at all and 0.46 and older refuse the whole file. So the first version that *writes* a new agent must come after 0.47 is everywhere, or every older process that is still running loses the registry. A profile in `config.toml` with an unknown `agent` is kept aside the same way (`Config.foreign_profiles`).

## Data files

| Path | Content |
|---|---|
| `~/.config/sampan/config.toml` (`SAMPAN_CONFIG`) | profiles, marketplaces, plugin lists, `[restore]`, `[ui]`, `[mcp]`, `[codex]` (profiles carry `agent` and `disabled`) |
| `~/.local/state/sampan/` (`SAMPAN_STATE_DIR`) | state directory |
| `registry.json` | sessions: tmux name, agent, profile, conversation id, cwd, state, last seen (UTC) |
| `folders.json` | session folders: folder paths with their collapsed state, and which folder each session is in (display only) |
| `definitions.json` (`definitions.lock`), `roles/<sha256>.md` | 0.42: the approved version of each role (full sha256 and time), and a read-only copy of every approved version, named by its own hash; the registry rows carry `role`, `role_sha`, `role_sid` (left out of the file while empty) |
| `env/<registry id>.json` (`env.lock`) | 0.43: the environment a person gave one session (only `GH_CONFIG_DIR`), one file per session, checked again at every launch; the registry is not changed and an older version does not read the folder (a session with an env starts with the default gh login after a downgrade) |
| `services.json` (`services.lock`) | 0.44: the service directory: name → what it provides, the registry id of the session, its conversation id when added, the credential's name and scope (never a value), `wake`; no approval field (`[mcp] confirm` decides) |
| `tree.json` (`tree.lock`, `history/tree-*.json`) | owner and parent of each session by registry `id` (0.36; display only; older versions never read it) |
| `notify.json` (`notify.lock`) | when `sampan notify test` last passed for each owner, with a hash of the command's argv |
| `dispatches.db` (`dispatches.lock`) | dispatch records in sqlite: who sent what to which session, state queued / sent / done / failed / cancelled (finer `status`), the deliveries, reply parts, doorbells and heartbeats; a finished dispatch older than `[dispatches] keep_days` (90) loses its bodies, its row stays; no row cap |
| `dispatches.json` | a stub `{"version": 3, "dispatches": [], "moved_to": "dispatches.db"}` since 0.17 (it makes 0.16 and older refuse to touch the dispatches); `migrate-0.17.json` (journal), `backup-0.17-*`, `migrate-0.17.reverted` (the downgrade mark) are the migration's files |
| `outbox/<id>.txt` | the exact text of a dispatch, handed to tmux through a buffer file |
| `history/registry-*.json` | previous registries (newest 20 by modification time) |
| `save.log` | one line per `sampan save` run; `sampan doctor` reads it |
| `actions.log` (`.1`, `.lock`) | messages of the plugin, marketplace, restart, restore, adopt, new, stop, move, forget, switch, folder and profile actions that ran, plus dispatches, with time and action; credentials masked (`actionlog.py`) |
| `usage/<profile>.json` | latest Claude 5h / weekly quota written by `sampan statusline` (Codex is read from its own rollout files, never copied here) |
| `resources.json` (`resources.lock`) | the last two memory readings (for the swap write-out rate), the last time "high and being written out" held, the boot time; written at most every 30 s |
| `limits-reservations.json` (`limits.lock`) | places of agents that are starting and not yet in `ps`: name, writer's pid and start time, expiry (about 2 minutes); only the file and a read-only look at the dispatches are touched under the lock |
| `heal-skip.json` | Codex rows whose parent conversation `sampan save` could not find (name, conversation, time): left alone for an hour so the same lookups and warning do not repeat every 5 minutes |
| `hooks/<pid>.json` | written by the optional SessionStart hook |
| `update-check.json` | cached newest version tag and the source it came from (6 hours) |
| `~/Library/LaunchAgents/io.github.royalroylo.sampan-save.plist` | macOS save every 5 minutes |

The file formats are documented in [docs/en/reference.md](docs/en/reference.md) (zh-TW: [docs/reference.md](docs/reference.md)).

## Testing

`tests/guard.py` makes any real `tmux`, `claude`, `codex`, `lsof`, `launchctl`, `uv`, `gh`, `npx` or other agent (`agy`, `gemini`, `copilot`) call fail the test; `node` too, except for the harness of `tests/test_webapp_render.py`. Platform and
environment are injected (`sys.platform`, `which`, `env`, `home`), never patched globally. `tests/test_scrub.py` keeps
private names out of the repository.
