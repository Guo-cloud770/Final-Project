"""Local classroom accounts. Contact lookup uses keyed digests, with no raw address stored."""
import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
import ssl
import subprocess
import sys
import time
from pathlib import Path
import urllib.parse
import urllib.request
from email.message import EmailMessage

SESSION_DAYS = 14
REMEMBER_DAYS = 30
KEY = b""
# Set only by the native Qt client, which has no console streams.
DESKTOP_DEMO = None


def init(db, directory):
    global KEY
    path = directory / "local.key"
    if not path.exists():
        with path.open("xb") as out:
            out.write(secrets.token_bytes(32))
        path.chmod(0o600)
    KEY = path.read_bytes()
    if len(KEY) != 32:
        raise RuntimeError("本地密钥无效")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY, account TEXT UNIQUE, name TEXT NOT NULL,
            email TEXT UNIQUE, phone TEXT UNIQUE, password TEXT, recovery TEXT,
            created INT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions(
            token TEXT PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users(id), expires INT,
            remembered INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS user_sequence(
            slot INTEGER PRIMARY KEY CHECK (slot=1), last_id INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO user_sequence SELECT 1, COALESCE(MAX(id),0) FROM users;
        CREATE TABLE IF NOT EXISTS codes(
            contact TEXT PRIMARY KEY, digest TEXT, sent INT, attempts INT DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS watchlist(
            id INTEGER PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users(id),
            symbol TEXT, UNIQUE(uid, symbol)
        );
    """)
    if "remembered" not in {row[1] for row in db.execute("PRAGMA table_info(sessions)")}:
        db.execute("ALTER TABLE sessions ADD COLUMN remembered INTEGER NOT NULL DEFAULT 0")
    db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
    db.execute("DELETE FROM codes WHERE sent<?", (time.time()-300,))


def digest(kind, value):
    return hmac.new(KEY, (kind + ":" + value).encode(), hashlib.sha256).hexdigest()


def password_hash(value, salt=None):
    salt = salt or secrets.token_hex(16)
    derived = hashlib.scrypt(value.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=3,
                             maxmem=64*1024*1024)
    return salt + ":" + derived.hex()


def check_password(value, stored):
    supplied = password_hash(value, stored.split(":")[0] if stored else None)
    return stored and hmac.compare_digest(supplied, stored)


def validate_password(value):
    if not 8 <= len(value) <= 128 or not value.strip():
        raise ValueError("请为模拟盘设置 8 至 128 位独立密码")


def normalize(contact):
    value = contact.strip().lower()
    if re.fullmatch(r"[a-z0-9._+-]{1,64}@(gmail\.com|qq\.com)", value):
        return "email", value
    value = value.replace(" ", "").replace("-", "")
    if re.fullmatch(r"0000000[0-9]{4}", value) and demo_enabled():
        return "phone", value
    if re.fullmatch(r"1[3-9][0-9]{9}", value):
        value = "+86" + value
    if re.fullmatch(r"\+[1-9][0-9]{7,14}", value):
        return "phone", value
    raise ValueError("请输入 Gmail、QQ 邮箱或有效手机号（海外号码带国家区号）")


def demo_enabled():
    return os.getenv("PAPER_DEMO", "1") == "1" and os.name == "nt"


def providers():
    return {"email": all(os.getenv(k) for k in ("PAPER_SMTP_HOST", "PAPER_SMTP_USER", "PAPER_SMTP_PASSWORD")),
            "demo": demo_enabled(),
            "phone": os.getenv("PAPER_SMS_URL", "").startswith("https://") and bool(os.getenv("PAPER_SMS_TOKEN"))}


def deliver(kind, contact, code):
    if kind == "phone" and contact.startswith("0000000") and demo_enabled():
        if DESKTOP_DEMO is not None:
            DESKTOP_DEMO(contact[-4:], code)
            return
        # Never pass the code via a file, HTTP response or command-line argument.
        target = "--demo-sms" if getattr(sys, "frozen", False) else str(Path(__file__).with_name("demo_sms.py"))
        child = subprocess.Popen([sys.executable, target],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        child.stdin.write((contact[-4:] + code).encode())
        child.stdin.close()
        if child.stdout.readline().strip() != b"ready":
            raise RuntimeError("demo window unavailable")
        child.stdout.close()
    elif kind == "email":
        user = os.environ["PAPER_SMTP_USER"]
        mail = EmailMessage()
        mail["From"], mail["To"], mail["Subject"] = user, contact, "潮汐模拟盘 · 身份验证"
        mail.set_content(f"本次验证码为 {code}，5 分钟内有效。请勿向他人透露。")
        with smtplib.SMTP_SSL(os.environ["PAPER_SMTP_HOST"], int(os.getenv("PAPER_SMTP_PORT", "465")),
                              context=ssl.create_default_context(), timeout=8) as smtp:
            smtp.login(user, os.environ["PAPER_SMTP_PASSWORD"])
            smtp.send_message(mail)
    else:
        req = urllib.request.Request(os.environ["PAPER_SMS_URL"],
              data=json.dumps({"phone": contact, "code": code, "expiresIn": 300}).encode(),
              headers={"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["PAPER_SMS_TOKEN"]})
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        with urllib.request.build_opener(NoRedirect).open(req, timeout=8) as resp:
            if not 200 <= resp.status < 300:
                raise ValueError()


def send_code(db, contact):
    kind, value = normalize(contact)
    if not providers()[kind] and not (kind == "phone" and value.startswith("0000000") and demo_enabled()):
        raise ValueError("未配置短信服务，可先用邮箱注册" if kind == "phone" else "未配置邮件服务，请使用恢复密钥")
    key = digest(kind, value)
    now = int(time.time())
    code = f"{secrets.randbelow(1000000):06}"
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM codes WHERE sent<?", (now-300,))
        if db.execute("SELECT 1 FROM codes WHERE contact=? AND sent>?", (key, now-60)).fetchone():
            raise ValueError("请在 60 秒后再获取验证码")
        db.execute("INSERT OR REPLACE INTO codes(contact,digest,sent) VALUES(?,?,?)",
                   (key, digest(key, code), now))
    try:
        deliver(kind, value, code)
    except Exception:
        with db:
            db.execute("DELETE FROM codes WHERE contact=? AND sent=?", (key, now))
        raise ValueError("验证码发送失败，请检查发送服务配置") from None


def verify_code(db, key, code):
    # Consume separately so a rejected login cannot roll back failed attempts.
    ok = False
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM codes WHERE contact=?", (key,)).fetchone()
        if row and row["attempts"] < 5 and time.time() < row["sent"] + 300:
            ok = hmac.compare_digest(row["digest"], digest(key, code.strip()))
            if ok:
                db.execute("DELETE FROM codes WHERE contact=?", (key,))
            else:
                db.execute("UPDATE codes SET attempts=attempts+1 WHERE contact=?", (key,))
    if not ok:
        raise ValueError("验证码错误或已过期，请重新获取")


def next_uid(db):
    """Never recycle the identity of a deleted account or its client-side settings."""
    db.execute("""UPDATE user_sequence SET last_id=MAX(last_id,
                  (SELECT COALESCE(MAX(id),0) FROM users))+1 WHERE slot=1""")
    return db.execute("SELECT last_id FROM user_sequence WHERE slot=1").fetchone()[0]


def new_guest(db):
    uid = next_uid(db)
    db.execute("INSERT INTO users(id,name,created) VALUES(?,?,?)", (uid, "体验用户", int(time.time())))
    return uid


def session(db, uid, *, remember=False):
    token = secrets.token_urlsafe(32)
    days = REMEMBER_DAYS if remember else SESSION_DAYS
    db.execute("INSERT INTO sessions(token,uid,expires,remembered) VALUES(?,?,?,?)",
               (digest("session", token), uid, int(time.time()) + days * 86400, int(remember)))
    return token


def current(db, token):
    return db.execute("""SELECT u.*, s.remembered FROM users u JOIN sessions s ON u.id=s.uid
                         WHERE s.token=? AND expires>?""", (digest("session", token), time.time())).fetchone()


def logout(db, token):
    db.execute("DELETE FROM sessions WHERE token=?", (digest("session", token),))


def confirm_deletion(user, data):
    if not user["account"]:
        raise ValueError("体验账户无法注销")
    if data.get("confirm") is not True or data.get("account") != user["account"]:
        raise ValueError("请核对当前资金账号并确认注销")
    password = data.get("password")
    if (not isinstance(password, str) or not 1 <= len(password) <= 128
            or not check_password(password, user["password"])):
        raise ValueError("当前模拟盘密码有误")


def delete_user(db, user):
    uid = user["id"]
    db.execute("DELETE FROM sessions WHERE uid=?", (uid,))
    db.execute("DELETE FROM codes WHERE contact IN (?,?)", (user["email"], user["phone"]))
    db.execute("DELETE FROM watchlist WHERE uid=?", (uid,))
    db.execute("DELETE FROM users WHERE id=? AND account=?", (uid, user["account"]))


def public(user):
    return {"name": user["name"], "account": user["account"], "guest": not user["account"],
            "email": bool(user["email"]), "phone": bool(user["phone"])}


def find_user(db, login):
    if re.fullmatch("[0-9]{8}", login):
        return db.execute("SELECT * FROM users WHERE account=?", (login,)).fetchone()
    kind, value = normalize(login)
    return db.execute(f"SELECT * FROM users WHERE {kind}=?", (digest(kind, value),)).fetchone()


def register(db, data):
    name = data.get("name", "").strip()
    if not 2 <= len(name) <= 18 or any(not ch.isprintable() for ch in name):
        raise ValueError("用户名需要 2 至 18 个可显示字符")
    password = data.get("password", "")
    validate_password(password)
    kind, value = normalize(data.get("contact", ""))
    key = digest(kind, value)
    if kind == "phone" or providers()["email"]:
        verify_code(db, key, data.get("code", ""))
    recovery = secrets.token_hex(12)
    hashed = password_hash(password)
    db.execute("BEGIN IMMEDIATE")
    if find_user(db, value):
        raise ValueError("此联系方式已注册，请直接登录")
    account = str(secrets.randbelow(90_000_000)+10_000_000)
    while find_user(db, account):
        account = str(secrets.randbelow(90_000_000)+10_000_000)
    uid = next_uid(db)
    db.execute(f"""INSERT INTO users (id,account,name,{kind},password,recovery,created)
                VALUES (?,?,?,?,?,?,?)""", (uid, account, name, key, hashed, digest("recovery", recovery),
                                             int(time.time())))
    return uid, recovery


def login(db, data):
    value = data.get("login", "").strip()
    user = find_user(db, value)
    if data.get("mode") == "code":
        kind, address = normalize(value)
        verify_code(db, digest(kind, address), data.get("code", ""))
        ok = user is not None
    else:
        ok = check_password(data.get("password", ""), user["password"] if user else None)
    if not ok:
        raise ValueError("账号或登录凭据有误")
    return user["id"]


def reset(db, data, user=None):
    password = data.get("password", "")
    validate_password(password)
    if user:
        ok = user["account"] and check_password(data.get("oldPassword", ""), user["password"])
    else:
        login_value = data.get("login", "").strip()
        user = find_user(db, login_value)
        if data.get("mode") == "code":
            kind, value = normalize(login_value)
            verify_code(db, digest(kind, value), data.get("code", ""))
            ok = user is not None
        else:
            recovery = data.get("recovery", "").strip().lower()
            ok = user and hmac.compare_digest(digest("recovery", recovery), user["recovery"])
    if not ok:
        raise ValueError("账号或验证信息有误")
    new_key = secrets.token_hex(12)
    cur = db.execute("UPDATE users SET password=?, recovery=? WHERE id=? AND recovery=?",
                     (password_hash(password), digest("recovery", new_key), user["id"], user["recovery"]))
    if cur.rowcount != 1:
        raise ValueError("密码已更新，请重新登录")
    db.execute("DELETE FROM sessions WHERE uid=?", (user["id"],))
    return user["id"], new_key


def bind(db, user, data):
    kind, value = normalize(data.get("contact", ""))
    if not user["account"] or user[kind]:
        raise ValueError("无法重复绑定")
    if not check_password(data.get("password", ""), user["password"]):
        raise ValueError("密码有误")
    key = digest(kind, value)
    verify_code(db, key, data.get("code", ""))
    result = db.execute(f"UPDATE OR IGNORE users SET {kind}=? WHERE id=? AND {kind} IS NULL", (key, user["id"]))
    if not result.rowcount:
        raise ValueError("无法绑定该联系方式")
