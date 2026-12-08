"""Wire calls for parity tests; read both output streams and HTTP headers before releasing a result."""
import argparse
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading

import qualify as q


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


@contextlib.contextmanager
def service(handler):
    with tempfile.TemporaryDirectory() as scratch:
        temp = Path(scratch)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", temp/"key.pem", "-out", temp/"cert.pem"],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server = q.TestService(("127.0.0.1", 0), handler)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(temp/"cert.pem", temp/"key.pem")
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        server.exchanges, server.lifetime, server.audit_records = 0, 3600, 0
        server.faults, server.private_values, server.mode = [], [], "normal"
        server.origin = q.XRAY if q.SERVICE == "xray" else q.GRAPH
        server.issuer = q.XRAY if q.SERVICE == "xray" else q.ISSUER
        server.token_path = "/api/v2/authenticate" if q.SERVICE == "xray" else "/"+q.SCOPE["tenant"]+"/oauth2/v2.0/token"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield temp, server
            q.check(not server.faults, "TLS witness: "+str(server.faults))
        finally:
            server.shutdown()
            thread.join()
            server.server_close()


def call(sock, server, case, caller, *, status=200, raw=False, flags=(), parameters=None, resource=None):
    body = {"resource": case["resource"] if resource is None else resource,
            "parameters": case["parameters"] if parameters is None else parameters}
    env = {"PATH":os.environ["PATH"], "KIAO_CHANNEL_SOCKET":sock, "PYTHONDONTWRITEBYTECODE":"1"}
    with tempfile.TemporaryDirectory() as tmp:
        headers = Path(tmp)/"headers"
        if caller == "curl":
            body.update(integration=q.SERVICE, operation=case["id"])
            cmd = ["curl","--disable","--silent","--show-error","--unix-socket",sock,"--json","@-",
                   "--dump-header", str(headers), "--write-out", "\n%{http_code}","http://localhost/delegate/http"]
        else:
            cmd = [sys.executable, str(q.ROOT/"scripts/client.py"), case["id"], *map(str, flags)]
        proc = subprocess.run(cmd, input=q.dumps(body).encode(), env=env, capture_output=True, timeout=45)
        visible = proc.stdout + proc.stderr + (headers.read_bytes() if headers.exists() else b"")
        for marker in [q.CLIENT,q.SECRET,q.COOKIE,*q.TOKENS,*server.private_values]:
            q.check(marker.encode() not in visible, "private marker in caller bytes, headers or stderr")
        if caller == "curl":
            q.check(proc.returncode == 0, "local curl transport")
            data, _, wire_status = proc.stdout.rpartition(b"\n")
            got = int(wire_status)
        else:
            data = proc.stdout if proc.returncode == 0 else proc.stderr
            got = (json.loads(data).get("status", 200) if proc.returncode == 0 else json.loads(data).get("status", 0))
        q.check(got == status, f"{case['id']} {caller} {server.mode}: expected {status}, got {got} ({len(data)} bytes); witness {server.faults}")
        if status >= 400:
            reply = json.loads(data)
            q.check(set(reply) == {"status","code"}, "non-public fields in error")
            return reply
        if caller == "curl" and (raw or status == 204):
            return data
        return json.loads(data)


def main(test):
    parser = argparse.ArgumentParser(description=test.__doc__)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    revision = subprocess.check_output(["git","-C",str(q.ROOT),"rev-parse","HEAD"],text=True).strip()
    proof = test(args.session.resolve(), revision)
    if args.out:
        args.out.write_text(json.dumps(proof, indent=2, sort_keys=True, ensure_ascii=False)+"\n")
    print(q.SERVICE, len(proof["operations"]), "operations with state and both callers")
