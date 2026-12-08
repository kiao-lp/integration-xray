"""Semantic wire oracle for the Xray commands from the M1 inventory.

Fields, arguments and result shapes here are independent of the package generator.
The legacy request is replayed against a freshly reset service by the parity runner.
"""
PROJECT = "QA"
ISSUES = {"test":("Test","10017","QA-17"),"precondition":("Precondition","10021","QA-21"),
          "set":("TestSet","10020","QA-20"),"plan":("TestPlan","10022","QA-22"),
          "execution":("TestExecution","10031","QA-31"),"requirement":("CoverableIssue","10034","QA-34")}
READ = {"test":"test","precondition":"precondition","set":"testSet","plan":"testPlan",
        "execution":"testExecution","requirement":"coverableIssue"}


def issue(kind):
    _, iid, key = ISSUES[kind]
    return {"issueId":iid, "jira":{"key":key,"summary":"Checkout","project":{"key":PROJECT}}}


def page(items, start=0, total=None):
    return {"start":start,"total":len(items) if total is None else total,"results":items}


def gql(op, target, r, p, variables, returned, *, result=None, mutation=False, other=None):
    upstream = {"data":{target:returned,**(other or {})}}
    return {"id":"xray."+op,"resource":{"project":PROJECT,**r},"parameters":p,"kind":"graphql",
            "method":"POST","path":"/api/v2/graphql","query":{},"field":target,"variables":variables,
            "mutation":mutation,"reply":upstream,"public":result if result is not None else {"result":returned}}


def rest(op, method, path, r, p, body, response, public, *, query=None):
    return {"id":"xray."+op,"resource":{"project":PROJECT,**r},"parameters":p,"kind":"rest","method":method,
            "path":"/api/v2"+path,"query":query or {},"body":body,"reply":response,"public":public,"mutation":method=="POST"}


