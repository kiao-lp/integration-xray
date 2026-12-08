"""Compile one approved selection and variable schema per Xray operation."""
import json
import re

from contract import ROOT, Package, array, choice, equal, fixed, integer, obj, parameter, resource, save, string

cfg = json.loads((ROOT / "examples/scope.json").read_text())
project = cfg["project"]
assert re.fullmatch(r"[A-Z][A-Z0-9_]{0,31}", project)
assert re.fullmatch(r"[1-9][0-9]{0,18}", cfg["projectId"])
issue_map = cfg["issues"]
for mapping in issue_map.values():
    assert mapping and all(re.fullmatch(project + r"-[1-9][0-9]{0,12}", k) and
                           re.fullmatch(r"[1-9][0-9]{0,18}", v) for k, v in mapping.items())

regions = {r: ("" if r == "global" else r + ".") + "xray.cloud.getxray.app" for r in ("global", "us", "eu", "au")}
region = cfg["region"]
package = Package("xray", "xrayBearer", {"type": "http", "scheme": "bearer"},
                  "https://" + regions[region], {"project": fixed(project)}, "0.1.0")
project_id = fixed(cfg["projectId"])
number = string(19, r"^[1-9][0-9]{0,18}$")
key = string(48, "^" + project + r"-[1-9][0-9]{0,12}$")
word = string(128)
text = {"type": "string", "maxLength": 8192}
start = integer(0, 10000)
limit = integer(1, 50)
folder = choice(cfg["folders"])
env = choice(cfg["environments"])
state = choice(cfg["statuses"])
run_id = choice(cfg["runs"])
step_id = choice(cfg["steps"])
job_id = choice(cfg["jobs"])
identity = 'issueId jira(fields:["key","summary","project"])'
kinds = {"test": "Test", "set": "TestSet", "plan": "TestPlan", "execution": "TestExecution",
         "precondition": "Precondition", "requirement": "CoverableIssue"}
fields = {"test": "testType{name} status{name}", "precondition": "preconditionType{name}",
          "execution": "testEnvironments", "requirement": "status(isFinal:true){name}"}
details = {"test": "steps{id action data result} gherkin unstructured folder{path}",
           "precondition": "definition folder{path}"}
types = {}


def shape(props, *required):
    return obj(props, list(required), open=True)


def define(name, value):
    types[name] = value
    return {"$ref": "types.json#/$defs/" + name}


def ids(kind):
    return choice(issue_map[kind].values())


def issue_keys(kind):
    return choice(issue_map[kind].keys())


def optional(value):
    return {**value, "type": [value["type"], "null"]}


def r(name, typ, schema):
    return (name, typ, schema, resource(name))


def p(name, typ, schema):
    return (name, typ, schema, parameter(name))


def public_result(value):
    return obj({"result": value})


name_obj = shape({"name": word}, "name")
jira = shape({"key": key, "summary": text, "project": shape({"key": fixed(project)}, "key")}, "key", "project")
manual = obj({"action": text, "data": text, "result": text}, ["action"])
step = shape({"id": word, "action": text, "data": text, "result": text}, "id")
issue = define("Issue", shape({"issueId": number, "jira": jira, "testType": name_obj, "status": name_obj,
    "preconditionType": name_obj, "testEnvironments": array(word), "steps": array(step, 100),
    "gherkin": optional(text), "unstructured": optional(text), "definition": optional(text),
    "folder": optional(shape({"path": folder}, "path"))}, "issueId", "jira"))
run_fields = f"id status{{name}} test{{{identity}}} testExecution{{{identity}}}"
run = define("Run", shape({"id": word, "status": name_obj, "test": issue, "testExecution": issue,
    "comment": optional(text), "steps": array(shape({"id": word, "status": name_obj, "actualResult": optional(text)}, "id")),
    "defects": array(key)}, "id", "test", "testExecution"))
folder_row = define("Folder", shape({"name": text, "path": folder, "issuesCount": integer(0, 1000000),
                                      "testsCount": integer(0, 1000000), "preconditionsCount": integer(0, 1000000)},"path"))
warnings = array(text)
update_result = shape({"warnings": warnings})
pagination = [p("start", "Int!", start), p("limit", "Int!", limit)]
collection = "total start results"


def page(items):
    return shape({"total": integer(0, 2147483647), "start": start, "results": array(items)}, "total", "start", "results")


