"""Rehearsal gateway stand-in on 127.0.0.1:18680: the companion's static build, and the API routes that the IMAGE'S
OWN nginx.conf proxies (its `location ~ ^/(a|b|...)(/|$)` list), to the backend on :18681. Everything else is
static: a missing file is 404 (nginx try_files), a non-GET on a static path is 405. /demo/ is 404.
Usage: gateway.py <dist dir> <nginx.conf>"""
import http.server, re, sys, urllib.error, urllib.request
DIST, CONF = sys.argv[1], sys.argv[2]
m = re.search(r'location ~ \^/\(([a-z|]+)\)\(/\|\$\)', open(CONF).read())
ROUTES = tuple(m.group(1).split('|')) if m else ()

def proxied(path):
    p = path.split('?', 1)[0]
    return any(p == '/' + r or p.startswith('/' + r + '/') for r in ROUTES)

class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k): super().__init__(*a, directory=DIST, **k)
    def log_message(self, *a): pass
    def proxy(self):
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0)) or None
        req = urllib.request.Request('http://127.0.0.1:18681' + self.path, data=body, method=self.command,
                                     headers={k: v for k, v in self.headers.items() if k.lower() not in ('host', 'connection')})
        try: r = urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as e: r = e
        except OSError: self.send_error(502); return
        data = r.read(); self.send_response(r.status)
        for k, v in r.headers.items():
            if k.lower() not in ('transfer-encoding', 'connection', 'content-length'): self.send_header(k, v)
        self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path.startswith('/demo/'): return self.send_error(404)
        if proxied(self.path): return self.proxy()
        return super().do_GET()
    def do_POST(self):
        if proxied(self.path): return self.proxy()
        self.send_error(405)
http.server.ThreadingHTTPServer(('127.0.0.1', 18680), H).serve_forever()
