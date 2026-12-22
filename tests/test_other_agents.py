"""0.47: Antigravity CLI, Gemini CLI and Copilot CLI are agents, never "a person at the terminal". Process shapes only (nothing is
started): agy as probed on 1.6.1 (its program is a full path ending in /antigravity; macOS cuts comm to 16 characters, see SpacedTest), the node ones as their packages install them."""
import dataclasses
import tempfile
import unittest
from pathlib import Path

from sampan import cli, limits, other_agents, person, send
from sampan.procs import list_procs
from sampan.tmux import Pane
from tests.fakes import FakeRunner, cp, ps_line
from tests.helpers import make_env

AGY = "/opt/homebrew/Caskroom/antigravity-cli/1.6.1/antigravity"
NODE = "/opt/homebrew/bin/node"
AGENTS = {
    "agy": ("antigravity", [(200, 100, AGY, f"{AGY} --conversation 7f")]),
    "agy, a prompt that names the desktop app": ("antigravity", [
        (200, 100, AGY, f"{AGY} why --type=utility in /Applications/Antigravity.app/Contents/MacOS/antigravity")]),
    "agy by its bare name": ("antigravity", [(200, 100, AGY, "antigravity -i /x.app/Contents/MacOS/antigravity")]),
    "agy, renamed": ("antigravity", [(200, 100, "/usr/local/bin/agy", "agy")]),
    "gemini": ("gemini", [(200, 100, NODE, "node --no-warnings=DEP0040 /opt/homebrew/bin/gemini"),
                          (201, 200, NODE, f"{NODE} --max-old-space-size=8192 /opt/homebrew/bin/gemini")]),
    "gemini by its package path": ("gemini", [(200, 100, "node", "node /Users/u/my dir/node_modules/@google/gemini-cli/dist/index.js -m x")]),
    "gemini, node options with a value": ("gemini", [(200, 100, "node", "node -r /x/hook.js /opt/bin/gemini")]),
    "copilot": ("copilot", [(200, 100, "node", "node /opt/homebrew/bin/copilot")]),
    "copilot, native binary": ("copilot", [(200, 100, "/x/copilot-darwin-arm64/copilot", "copilot --resume")]),
    "copilot by its package path": ("copilot", [(200, 100, "node", "node /x/lib/node_modules/@github/copilot/npm-loader.js")]),
}
HOME = "/Users/Jane Doe"
AGENTS |= {
    "agy, comm cut by macOS": ("antigravity", [(200, 100, AGY[:16], f"{AGY} --conversation 7f")]),
    "agy under a home with a space (macOS)": ("antigravity", [(200, 100, HOME + "/", f"{HOME}/.local/bin/agy -c")]),
    "agy under a home with a space (Linux)": ("antigravity", [(200, 100, "agy", "/home/Jane Doe/.local/bin/agy")]),
    "gemini under a home with a space": ("gemini", [(200, 100, "node", f"node --no-warnings=DEP0040 {HOME}/.nvm/versions/node/v24/bin/gemini -m x"),
                                                    (201, 200, HOME + "/", f"{HOME}/.nvm/versions/node/v24/bin/node --max=1 {HOME}/.nvm/versions/node/v24/bin/gemini -m x")]),
    "gemini by npx under a home with a space": ("gemini", [(200, 100, "node", f"node {HOME}/.npm/_npx/ab12/node_modules/.bin/gemini")]),
    "copilot under a home with a space": ("copilot", [(200, 100, "node", f"node {HOME}/.nvm/versions/node/v24/bin/copilot")]),
}
HELPER = "/Applications/Antigravity.app/Contents/Frameworks/Antigravity Helper (Plugin).app/Contents/MacOS/Antigravity Helper (Plugin)"
PEOPLE = {
    "a plain terminal": [(200, 100, "/bin/zsh", "-zsh")],
    "VS Code": [(200, 100, "/Applications/Visual", "/Applications/Visual Studio Code.app/Contents/MacOS/Electron"),
                (201, 200, "/Applications/Visual", "/Applications/Visual Studio Code.app/Contents/Frameworks/Code Helper.app/Contents/MacOS/Code Helper --type=utility")],
    "a node parent": [(200, 100, "node", "node /home/u/.vscode-server/bin/1/out/bootstrap-fork --type=ptyHost")],
    "a node script whose arguments name an agent": [(200, 100, "node", "node /x/server.js --with gemini copilot")],
    "a node parent with the copilot extension's folder in an option": [(200, 100, "node", "node /x/s.js --ext=/x/github.copilot-1.2/dist")],
    "bare node": [(200, 100, "node", "node")],
    "the Antigravity desktop app (macOS)": [(200, 100, "/Applications/Antigravity.app/Contents/MacOS/Electron", "/Applications/Antigravity.app/Contents/MacOS/Electron"),
                                            (201, 200, HELPER.split()[0], HELPER + " --type=utility")],
    "a lower-case binary inside an .app": [(200, 100, "/Applications/Antigravity.app/Contents/MacOS/antigravity", "/Applications/Antigravity.app/Contents/MacOS/antigravity")],
    "the Antigravity desktop app (Linux)": [(200, 100, "antigravity", "/usr/share/antigravity/antigravity"),
                                            (201, 200, "antigravity", "/usr/share/antigravity/antigravity --type=utility --utility-sub-type=x")],
    "an editor on a file named like an agent": [(200, 100, "/usr/bin/vim", "/usr/bin/vim /x/bin/agy")],
    "a shell with an option before such a file": [(200, 100, "/bin/zsh", "/bin/zsh -x /x/bin/gemini")],
    "an editor on a relative file": [(200, 100, "/usr/bin/vim", "/usr/bin/vim src/gemini")],
    "an editor on a relative file, comm cut": [(200, 100, "/opt/homebrew/bi", "/opt/homebrew/bin/nvim work/copilot")],
    "a script with such an argument": [(200, 100, "/bin/bash", "/bin/bash build.sh tools/agy")],
    "the same on Linux": [(200, 100, "vim.basic", "/usr/bin/vim src/gemini")],
    "a tmux client": [(200, 100, "/opt/homebrew/bi", "/opt/homebrew/bin/tmux attach work/gemini")],
    "a node tool with such an argument": [(200, 100, "node", "node /opt/homebrew/bin/nodemon src/gemini")],
    "a zombie": [(200, 100, AGY, AGY, "Z")],
}