def gql(name, field, variables, selection, result, *, mutation=False, args=None, extra=None,
        checks=(), selected=None, public=None):
    # Optional GraphQL variables are omitted from the JSON variables object.
    opname = "".join(s.title() for s in name.replace("_", ".").split("."))
    declarations = ", ".join("$" + var + ": " + typ for var, typ, _, _ in variables)
    invocation = args if args is not None else ", ".join(var + ": $" + var for var, _, _, _ in variables)
    call = field + ("(" + invocation + ")" if invocation else "") + (" { " + selection + " }" if selection else "")
    document = ("mutation " if mutation else "query ") + opname + "(" + declarations + ") { " + call + " }"
    var_schema = obj({var: schema for var, _, schema, _ in variables}, [var for var, typ, _, _ in variables if typ.endswith("!")])
    body = obj({"query": fixed(document), "operationName": fixed(opname), "variables": var_schema})
    bindings = {"body#/query": fixed(document), "body#/operationName": fixed(opname)}
    resources = dict(extra or {})
    for var, _, schema, source in variables:
        bindings["body#/variables/" + var] = source
        if "fromResource" in source:
            resources[source["fromResource"][1:]] = schema
    prefix = "/data/" + field.split("(", 1)[0]
    response = shape({"data": shape({field: result}, field), "errors": array({}, 0)}, "data")
    package.operation(name, "POST", "/api/v2/graphql", file="contracts/" + name + ".json",
        resources=resources, bindings=bindings, body=body, response=response,
        public=public or public_result(result), select=selected or {"result": prefix},
        equals=[equal(prefix + pointer, prop) for pointer, prop in checks])


def issue_ops():
    lookup = [("jql", "String!", fixed("project = " + project), fixed("project = " + project))]
    for kind, gql_type in kinds.items():
        getter = "get" + gql_type
        ref = r("issueId", "String!", ids(kind))
        view = identity + " " + fields.get(kind, "")
        gql(kind + ".search", getter + "s", lookup + [p("issueIds", "[String]", array(ids(kind), 50, 1))] + pagination,
            collection + " { " + view + " }", page(issue))
        gql(kind + ".get", getter, [ref], view + " " + details.get(kind, ""), issue, checks=[("/issueId","issueId")])
        if kind == "requirement":
            continue
        jira_input = obj({"fields": obj({"project": obj({"key": fixed(project)}), "summary": string(255),
                                          "labels": array(word, 12)}, ["project", "summary"])})
        variables = [p("jira", "JSON!", jira_input)]
        if kind == "test":
            variables += [p("testType", "UpdateTestTypeInput", obj({"name": word})), p("steps","[CreateStepInput]",array(manual, 20, 1)),
                          p("gherkin","String",text),p("unstructured","String",text),
                          p("preconditionIssueIds","[String]",array(ids("precondition"),20,1))]
        else:
            variables += [p("testIssueIds","[String]",array(ids("test"),20,1))]
        if kind == "precondition":
            variables += [p("preconditionType", "UpdatePreconditionTypeInput", obj({"name": word})), p("definition","String",text)]
        if kind == "execution":
            variables.append(p("testEnvironments", "[String]", array(env,10,1)))
        if kind in ("precondition", "test"):
            variables.append(p("folderPath", "String", folder))
        item = gql_type[0].lower() + gql_type[1:]
        gql(kind + ".create", "create" + gql_type, variables, item + " { " + identity + " }", shape({item:issue},item), mutation=True)

    updates = {"type": ("updateTestType","testType","UpdateTestTypeInput!",obj({"name":word})),
               "gherkin": ("updateGherkinTestDefinition","gherkin","String!",text),
               "definition": ("updateUnstructuredTestDefinition","unstructured","String!",text),
               "folder": ("updateTestFolder","folderPath","String!",folder)}
    for name,(field,var,typ,schema) in updates.items():
        returns_issue = name != "folder"
        gql("test.set_" + name, field, [r("issueId","String!",ids("test")),p(var,typ,schema)],
            identity if returns_issue else "", issue if returns_issue else text, mutation=True,
            checks=[("/issueId","issueId")] if returns_issue else [])
    for name,prop,schema in [("type","preconditionType",obj({"name":word})),("definition","definition",text),("folder","folderPath",folder)]:
        gql("precondition.set_" + name,"updatePrecondition",[r("issueId","String!",ids("precondition")),
            p("data","UpdatePreconditionInput!",obj({prop:schema}))],identity,issue,mutation=True,checks=[("/issueId","issueId")])


