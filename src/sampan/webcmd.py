"""sampan web (0.40, W1): start the read-only local web page. A person's command (person.PERSON), at a terminal."""
import subprocess

from . import update as update_mod
from . import webserver, webview

NOT_A_TERMINAL = "sampan web 要在一般終端機執行（stdin、stdout 都是終端機；agent 的 shell 呼叫不行）"


def cmd_web(cfg, run, out, *, port=0, owner=None, copy=False, serve=True):
    """Print the one-time address and serve until Ctrl-C. Returns the exit code; with serve=False (the tests) the server
    is returned instead of being run: (server, auth, url)."""
    owner = owner or ""
    problem = webview.owner_problem(cfg, owner)
    if problem:
        out(f"❌ {problem}")
        return 2
    reader = webview.Reader(cfg, run, owner=owner, started_version=update_mod.current_version())
    try:
        server, auth = webserver.create(reader, port=port, say=out)
    except OSError as e:
        out(f"❌ 開不了 127.0.0.1:{port}：{e}")
        return 2
    url = f"http://127.0.0.1:{server.server_address[1]}/#t={auth.token}"
    out("sampan web（唯讀；只綁 127.0.0.1）。這個網址只能用一次，第二次使用會讓服務失效：")
    out(url)
    out(f"你是 {owner or '（這台機器沒有設定 owner）'}；別人的 session 不給畫面。Ctrl-C 結束。")
    if copy:
        try:
            subprocess.run(["pbcopy"], input=url, text=True, check=False, timeout=5)
        except (OSError, subprocess.SubprocessError):
            out("（pbcopy 不能用，請自己複製上面的網址）")
    if not serve:
        return server, auth, url
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
