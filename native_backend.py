"""In-process transport for the desktop client. No server or network listener."""
from contextlib import closing
import os
from pathlib import Path
import re
import stat
import tempfile
import threading

import app
import auth
import agent
import market
from lb_auth import _protect


def _save_login(path, token):
    """Only an expiring random session token. Windows seals it for this OS user."""
    payload = _protect(b"TideDesktopLogin1:" + token.encode("ascii"))
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read_login(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 16384:
        raise ValueError("登录记忆无效")
    if os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("登录记忆权限无效")
    value = _protect(path.read_bytes(), decrypt=True)
    match = re.fullmatch(rb"TideDesktopLogin1:([A-Za-z0-9_-]{43})", value)
    if not match:
        raise ValueError("登录记忆无效")
    return match[1].decode("ascii")


class DesktopSession:
    """Keep the practice profile separate from the optional registered login."""

    def __init__(self):
        self.lock = threading.RLock()
        self.token = ""
        self.generation = 0
        app.initialize()
        if not market.OFFLINE:
            market.warmup()
        agent.start(app.connect)
        self.login_file = app.DATA / "desktop.session"
        self.profile = self._restore() or self.guest()

    def _forget(self):
        try:
            self.login_file.unlink(missing_ok=True)
        except OSError:
            # Logout, account deletion and disabling persistence revoke the
            # session in SQLite even if an obsolete file cannot be removed.
            pass

    def _restore(self):
        try:
            token = _read_login(self.login_file)
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            self._forget()
            return None
        with closing(app.connect()) as db:
            user = auth.current(db, token)
            if user and user["account"] and user["remembered"]:
                self.token = token
                self.generation += 1
                return app.snapshot(db, user)
        self._forget()
        return None

    def guest(self):
        with self.lock, closing(app.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS desktop_guest (
                id INTEGER PRIMARY KEY CHECK (id=1), uid INTEGER REFERENCES users(id))""")
            user = db.execute("""SELECT u.* FROM users u JOIN desktop_guest d
                                ON d.uid=u.id WHERE d.id=1 AND u.account IS NULL""").fetchone()
            if not user:
                uid = auth.new_guest(db)
                app.create_portfolio(db, uid)
                db.execute("INSERT OR REPLACE INTO desktop_guest VALUES(1,?)", (uid,))
            else:
                uid = user["id"]
            self.token = auth.session(db, uid)
            self.generation += 1
            return app.snapshot(db, auth.current(db, self.token))

    def execute(self, path, data, post, generation):
        # Writes serialize against login/logout. A late request can never cross accounts.
        if post:
            with self.lock:
                return self._execute(path, data, True, generation)
        return self._execute(path, data, False, generation)

    def _execute(self, path, data, post, generation):
        token = self.token
        if generation != self.generation:
            raise app.LoginRequired()
        action = app.Actions()
        with closing(app.connect()) as db, db:
            user = auth.current(db, token)
            if not user:
                raise app.LoginRequired()
            if post:
                result = action.write_api(db, user, token, path, data)
            else:
                result = action.read_api(db, user, path, data)
            if result is None:
                raise ValueError("此功能暂不可用")
            if post and action.cookie is not None and result.get("remembered"):
                try:
                    _save_login(self.login_file, action.cookie)
                except (OSError, ValueError):
                    # Never discard a successful registration or its recovery
                    # code just because this computer could not remember it.
                    uid = auth.current(db, action.cookie)["id"]
                    auth.logout(db, action.cookie)
                    action.cookie = auth.session(db, uid)
                    result["remembered"] = False
                    result["rememberWarning"] = "无法保存登录记忆，本次仍可正常使用。"
        if post and action.cookie is not None:
            if not result.get("remembered"):
                self._forget()
            if not action.cookie:
                self.profile = self.guest()
            else:
                self.token = action.cookie
                self.generation += 1
                self.profile = {k:v for k,v in result.items() if k != "recovery"}
            return {**self.profile, "recovery":result.get("recovery")}
        return result

    def close(self):
        with self.lock, closing(app.connect()) as db, db:
            user = auth.current(db, self.token)
            if user:
                agent.stop(user["id"])
                if not user["remembered"]:
                    auth.logout(db, self.token)
            self.token = ""
            self.generation += 1