def cases():
    paging={"start":0,"limit":2}
    references = {"test":["preconditions","sets","plans","executions","requirements","runs"],
        "plan":["tests","executions"],"execution":["tests","plans","runs"],"set":["tests"],
        "precondition":["tests"],"requirement":["tests"]}
    relation_fields={"sets":"testSets","plans":"testPlans","executions":"testExecutions","requirements":"coverableIssues","runs":"testRuns"}
    run={"id":"run-17","status":{"name":"PASSED"},"test":issue("test"),"testExecution":issue("execution")}
    for kind,(native,iid,_) in ISSUES.items():
        base=issue(kind)
        getter="get"+native
        yield gql(kind+".search", getter+"s", {},paging,{"jql":"project = QA",**paging},page([base]))
        yield gql(kind+".get",getter,{"issueId":iid},{},{"issueId":iid},base)
        if kind!="requirement":
            data={"jira":{"fields":{"summary":"Checkout","project":{"key":"QA"}}}}
            if kind=="test":
                data.update({"steps":[{"action":"Open checkout","result":"Cart visible"}],"testType":{"name":"Manual"}})
            yield gql(kind+".create","create"+native,{},data,data,{READ[kind]:base},mutation=True)
        for target in references[kind]:
            field=relation_fields.get(target,target)
            value=page([run if target=="runs" else issue(target[:-1])])
            yield gql(kind+".related_"+target,getter,{"issueId":iid},paging,{"issueId":iid,**paging},
                      {**base,field:value},result={"result":value})
    for name,field,var,value in [
        ("type","updateTestType","testType",{"name":"Manual"}),("gherkin","updateGherkinTestDefinition","gherkin","Feature: Checkout"),
        ("definition","updateUnstructuredTestDefinition","unstructured","Cart visible"),("folder","updateTestFolder","folderPath","/Release")]:
        yield gql("test.set_"+name,field,{"issueId":"10017"},{var:value},{"issueId":"10017",var:value},
                  "ok" if name=="folder" else issue("test"),mutation=True)
    for name,var,value in [("type","preconditionType",{"name":"Manual"}),("definition","definition","Cart open"),("folder","folderPath","/Release")]:
        yield gql("precondition.set_"+name,"updatePrecondition",{"issueId":"10021"},{"data":{var:value}},
                  {"issueId":"10021","data":{var:value}},issue("precondition"),mutation=True)
    for kind,targets in {"set":["tests"],"plan":["tests","executions"],"execution":["tests","environments"],"precondition":["tests"]}.items():
        for target in targets:
            for action,direction in [("add","To"),("remove","From")]:
                noun,var,ret,values={"tests":("Tests","testIssueIds","addedTests",["10017"]),
                   "executions":("TestExecutions","testExecIssueIds","addedTestExecutions",["10031"]),
                   "environments":("TestEnvironments","testEnvironments","associatedTestEnvironments",["chrome"])}[target]
                source={"issueId":ISSUES[kind][1]}
                yield gql(kind+"."+action+"_"+target,action+noun+direction+ISSUES[kind][0],source,{var:values},
                          {**source,var:values},{ret:values} if action=="add" else "ok",mutation=True)
    def simple(op,field,r,p,reply,**kw):
        return gql(op,field,r,p,{**r,**p},reply,**kw)
    yield gql("project.get","getProjectSettings",{},{},{"projectIdOrKey":PROJECT},
              {"projectId":"10000","testCoverageSettings":{"coverableIssueTypeIds":["10001"],"issueLinkTypeId":"10002","issueLinkTypeDirection":"inward"}})
    for op,field in [("status.list","getStatuses"),("step_status.list","getStepStatuses")]:
        yield simple(op,field,{"projectId":"10000"},{},[{"name":"PASSED"}])
    yield simple("step.add","addTestStep",{"issueId":"10017"},{"step":{"action":"Checkout"}},{"id":"step-1"},mutation=True)
    for verb,field in [("update","updateTestStep"),("remove","removeTestStep")]:
        data={"step":{"action":"Open cart"}} if verb=="update" else {}
        yield gql("step."+verb,field,{"testId":"10017","stepId":"step-1"},data,{"stepId":"step-1",**data},
                  {"warnings":[]} if verb=="update" else "ok",mutation=True)
    folder={"projectId":"10000","path":"/Checkout"}
    row={"name":"Checkout","path":"/Checkout","testsCount":1}
    yield simple("folder.get","getFolder",folder,{},row)
    yield simple("folder.tests","getTests",{"projectId":"10000","folder":{"path":"/Checkout","includeDescendants":False}},paging,page([issue("test")]))
    for verb,r,p in [("create",folder,{}),("rename",folder,{"newName":"Review"}),("move",{**folder,"destinationPath":"/Release"},{})]:
        yield simple("folder."+verb,verb+"Folder",r,p,{"folder":row},mutation=True)
    yield simple("run.list","getTestRuns",{"testIssueIds":["10017"]},paging,page([run]))
    yield simple("run.get","getTestRunById",{"id":"run-17"},{},{**run,"steps":[{"id":"step-1","actualResult":"Cart visible"}]})
    for prop,val in [("status","PASSED"),("comment","Reviewed")]:
        yield simple("run.set_"+prop,"updateTestRun"+prop.title(),{"id":"run-17"},{prop:val},val,mutation=True)
    yield simple("run.record_step","updateTestRunStep",{"testRunId":"run-17","stepId":"step-1"},
                 {"updateData":{"actualResult":"Cart visible","status":"PASSED"}},{"warnings":[]},mutation=True)
    for verb,field in [("add","addDefectsToTestRun"),("remove","removeDefectsFromTestRun")]:
        yield simple("run."+verb+"_defects",field,{"id":"run-17"},{"issues":["QA-34"]},
                     {"addedDefects":["QA-34"]} if verb=="add" else "ok",mutation=True)
    yield simple("run.add_evidence","addEvidenceToTestRun",{"id":"run-17"},
                 {"evidence":[{"filename":"cart.txt","mimeType":"text/plain","data":"Y2FydA=="}]},{"addedEvidence":["evidence-1"]},mutation=True)
    r={"issueId":"10034","testId":"10017","testPlan":"10022"}
    p={"environment":"chrome","version":"1.0"}
    requirement={**issue("requirement"),"status":{"name":"COVERED"}}
    test={**issue("test"),"status":{"name":"PASSED"}}
    yield gql("coverage.get","getCoverableIssue",r,p,{**r,**p},requirement,other={"getTest":test},result={"requirement":requirement,"test":test})
    recorded={"testKey":"QA-17","status":"PASSED"}
    created={"testInfo":{"projectKey":PROJECT,"summary":"Checkout","type":"Manual"},"status":"PASSED"}
    reply={"id":"10031","key":"QA-31"}
    for suffix,item,create in [("xray",recorded,False),("xray_create",created,True)]:
        body={"testExecutionKey":"QA-31","tests":[item]}
        yield rest("results.import_"+suffix,"POST","/import/execution",{"allowCreateTests":create},{"report":body},body,reply,reply)
    for fmt in ("cucumber","behave"):
        def tag(name):
            return {"name":"@"+name} if fmt=="cucumber" else name
        body=[{"name":"Checkout","tags":[tag("TESTEXEC_QA-31")],"elements":[{"name":"Cart","tags":[tag("TEST_QA-17")],
                  "steps":[{"keyword":"Then","name":"Cart visible","result":{"status":"passed"}}]}]}]
        yield rest("results.import_"+fmt,"POST","/import/execution/"+fmt,{},{"report":body},body,{"testExecIssue":reply},{"testExecIssue":reply})
    tests=[{"testtype":"Manual","fields":{"summary":"Cart","project":{"key":PROJECT}}}]
    yield rest("tests.bulk_import","POST","/import/test/bulk",{"allowCreateTests":True},{"tests":tests},tests,{"jobId":"job-1"},{"jobId":"job-1"})
    reply={"status":"successful","result":{"issues":[{"key":"QA-17"}],"errors":[]}}
    yield rest("import_job.get","GET","/import/test/bulk/job-1/status",{"job":"job-1"},{},None,reply,
               {"status":"successful","issues":[{"key":"QA-17"}]})
