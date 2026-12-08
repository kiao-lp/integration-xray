"""Wire formats for the eight result imports, the asynchronous job and feature export."""
from contract import ROOT, array, choice, equal, fixed, integer, obj, parameter, resource, string


def report_lookup(pkg, project):
    key = string(48, r"^[A-Z][A-Z0-9_]*-[1-9][0-9]*$")
    jql = string(60, "^key = " + project + r"-[1-9][0-9]*$")
    query = (ROOT / "contracts/verify-report-issue.graphql").read_text()
    issue = obj({"jira": obj({"key": key, "project": obj({"key": string(32)})})})
    group = obj({"total": integer(0, 1000000), "results": array(issue, 1)})
    fields = {"tests": "getTests", "executions": "getTestExecutions", "plans": "getTestPlans"}
    # Any errors member causes the private lookup to fail closed in R2.
    errors = array(obj({}, [], open=True), 8)
    dataset = obj({field: group for field in fields.values()})
    pkg.operation("verifyReportIssue", "POST", "/api/v2/graphql", file="contracts/verify-report.json",
        internal=True, resource_schema=obj({"jql": jql}),
        body=obj({"operationName": fixed("VerifyReportIssue"), "query": fixed(query), "variables": obj({"jql": jql})}),
        bindings={"body#/operationName": fixed("VerifyReportIssue"), "body#/query": fixed(query),
                  "body#/variables/jql": resource("jql")},
        response=obj({"data": dataset, "errors": errors}, ["data"], open=True),
        public=obj({**{name: group for name in fields}, "errors": errors}, list(fields)),
        select={**{name: "/data/" + field for name, field in fields.items()}, "errors": "/errors"})