relations = {"test": ["preconditions","sets","plans","executions","requirements","runs"],
             "plan":["tests","executions"],"execution":["tests","plans","runs"],
             "set":["tests"],"precondition":["tests"],"requirement":["tests"]}
relation_fields = {"sets":"testSets","plans":"testPlans","executions":"testExecutions","requirements":"coverableIssues","runs":"testRuns"}


def relationship_ops():
    for kind, targets in relations.items():
        for target in targets:
            prop = relation_fields.get(target,target)
            getter = "get" + kinds[kind]
            nested = run if target == "runs" else issue
            result = shape({"issueId":number, "jira":jira, prop:page(nested)},"issueId","jira",prop)
            selection = run_fields if target == "runs" else identity + " " + fields.get(target[:-1], "")
            gql(kind + ".related_" + target, getter, [r("issueId","String!",ids(kind))] + pagination,
                identity + " " + prop + "(limit:$limit,start:$start){total start results{" + selection + "}}",
                result,args="issueId:$issueId",checks=[("/issueId","issueId")],
                selected={"result":"/data/" + getter + "/" + prop}, public=public_result(page(nested)))
    for kind, targets in {"set":["tests"],"plan":["tests","executions"],"execution":["tests","environments"],"precondition":["tests"]}.items():
        for target in targets:
            noun, argument, value_schema, added = {"tests":("Tests","testIssueIds",ids("test"),"addedTests"),
                 "executions":("TestExecutions","testExecIssueIds",ids("execution"),"addedTestExecutions"),
                 "environments":("TestEnvironments","testEnvironments",env,"associatedTestEnvironments")}[target]
            for verb, direction in [("add","To"),("remove","From")]:
                select = added if verb == "add" else ""
                result = shape({added:array(value_schema)},added) if select else text
                gql(kind + "." + verb + "_" + target,verb + noun + direction + kinds[kind],
                    [r("issueId","String!",ids(kind)),p(argument,"[String]!",array(value_schema,25,1))],
                    select,result,mutation=True)


