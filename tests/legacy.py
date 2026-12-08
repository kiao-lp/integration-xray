"""Capture the versioned legacy commands on memory-only HTTP fixtures."""
import argparse
import hashlib
import io
import json
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from zipfile import ZipFile

sys.dont_write_bytecode=True
from cases import cases,ISSUES


def write(root,name,data):
    path=root/name
    if isinstance(data,bytes):
        path.write_bytes(data)
    else:
        path.write_text(data if isinstance(data,str) else json.dumps(data))
    return str(path)


def arguments(case,root):
    _,kind,act=case["id"].split(".",2)
    variables=case.get("variables",{})
    pars=case["parameters"]
    if kind in ISSUES:
        iid=ISSUES[kind][1]
        if act=="search":return ["search",kind,"--jql","project = QA","--limit","2"]
        if act=="get":return ["get",kind,iid]
        if act=="create":
            out=["create",kind,"QA","Checkout"]
            return out+(["--type","Manual","--steps",write(root,"steps",pars["steps"])] if kind=="test" else [])
        if act.startswith("related_"):
            return ["related",kind,iid,act.removeprefix("related_"),"--limit","2"]
        field,prop=act.split("_",1)
        if field=="set":
            value=next(iter(pars.values()))
            if kind=="precondition":value=next(iter(value.values()))
            if prop=="type":value=value["name"]
            if prop in ("definition","gherkin"):value=write(root,prop,value)
            return ["edit",kind,iid,"--"+prop,value]
        return ["link",field,kind,iid,prop,*next(iter(pars.values()))]
    if kind=="project":return ["project","QA"]
    if kind in ("status","step_status"):return ["statuses","10000"]+(["--steps"] if kind=="step_status" else [])
    if kind=="step":
        return ["step",act,"10017" if act=="add" else "step-1"]+([write(root,"step",pars["step"])] if act!="remove" else [])
    if kind=="folder":
        extra={"tests":["--limit","2"],"rename":["Review"],"move":["/Release"]}.get(act,[])
        return ["folder",act,"10000","/Checkout",*extra]
    if kind=="coverage":
        document='query Coverage($test:String!,$requirement:String!,$plan:String!,$version:String!,$env:String!){getTest(issueId:$test){issueId jira(fields:["key","summary","project"]) status(version:$version,environment:$env,testPlan:$plan){name}} getCoverableIssue(issueId:$requirement){issueId jira(fields:["key","summary","project"]) status(version:$version,environment:$env,testPlan:$plan,isFinal:true){name}}}'
        return ["graphql",write(root,"coverage.graphql",document),"--variables",write(root,"coverage.json",
            {"test":"10017","requirement":"10034","plan":"10022","version":"1.0","env":"chrome"})]
    if kind=="run":
        if act=="list":return ["runs","--test","10017","--limit","2"]
        if act=="get":return ["run","run-17","--details"]
        if act.startswith("set_"):
            prop=act[4:];return ["record","run-17","--"+prop,pars[prop]]
        if act=="record_step":return ["record-step","run-17","step-1","--status","PASSED","--actual-result","Cart visible"]
        if act.endswith("_defects"):return ["defects",act.split("_")[0],"run-17","QA-34"]
        return ["evidence","run-17",write(root,"cart.txt",b"cart")]
    if kind=="results":
        fmt="xray" if act=="import_xray_create" else act.removeprefix("import_")
        return ["import-results",fmt,write(root,"report",pars["report"])]
    if kind=="tests":return ["import-tests",write(root,"bulk",pars["tests"])]
    return ["import-status","job-1","--details"]


def normalize(case,old):
    _,kind,op=case["id"].split(".",2)
    if "items" in old and "total" in old:
        return {"result":{"start":case["parameters"]["start"],"total":old["total"],"results":old["items"]}}
    if kind in ("status","step_status"):
        return {"result":old["items"]}
    if kind=="run" and op=="record_step":
        return {"result":{k:v for k,v in old.items() if k not in ("runId","stepId")}}
    if kind=="coverage":
        return {"test":old["getTest"],"requirement":old["getCoverableIssue"]}
    if kind=="import_job":
        return {"status":old["status"],"issues":old["result"]["issues"]}
    if kind=="results":
        return old if "key" in case["public"] else {"testExecIssue":old}
    if kind=="tests" or set(old)=={"result"}:
        return old
    return {"result":old}


class Wire:
    def __init__(self,reply):
        self.reply=reply
        self.records=[]
    def open(self,req,timeout):
        u=urlsplit(req.full_url)
        content=req.get_header("Content-type")
        body=req.data
        record={"method":req.method if hasattr(req,"method") else req.get_method(),"path":u.path,
                "query":parse_qs(u.query),"media":content}
        if content=="application/json":record["body"]=json.loads(body)
        elif body is not None:record["sha256Corps"]=hashlib.sha256(body).hexdigest()
        self.records.append(record)
        return io.BytesIO(self.reply if isinstance(self.reply,bytes) else json.dumps(self.reply).encode())


def capture(source):
    sys.path.insert(0,str(source/"scripts"))
    import xray
    from xray_client import XrayClient
    evidence={}
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        def replay(argv,reply):
            wire=Wire(reply)
            client=XrayClient()
            client.base="https://eu.xray.cloud.getxray.app/api/v2";client.token="fixture"
            client.opener=wire
            args=xray.parser().parse_args(argv)
            output=args.handler(client,args)
            assert len(wire.records)==1
            return wire.records[0],output
        for case in cases():
            record,old=replay(arguments(case,root),case["reply"])
            check=normalize(case,old)
            assert check==case["public"], (case["id"],check,case["public"])
            assert (record["method"],record["path"])==(case["method"],case["path"]),case["id"]
            if case["kind"]=="graphql":
                assert case["field"] in record["body"]["query"]
            elif "body" in record:
                assert record["body"]==case["body"]
            evidence[case["id"]]={"requete":record,"projectionCommune":check}
        roots={"junit":"testsuite","nunit":"test-run","xunit":"assemblies","testng":"testng-results","robot":"robot"}
        for fmt,tag in roots.items():
            xml=("<"+tag+' name="QA-17"/>').encode()
            record,out=replay(["import-results",fmt,write(root,fmt,xml),"--project","QA","--execution","QA-31"],
                              {"id":"10031","key":"QA-31"})
            assert record["sha256Corps"]==hashlib.sha256(xml).hexdigest() and record["media"]=="text/xml"
            evidence["xray.results.import_"+fmt]={"requete":record,"projectionHistorique":out}
        buf=io.BytesIO()
        from zipfile import ZipInfo
        with ZipFile(buf,"w") as z:
            z.writestr(ZipInfo("cart.feature",(2020,1,1,0,0,0)),b"Feature: Checkout\n")
        archive=root/"features.zip"
        record,_=replay(["export-cucumber",str(archive),"--keys","QA-17","QA-18"],buf.getvalue())
        assert archive.read_bytes()==buf.getvalue()
        evidence["xray.features.export"]={"requete":record,"sha256ZIP":hashlib.sha256(archive.read_bytes()).hexdigest()}
        target=root/"filtered.zip"
        record,_=replay(["export-cucumber",str(target),"--filter","10500"],buf.getvalue())
        evidence["xray.features.export_filter"]={"requete":record,"sha256ZIP":hashlib.sha256(target.read_bytes()).hexdigest()}
    return evidence


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("output",type=Path)
    args=p.parse_args()
    args.output.write_text(json.dumps(capture(args.source.resolve()),indent=2,ensure_ascii=False)+"\n")
