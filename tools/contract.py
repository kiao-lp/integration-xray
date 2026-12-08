"""Build the reviewed OpenAPI documents and their worker-side bindings."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def string(limit, pattern=None):
    result = {"type": "string", "minLength": 1, "maxLength": limit}
    if pattern:
        result["pattern"] = pattern
    return result


def integer(low, high):
    return {"type": "integer", "minimum": low, "maximum": high}


def choice(values):
    return {"type": "string", "enum": list(values)}


def fixed(value):
    return {"const": value}


def array(items, maximum=50, minimum=0):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": maximum}


def obj(properties, required=None, *, open=False):
    fields = list(properties) if required is None else required
    result = {"type": "object", "properties": properties, "additionalProperties": open}
    if fields:
        result["required"] = fields
    return result


def resource(name):
    return {"fromResource": "/" + name}


def parameter(name):
    return {"fromParameters": "/" + name}


def equal(body, name):
    return {"body": body, "resource": "/" + name}


def each(items, field, name):
    return {"items": items, "field": field, "resource": "/" + name}


class Package:
    def __init__(self, service, scheme, security, origin, scope, version):
        self.service = service
        self.origin = origin
        self.scope = scope
        self.security = security
        self.scheme = scheme
        self.version = version
        self.docs = {}
        self.policy = {}
        self.index = {}

    def operation(self, name, method, path, *, file="openapi.json", resources=None, params=(),
                  body=None, bindings=None, response=None, public=None, select=None,
                  equals=(), rows=(), page=False, status=200, request_media="application/json",
                  response_media="application/json", extra_responses=None, artifact=None,
                  resource_schema=None, native=None, preflight=(), empty=False, redirects=0,
                  filter_rows=None, internal=False):
        full = self.service + "." + name
        title = "".join(x.title() for x in name.replace("_", ".").split("."))
        if file not in self.docs:
            self.docs[file] = {"openapi": "3.1.1", "info": {"title": full.split(".")[0].title() + " Cloud", "version": self.version},
                "servers": [{"url": self.origin}], "security": [{self.scheme: []}],
                "paths": {}, "components": {"securitySchemes": {self.scheme: self.security}, "schemas": {}}}
        doc = self.docs[file]
        route = doc["paths"].setdefault(path, {})
        assert method.lower() not in route, (name, file, path)
        description = {"description": "Provider success"}
        if response is not None:
            description["content"] = {response_media: {"schema": response}}
        op = {"operationId": full, "responses": {str(status): description, **(extra_responses or {})}}
        route[method.lower()] = op
        pbindings = dict(bindings or {})
        request_params = []
        for location, key, schema, source, required in params:
            request_params.append({"in": location, "name": key, "schema": schema, "required": required})
            if source is not None:
                pbindings[location + "." + key] = source
        if page:
            request_params.append({"in": "query", "name": "$skiptoken", "required": False, "schema": string(2048)})
        if request_params:
            op["parameters"] = request_params
        if body is not None:
            op["requestBody"] = {"required": True, "content": {request_media: {"schema": body}}}
        schemas = doc["components"]["schemas"]
        schemas[title + "Resource"] = resource_schema or obj({**self.scope, **(resources or {})})
        schemas[title + "Public"] = public if public is not None else obj({})
        if not internal:
            self.index[full] = {"contract": file, "method": method, "path": path}
        projection = {"publicSchema": file + "#/components/schemas/" + title + "Public", "select": select or {}}
        if equals:
            projection["requireEqual"] = list(equals)
        if rows:
            projection["requireEachEqual"] = list(rows)
        entry = {"contract": file, "resourceSchema": file + "#/components/schemas/" + title + "Resource",
                 "bindings": pbindings, "authentication": {"connectionType": self.service,
                   "scheme": self.scheme, "exchange": "xray" if self.service == "xray" else "graph"},
                 "response": {str(status): projection}}
        if native:
            entry["requestBody"] = native
        if preflight:
            entry["preflight"] = list(preflight)
        if empty:
            entry["response"][str(status)] = {"empty": True}
        if redirects:
            entry["maxRedirects"] = redirects
        if filter_rows:
            projection["filterRows"] = filter_rows
        if artifact:
            entry.pop("response")
            entry["artifact"] = artifact
            self.index[full]["artifact"] = artifact
        if page:
            entry["pagination"] = {"next": "/@odata.nextLink", "query": "$skiptoken", "items": "items", "maxPages": 4}
        self.policy[full] = entry

    def write(self):
        for file, doc in self.docs.items():
            save(ROOT / file, doc)
        save(ROOT / "kiao-broker.json", {"schemaVersion": 1, "integration": self.service,
             "contracts": sorted(self.docs), "operations": dict(sorted(self.policy.items()))})
        save(ROOT / "operations.json", dict(sorted(self.index.items())))
