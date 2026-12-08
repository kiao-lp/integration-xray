#!/usr/bin/env python3
"""Run the installed client and a shell caller against the pinned worker session and a private TLS witness."""
import argparse
import base64
import contextlib
import copy
import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, unquote

sys.dont_write_bytecode = True
from cases import cases

ROOT = Path(__file__).resolve().parents[1]
SERVICE = "xray"
SCOPE = json.loads((ROOT/"examples/scope.json").read_text())
PROJECT = "QA"
SITE = ",".join(SCOPE.get(k,"") for k in ("hostname","collection","web"))
XRAY = "eu.xray.cloud.getxray.app"
GRAPH = "graph.microsoft.com"
ISSUER = "login.microsoftonline.com"
CLIENT = "fixture-client-identity"
SECRET = "fixture-private-credential"
COOKIE = "fixture-private-cookie"
TOKENS = set()


def dumps(x):
    return json.dumps(x,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def token(service, ttl, count):
    if service == "sharepoint":
        return "graph-private-bearer-" + str(count)
    claims=base64.urlsafe_b64encode(dumps({"exp":int(time.time())+ttl,"jti":count}).encode()).decode().rstrip("=")
    return "fixture." + claims + ".private"


def apply_effect(case, body, state):
    if not case["mutation"]:
        return
    if case["kind"]=="graphql":
        variables=body["variables"]
        if "issueId" in variables and any(k in variables for k in ("testIssueIds","testExecIssueIds","testEnvironments")):
            key=case["id"].split(".")[1]+":"+variables["issueId"]
            values=next(variables[k] for k in ("testIssueIds","testExecIssueIds","testEnvironments") if k in variables)
            if ".remove_" in case["id"]:
                state[key]=sorted(set(state.get(key,values))-set(values))
            else:
                state[key]=sorted(set(state.get(key,[]))|set(values))
        else:
            state[case["field"]]=copy.deepcopy(variables)
    elif case["method"]=="PATCH":
        state[case["path"]]={**state.get(case["path"],{}),**body}
    else:
        state[case["path"]]=copy.deepcopy(body)


class TestService(ThreadingHTTPServer):
    def handle_error(self,*_):
        self.faults.append("exception in TLS witness")

    def reset(self,case):
        self.case=case
        self.requests=[]
        self.mode="normal"
        self.writes=0
        self.state={}
        if case.get("etag"):
            self.state[case["path"]]={"etag":case["etag"]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*_):
        pass

    def reply(self,status,data,cookie=False):
        out=dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(out)))
        if cookie:
            self.send_header("Set-Cookie",COOKIE)
        self.end_headers()
        self.wfile.write(out)

    def handle_call(self):
        s=self.server
        try:
            host=self.headers.get("Host")
            url=urlsplit(self.path)
            raw=self.rfile.read(int(self.headers.get("Content-Length","0")))
            auth=self.headers.get("Authorization")
            if url.path==s.token_path:
                check(host==s.issuer and self.command=="POST" and not auth, "exchange origin/method")
                if SERVICE=="xray":
                    check(self.headers.get_content_type()=="application/json" and json.loads(raw)=={"client_id":CLIENT,"client_secret":SECRET},"Xray exchange")
                else:
                    form=parse_qs(raw.decode())
                    check(self.headers.get_content_type()=="application/x-www-form-urlencoded" and form=={
                        "grant_type":["client_credentials"],"client_id":[CLIENT],"client_secret":[SECRET],
                        "scope":["https://graph.microsoft.com/.default"]},"Entra audience and form")
                s.exchanges+=1
                ttl=0 if s.mode=="expired" else s.lifetime
                issued=token(SERVICE,ttl,s.exchanges)
                TOKENS.add(issued)
                s.current_token=issued
                self.reply(200,issued if SERVICE=="xray" else {"access_token":issued,"token_type":"Bearer","expires_in":ttl})
                return
            c=s.case
            check(host==s.origin and auth=="Bearer "+s.current_token,"business origin/authorization")
            s.requests.append((self.command,url.path))
            query={k:v[0] if len(v)==1 else v for k,v in parse_qs(url.query).items()}
            check(self.command==c["method"] and unquote(url.path)==c["path"], "provider route")
            if s.mode=="auth-failure":
                self.reply(401,{"diagnostic":SECRET});return
            if c["kind"]=="graphql":
                body=json.loads(raw)
                check(self.headers.get_content_type()=="application/json" and set(body)=={"query","variables","operationName"} and
                      body["operationName"]=="".join(v.title() for v in c["id"].split(".",1)[1].replace("_",".").split(".")) and
                      (("mutation " if c["mutation"] else "query ")+body["operationName"]+"(") in body["query"] and
                      c["field"]+"(" in body["query"] and body["variables"]==c["variables"], "named document and bounded variables")
            else:
                body=json.loads(raw) if raw else None
                expected=c["query"]
                if s.mode=="paged" and len(s.requests)==2:
                    expected={**expected,"$skiptoken":"next-row"}
                check(query==expected and body==c["body"],"provider query/body")
                check(self.headers.get("If-Match")==c.get("etag"),"write precondition")
            if s.mode=="stale":
                self.reply(412,{"error":SECRET});return
            response=copy.deepcopy(c["reply"])
            if c["mutation"]:
                apply_effect(c,body,s.state)
                s.writes+=1
            if s.mode=="partial":
                response["errors"]=[{"message":SECRET}]
            elif s.mode in ("foreign","echo-secret","echo-token","echo-client"):
                mutate_response(c["id"],response,s.mode,s.current_token)
            elif s.mode in ("paged","foreign-next") and len(s.requests)==1:
                base=("https://"+s.origin if s.mode=="paged" else "https://unapproved.example")
                response["@odata.nextLink"]=base+self.path+"&%24skiptoken=next-row"
            # Error diagnostics, capabilities, cookies and undeclared identifiers never belong to the projection.
            response.update({"diagnostics":SECRET,"access_token":s.current_token, "client_id":CLIENT,
                             "@microsoft.graph.downloadUrl":"https://example.invalid/"+COOKIE})
            self.reply(200,response,cookie=True)
        except Exception as exc:
            s.faults.append(str(exc))
            self.reply(500,{"error":"fixture mismatch"})

    do_GET=do_PATCH=do_POST=do_PUT=handle_call


