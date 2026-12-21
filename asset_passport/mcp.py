"""Local, read-only legacy MCP stdio server for an explicitly chosen asset root."""
import argparse
import json
import sys
from pathlib import Path
from .audit import audit_asset,scan_assets,PROFILES,AuditError

SCHEMAS=[
    {"name":"asset_passport_audit","description":"Inspect a glTF or GLB asset under the configured local root.","inputSchema":{"type":"object","properties":{"path":{"type":"string"},"profile":{"type":"string","enum":list(PROFILES)}},"required":["path"],"additionalProperties":False},"annotations":{"readOnlyHint":True,"destructiveHint":False,"openWorldHint":False,"idempotentHint":True}},
    {"name":"asset_passport_scan","description":"Inspect all glTF/GLB files under a relative directory inside the configured local root.","inputSchema":{"type":"object","properties":{"path":{"type":"string"},"profile":{"type":"string","enum":list(PROFILES)}},"required":["path"],"additionalProperties":False},"annotations":{"readOnlyHint":True,"destructiveHint":False,"openWorldHint":False,"idempotentHint":True}}
]
VERSIONS=["2025-11-25","2025-06-18","2025-03-26","2024-11-05"]
def resolve(root,value):
    if not isinstance(value,str) or not value.strip() or Path(value).is_absolute():raise AuditError("Use a relative path inside the configured root")
    path=(root/value).resolve(strict=True)
    if not path.is_relative_to(root):raise AuditError("Path escapes configured root")
    return path

def call(root,params):
    if not isinstance(params,dict):raise AuditError("Invalid parameters")
    name=params.get("name");args=params.get("arguments",{})
    if not isinstance(args,dict) or set(args)-{"path","profile"} or "path" not in args:raise AuditError("Expected path and optional profile")
    path=resolve(root,args["path"]);profile=args.get("profile","desktop")
    if profile not in PROFILES:raise AuditError("Unknown profile")
    if name=="asset_passport_audit":
        if path.suffix.lower() not in (".gltf",".glb"):raise AuditError("Only glTF/GLB files may be inspected")
        return audit_asset(path,profile,display_name=path.relative_to(root).as_posix())
    if name=="asset_passport_scan":return scan_assets(path,profile)
    raise AuditError("Unknown tool")

def main(argv=None):
    p=argparse.ArgumentParser();p.add_argument("--root",required=True);a=p.parse_args(argv)
    try:
        root=Path(a.root).resolve(strict=True)
        if not root.is_dir():raise AuditError("Root must be directory")
    except (OSError,AuditError) as exc:print(str(exc),file=sys.stderr);return 2
    def send(msg):print(json.dumps(msg,ensure_ascii=False),flush=True)
    def error(i,c,m):send({"jsonrpc":"2.0","id":i,"error":{"code":c,"message":m}})
    for line in sys.stdin:
        try:msg=json.loads(line)
        except ValueError:error(None,-32700,"Parse error");continue
        if not isinstance(msg,dict) or msg.get("jsonrpc")!="2.0" or not isinstance(msg.get("method"),str):error(None,-32600,"Invalid Request");continue
        if "id" not in msg:continue
        i=msg["id"];method=msg["method"];params=msg.get("params",{})
        try:
            if method=="initialize":
                version=params.get("protocolVersion")
                result={"protocolVersion":version if version in VERSIONS else VERSIONS[0],"serverInfo":{"name":"asset-passport","version":"0.1.0"},"capabilities":{"tools":{"listChanged":False}},"instructions":"Read-only metadata audit; paths relative to configured asset root."}
            elif method=="ping":result={}
            elif method=="tools/list":result={"tools":SCHEMAS}
            elif method=="tools/call":
                try:
                    output=call(root,params);result={"content":[{"type":"text","text":json.dumps(output,ensure_ascii=False)}],"isError":False}
                except (AuditError,OSError,ValueError,TypeError,KeyError,RecursionError) as exc:result={"content":[{"type":"text","text":str(exc)}],"isError":True}
            else:error(i,-32601,"Method not found");continue
            send({"jsonrpc":"2.0","id":i,"result":result})
        except (ValueError,TypeError,AttributeError,KeyError):error(i,-32602,"Invalid params")
    return 0
if __name__=="__main__":raise SystemExit(main())
