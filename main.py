from __future__ import annotations

import logging
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from airclip.config import MAC, data_dir


@contextmanager
def single_instance(directory, background):
    # The OS releases the lock even after a crash. Opening the application a
    # second time asks the existing process to show its settings.
    path = directory / "instance.lock"
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            if MAC:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            if not background:
                path.touch()
            yield None
        else:
            stamp = path.stat().st_mtime_ns

            def watch(app):
                nonlocal stamp
                while not done.wait(0.75):
                    changed = path.stat().st_mtime_ns
                    if stamp != changed:
                        stamp = changed
                        app.show()

            done = threading.Event()
            try:
                yield lambda app: threading.Thread(target=watch, args=(app,), daemon=True).start()
            finally:
                done.set()


def self_test():
    """Test a packaged build without accessing the clipboard or registering a shortcut."""
    from airclip.app import App

    with tempfile.TemporaryDirectory() as tmp:
        app = App(Path(tmp), background=True, self_test=True)
        passed = threading.Event()

        def verify():
            try:
                if not app.window.events.loaded.wait(20):
                    return
                script = "document.querySelectorAll('kbd').length >= 3 && !!window.pywebview.api"
                for _ in range(40):
                    if app.window.evaluate_js(script) and app.tray.icon.visible and app.network.session:
                        passed.set()
                        break
                    time.sleep(.1)
            finally:
                app.quit()

        threading.Thread(target=verify, daemon=True).start()
        app.run()
        return 0 if passed.is_set() and not app.thread.is_alive() else 1


def main():
    if sys.platform not in ("darwin", "win32"):
        raise SystemExit("AirClip поддерживает Windows и macOS.")
    if "--self-test" in sys.argv:
        raise SystemExit(self_test())
    directory = data_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    background = "--background" in sys.argv
    with single_instance(directory, background) as watch:
        if watch is None:
            return
        logging.basicConfig(
            level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s",
            handlers=[RotatingFileHandler(directory / "AirClip.log", maxBytes=256_000,
                                          backupCount=1, encoding="utf-8")],
        )
        try:
            from airclip.app import App
            app = App(directory, background)
            watch(app)
            app.run()
        except Exception:
            logging.exception("AirClip startup failed")
            raise


if __name__ == "__main__":
    main()
