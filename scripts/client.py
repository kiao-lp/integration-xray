#!/usr/bin/env python3
"""Call a named operation through the execution's private Unix socket."""
import argparse
import hashlib
import http.client
import json
import os
import socket
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SERVICE = "xray"


def load_json(raw):
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("duplicate member")
        return value
    def invalid(_):
        raise ValueError("non-finite number")
    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def read_input(stream, maximum=65536):
    data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("input too large")
    return data


class PrivateHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(15)
        self.sock.connect(os.environ["KIAO_CHANNEL_SOCKET"])


def write_artifact(response, output, policy, resource):
    if response.getheader("Content-Type") != policy["mediaType"]:
        raise ValueError("unexpected artifact type")
    data = read_input(response, policy["maxBytes"])
    checksum = hashlib.sha256(data).hexdigest()
    if checksum != resource["sha256"]:
        raise ValueError("unexpected artifact digest")
    # Link the verified bytes into place atomically, even if another caller chose this path.
    temp = None
    try:
        with NamedTemporaryFile(dir=output.parent, delete=False) as f:
            temp = f.name
            f.write(data)
        os.link(temp, output)
    finally:
        if temp is not None:
            os.unlink(temp)
    return {"output":str(output),"bytes":len(data),"sha256":checksum}


def send(envelope, output=None, artifact=None):
    data = json.dumps(envelope, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    if len(data) > 65536:
        raise ValueError("request too large")
    connection = PrivateHTTP("localhost")
    try:
        connection.request("POST", "/delegate/http", body=data, headers={"Content-Type":"application/json"})
        response = connection.getresponse()
        if artifact and 200 <= response.status < 300:
            return 0, write_artifact(response, output, artifact, envelope["resource"])
        body = load_json(read_input(response, 262144))
        if not isinstance(body, dict):
            raise ValueError("invalid response")
        if 200 <= response.status < 300:
            return 0, body
        codes = {"invalid_request","access_denied","not_found","precondition_failed",
                 "upstream_failed","upstream_rate_limited","limit_exceeded","conflict"}
        code = body.get("code")
        return 1, {"status":response.status,"code":code if code in codes else "request_failed"}
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", help="operationId, short name, or list")
    parser.add_argument("--input", type=Path, help="JSON with resource and parameters (default: stdin)")
    parser.add_argument("--output",type=Path,help="new local ZIP file for an export with an approved digest")
    parser.add_argument("--report", type=Path, help="read the bounded report or bulk definitions locally")
    parser.add_argument("--validate-only", action="store_true", help="validate the report locally and exit")
    args = parser.parse_args()
    operations = load_json((ROOT / "operations.json").read_bytes())
    if args.operation == "list":
        return 0, {op:entry.get("requires","available") for op,entry in operations.items()}
    op = args.operation if args.operation.startswith(SERVICE + ".") else SERVICE + "." + args.operation
    if op not in operations:
        return 2, {"code":"unknown_operation"}
    entry = operations[op]
    artifact = entry.get("artifact")
    if bool(artifact) != bool(args.output) or args.output and os.path.lexists(args.output):
        return 2, {"code":"expected_new_artifact_destination"}
    if args.report or args.validate_only:
        from reports import read_report
        if not args.report:
            raise ValueError("missing report")
        data, field = read_report(ROOT, op, entry, args.report)
        if args.validate_only:
            return 0, {"operation":op,"valid":True}
    if "requires" in entry:
        return 2, {"code":"worker_capability_required","capability":entry["requires"]}
    if args.input:
        with args.input.open("rb") as f:
            call = load_json(read_input(f))
    else:
        call = load_json(read_input(sys.stdin.buffer))
    if not isinstance(call, dict) or set(call) != {"resource","parameters"} or not all(isinstance(v,dict) for v in call.values()):
        raise ValueError("invalid envelope")
    if args.report:
        if field in call["parameters"]:
            raise ValueError("duplicate report")
        call["parameters"][field] = data
    return send({"integration":SERVICE,"operation":op,**call}, args.output, artifact)


if __name__ == "__main__":
    try:
        status, result = main()
    except (ValueError, KeyError, TypeError, OSError, RecursionError, http.client.HTTPException):
        status, result = 2, {"code":"invalid_input_or_unavailable_channel"}
    print(json.dumps(result, ensure_ascii=False), file=sys.stderr if status else sys.stdout)
    sys.exit(status)
