"""Compare all five XML imports against the legacy CLI, independent provider state and R2."""
import copy
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

import qualify as q
from witness import call, digest, encoded, main, service

REFERENCE = {
    "junit": ("properties", ".//property", "value"),
    "nunit": ("properties", ".//property", "value"),
    "xunit": ("traits", ".//trait", "value"),
    "testng": ("attributes", ".//attribute", None),
    "robot": ("tag", ".//tag", None),
}
RUN = next(c for c in q.cases() if c["id"] == "xray.run.get")
LOOKUP = (q.ROOT/"contracts/verify-report-issue.graphql").read_text()


def reset(server):
    server.mode = "normal"
    server.kinds = {"QA-17":"getTests","QA-18":"getTests","QA-22":"getTestPlans","QA-31":"getTestExecutions"}
    server.runs = {"QA-31":{"QA-17":"TODO","QA-18":"FAILED"}}
    server.plans = {"QA-22":set()}
    server.implicit = {}
    server.uploads, server.lookups = [], []


class Imports(q.Handler):
    def handle_call(self):
        s = self.server
        url = urlsplit(self.path)
        if url.path == s.token_path:
            return super().handle_call()
        try:
            assert self.headers["Host"] == q.XRAY and self.headers["Authorization"] == "Bearer "+s.current_token
            assert self.command == "POST"
            raw = self.rfile.read(int(self.headers.get("Content-Length","0")))
            if url.path == "/api/v2/graphql":
                body = json.loads(raw)
                if body["operationName"] == "RunGet":
                    assert body["variables"] == {"id":"run-17"}
                    result = copy.deepcopy(RUN["reply"])
                    result["data"]["getTestRunById"]["status"]["name"] = s.runs["QA-31"]["QA-17"]
                    return self.reply(200,result)
                assert body["operationName"] == "VerifyReportIssue" and body["query"] == LOOKUP
                assert list(body["variables"]) == ["jql"]
                match = re.fullmatch(r"key = (QA-[1-9][0-9]*)",body["variables"]["jql"])
                assert match
                key = match[1]
                s.lookups.append(key)
                kind = s.kinds.get(key)
                if key == "QA-17" and s.mode == "wrong-type":
                    kind = "getTestPlans"
                if key == "QA-17" and s.mode == "missing":
                    kind = None
                project = "OPS" if key == "QA-22" and s.mode == "foreign-project" else "QA"
                parts = {}
                for name in ("getTestExecutions","getTestPlans","getTests"):
                    rows = [{"jira":{"key":key,"project":{"key":project}}}] if name == kind else []
                    parts[name] = {"total":len(rows),"results":rows}
                data = {"data":parts}
                if s.mode == "partial":
                    data["errors"] = [{"message":"unavailable lookup"}]
                return self.reply(200,data)
            fmt = url.path.rsplit("/",1)[-1]
            assert url.path == "/api/v2/import/execution/"+fmt and fmt in REFERENCE
            query = parse_qs(url.query)
            assert query["projectKey"] == ["QA"] and query["testPlanKey"] == ["QA-22"]
            assert self.headers.get("Content-Type") == "text/xml"
            execution = query.get("testExecKey", ["QA-44"])[0]
            tree = ET.fromstring(raw)
            _, selector, attr = REFERENCE[fmt]
            ref = tree.find(selector)
            if ref is None:
                name = (tree.find(".//suite").get("name") if fmt == "robot" else "Spec")+".check"
                key = s.implicit.setdefault(name, "QA-90")
                s.kinds[key] = "getTests"
            else:
                key = ref.get(attr) if attr else ref.text
            assert key in s.kinds and s.kinds[key] == "getTests"
            # Derive the observed result from the document independently of the package.
            if fmt == "junit":
                passed = tree.find(".//failure") is None and tree.find(".//error") is None
            elif fmt == "robot":
                passed = tree.find(".//test/status").get("status") == "PASS"
            else:
                selector, attr, success = {"nunit":(".//test-case","result","Passed"),
                    "xunit":(".//test","result","Pass"),"testng":(".//test-method","status","PASS")}[fmt]
                passed = tree.find(selector).get(attr) == success
            s.kinds[execution] = "getTestExecutions"
            s.runs.setdefault(execution,{})[key] = "PASSED" if passed else "FAILED"
            s.plans["QA-22"].add(execution)
            s.uploads.append({"method":"POST","path":url.path,"query":query,"media":"text/xml","sha256Corps":digest(raw)})
            reported = "QA-32" if s.mode == "wrong-response" else execution
            issue = {"id":"10031" if execution == "QA-31" else "10044", "key":reported}
            reply = {"testExecIssue":{**issue,"self":"https://example.invalid/private"}} if s.wrapped else issue
            self.reply(200, {**reply,"diagnostic":q.SECRET}, cookie=True)
        except Exception as exc:
            s.faults.append(type(exc).__name__+" in XML witness")
            self.reply(500,{})
    do_POST = handle_call


def sample(fmt, raw, scope):
    return {"id":"xray.results.import_"+fmt, "resource":{"scope":scope,"sha256":digest(raw)},
            "parameters":{"payload":encoded(raw)}}