def tracking_ops():
    gql("project.get","getProjectSettings",[("projectIdOrKey","String!",fixed(project),resource("project"))],
        "projectId testEnvironments testCoverageSettings{coverableIssueTypeIds issueLinkTypeId issueLinkTypeDirection}",
        shape({"projectId":project_id,"testEnvironments":array(word),"testCoverageSettings":
            shape({"coverableIssueTypeIds":array(number),"issueLinkTypeId":number,"issueLinkTypeDirection":word})},"projectId"))
    for is_step in (False,True):
        field = "getStepStatuses" if is_step else "getStatuses"
        props = {"name":word, "testStatus":name_obj} if is_step else {"name":word,"final":{"type":"boolean"},"coverageStatus":word}
        gql("step_status.list" if is_step else "status.list",field,[r("projectId","String!",project_id)],
            "name testStatus{name}" if is_step else "name final coverageStatus",array(shape(props,"name")))
    gql("step.add","addTestStep",[r("issueId","String!",ids("test")),p("step","CreateStepInput!",manual)],"id",shape({"id":word},"id"),mutation=True)
    gql("step.update","updateTestStep",[r("stepId","String!",step_id),p("step","UpdateStepInput!",manual)],"warnings",
        update_result,mutation=True,extra={"testId":ids("test")})
    gql("step.remove","removeTestStep",[r("stepId","String!",step_id)],"",text,mutation=True,extra={"testId":ids("test")})
    folder_args = [r("projectId","String!",project_id),r("path","String!",folder)]
    folder_fields = "name path issuesCount testsCount preconditionsCount"
    gql("folder.get","getFolder",folder_args,folder_fields + " folders",
        shape({"name":text,"path":folder,"issuesCount":integer(0,1000000),"testsCount":integer(0,1000000),
               "preconditionsCount":integer(0,1000000),"folders":array(folder)},"path"),checks=[("/path","path")])
    folder_filter = obj({"path":folder,"includeDescendants":{"type":"boolean"}})
    gql("folder.tests","getTests",[r("projectId","String!",project_id),r("folder","FolderSearchInput!",folder_filter)] + pagination,
        collection + " { " + identity + " }",page(issue))
    for verb,extra in [("create",[]),("rename",[p("newName","String!",string(80,r"^[A-Za-z0-9 _-]+$"))]),
                        ("move",[r("destinationPath","String!",folder)])]:
        gql("folder." + verb,verb + "Folder",folder_args + extra,"folder{" + folder_fields + "}",shape({"folder":folder_row},"folder"),mutation=True)
    gql("run.list","getTestRuns",[r("testIssueIds","[String]!",array(ids("test"),20,1)),p("testExecIssueIds","[String]",array(ids("execution"),20,1)),
        p("testPlanIssueIds","[String]",array(ids("plan"),20,1)),p("statuses","[String]",array(word,12,1))] + pagination,
        collection + " { " + run_fields + " }",page(run))
    run_ref = r("id","String!",run_id)
    gql("run.get","getTestRunById",[run_ref],run_fields + " steps{id status{name} actualResult} comment defects",run,checks=[("/id","id")])
    for prop,schema in [("status",state),("comment",text)]:
        gql("run.set_" + prop,"updateTestRun" + prop.title(),[run_ref,p(prop,"String!",schema)],"",text,mutation=True)
    update = obj({"status":state,"actualResult":text,"comment":text},[])
    update["minProperties"] = 1
    gql("run.record_step","updateTestRunStep",[r("testRunId","String!",run_id),r("stepId","String!",step_id),
        p("iterationRank","String",string(5,r"^[0-9]+$")),p("updateData","UpdateTestRunStepInput!",update)],"warnings",update_result,mutation=True)
    for verb,field in [("add","addDefectsToTestRun"),("remove","removeDefectsFromTestRun")]:
        gql("run." + verb + "_defects",field,[run_ref,p("issues","[String]!",array(issue_keys("requirement"),20,1))],
            "addedDefects" if verb=="add" else "", shape({"addedDefects":array(key)}) if verb=="add" else text,mutation=True)
    attachment = obj({"filename":string(126,r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$"), "mimeType":choice(["image/png","text/plain"]),
                      "data":string(32768,r"^[A-Za-z0-9+/]+={0,2}$")})
    gql("run.add_evidence","addEvidenceToTestRun",[run_ref,p("evidence","[AttachmentDataInput]!",array(attachment,1,1))],
        "addedEvidence",shape({"addedEvidence":array(word)}),mutation=True)
    # The two approved branches use the same version, environment and plan from the grant.
    name = "coverage.get"
    variables = [r("issueId","String!",ids("requirement")),r("testId","String!",ids("test")),
                 p("environment","String",env),p("version","String",choice(cfg["versions"])),r("testPlan","String",ids("plan"))]
    status = "status(environment:$environment,version:$version,testPlan:$testPlan,isFinal:true){name}"
    gql(name,"getCoverableIssue",variables,identity + " " + status,issue,args="issueId:$issueId",checks=[("/issueId","issueId")])
    doc = package.docs["contracts/coverage.get.json"]
    op = doc["paths"]["/api/v2/graphql"]["post"]
    body = op["requestBody"]["content"]["application/json"]["schema"]
    query = body["properties"]["query"]["const"][:-1] + " getTest(issueId:$testId){ " + identity + " " + status.replace(",isFinal:true","") + " } }"
    body["properties"]["query"]["const"] = query
    policy = package.policy["xray.coverage.get"]
    policy["bindings"]["body#/query"] = fixed(query)
    data = op["responses"]["200"]["content"]["application/json"]["schema"]["properties"]["data"]
    data["properties"]["getTest"] = issue
    data["required"].append("getTest")
    doc["components"]["schemas"]["CoverageGetPublic"] = obj({"requirement":issue,"test":issue})
    policy["response"]["200"]["select"] = {"requirement":"/data/getCoverableIssue","test":"/data/getTest"}
    policy["response"]["200"]["requireEqual"].append(equal("/data/getTest/issueId","testId"))


if __name__ == "__main__":
    from reports import add_imports
    issue_ops()
    relationship_ops()
    tracking_ops()
    add_imports(package, cfg)
    save(ROOT / "contracts/types.json", {"$defs":types})
    package.write()
