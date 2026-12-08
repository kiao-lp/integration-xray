"""Validate every named document against the provider's published field and argument signatures."""
import json
from pathlib import Path

from graphql import build_schema, parse, validate

root=Path(__file__).resolve().parents[1]
schema=build_schema((root/"tests/xray-schema.graphql").read_text())
manifest=json.loads((root/"kiao-broker.json").read_text())
names=set()
for identifier,policy in manifest["operations"].items():
    bindings=policy["bindings"]
    if "body#/query" not in bindings:
        continue
    name=bindings["body#/operationName"]["const"]
    document=parse(bindings["body#/query"]["const"])
    assert len(document.definitions)==1 and document.definitions[0].name.value==name and name not in names, identifier
    errors=validate(schema,document)
    assert not errors,(identifier,[e.message for e in errors])
    names.add(name)
print(len(names),"named documents validated")