def runner(chain, *, tail=300):
    """ps with launchd, a login shell, the given processes, and a shell with sampan (pid 301) under the last of them."""
    lines = [ps_line(1, 0, "/sbin/launchd", "/sbin/launchd"), ps_line(100, 1, "/bin/zsh", "-zsh"), *(ps_line(*c) for c in chain),
             ps_line(tail, chain[-1][0], "/bin/zsh", "/bin/zsh -c sampan"), ps_line(tail + 1, tail, "python3", "python3 sampan")]
    run = FakeRunner()
    run.on(["ps", "-A"], cp(out="\n".join(lines) + "\n"))
    return run


class CallerTest(unittest.TestCase):
    def setUp(self):
        self.cfg = make_env(Path(tempfile.mkdtemp()))

    def test_a_known_agent_is_never_a_person(self):
        for label, (name, chain) in AGENTS.items():
            with self.subTest(label):
                c = send.lookup_caller(self.cfg, runner(chain), 301)
                self.assertEqual((c.name, c.agent, send.caller_kind(c)), (None, name, "unregistered"))

    def test_a_person_stays_a_person(self):
        for label, chain in PEOPLE.items():
            with self.subTest(label):
                self.assertEqual(send.lookup_caller(self.cfg, runner(chain), 301), send.TERMINAL)

    def test_the_nearest_agent_counts(self):
        both = [(200, 100, "claude", "claude"), (201, 200, AGY, AGY)]
        self.assertEqual(send.lookup_caller(self.cfg, runner(both), 301).agent, "antigravity")
        both = [(200, 100, AGY, AGY), (201, 200, "claude", "claude")]
        self.assertEqual(send.lookup_caller(self.cfg, runner(both), 301).agent, "claude")

    def test_every_person_only_command_is_refused(self):
        self.assertTrue(self.cfg.mcp_confirm)
        for label, (_name, chain) in AGENTS.items():
            for cfg in (self.cfg, dataclasses.replace(self.cfg, mcp_confirm=False)):  # a person's command whatever confirm says
                said = []
                with self.subTest(label):
                    self.assertTrue(person.refuse(cfg, runner(chain), said.append, "sampan restart",
                                                  lambda c, r: send.lookup_caller(c, r, 301)))
                    self.assertIn("sampan restart", said[0])

    def test_confirm_refuses_its_send(self):
        for label, (_name, chain) in AGENTS.items():
            with self.subTest(label):
                said = []
                caller = send.command_caller(self.cfg, runner(chain), 301)
                self.assertTrue(cli._agent_refused(self.cfg, caller, said.append))
                self.assertFalse(cli._agent_refused(dataclasses.replace(self.cfg, mcp_confirm=False), caller, said.append))

    def test_a_person_is_not_refused(self):
        for label, chain in PEOPLE.items():
            with self.subTest(label):
                self.assertFalse(person.refuse(self.cfg, runner(chain), lambda s: None, "sampan restart",
                                               lambda c, r: send.lookup_caller(c, r, 301)))
                self.assertFalse(cli._agent_refused(self.cfg, send.command_caller(self.cfg, runner(chain), 301), lambda s: None))


