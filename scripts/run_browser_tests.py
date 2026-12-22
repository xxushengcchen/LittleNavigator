"""Exercise the UI against disposable local services on kernel-assigned ports."""
import contextlib
import functools
import http.server
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

import yaml

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "voice-assistant"


@contextlib.contextmanager
def serve(server):
    with server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


class QuietSite(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def main():
    for key in ("LITTLE_NAVIGATOR_AI_KEY", "LITTLE_NAVIGATOR_TTS_KEY"):
        os.environ.pop(key, None)
    sys.path.insert(0, str(APP))
    from app.server import Handler, Server, Service

    with tempfile.TemporaryDirectory(prefix="ln-qa-") as temp, contextlib.ExitStack() as stack:
        config = {
            "asr": {"models_dir": str(ROOT / "models")},
            "ai": {"enabled": False, "tts": {"adapter": "local"}},
            "playback": {"enabled": False},
            "proactive_radio": {"enabled": False},
            "car_control": {"enabled": False},
        }
        path = Path(temp) / "config.yaml"
        path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        service = Service(cfg_path=str(path), sim=True)
        stack.callback(service.close)
        Handler.service = service
        address = ("127.0.0.1", 0)
        app = stack.enter_context(serve(Server(address, Handler)))
        site_handler = functools.partial(QuietSite, directory=str(ROOT / "website"))
        site = stack.enter_context(serve(http.server.ThreadingHTTPServer(address, site_handler)))
        env = dict(os.environ, LN_UI_URL=app, LN_SITE_URL=site)
        failures = []
        for name in ("test_ui.cjs", "test_ui_states.cjs", "test_design.cjs"):
            result = subprocess.run(["node", APP / "tools" / name], cwd=ROOT, env=env)
            if result.returncode:
                failures.append(name)
        if failures:
            print("未通过", *failures)
        return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
