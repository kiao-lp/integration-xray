"""Local, bounded validation for report files. The worker validates each submitted JSON body."""
import base64
import json
import re
from xml.etree import ElementTree

XML_ROOTS = {"junit":{"testsuite","testsuites"},"nunit":{"test-run","test-results"},"xunit":{"assembly","assemblies"},
             "testng":{"testng-results"},"robot":{"robot"}}


def valid(schema, value):
    if "const" in schema and value != schema["const"] or "enum" in schema and value not in schema["enum"]:
        return False
    kind = schema.get("type")
    if kind == "object":
        return (isinstance(value,dict) and set(schema.get("required",[])) <= value.keys() and
                len(value) >= schema.get("minProperties",0) and all(
                    valid(schema["properties"][k],v) if k in schema["properties"] else schema.get("additionalProperties",True)
                    for k,v in value.items()))
    if kind == "array":
        return (isinstance(value,list) and schema.get("minItems",0) <= len(value) <= schema.get("maxItems",65536)
                and all(valid(schema["items"],v) for v in value)
                and ("contains" not in schema or any(valid(schema["contains"],v) for v in value)))
    if kind == "string":
        return (isinstance(value,str) and schema.get("minLength",0) <= len(value) <= schema.get("maxLength",65536)
                and ("pattern" not in schema or re.search(schema["pattern"],value) is not None))
    if kind in ("integer","number"):
        return (type(value) in ((int,) if kind == "integer" else (int,float)) and
                schema.get("minimum",float("-inf")) <= value <= schema.get("maximum",float("inf")))
    return True


def read_report(root, operation, entry, path):
    from client import load_json, read_input
    with path.open("rb") as stream:
        raw = read_input(stream,32768)
    if operation == "xray.tests.bulk_import":
        field, fmt = "tests", "bulk"
    elif operation.startswith("xray.results.import_"):
        field, fmt = "report", operation.removeprefix("xray.results.import_")
    else:
        raise ValueError("not an import")
    if fmt in XML_ROOTS:
        # Restrict the local XML profile to UTF-8 and elements without external declarations.
        xml = raw.decode("utf-8")
        if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper() or "\x00" in xml:
            raise ValueError("unsupported XML declaration")
        try:
            tree = ElementTree.fromstring(xml)
        except ElementTree.ParseError as exc:
            raise ValueError("invalid XML") from exc
        scope = load_json((root/"examples/scope.json").read_bytes())
        known = {k for group in scope["issues"].values() for k in group}
        case_tag = {"junit":"testcase","nunit":"test-case","xunit":"test","testng":"test-method","robot":"test"}[fmt]
        if tree.tag not in XML_ROOTS[fmt] or not any(tree.iter(case_tag)) or any("}" in e.tag for e in tree.iter()):
            raise ValueError("unexpected root")
        for elem in tree.iter():
            for v in [elem.text or "",elem.tail or "",*elem.attrib.values()]:
                if any(k not in known for k in re.findall(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9_]*-[1-9][0-9]*)(?![A-Za-z0-9])",v)):
                    raise ValueError("foreign issue")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii"), "payload"
    report = load_json(raw)
    doc = json.loads((root / entry["contract"]).read_bytes())
    schema = doc["paths"][entry["path"]]["post"]["requestBody"]["content"]["application/json"]["schema"]
    if not valid(schema,report):
        raise ValueError("invalid report")
    return report,field
