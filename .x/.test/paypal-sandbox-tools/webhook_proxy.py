"""Dev only: forward POST /payments/paypal/webhook/ to the local Django server, refuse the rest."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PATH = "/payments/paypal/webhook/"
MAX_BODY = 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def reply(self, status, body=b""):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self):
        self.reply(404)

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.reply(411)
        if self.path != PATH:
            return self.reply(404)
        if not 0 <= size <= MAX_BODY:
            return self.reply(413)
        body = self.rfile.read(size)
        headers = {
            k: v
            for k, v in self.headers.items()
            if k.lower().startswith("paypal-") or k.lower() in ("content-type", "user-agent")
        }
        headers["Host"] = "localhost:8010"
        conn = http.client.HTTPConnection("127.0.0.1", 8010, timeout=60)
        try:
            conn.request("POST", PATH, body=body, headers=headers)
            res = conn.getresponse()
            status, data = res.status, res.read()
        except OSError:
            return self.reply(502)
        finally:
            conn.close()
        # DEBUG error pages must not leave this PC
        self.reply(status, data if status < 400 else b"")


ThreadingHTTPServer(("127.0.0.1", 8099), Handler).serve_forever()
