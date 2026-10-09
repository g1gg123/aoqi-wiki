"""战报重放查看器的 HTTP 层：只读接口转给 webdata，静态文件来自 web/。只监听 127.0.0.1。"""
import json
import mimetypes
import os
import socketserver
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import webdata
from .webdata import WebDataError

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png"}


class NotFound(Exception):
    pass


def make_handler(root, web_dir, program_dir):
    def param(query, name):
        values = query.get(name)
        if not values or not values[0]:
            raise WebDataError("缺少参数 %s" % name)
        return values[0]

    def existing_dir(rel, need_replay):
        path = webdata.resolve(root, rel)
        marker = os.path.join(path, "replay.json") if need_replay else path
        if not (os.path.isdir(path) and os.path.exists(marker)):
            raise NotFound("找不到：%s" % rel)
        return path

    def api(path, query):
        if path == "/api/runs":
            return webdata.list_runs(root)
        if path == "/api/summary":
            rel = param(query, "run")
            result = webdata.summarize_run(existing_dir(rel, False))
            result["run"] = rel
            return result
        if path == "/api/compare":
            a, b = param(query, "a"), param(query, "b")
            result = webdata.compare_runs(existing_dir(a, False), existing_dir(b, False))
            result["a"]["path"], result["b"]["path"] = a, b
            return result
        if path == "/api/replay":
            rel = param(query, "path")
            return webdata.load_replay(root, existing_dir(rel, True), program_dir)
        raise NotFound("未知接口：%s" % path)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):          # 不刷屏
            pass

        def _send(self, code, ctype, body):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, obj):
            self._send(code, TYPES[".json"], json.dumps(obj, ensure_ascii=False, default=str))

        def do_GET(self):
            url = urlparse(self.path)
            if url.path.startswith("/api/"):
                try:
                    self._json(200, api(url.path, parse_qs(url.query)))
                except WebDataError as e:
                    self._json(400, {"error": str(e)})
                except (NotFound, FileNotFoundError) as e:
                    self._json(404, {"error": str(e)})
                except ValueError as e:
                    self._json(500, {"error": "JSON 解析失败：%s" % e})
                return
            self._static(url.path)

        def _static(self, path):
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            try:
                full = webdata.resolve(web_dir, rel)
            except WebDataError:
                self._send(404, "text/plain; charset=utf-8", "找不到")
                return
            if not os.path.isfile(full):
                self._send(404, "text/plain; charset=utf-8", "找不到")
                return
            ext = os.path.splitext(full)[1].lower()
            ctype = TYPES.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
            with open(full, "rb") as f:
                self._send(200, ctype, f.read())

    return Handler


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False                  # 端口被占用时必须绑定失败（web_main 据此报错退出）
    daemon_threads = True

    def server_bind(self):
        """绑定端口，但不做主机名反向解析。

        标准库 HTTPServer.server_bind 会调用 socket.getfqdn(host)；本机主机名是中文（「暗影精灵」），
        Windows 的反向解析返回 GBK 字节，Python 按 UTF-8 解码会抛 UnicodeDecodeError，服务直接起不来。
        server_name 只用于日志，这里直接用地址，避免依赖反向解析。
        """
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


def make_server(root, port, web_dir, program_dir):
    return _Server(("127.0.0.1", port), make_handler(root, web_dir, program_dir))