def mutate_response(op,reply,mode,current_token):
    if op=="xray.test.get":
        jira=reply["data"]["getTest"]["jira"]
        if mode=="foreign":
            jira["key"],jira["project"]["key"]="DEV-17","DEV"
        else:
            jira["summary"]={"echo-token":current_token,"echo-secret":SECRET,"echo-client":CLIENT}[mode]
    elif op=="sharepoint.file.get":
        if mode=="foreign":
            reply["sharepointIds"]["webId"]="finance"
        else:
            reply["name"]={"echo-token":current_token,"echo-secret":SECRET,"echo-client":CLIENT}[mode]
    elif op=="sharepoint.search.page":
        reply["value"][0]["hitsContainers"][0]["hits"][0]["resource"]["sharepointIds"]["webId"]="finance"
    else:
        raise AssertionError("unexpected response filter scenario")


@contextlib.contextmanager
def session(binary,temp,witness,grant_cases,rev):
    directory=Path(tempfile.mkdtemp(dir=temp))
    (directory/"dcms").mkdir()
    sock=str(directory/"channel.sock")
    # Validation tests grant the incorrect parameter value explicitly in a few cases to exercise the package schema as well.
    grants=[]
    for c in grant_cases:
        params={"/"+k:[v] for k,v in c["parameters"].items()}
        for key,value in c.get("invalidAllowed",{}).items():
            params.setdefault("/"+key,[]).append(value)
        grant={"operationId":c["id"],"resource":c["resource"],"parameterValues":params}
        if "redirectTargets" in c:
            grant["redirectTargets"]=c["redirectTargets"]
        grants.append(grant)
    conn={"type":SERVICE,"baseUrl":"https://"+witness.origin,"authScheme":"xrayBearer" if SERVICE=="xray" else "graphApplication",
          "mode":"xray" if SERVICE=="xray" else "graph","user":CLIENT,"secret":SECRET,"tokenUrl":"https://"+witness.issuer+witness.token_path}
    cfg={"Repo":str(ROOT),"Revision":rev,"Directory":str(directory),"CA":str(temp/"cert.pem"),
         "Socket":sock,"Witness":"https://127.0.0.1:"+str(witness.server_port),"Connection":conn,"Grants":grants}
    log=(directory/"audit").open("w+")
    p=subprocess.Popen([str(binary)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,text=True)
    try:
        p.stdin.write(dumps(cfg)+"\n");p.stdin.flush()
        ready=p.stdout.readline()
        if not ready:
            log.seek(0)
            raise RuntimeError("test session refused: "+log.read()[:1500])
        yield sock,p,json.loads(ready)
    finally:
        p.stdin.close()
        p.wait(timeout=30)
        log.seek(0);audit=log.read();log.close()
        check(all(v not in audit for v in [SECRET,COOKIE,CLIENT,*TOKENS,*getattr(witness,"private_values",[])]),"private value in audit")
        records=[json.loads(line) for line in audit.splitlines() if line.startswith("{")]
        if p.returncode == 0:
            check(any("operation" in record for record in records),"missing worker audit records")
            check(all(set(r)=={"time","level","msg","component","integration","operation","status"} and
                      r["msg"]=="delegated HTTP call" and r["component"]=="http-broker" for r in records),
                  "unexpected field in caller audit")
            if hasattr(witness,"audit_records"):
                witness.audit_records += len(records)
        for path in (directory/"account").rglob("*"):
            if path.is_file():
                saved=path.read_bytes()
                check(all(v.encode() not in saved for v in TOKENS),"intermediate token persisted in worker account")
        check(p.returncode == 0, "test session: " + audit.splitlines()[-1] if audit else "test session failed")


def invoke(sock,c,*,shell=False,parameters=None,resource=None):
    env={"PATH":os.environ["PATH"],"KIAO_CHANNEL_SOCKET":sock,"PYTHONDONTWRITEBYTECODE":"1"}
    body={"resource":c["resource"] if resource is None else resource,"parameters":c["parameters"] if parameters is None else parameters}
    if shell:
        args=["curl","--disable","--silent","--show-error","--fail-with-body","--unix-socket",sock,
              "--json","@-","http://localhost/delegate/http"]
        body.update(integration=SERVICE,operation=c["id"])
    else:
        args=[sys.executable,str(ROOT/"scripts/client.py"),c["id"]]
    result=subprocess.run(args,input=dumps(body),text=True,capture_output=True,env=env,timeout=20)
    out=result.stdout or result.stderr
    check(all(v not in result.stdout+result.stderr for v in (CLIENT,SECRET,COOKIE,*TOKENS)), "private value in caller output")
    return result.returncode,json.loads(out)


def assert_ok(sock,c,shell=False):
    code,result=invoke(sock,c,shell=shell)
    check(code==0 and result==c["public"],c["id"]+" projection: "+str(code)+" "+str(result)[:250])


def protocol_tests(binary,temp,witness,all_cases,rev):
    by_id={c["id"]:c for c in all_cases}
    op="xray.test.get" if SERVICE=="xray" else "sharepoint.file.get"
    c=by_id[op]
    proved=[]
    gaps=[]
    exchange_evidence={}
    witness.reset(c)
    with session(binary,temp,witness,[c],rev) as (sock,proc,_):
        before=witness.exchanges
        assert_ok(sock,c);assert_ok(sock,c,True)
        check(witness.exchanges==before+1,"token reused inside execution")
        exchange_evidence.update(origineService=witness.origin,origineEmetteur=witness.issuer,
            cheminJeton=witness.token_path,echangesPourDeuxAppels=1,protocole="regional-client-key" if SERVICE=="xray" else "client_credentials",
            audience="origine Xray du droit" if SERVICE=="xray" else "https://graph.microsoft.com/.default")
        foreign={**c["resource"],**({"project":"DEV"} if SERVICE=="xray" else {"drive":"b!Finance"})}
        trials=[]
        for shell in (False,True):
            caller="curl" if shell else "client"
            witness.mode="normal"
            before=len(witness.requests)
            code,reply=invoke(sock,c,resource=foreign,shell=shell)
            check(code and reply.get("status")==403 and len(witness.requests)==before,"foreign resource sent")
            for field in ("authorization","query" if SERVICE=="xray" else "nextLink"):
                check(invoke(sock,c,parameters={field:"unknown"},shell=shell)[1].get("status")==400,"undeclared input")
            check(before==len(witness.requests),"unexpected input sent")
            for mode in ("foreign","echo-secret","echo-token","echo-client"):
                witness.mode=mode
                code,reply=invoke(sock,c,shell=shell)
                check(code and reply=={"status":502,"code":"upstream_failed"},"foreign or reflected result released")
                trials.append({"appelant":caller,"essai":mode,"status":502,"sortiesEtErreursSansIdentifiants":True})
            trials.append({"appelant":caller,"essai":"ressource-hors-droit","status":403,"envois":0})
        witness.privacy_trials=trials
        proved.append("public-client-id-reflection-blocked-both-callers")
        witness.mode="auth-failure"
        check(invoke(sock,c,shell=True)[1].get("status")==502,"upstream auth error")
        witness.mode="expired"
        calls=len(witness.requests)
        for shell in (False,True):
            check(invoke(sock,c,shell=shell)[1].get("status")==502 and len(witness.requests)==calls,
                  "expired exchange reached business service")
            trials.append({"appelant":"curl" if shell else "client","essai":"jeton-emis-expire","status":502,"envois":0})
        exchange_evidence["envoisAvecJetonExpire"]=len(witness.requests)-calls
        witness.mode="normal"
        # JWT exp has whole-second precision. Allow the first request to finish under load.
        witness.lifetime=5
        assert_ok(sock,c)
        n=witness.exchanges
        time.sleep(5.1)
        witness.lifetime=3600
        assert_ok(sock,c)
        check(witness.exchanges==n+1,"no renewal after expiration")
        exchange_evidence["echangesPourRenouvellement"]=witness.exchanges-n
        witness.exchange_evidence=exchange_evidence
        proc.stdin.write('"revoke"\n');proc.stdin.flush()
        check(json.loads(proc.stdout.readline()) is True,"test owner revoke")
        before,calls=witness.exchanges,len(witness.requests)
        for shell in (False,True):
            check(invoke(sock,c,shell=shell)[1].get("status")==403 and witness.exchanges==before and len(witness.requests)==calls,
                  "revoked connection dispatched")
            trials.append({"appelant":"curl" if shell else "client","essai":"revocation","acquittementProprietaire":True,
                           "status":403,"echangesApresRevocation":0,"envois":0})
        proved+=["exchange","cache","rejected-expired-exchange","renewal","revocation","foreign-resource-before-dispatch",
                 "foreign-response","public-secret-and-bearer-reflection","private-response-fields-and-audit"]
    if SERVICE=="xray":
        relation=copy.deepcopy(by_id["xray.plan.add_tests"])
        relation["invalidAllowed"]={"testIssueIds":["10017","90034"]}
        report=copy.deepcopy(by_id["xray.results.import_xray"])
        bad=copy.deepcopy(report["parameters"]["report"])
        bad["tests"].append({"testKey":"DEV-99","status":"PASSED"})
        report["invalidAllowed"]={"report":bad}
        witness.reset(relation)
        with session(binary,temp,witness,[relation,report,c],rev) as (sock,_,_):
            for case in (relation,report):
                code,out=invoke(sock,case,shell=True,parameters=case["invalidAllowed"])
                check(code!=0 and out.get("status")==400 and not witness.requests,"reference outside QA reached service")
            witness.reset(c);witness.mode="partial"
            check(invoke(sock,c,shell=True)[1].get("status")==502,"partial GraphQL data released")
        proved+=["cross-project-link-batch","cross-project-report","partial-graphql-error"]
    else:
        edit=copy.deepcopy(by_id["sharepoint.item.edit"])
        edit["invalidAllowed"]={"fields":{"Payroll":"disallowed"}}
        listing=by_id["sharepoint.page.list"];search=by_id["sharepoint.search.page"]
        witness.reset(edit)
        with session(binary,temp,witness,[edit,listing,search],rev) as (sock,_,_):
            check(invoke(sock,edit,shell=True,parameters=edit["invalidAllowed"])[1].get("status")==400 and not witness.requests,"unapproved column sent")
            witness.mode="stale"
            check(invoke(sock,edit)[1].get("status")==412 and witness.writes==0,"stale Graph update committed")
            witness.reset(listing);witness.mode="paged"
            code,out=invoke(sock,listing)
            check(code==0 and out["items"]==listing["public"]["items"]*2 and len(witness.requests)==2,"continuation retained private")
            witness.reset(listing);witness.mode="foreign-next"
            check(invoke(sock,listing,shell=True)[1].get("status")==502 and len(witness.requests)==1,"foreign continuation")
            witness.reset(search);witness.mode="foreign"
            check(invoke(sock,search)[1].get("status")==502,"foreign indexed hit")
        proved+=["site-bound-hit","unchanged-after-412","unapproved-column","same-site-pagination","foreign-continuation"]
    return proved,gaps


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--session",type=Path,required=True)
    cli.add_argument("--out",type=Path)
    cli.add_argument("--only", nargs="+")
    args=cli.parse_args()
    rev=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()
    listed=list(cases())
    manifest=json.loads((ROOT/"kiao-broker.json").read_text())
    catalogue=json.loads((ROOT/"operations.json").read_text())
    classic={op for op in catalogue if not any(k in manifest["operations"][op] for k in ("artifact","requestBody","preflight"))}
    check(len(listed)==len({c["id"] for c in listed}) and {c["id"] for c in listed}==classic,"JSON oracle coverage")
    legacy=json.loads((ROOT/"tests/legacy-wire.json").read_text())
    chosen=[c for c in listed if not args.only or c["id"] in args.only]
    check(bool(chosen),"no selected cases")
    receipts=[];evidence=[]
    with tempfile.TemporaryDirectory() as d:
        temp=Path(d)
        subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=127.0.0.1",
              "-addext","subjectAltName=IP:127.0.0.1","-keyout",str(temp/"key.pem"),"-out",str(temp/"cert.pem")],
              check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        witness=TestService(("127.0.0.1",0),Handler)
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(temp/"cert.pem",temp/"key.pem")
        witness.socket=tls.wrap_socket(witness.socket,server_side=True)
        witness.exchanges=0;witness.lifetime=3600;witness.faults=[];witness.audit_records=0
        witness.origin=XRAY if SERVICE=="xray" else GRAPH
        witness.issuer=XRAY if SERVICE=="xray" else ISSUER
        witness.token_path="/api/v2/authenticate" if SERVICE=="xray" else "/"+SCOPE["tenant"]+"/oauth2/v2.0/token"
        thread=threading.Thread(target=witness.serve_forever,daemon=True);thread.start()
        try:
            for i in range(0,len(chosen),16):
                batch=chosen[i:i+16]
                with session(args.session,temp,witness,batch,rev) as (sock,_,receipt):
                    receipts.append(receipt)
                    for case in batch:
                        reference_state={}
                        if case.get("etag"):
                            reference_state[case["path"]]={"etag":case["etag"]}
                        record=legacy[case["id"]]
                        check(record["projectionCommune"]==case["public"],case["id"]+" historical projection")
                        wire=record["requete"] if "requete" in record else record["requetes"][-1]
                        check((wire["method"],wire["path"])==(case["method"],case["path"]),case["id"]+" historical route")
                        expected_body=wire.get("body")
                        if case["kind"]=="graphql":
                            variables={k.removeprefix(case["field"]+"_"):v for k,v in expected_body["variables"].items()}
                            if case["id"]=="xray.coverage.get":
                                names={"test":"testId","requirement":"issueId","env":"environment","plan":"testPlan"}
                                variables={names.get(k,k):v for k,v in variables.items()}
                            for key in ("limit","start"):
                                if key in case["variables"] and key not in variables:
                                    match=re.search(r"\b"+key+r":([0-9]+)\b",expected_body["query"])
                                    check(match is not None,case["id"]+" missing historical page bound")
                                    variables[key]=int(match[1])
                            check(variables==case["variables"],case["id"]+" historical variables")
                            if case["mutation"]:
                                expected_body={"variables":variables}
                        else:
                            check(wire.get("query",{})=={k:[v] for k,v in case["query"].items()},case["id"]+" historical REST query")
                            check(expected_body==case["body"],case["id"]+" historical body")
                        if case.get("etag"):
                            check(wire["ifMatch"]==case["etag"],case["id"]+" historical version")
                        apply_effect(case,expected_body,reference_state)
                        for shell in (False,True):
                            witness.reset(case)
                            assert_ok(sock,case,shell)
                            check(not witness.faults,str(witness.faults))
                            check(witness.writes==int(case["mutation"]) and witness.state==reference_state and len(witness.requests)==1,
                                  case["id"]+" business effect differs")
                        evidence.append({"operationId":case["id"],"appelsParClient":1,"mutationsParClient":witness.writes,
                            "appelants":{"client":{"status":200,"envois":1},"curl":{"status":200,"envois":1}},
                            "methode":case["method"],"cheminTemoin":case["path"],"etatCompare":True,
                            "sha256RequeteHistorique":hashlib.sha256(dumps(wire).encode()).hexdigest(),
                            "sha256Projection":hashlib.sha256(json.dumps(case["public"],sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()})
                print(SERVICE,len(evidence),"/",len(chosen),flush=True)
            protocols,gaps=protocol_tests(args.session,temp,witness,listed,rev)
            check(not witness.faults,str(witness.faults))
        finally:
            witness.shutdown();thread.join();witness.server_close()
        proof={"revision":{k:receipts[0][k] for k in ("integration","commit","contractSha256","manifestSha256")},
               "fichiersContrat":receipts[0]["contractFiles"],"appels":["scripts/client.py","curl sur socket Unix"],
               "operations":evidence,"controles":protocols,"echangesTLS":witness.exchanges,"controlesNonSatisfaits":gaps,"confidentialite":witness.privacy_trials,"preuveEchange":witness.exchange_evidence,"lignesAuditVerifiees":witness.audit_records}
        if args.out:
            args.out.write_text(json.dumps(proof,indent=2,sort_keys=True,ensure_ascii=False)+"\n")
        print(SERVICE,len(evidence),"operations;",len(protocols),"controls passed;",len(gaps),"open observations")
if __name__=="__main__":
    main()
