import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


class ReportValidation(unittest.TestCase):
    def run_report(self,op,value,ok):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"report"
            path.write_text(value if isinstance(value,str) else json.dumps(value))
            result=subprocess.run([sys.executable,str(ROOT/"scripts/client.py"),op,"--validate-only","--report",str(path)],
                capture_output=True,text=True,env={"PATH":os.environ["PATH"]})
            self.assertEqual(result.returncode==0,ok,(op,result.stdout,result.stderr))

    def test_xml_formats_and_foreign_identifiers(self):
        for fmt,root in {"junit":"testsuite","nunit":"test-run","xunit":"assembly","testng":"testng-results","robot":"robot"}.items():
            with self.subTest(fmt=fmt):
                op="results.import_"+fmt
                example=(ROOT/"examples"/(fmt+".xml")).read_text()
                self.run_report(op,example,True)
                self.run_report(op,example.replace("QA-17","QA-22"),False)
                self.run_report(op,example.replace("QA-17","OPS-9"),False)
                from xml.etree import ElementTree
                tree=ElementTree.fromstring(example)
                ElementTree.SubElement(tree,"requirements").text="QA-34"
                self.run_report(op,ElementTree.tostring(tree,encoding="unicode"),False)
                self.run_report(op,f'<{root} name="QA-17"/>',False)
                self.run_report(op,f'<{root}><property value="DEV-8"/></{root}>',False)
                self.run_report(op,f'<{root}><property value="DEV&#45;8"/></{root}>',False)
                self.run_report(op,"<invalid/>",False)

    def test_json_imports_and_creation_grants(self):
        report={"testExecutionKey":"QA-31","tests":[{"testKey":"QA-17","status":"PASSED"}]}
        self.run_report("results.import_xray",report,True)
        self.run_report("results.import_xray",dict(report,testExecutionKey="DEV-31"),False)
        new={**report,"tests":[{"testInfo":{"projectKey":"QA","summary":"Buy","type":"Manual"},"status":"PASSED"}]}
        self.run_report("results.import_xray",new,False)
        self.run_report("results.import_xray_create",new,True)
        defs=[{"testtype":"Manual","fields":{"summary":"Buy","project":{"key":"QA"}}}]
        self.run_report("tests.bulk_import",defs,True)
        defs[0]["fields"]["project"]["key"]="DEV"
        self.run_report("tests.bulk_import",defs,False)
        self.run_report("results.import_xray",'{"tests":[],"tests":[]}',False)

    def test_bdd_reports_require_project_tags_on_every_scenario(self):
        for fmt in ("behave","cucumber"):
            def tag(name):
                return {"name":"@"+name} if fmt=="cucumber" else name
            bdd=[{"name":"Feature","tags":[tag("TESTEXEC_QA-31")],"elements":[{"name":"Scenario",
                  "tags":[tag("TEST_QA-17")],"steps":[{"name":"Buy","keyword":"Then","result":{"status":"passed"}}]}]}]
            self.run_report("results.import_"+fmt,bdd,True)
            bdd[0]["elements"][0]["tags"].append(tag("TEST_DEV-8"))
            self.run_report("results.import_"+fmt,bdd,False)

    def test_inventory_and_closed_worker_surface(self):
        operations=json.loads((ROOT/"operations.json").read_bytes())
        policy=json.loads((ROOT/"kiao-broker.json").read_bytes())["operations"]
        inventory=json.loads((ROOT/"inventory.json").read_bytes())
        self.assertTrue({c["operationId"] for g in inventory["usages"] for c in g["correspondances"]} <= set(operations))
        for op,entry in operations.items():
            self.assertEqual("requires" in entry,op not in policy)
            if "requires" in entry:
                result=subprocess.run([sys.executable,str(ROOT/"scripts/client.py"),op],input="",capture_output=True,text=True)
                self.assertEqual(json.loads(result.stderr)["code"],"worker_capability_required")
            elif entry["path"].endswith("/graphql"):
                bindings=policy[op]["bindings"]
                self.assertEqual(set(bindings["body#/query"]),{"const"})
                self.assertEqual(set(bindings["body#/operationName"]),{"const"})
                self.assertIn(bindings["body#/operationName"]["const"]+"(",bindings["body#/query"]["const"])


if __name__=="__main__":
    unittest.main()
