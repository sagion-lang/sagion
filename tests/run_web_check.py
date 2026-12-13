#!/usr/bin/env python3
"""web.fetch contract check: local HTTP fixture + self-signed HTTPS.
200 JSON ok; 404 JSON -> E401; 200 HTML -> E401; redirect followed;
self-signed cert -> E401 (TLS verification on); CA-signed https ok;
https->http downgrade -> E401. Seed == native for web contract."""
import http.server, os, ssl, subprocess, sys, tempfile, threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PORTS = {}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/ok":
            body, code, ct = b'{"a": 1}', 200, "application/json"
        elif self.path == "/missing":
            body, code, ct = b'{"error": "nope"}', 404, "application/json"
        elif self.path == "/html":
            body, code, ct = b"<html>hi</html>", 200, "text/html"
        elif self.path == "/downgrade":
            self.send_response(302); self.send_header("Location", f"http://127.0.0.1:{PORTS['http']}/ok"); self.end_headers(); return
        elif self.path == "/redir":
            self.send_response(302); self.send_header("Location", "/ok"); self.end_headers(); return
        else:
            body, code, ct = b"{}", 200, "application/json"
        self.send_response(code); self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)

def serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]

def main():
    http_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    hp = serve(http_srv); PORTS['http'] = hp
    tmp = tempfile.mkdtemp()
    cert, key = os.path.join(tmp, "c.pem"), os.path.join(tmp, "k.pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout", key,
                    "-out", cert, "-days", "1", "-nodes", "-subj", "/CN=localhost"],
                   check=True, capture_output=True)
    https_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(cert, key)
    https_srv.socket = ctx.wrap_socket(https_srv.socket, server_side=True)
    sp = serve(https_srv)
    ca, cakey = os.path.join(tmp, "ca.pem"), os.path.join(tmp, "ca.key")
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-keyout",cakey,"-out",ca,"-days","1","-nodes","-subj","/CN=Sagion Test CA"],check=True,capture_output=True)
    csr, skey, scert = os.path.join(tmp,"s.csr"), os.path.join(tmp,"s.key"), os.path.join(tmp,"s.pem")
    subprocess.run(["openssl","req","-newkey","rsa:2048","-keyout",skey,"-out",csr,"-nodes","-subj","/CN=localhost"],check=True,capture_output=True)
    ext = os.path.join(tmp,"ext.cnf"); open(ext,"w").write("subjectAltName=IP:127.0.0.1,DNS:localhost\n")
    subprocess.run(["openssl","x509","-req","-in",csr,"-CA",ca,"-CAkey",cakey,"-CAcreateserial","-out",scert,"-days","1","-extfile",ext],check=True,capture_output=True)
    good_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    gctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); gctx.load_cert_chain(scert, skey)
    good_srv.socket = gctx.wrap_socket(good_srv.socket, server_side=True)
    gp = serve(good_srv)
    prog = f'''use web
make probe(url):
    attempt:
        d = web.fetch(url)
        show "ok", d
    failed e:
        show "err"
probe("http://127.0.0.1:{hp}/ok")
probe("http://127.0.0.1:{hp}/missing")
probe("http://127.0.0.1:{hp}/html")
probe("http://127.0.0.1:{hp}/redir")
probe("https://127.0.0.1:{sp}/ok")
probe("https://127.0.0.1:{gp}/ok")
probe("https://127.0.0.1:{gp}/downgrade")
'''
    src = os.path.join(tmp, "webprobe.sion"); open(src, "w").write(prog)
    env = dict(os.environ, SSL_CERT_FILE=ca, CURL_CA_BUNDLE=ca)
    seed = subprocess.run([sys.executable, "sagion.py", "run", src], cwd=ROOT,
                          capture_output=True, text=True, timeout=60, env=env)
    exe = os.path.join(tmp, "webprobe")
    build = subprocess.run([os.path.join(ROOT, ".venv/bin/python"), "sagionc.py", "build", src, "-o", exe],
                           cwd=ROOT, capture_output=True, text=True, timeout=120)
    if build.returncode != 0:
        print("FAIL build", build.stderr); return 1
    native = subprocess.run([exe], capture_output=True, text=True, timeout=60, env=env)
    want = "ok {a: 1}\nerr\nerr\nok {a: 1}\nerr\nok {a: 1}\nerr\n"
    ok = seed.stdout == want and native.stdout == want
    print("seed:", repr(seed.stdout)); print("native:", repr(native.stdout))
    print("WEB CHECK:", "ALL PASS" if ok else "FAIL")
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())
