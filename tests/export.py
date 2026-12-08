"""Exercise pinned feature exports through the artifact-capable M3 worker."""
import argparse
import hashlib
import io
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from zipfile import ZipFile,ZipInfo

sys.dont_write_bytecode=True
from qualify import Handler, ROOT, TestService, XRAY, check, dumps, session


class Export(Handler):
    def handle_call(self):
        url=urlsplit(self.path)
        if url.path!="/api/v2/export/cucumber":
            return super().handle_call()
        s=self.server
        try:
            check(self.command=="GET" and self.headers["Host"]==XRAY and
                  self.headers["Authorization"]=="Bearer "+s.current_token, "artifact authorization")
            check(self.headers.get("Accept")=="application/octet-stream","artifact media type")
            check(parse_qs(url.query)==s.expected,"artifact selector")
            s.exports+=1
            data=s.content if s.mode=="normal" else b"unexpected"
            self.send_response(200);self.send_header("Content-Type","application/octet-stream")
            self.send_header("Set-Cookie","private");self.send_header("Content-Length",str(len(data)));self.end_headers()
            self.wfile.write(data)
        except Exception as exc:
            s.faults.append(str(exc));self.reply(500,{})

    do_GET=handle_call


def run(binary):
    revision=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()
    legacy=json.loads((ROOT/"tests/legacy-wire.json").read_text())
    z=io.BytesIO()
    with ZipFile(z,"w") as archive:
        archive.writestr(ZipInfo("cart.feature",(2020,1,1,0,0,0)),b"Feature: Checkout\n")
    digest=hashlib.sha256(z.getvalue()).hexdigest()
    cases=[]
    for op,key,value in [("features.export","keys","QA-17;QA-18"),("features.export_filter","filter","10500")]:
        case={"id":"xray."+op,"resource":{"project":"QA",key:value,"sha256":digest},"parameters":{}}
        check(digest==legacy[case["id"]]["sha256ZIP"] and legacy[case["id"]]["requete"]["query"]=={key:[value]},"legacy export mismatch")
        cases.append(case)
    with tempfile.TemporaryDirectory() as path:
        temp=Path(path)
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=127.0.0.1",
            "-addext","subjectAltName=IP:127.0.0.1","-keyout",str(temp/"key.pem"),"-out",str(temp/"cert.pem")],
            check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        service=TestService(("127.0.0.1",0),Export)
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(temp/"cert.pem",temp/"key.pem")
        service.socket=tls.wrap_socket(service.socket,server_side=True)
        service.exchanges=0;service.exports=0;service.lifetime=3600;service.faults=[];service.content=z.getvalue()
        service.origin=service.issuer=XRAY;service.token_path="/api/v2/authenticate";service.mode="normal"
        thread=threading.Thread(target=service.serve_forever,daemon=True);thread.start()
        try:
            with session(binary,temp,service,cases,revision) as (sock,_,receipt):
                for i,c in enumerate(cases):
                    service.expected=legacy[c["id"]]["requete"]["query"]
                    dest=temp/("feature-"+str(i)+".zip")
                    cmd=[sys.executable,str(ROOT/"scripts/client.py"),c["id"],"--output",str(dest)]
                    env={"PATH":os.environ["PATH"],"KIAO_CHANNEL_SOCKET":sock}
                    payload=dumps({"resource":c["resource"],"parameters":{}}).encode()
                    client=subprocess.run(cmd,input=payload,capture_output=True,env=env,check=True)
                    check(json.loads(client.stdout)["sha256"]==digest and dest.read_bytes()==z.getvalue(),"client ZIP")
                    with ZipFile(dest) as archive:
                        check(archive.namelist()==["cart.feature"] and archive.read("cart.feature")==b"Feature: Checkout\n","feature contents")
                    calls=service.exports
                    exists=subprocess.run(cmd,input=payload,capture_output=True,env=env)
                    check(exists.returncode!=0 and service.exports==calls and dest.read_bytes()==z.getvalue(),"existing destination overwritten")
                    raw=dumps({"integration":"xray","operation":c["id"],"resource":c["resource"],"parameters":{}})
                    shell=["curl","--disable","--silent","--show-error","--fail-with-body","--unix-socket",sock,"--json","@-","http://localhost/delegate/http"]
                    check(subprocess.run(shell,input=raw.encode(),capture_output=True,check=True).stdout==z.getvalue(),"shell ZIP")
                    foreign=json.loads(raw);foreign["resource"]["project"]="DEV"
                    before=service.exports
                    denied=subprocess.run(shell,input=dumps(foreign).encode(),capture_output=True)
                    check(json.loads(denied.stdout)["status"]==403 and before==service.exports,"foreign archive dispatched")
                service.mode="changed"
                other=temp/"changed.zip";cmd[-1]=str(other)
                failed=subprocess.run(cmd,input=payload,capture_output=True,env=env)
                check(failed.returncode!=0 and json.loads(failed.stderr)["status"]==502 and not other.exists(),"changed bytes released")
                check(not service.faults,str(service.faults))
            return {"revision":{k:receipt[k] for k in ("integration","commit","contractSha256","manifestSha256")},
                    "operations":[c["id"] for c in cases],"sha256ZIP":digest,"octets":len(z.getvalue()),
                    "membres":["cart.feature"],"appelsParClientEtSelecteur":1,
                    "controles":["octets-et-feature-identiques-a-l-historique","curl-et-client-du-paquet",
                                "destination-existante-preservee","projet-etranger-refuse","empreinte-differente-aucun-fichier"],
                    "echangesTLS":service.exchanges}
        finally:
            service.shutdown();thread.join();service.server_close()


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--session",type=Path,required=True);p.add_argument("--out",type=Path)
    a=p.parse_args()
    proof=run(a.session)
    if a.out:a.out.write_text(json.dumps(proof,indent=2,ensure_ascii=False)+"\n")
    print("2 selectors, byte-for-byte parity, changed artifact rejected")
