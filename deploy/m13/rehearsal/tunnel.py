"""Rehearsal stand-in for the Till Quick Tunnel's metrics endpoint (127.0.0.1:18682/ready)."""
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200 if self.path == '/ready' else 404); self.end_headers(); self.wfile.write(b'{"status":200}')
http.server.ThreadingHTTPServer(('127.0.0.1', 18682), H).serve_forever()