def check_format(binary, temp, server, rev, fmt, old):
    raw = (q.ROOT/"examples"/(fmt+".xml")).read_bytes()
    scope = json.loads((q.ROOT/"examples"/("import-"+fmt+".json")).read_text())["resource"]["scope"]
    normal = sample(fmt, raw, scope)
    wrong_bytes = {"payload":encoded(raw+b"\n")}
    normal["invalidAllowed"] = wrong_bytes
    container = REFERENCE[fmt][0].encode()
    field = rb"<"+container+rb"\b[^>]*>.*?</"+container+rb">"
    implicit = re.sub(field,b"",raw,flags=re.S)
    assert implicit != raw
    extension = re.sub(field,lambda m:m[0]+b"<requirements>QA-34</requirements>",raw,flags=re.S)
    duplicate = re.sub(field,lambda m:m[0]+m[0],raw,flags=re.S)
    without_execution = {k:v for k,v in scope.items() if k!="execution"}
    refused = {
        "foreign-key":sample(fmt,raw.replace(b"QA-17",b"DEV-9"),scope),
        "ungranted-test":sample(fmt,raw.replace(b"QA-17",b"QA-18"),scope),
        "additional-effect":sample(fmt,extension,scope),
        "duplicate-effect":sample(fmt,duplicate,scope),
        "implicit-test-without-grant":sample(fmt,implicit,scope),
        "execution-creation-without-grant":sample(fmt,raw,without_execution),
    }
    identity = "Suite.check" if fmt=="robot" else "Spec.check"
    upsert = sample(fmt,implicit,{**scope,"implicitCases":[identity]})
    create = sample(fmt,raw,{**without_execution,"createExecution":True})
    evidence = {}
    reset(server)
    with q.session(binary,temp,server,[normal,RUN,*refused.values(),upsert,create],rev) as (sock,_,receipt):
        for caller in ("client","curl"):
            reset(server)
            server.wrapped = caller == "curl"
            before = call(sock,server,RUN,caller)["result"]["status"]["name"]
            assert before == "TODO"
            out = (call(sock,server,normal,caller,parameters={},flags=["--report",q.ROOT/"examples"/(fmt+".xml")])
                   if caller=="client" else call(sock,server,normal,caller))
            issue = out.get("testExecIssue",out)
            assert issue == old["projectionHistorique"] and server.uploads == [old["requete"]]
            assert server.lookups == ["QA-31","QA-22","QA-17"]
            after = call(sock,server,RUN,caller)["result"]
            assert after["status"]["name"] == "PASSED" and after["test"]["jira"]["key"] == "QA-17"
            assert after["testExecution"]["jira"]["key"] == "QA-31"
            assert server.runs == {"QA-31":{"QA-17":"PASSED","QA-18":"FAILED"}} and server.plans == {"QA-22":{"QA-31"}}
            neg = {}
            def reject(name,case,status=403,**overrides):
                count = len(server.uploads)
                state = copy.deepcopy((server.runs,server.plans,server.implicit))
                call(sock,server,case,caller,status=status,**overrides)
                assert len(server.uploads)==count and (server.runs,server.plans,server.implicit)==state
                neg[name] = {"status":status,"postImport":0,"mutations":0}
            for name,c in refused.items():
                reject(name,c)
            reject("different-bytes",normal,parameters=wrong_bytes)
            for key,val in (("project","DEV"),("plan","DEV-22"),("execution","DEV-31")):
                reject("foreign-"+key,normal,resource={**normal["resource"],"scope":{**scope,key:val}})
            for mode,code in (("missing",403),("wrong-type",403),("foreign-project",403),("partial",502)):
                server.mode=mode
                reject(mode,normal,code)
            # A refused response does not undo a POST. Read its effect without retrying it.
            server.mode="wrong-response"
            count=len(server.uploads)
            call(sock,server,normal,caller,status=502)
            assert len(server.uploads)==count+1 and call(sock,server,RUN,caller)["result"]["status"]["name"]=="PASSED"
            server.mode="normal"
            count=len(server.uploads)
            call(sock,server,upsert,caller)
            call(sock,server,upsert,caller)
            assert server.implicit=={identity:"QA-90"} and server.runs["QA-31"]["QA-90"]=="PASSED"
            created = call(sock,server,create,caller)
            assert created.get("testExecIssue",created)["key"]=="QA-44"
            assert len(server.uploads)==count+3 and server.runs["QA-44"]=={"QA-17":"PASSED"} and "QA-44" in server.plans["QA-22"]
            assert server.runs["QA-31"]["QA-18"]=="FAILED"
            evidence[caller]={"historique":issue,"formeFournisseur":"testExecIssue" if server.wrapped else "key",
                "sha256OctetsRecus":digest(raw),"octets":len(raw),"postInitial":1,
                "lecturesTypeProjet":["QA-31","QA-22","QA-17"],"planRelu":"QA-22","executionRelue":"QA-31",
                "runRelu":["TODO","PASSED"],"autreRun":"FAILED","refusAvantEnvoi":neg,
                "projectionIncoherente":{"status":502,"post":1,"relecture":"PASSED"},
                "creationAccordee":{"execution":"QA-44","testImplicite":"QA-90","identite":identity,"upserts":2,"testsCrees":1}}
    return evidence,{k:receipt[k] for k in ("integration","commit","contractSha256","manifestSha256")}


def run(binary,rev):
    """Revoke ungranted effects before the import and re-read allocated runs on a stateful witness."""
    legacy=json.loads((q.ROOT/"tests/legacy-wire.json").read_text())
    operations={}
    with service(Imports) as (temp,server):
        for fmt in REFERENCE:
            op="xray.results.import_"+fmt
            operations[op],receipt=check_format(binary,temp,server,rev,fmt,legacy[op])
            print(fmt,"ok",flush=True)
        return {"revision":receipt,"operations":operations,"echangesTLS":server.exchanges,
                "lignesAuditVerifiees":server.audit_records}

if __name__=="__main__":
    main(run)
