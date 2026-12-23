"""Optional local /decide service. No keys, database access or broker connection."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import time


ROOT = Path(__file__).resolve().parent
INBOX = ROOT / "local" / "bridge"
FIELDS = {"provider", "market", "symbol", "price", "prev", "simulated", "held", "available"}
SIDES = ("buy", "sell", "hold")


def validate(context):
    if not isinstance(context, dict) or set(context) != FIELDS:
        raise ValueError
    if context["provider"] not in ("local", "harness", "trae"):
        raise ValueError
    if context["market"] not in ("CN", "HK", "US", "CNOPT", "CNFUT", "USOPT", "USFUT"):
        raise ValueError
    if not re.fullmatch(r"[a-zA-Z0-9._^:-]{2,42}", context["symbol"]):
        raise ValueError
    for field in ("price", "prev"):
        if type(context[field]) not in (int, float) or not 0 < context[field] <= 10**9:
            raise ValueError
    if any(type(context[n]) is not int for n in ("held", "available")):
        raise ValueError
    if not 0 <= context["available"] <= context["held"] or type(context["simulated"]) is not bool:
        raise ValueError


def local_strategy(context):
    """Simple threshold example. Replace this function to experiment locally."""
    change = context["price"] / context["prev"] - 1
    if change > 0.005 and not context["held"]:
        return "buy"
    if change < -0.005 and context["available"]:
        return "sell"
    return "hold"


def file_strategy(context, timeout=70):
    """Each request has a unique reply filename. Accept one constrained response only."""
    folder = INBOX / context["provider"]
    folder.mkdir(exist_ok=True, parents=True, mode=0o700)
    identifier = secrets.token_hex(12)
    request = folder / (identifier + ".request.json")
    answer = folder / (identifier + ".answer.json")
    packet = dict(context=context, responseFile=answer.name, deadlineUnix=int(time.time()+timeout),
                  allowedActions=list(SIDES))
    temp = request.with_suffix(".tmp")
    with temp.open("x", encoding="utf-8") as out:
        json.dump(packet, out, ensure_ascii=False, indent=2)
    os.replace(temp, request)
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if answer.is_file() and not answer.is_symlink() and answer.stat().st_size <= 256:
                try:
                    result = json.loads(answer.read_text(encoding="utf-8-sig"))
                except (PermissionError, json.JSONDecodeError, UnicodeError):
                    # Files written by an editor may still be in progress.
                    time.sleep(.2)
                    continue
                if not isinstance(result, dict) or set(result) != {"action"} or result["action"] not in SIDES:
                    raise ValueError
                answer.unlink()
                return result["action"]
            time.sleep(.2)
        raise TimeoutError
    finally:
        request.unlink(missing_ok=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/health"):
            self.respond(200, dict(service="潮汐本机 Agent", path="POST /decide", ready=True))
        else:
            self.respond(404, {"error": "未知接口"})

    def do_POST(self):
        port = self.server.server_port
        if (self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}")
                or self.headers.get("Origin") or self.headers.get("X-Paper-Agent") != "1"):
            # A socket closed with a small unread request body can send RST on
            # Windows, losing the HTTP rejection. Never parse unauthorized data.
            try:
                length = int(self.headers.get("Content-Length", 0))
                if 0 < length <= 2048:
                    self.connection.settimeout(1)
                    self.rfile.read(length)
            except (OSError, ValueError):
                pass
            return self.respond(403, {"error": "请使用本机模拟盘或本机脚本调用"})
        if self.path != "/decide":
            return self.respond(404, {"error": "未知接口"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 2048 or self.headers.get_content_type() != "application/json":
                raise ValueError
            data = json.loads(self.rfile.read(length))
            validate(data)
            side = local_strategy(data) if data["provider"] == "local" else file_strategy(data)
            if side not in SIDES:
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            return self.respond(400, {"error": "请求或响应格式不正确"})
        except TimeoutError:
            return self.respond(504, {"error": "等待本机 Agent 响应超时"})
        except OSError:
            return self.respond(500, {"error": "无法读写本机收件箱"})
        self.respond(200, {"action": side})


def serve():
    parser = argparse.ArgumentParser(description="潮汐模拟盘 · 本机 Agent 接口")
    parser.add_argument("--port", type=int, default=8766)
    options = parser.parse_args()
    if not 1024 <= options.port <= 65535:
        parser.error("请选择 1024 至 65535 的端口")
    try:
        server = ThreadingHTTPServer(("127.0.0.1", options.port), Handler)
    except OSError:
        parser.error("端口不可用，请用 --port 指定另一端口并在模拟盘中同步修改")
    print(f"本机 Agent 已就绪   http://127.0.0.1:{options.port}/health")
    print("在交易页选择本机接口即可体验，无需密钥。按 Ctrl+C 停止服务。")
    print("TRAE CN 和 DeepSeek Harness 文件收件箱", INBOX, flush=True)
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    serve()