class CountTest(unittest.TestCase):
    def setUp(self):
        self.cfg = make_env(Path(tempfile.mkdtemp()))

    def count(self, chain, panes=()):
        return limits.count(self.cfg, list_procs(runner(chain)), list(panes), [], [], [])

    def test_each_agent_counts_once_in_and_outside_tmux(self):
        for label, (name, chain) in AGENTS.items():
            with self.subTest(label):
                c = self.count(chain)
                self.assertEqual((c.total, c.outside), (1, 1))
                c = self.count(chain, [Pane("a", "%1", 100, "zsh", "/")])
                self.assertEqual((c.total, c.outside, c.items[0].name, c.items[0].kind), (1, 0, "a", name))
                self.assertEqual(c.running_names, frozenset())  # never "the claude / codex of session a is up"

    def test_what_a_person_runs_does_not_count(self):
        for label, chain in PEOPLE.items():
            with self.subTest(label):
                self.assertEqual(self.count(chain).total, 0)

    def test_a_headless_or_mcp_command_does_not_count(self):
        for args in ("-p hi", "--prompt=hi", "--print hi", "mcp list"):
            self.assertEqual(self.count([(200, 100, AGY, f"{AGY} {args}")]).total, 0, args)
            self.assertEqual(self.count([(200, 100, "node", f"node /x/bin/gemini {args}")]).total, 0, args)

    def test_one_started_by_claude_counts_beside_it(self):
        chain = [(200, 100, "claude", "claude"), (201, 200, "/bin/zsh", "zsh"), (202, 201, AGY, AGY)]
        self.assertEqual(self.count(chain, [Pane("a", "%1", 100, "zsh", "/")]).total, 2)


class SpacedTest(unittest.TestCase):
    def test_ps_columns_split_where_the_command_line_begins(self):
        for line, want in (("/Users/Jane Doe/ /Users/Jane Doe/.local/bin/x 6", ("Jane Doe", "/Users/Jane Doe/.local/bin/x 6")),
                           ("/bin/zsh         /bin/zsh -c x", ("zsh", "/bin/zsh -c x")), ("/bin/zsh -zsh", ("zsh", "-zsh")),
                           ("claude claude --resume x", ("claude", "claude --resume x")), ("ps", ("ps", "")),
                           ("/Applications/Vi /Applications/Visual Studio Code.app/x", ("Vi", "/Applications/Visual Studio Code.app/x"))):
            run = FakeRunner().on(["ps", "-A"], cp(out=f"  7  1 S {line}\n"))
            p = list_procs(run)[7]
            self.assertEqual((p.comm or "Jane Doe", p.args), want)

    def test_the_cut_comm_of_two_programs_in_one_folder_makes_no_desktop_app(self):
        chain = [(200, 100, "/Users/u/.local/", "/Users/u/.local/bin/agy"), (201, 200, "/Users/u/.local/", "/Users/u/.local/x/tool --type=a")]
        self.assertEqual(send.lookup_caller(make_env(Path(tempfile.mkdtemp())), runner(chain[:1]), 301).agent, "antigravity")
        self.assertIsNotNone(other_agents.other_agent(procs := list_procs(runner(chain)), procs[200]))


class NameTest(unittest.TestCase):
    def test_no_shape_is_claude_or_codex(self):
        for chain in ([(200, 100, "claude", "claude")], [(200, 100, "node", "node /opt/bin/codex")]):
            procs = list_procs(runner(chain))
            self.assertIsNone(other_agents.other_agent(procs, procs[200]))


if __name__ == "__main__":
    unittest.main()
