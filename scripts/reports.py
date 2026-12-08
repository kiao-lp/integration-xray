"""Local, bounded validation for report files. The worker validates each submitted JSON body."""
import base64
import json
import re
from xml.etree import ElementTree

XML_FORMATS = {"junit","nunit","xunit","testng","robot"}


def xml_references(tree, profile, issues):
    """Check recognized effects without consulting the private lookup or assuming a live grant."""
    if tree.tag not in profile["roots"]:
        raise ValueError("unexpected XML root")
    count = 0
    todo = [(tree, 1)]
    while todo:
        node, depth = todo.pop()
        definition = profile["elements"].get(node.tag)
        if definition is None or depth > 128 or set(node.attrib)-set(definition["attributes"]):
            raise ValueError("unsupported XML element or attribute")
        children = [child.tag for child in node]
        if set(children)-set(definition["children"]):
            raise ValueError("unsupported XML child")
        if node.tag == profile["case"]:
            references = list(node.iter(profile["reference"]))
            if not node.get("name") or len(set(children)) != len(children) or len(references) > 1:
                raise ValueError("ambiguous XML case")
            count += 1
        if node.tag == profile["reference"]:
            if profile["property"] and node.get("name") != profile["property"]:
                raise ValueError("unsupported reference")
            key = (node.text or "").strip() if node.tag in ("tag","attribute") else node.get("value")
            if key not in issues:
                raise ValueError("unknown test reference")
        todo.extend((child, depth+1) for child in node)
    if not count:
        raise ValueError("report has no cases")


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
    if fmt in XML_FORMATS:
        # Restrict the local XML profile to UTF-8 and elements without external declarations.
        xml = raw.decode("utf-8")
        if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper() or "\x00" in xml:
            raise ValueError("unsupported XML declaration")
        try:
            tree = ElementTree.fromstring(xml)
        except ElementTree.ParseError as exc:
            raise ValueError("invalid XML") from exc
        scope = load_json((root/"examples/scope.json").read_bytes())
        profiles = load_json((root/"scripts/xml-profiles.json").read_bytes())
        xml_references(tree, profiles[fmt], scope["issues"]["test"])
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii"), "payload"
    report = load_json(raw)
    doc = json.loads((root / entry["contract"]).read_bytes())
    schema = doc["paths"][entry["path"]]["post"]["requestBody"]["content"]["application/json"]["schema"]
    if not valid(schema,report):
        raise ValueError("invalid report")
    return report,field