def add_imports(pkg, scope):
    project = scope["project"]
    keys = scope["issues"]
    text = string(1024)
    test = choice(keys["test"])
    execution = choice(keys["execution"])
    plan = choice(keys["plan"])
    env = choice(scope["environments"])
    status = choice(scope["statuses"])
    provider_issue = obj({"id":string(19,r"^[1-9][0-9]*$"), "key":execution}, ["key"], open=True)
    result = obj({**provider_issue["properties"],"testExecIssue":provider_issue}, [], open=True)
    result["oneOf"] = [{"required":["key"]},{"required":["testExecIssue"]}]
    result_public = obj(result["properties"], [])
    ids = {"key":"/key","id":"/id","testExecIssue":"/testExecIssue"}
    def post(name, route, schema, source, **kw):
        pkg.operation(name,"POST","/api/v2/import/" + route,body=schema,bindings={"body#":source},
            response=result,public=result_public,select=ids,**kw)

    info = obj({"project":fixed(project),"testPlanKey":plan,"testEnvironments":array(env,10,1)}, ["project"])
    recorded = obj({"testKey":test,"status":status,"comment":text},["testKey","status"])
    def report(item):
        return obj({"testExecutionKey":execution,"tests":array(item,64,1),"info":info},["testExecutionKey","tests"])
    post("results.import_xray","execution",report(recorded),parameter("report"),resources={"allowCreateTests":fixed(False)})
    # Test creation has its own operation and grant; the normal result writer cannot supply testInfo.
    test_info = obj({"projectKey":fixed(project),"summary":string(255),"type":choice(["Manual","Generic","Cucumber"])})
    new_test = obj({"testInfo":test_info,"status":status})
    post("results.import_xray_create","execution",report(new_test),parameter("report"),
         resources={"allowCreateTests":fixed(True)},file="contracts/import-create.json")
    tags = ["@TEST_" + k for k in keys["test"]] + ["@TESTEXEC_" + k for k in keys["execution"]] + ["@REQ_" + k for k in keys["requirement"]]
    tag = obj({"name":choice(tags),"line":integer(0,100000)}, ["name"])
    cucumber_tags = array(tag,12,1)
    cucumber_tags["contains"] = obj({"name":choice(["@TEST_" + k for k in keys["test"]])},["name"],open=True)
    tag_names = choice([t[1:] for t in tags])
    behave_tags = array(tag_names,12,1)
    behave_tags["contains"] = choice(["TEST_" + k for k in keys["test"]])
    step = obj({"keyword":string(24),"name":text,"line":integer(0,100000),"result":obj(
        {"status":choice(["passed","failed","skipped","undefined","pending"]),"duration":{"type":"number","minimum":0,"maximum":1000000000000}},
        ["status"])},["keyword","name","result"])
    for fmt in ("cucumber","behave"):
        is_cucumber = fmt == "cucumber"
        checked_tags = cucumber_tags if is_cucumber else behave_tags
        scenario = obj({"keyword":string(32),"type":choice(["scenario"]),"id":string(256),"name":text,
            "tags":checked_tags,"steps":array(step,64,1),"line":integer(0,100000)},["name","tags","steps"])
        feature = obj({"name":text,"keyword":string(24),"uri":string(180,r"^[a-zA-Z0-9_./-]+$"),
            "id":string(256),"tags":array(tag if is_cucumber else tag_names,12,1), "elements":array(scenario,32,1)},
            ["name","tags","elements"])
        feature["properties"]["tags"]["contains"] = (obj({"name":choice(["@TESTEXEC_" + k for k in keys["execution"]])},["name"],open=True)
            if is_cucumber else choice(["TESTEXEC_" + k for k in keys["execution"]]))
        post("results.import_" + fmt,"execution/" + fmt,array(feature,16,1),parameter("report"))
    report_lookup(pkg, project)
    xml_roots = {"junit": ["testsuite", "testsuites"], "nunit": ["test-run", "test-results"],
                 "xunit": ["assembly", "assemblies"], "testng": ["testng-results"], "robot": ["robot"]}
    xml_scope = obj({"project": fixed(project), "execution": execution, "plan": plan, "tests": array(test, 32),
                     "implicitCases": array(string(255), 32), "createExecution": {"type": "boolean"}},
                    ["project", "tests", "implicitCases", "createExecution"])
    digest = string(64, r"^[0-9a-f]{64}$")
    exec_info = obj({"key": string(48, "^" + project + r"-[1-9][0-9]*$"),
                     "id": string(19, r"^[1-9][0-9]*$")}, ["key"])
    xml_public = {**exec_info["properties"], "testExecIssue": exec_info}
    xml_result = obj({**xml_public, "testExecIssue": {**exec_info, "additionalProperties": True}}, [], open=True)
    xml_result["oneOf"] = [{"required": ["key"]}, {"required": ["testExecIssue"]}]
    for fmt, roots in xml_roots.items():
        params = [("query", q, schema, resource("scope/" + field), q == "projectKey") for q, field, schema in
                  [("projectKey", "project", fixed(project)), ("testExecKey", "execution", execution), ("testPlanKey", "plan", plan)]]
        params.append(("query", "testEnvironments", env, parameter("environment"), False))
        native = {"mediaType": "text/xml", "maxBytes": 32768, "base64urlFromParameters": "/payload",
                  "sha256FromResource": "/sha256", "xmlRoots": roots,
                  "xmlReport": {"format": fmt, "scopeFromResource": "/scope", "lookupOperation": "xray.verifyReportIssue"}}
        pkg.operation("results.import_" + fmt, "POST", "/api/v2/import/execution/" + fmt,
            resource_schema=obj({"scope": xml_scope, "sha256": digest}), params=params,
            body={"type": "string", "maxLength": 32768}, request_media="text/xml", native=native,
            response=xml_result, public=obj(xml_public, []), select=ids)
    bulk = obj({"testtype":choice(["Manual","Generic","Cucumber"]),
        "fields":obj({"project":obj({"key":fixed(project)}),"summary":string(255)}),
        "steps":array(obj({"action":text,"data":text,"result":text},["action"]),32)},["testtype","fields"])
    job = string(128,r"^[a-zA-Z0-9_-]+$")
    pkg.operation("tests.bulk_import","POST","/api/v2/import/test/bulk",resources={"allowCreateTests":fixed(True)},
        body=array(bulk,1000,1),bindings={"body#":parameter("tests")},
        response=obj({"jobId":job},open=True), public=obj({"jobId":job}), select={"jobId":"/jobId"})
    row = obj({"key":string(48,"^" + project + r"-[1-9][0-9]*$")},open=True)
    progress = obj({"status":string(64),"progressValue":integer(0,100),"result":obj({"issues":array(row,1000)},[],open=True)},["status"],open=True)
    pkg.operation("import_job.get","GET","/api/v2/import/test/bulk/{job}/status",
        resources={"job":choice(scope["jobs"])},params=[("path","job",job,resource("job"),True)],
        response=progress,public=obj({"status":string(64),"progressValue":integer(0,100),"issues":array(row,1000)},["status"]),
        select={"status":"/status","progressValue":"/progressValue","issues":"/result/issues"})
    keys_expr = "(?:" + "|".join(keys["test"]) + ")"
    query_keys = string(256,"^" + keys_expr + "(?:;" + keys_expr + "){0,15}$")
    digest = string(64,r"^[0-9a-f]{64}$")
    artifact = {"mediaType":"application/octet-stream","maxBytes":1048576,"sha256FromResource":"/sha256"}
    for name,field,selector in [("features.export","keys",query_keys),
                                ("features.export_filter","filter",choice(scope["filters"]))]:
        pkg.operation(name,"GET","/api/v2/export/cucumber",resources={field:selector,"sha256":digest},
            file="openapi.json" if field=="keys" else "contracts/export-filter.json",
            params=[("query",field,selector,resource(field),True)],response={"type":"string","format":"binary"},
            response_media=artifact["mediaType"],artifact=artifact)
