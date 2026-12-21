"""Inspect glTF 2.0/GLB metadata without loading a 3D engine or fetching resources."""
from __future__ import annotations
import base64
import hashlib
import json
import math
import struct
from pathlib import Path
from urllib.parse import urlsplit, unquote_to_bytes, unquote
from typing import Any

SCHEMA = 1
MAX_ASSET_BYTES = 256 * 1024 * 1024
MAX_JSON_BYTES = 32 * 1024 * 1024
MAX_EXTERNAL_IMAGE_BYTES = 64 * 1024 * 1024
MAX_RESOURCE_BYTES = 512 * 1024 * 1024
PROFILES = {
    "mobile": {"max_triangles": 50_000, "max_vertices": 70_000, "max_materials": 8, "max_texture_size": 2048, "max_bytes": 20*1024*1024},
    "desktop": {"max_triangles": 200_000, "max_vertices": 300_000, "max_materials": 16, "max_texture_size": 4096, "max_bytes": 80*1024*1024},
    "cinematic": {"max_triangles": 1_000_000, "max_vertices": 1_500_000, "max_materials": 64, "max_texture_size": 8192, "max_bytes": 256*1024*1024},
}
class AuditError(ValueError): pass

def _read(path: Path, limit: int) -> bytes:
    try:
        if not path.is_file(): raise AuditError("Not a regular file")
        if path.stat().st_size > limit: raise AuditError(f"File exceeds inspection cap ({limit} bytes)")
        data = path.read_bytes()
        if len(data) > limit: raise AuditError("File exceeds inspection cap")
        return data
    except OSError as exc: raise AuditError(f"Could not read {path.name}: {exc.strerror}") from exc

def _json(raw: bytes) -> dict:
    if len(raw)>MAX_JSON_BYTES: raise AuditError("JSON exceeds inspection cap")
    try:
        result=json.loads(raw.decode("utf-8"),parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Non-finite JSON number")))
    except (UnicodeError, ValueError, RecursionError) as exc: raise AuditError("Invalid glTF JSON") from exc
    if not isinstance(result,dict): raise AuditError("glTF JSON root must be an object")
    asset=result.get("asset")
    if not isinstance(asset,dict) or asset.get("version")!="2.0": raise AuditError("Only glTF asset version 2.0 is supported")
    if asset.get("minVersion","2.0") not in ("2.0",): raise AuditError("Unsupported glTF minimum version")
    return result

def _parse(raw:bytes, suffix:str) -> tuple[dict,bytes|None]:
    if suffix==".gltf": return _json(raw),None
    if suffix!=".glb": raise AuditError("Expected .gltf or .glb")
    if len(raw)<20: raise AuditError("Truncated GLB header")
    magic,version,length=struct.unpack_from("<4sII",raw)
    if magic!=b"glTF" or version!=2 or length!=len(raw): raise AuditError("Invalid GLB 2.0 header or file length")
    at=12; data=None; binary=None
    while at<len(raw):
        if at+8>len(raw): raise AuditError("Truncated GLB chunk header")
        n,kind=struct.unpack_from("<I4s",raw,at); at+=8
        if n%4 or at+n>len(raw): raise AuditError("Invalid GLB chunk length")
        payload=raw[at:at+n]; at+=n
        if data is None:
            if kind!=b"JSON": raise AuditError("GLB first chunk is not JSON")
            data=_json(payload)
        elif kind==b"JSON": raise AuditError("Duplicate GLB JSON chunk")
        elif kind==b"BIN\0":
            if binary is not None: raise AuditError("Duplicate GLB BIN chunk")
            binary=payload
    if data is None: raise AuditError("GLB has no JSON chunk")
    return data,binary

def _array(doc,key):
    val=doc.get(key,[])
    if not isinstance(val,list): raise AuditError(f"{key} must be an array")
    return val

def _entry(arr,i):
    return arr[i] if type(i) is int and 0<=i<len(arr) and isinstance(arr[i],dict) else None

def _count(a):
    val=a.get("count") if a else None
    return val if type(val) is int and 0<=val<=2**32-1 else None

def _uri_data(uri,root,limit):
    if not isinstance(uri,str): raise AuditError("URI is not a string")
    if uri.startswith("data:"):
        header,sep,content=uri.partition(",")
        if not sep: raise AuditError("Malformed data URI")
        if len(content)>limit*3+64: raise AuditError("Data URI exceeds inspection cap")
        try:
            raw=base64.b64decode(content,validate=True) if header.lower().endswith(";base64") else unquote_to_bytes(content)
        except (ValueError, TypeError) as exc: raise AuditError("Invalid data URI") from exc
        if len(raw)>limit: raise AuditError("Data URI exceeds inspection cap")
        return raw
    try: uri_parts=urlsplit(uri)
    except ValueError as exc: raise AuditError("Malformed external URI") from exc
    if uri_parts.scheme or uri_parts.netloc or uri_parts.query or uri_parts.fragment:
        raise AuditError("Remote, absolute, or parameterized URI will not be fetched")
    path=unquote(uri_parts.path)
    if not path or "\\" in path or "\x00" in path or Path(path).is_absolute():
        raise AuditError("Unsafe external URI")
    try: target=(root/path).resolve(strict=True)
    except (OSError, RuntimeError) as exc: raise AuditError("External resource missing or inaccessible") from exc
    if not target.is_relative_to(root): raise AuditError("External URI escapes asset directory")
    return _read(target,limit)

def image_dimensions(data:bytes):
    if len(data)>=24 and data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16]==b"IHDR":
        w,h=struct.unpack_from(">II",data,16)
        return (w,h) if w and h else None
    if data[:2]==b"\xff\xd8":
        offset=2
        while offset+4<=len(data):
            if data[offset]!=0xff: return None
            while offset<len(data) and data[offset]==0xff: offset+=1
            if offset>=len(data): break
            marker=data[offset]; offset+=1
            if marker in (0xd8,0xd9) or 0xd0<=marker<=0xd7: continue
            if marker==0xda or offset+2>len(data): break
            n=struct.unpack_from(">H",data,offset)[0]
            if n<2 or offset+n>len(data): break
            if marker in (0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf) and n>=7:
                h,w=struct.unpack_from(">HH",data,offset+3)
                return (w,h) if w and h else None
            offset+=n
    # KTX2 identifier and header pixelWidth/pixelHeight, metadata only
    if len(data)>=44 and data.startswith(b"\xabKTX 20\xbb\r\n\x1a\n"):
        w,h=struct.unpack_from("<II",data,20)
        return (w,h) if w and h else None
    return None

def _triangle_count(mode,count):
    if mode==4:return count//3
    if mode in (5,6):return max(0,count-2)
    return 0

def _profile(profile,overrides=None):
    if profile not in PROFILES:raise AuditError(f"Unknown profile: {profile}")
    budgets=dict(PROFILES[profile])
    for k,v in (overrides or {}).items():
        if k not in budgets or type(v) is not int or v<=0:raise AuditError(f"Invalid budget: {k}")
        budgets[k]=v
    return budgets

def audit_asset(path, profile="desktop", overrides=None, *, display_name=None):
    """Return a deterministic, JSON-serializable audit (metadata checks, not full validator)."""
    path=Path(path).resolve(strict=True)
    root=path.parent; raw=_read(path,MAX_ASSET_BYTES); doc,bin_chunk=_parse(raw,path.suffix.lower())
    budgets=_profile(profile,overrides)
    issues=[]; details=[]; buffers=[]
    def issue(severity,code,location,message):
        issues.append(dict(severity=severity,code=code,location=location,message=message))
    accessors=_array(doc,"accessors")
    meshes=_array(doc,"meshes")
    nodes=_array(doc,"nodes")
    materials=_array(doc,"materials")
    images=_array(doc,"images")
    textures=_array(doc,"textures")
    views=_array(doc,"bufferViews")
    skins=_array(doc,"skins")
    total_triangles=total_vertices=0
    used_materials=set()
    mesh_triangles={}
    primitive_count=0
    for mi,mesh in enumerate(meshes):
        loc=f"meshes[{mi}]"
        if not isinstance(mesh,dict) or not isinstance(mesh.get("primitives"),list):
            issue("error","MESH_INVALID",loc,"Mesh has no valid primitives array");continue
        mesh_total=0
        for pi,primitive in enumerate(mesh["primitives"]):
            primitive_count+=1; pl=f"{loc}.primitives[{pi}]"
            if not isinstance(primitive,dict):
                issue("error","PRIMITIVE_INVALID",pl,"Primitive must be an object");continue
            attrs=primitive.get("attributes")
            if not isinstance(attrs,dict):
                issue("error","ATTRIBUTES_MISSING",pl,"Primitive attributes missing");continue
            pos=_entry(accessors,attrs.get("POSITION")); count=_count(pos)
            if count is None or count==0:
                issue("error","POSITION_INVALID",pl,"POSITION accessor missing or invalid");continue
            if pos.get("type")!="VEC3":issue("error","POSITION_TYPE",pl,"POSITION must be VEC3")
            if not isinstance(pos.get("min"),list) or not isinstance(pos.get("max"),list):
                issue("warning","POSITION_BOUNDS",pl,"POSITION min/max bounds missing")
            total_vertices+=count
            for semantic,idx in attrs.items():
                attr=_entry(accessors,idx)
                if _count(attr)!=count:issue("error","ATTRIBUTE_COUNT",pl,f"{semantic} accessor missing or count mismatch")
            if "indices" in primitive:
                indices=_entry(accessors,primitive["indices"]); draw_count=_count(indices)
                if draw_count is None or indices.get("type")!="SCALAR" or indices.get("componentType") not in (5121,5123,5125):
                    issue("error","INDEX_ACCESSOR",pl,"Invalid indices accessor");continue
            else:draw_count=count
            mode=primitive.get("mode",4)
            if type(mode) is not int or not 0<=mode<=6:
                issue("error","PRIMITIVE_MODE",pl,"Unknown primitive mode");continue
            if mode==4 and draw_count%3:
                issue("error","TRIANGLE_COUNT",pl,"TRIANGLES draw count is not divisible by 3")
            tri=_triangle_count(mode,draw_count);mesh_total+=tri;total_triangles+=tri
            if mode in (4,5,6):
                if "NORMAL" not in attrs:issue("warning","NORMALS_MISSING",pl,"No explicit normals; importer may compute them")
                if "TEXCOORD_0" not in attrs:issue("warning","UV_MISSING",pl,"No UV0 texture coordinates")
            if "material" in primitive:
                material=primitive["material"]
                if _entry(materials,material) is None:issue("error","MATERIAL_REF",pl,"Invalid material reference")
                else:used_materials.add(material)
            ext=primitive.get("extensions",{})
            if isinstance(ext,dict) and "KHR_draco_mesh_compression" in ext:
                issue("info","DRACO_METADATA",pl,"Compressed geometry counted from accessor metadata; binary geometry not decoded")
        mesh_triangles[mi]=mesh_total
    # Node-instanced triangle count is a separate estimate, not a view/render draw-call count.
    instances=0; instance_triangles=0
    for ni,node in enumerate(nodes):
        if not isinstance(node,dict):issue("error","NODE_INVALID",f"nodes[{ni}]","Node must be an object");continue
        if "mesh" in node:
            mi=node["mesh"]
            if _entry(meshes,mi) is None:issue("error","MESH_REF",f"nodes[{ni}]","Invalid mesh reference");continue
            instances+=1;instance_triangles+=mesh_triangles.get(mi,0)
        sc=node.get("scale")
        if isinstance(sc,list) and len(sc)==3 and all(type(v) in (int,float) and -1e100<v<1e100 for v in sc):
            if any(x==0 for x in sc):issue("warning","ZERO_SCALE",f"nodes[{ni}]","Node has zero scale")
            elif math.prod(sc)<0:issue("warning","MIRRORED_SCALE",f"nodes[{ni}]","Negative determinant scale; confirm winding/import policy")
    resource_bytes=0
    resource_digests=[]
    for bi,b in enumerate(_array(doc,"buffers")):
        loc=f"buffers[{bi}]"; payload=None
        if not isinstance(b,dict):issue("error","BUFFER_INVALID",loc,"Buffer must be an object");buffers.append(None);continue
        try:
            if "uri" in b:payload=_uri_data(b["uri"],root,min(MAX_ASSET_BYTES,MAX_RESOURCE_BYTES-resource_bytes))
            elif bi==0 and bin_chunk is not None:payload=bin_chunk
            else:raise AuditError("Buffer payload missing")
            length=b.get("byteLength")
            if type(length) is not int or length<0 or len(payload)<length:
                issue("error","BUFFER_LENGTH",loc,"Declared byte length exceeds available bytes");payload=None
        except AuditError as exc:issue("error","BUFFER_UNAVAILABLE",loc,str(exc))
        if payload is not None:
            if resource_bytes+len(payload)>MAX_RESOURCE_BYTES:
                issue("error","RESOURCE_CAP",loc,"Total inspected resources exceed memory cap");payload=None
            else:
                resource_bytes+=len(payload);resource_digests.append(hashlib.sha256(payload).digest())
        buffers.append(payload)
    def view_data(i):
        view=_entry(views,i)
        if view is None:raise AuditError("Invalid bufferView reference")
        bi=view.get("buffer")
        if type(bi) is not int or not 0<=bi<len(buffers) or buffers[bi] is None:raise AuditError("Buffer unavailable")
        off=view.get("byteOffset",0);size=view.get("byteLength")
        if type(off) is not int or type(size) is not int or off<0 or size<0 or off+size>len(buffers[bi]):raise AuditError("bufferView outside buffer bounds")
        return memoryview(buffers[bi])[off:off+size]
    for vi in range(len(views)):
        try:view_data(vi)
        except AuditError as exc:issue("error","BUFFER_VIEW",f"bufferViews[{vi}]",str(exc))
    # Image header probe: does not decode pixels or estimate GPU memory.
    max_texture=0; external_bytes=0
    # Count resource bytes separately, avoiding double-counting GLB and embedded data.
    external_seen=set()
    def account_uri(uri,payload):
        nonlocal external_bytes
        if isinstance(uri,str) and not uri.startswith("data:") and payload is not None:
            key=(root/unquote(urlsplit(uri).path)).resolve()
            if key not in external_seen:external_seen.add(key);external_bytes+=len(payload)
    for b,payload in zip(_array(doc,"buffers"),buffers):
        if isinstance(b,dict) and "uri" in b and payload is not None:account_uri(b["uri"],payload)
    for ii,img in enumerate(images):
        loc=f"images[{ii}]"; data=None
        item={"index":ii,"name":str(img.get("name","")) if isinstance(img,dict) else "","width":None,"height":None}
        try:
            if not isinstance(img,dict):raise AuditError("Image must be an object")
            if "uri" in img:
                data=_uri_data(img["uri"],root,min(MAX_EXTERNAL_IMAGE_BYTES,MAX_RESOURCE_BYTES-resource_bytes));account_uri(img["uri"],data)
                resource_bytes+=len(data)
            elif "bufferView" in img:
                view=view_data(img["bufferView"])
                if len(view)>MAX_EXTERNAL_IMAGE_BYTES:raise AuditError("Embedded image exceeds cap")
                data=bytes(view)
            else:raise AuditError("No image URI or bufferView")
            resource_digests.append(hashlib.sha256(data).digest())
            dim=image_dimensions(data)
            if dim is None:issue("warning","IMAGE_DIMENSIONS_UNKNOWN",loc,"Image headers not supported or invalid")
            else:
                w,h=dim;item.update(width=w,height=h);max_texture=max(max_texture,w,h)
                if max(w,h)>budgets["max_texture_size"]:issue("warning","TEXTURE_BUDGET",loc,f"{w}×{h} exceeds {budgets['max_texture_size']} px profile limit")
                if w&(w-1) or h&(h-1):issue("info","NPOT_TEXTURE",loc,"Non-power-of-two dimensions; verify target compression/import settings")
        except AuditError as exc:issue("error","IMAGE_UNAVAILABLE",loc,str(exc))
        details.append(item)
    metrics={"file_bytes":len(raw),"external_bytes":external_bytes,"total_bytes":len(raw)+external_bytes,
             "meshes":len(meshes),"primitives":primitive_count,"vertices":total_vertices,"triangles":total_triangles,
             "mesh_instances":instances,"instance_triangles":instance_triangles,"materials":len(materials),
             "used_materials":len(used_materials),"images":len(images),"textures":len(textures),
             "max_texture_size":max_texture,"nodes":len(nodes),"skins":len(skins),"animations":len(_array(doc,"animations"))}
    for metric,budgetkey,code in (("triangles","max_triangles","TRIANGLE_BUDGET"),("vertices","max_vertices","VERTEX_BUDGET"),("materials","max_materials","MATERIAL_BUDGET"),("total_bytes","max_bytes","SIZE_BUDGET")):
        if metrics[metric]>budgets[budgetkey]:
            issue("warning",code,"asset",f"{metrics[metric]:,} exceeds {budgets[budgetkey]:,} profile budget")
    if not meshes:issue("info","NO_MESH","asset","No mesh data in asset")
    issue_counts={s:sum(i["severity"]==s for i in issues) for s in ("error","warning","info")}
    # Hash includes all successfully read resource bytes, not paths or timestamps.
    asset_hash=hashlib.sha256(raw)
    for digest in resource_digests:asset_hash.update(digest)
    report={"schema":SCHEMA,"kind":"asset","asset":display_name or path.name,"profile":profile,"budgets":budgets,
            "source_sha256":hashlib.sha256(raw).hexdigest(),"resource_fingerprint":asset_hash.hexdigest(),
            "metrics":metrics,"images":details,"issues":issues,"issue_counts":issue_counts}
    return report

def scan_assets(directory,profile="desktop",overrides=None):
    root=Path(directory).resolve(strict=True)
    if not root.is_dir():raise AuditError("Expected a directory")
    assets=[]; failures=[]
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in (".gltf",".glb") or not path.is_file():continue
        rel=path.relative_to(root).as_posix()
        if not path.resolve().is_relative_to(root):
            failures.append({"asset":rel,"error":"Symlink escapes scan directory"});continue
        try:assets.append(audit_asset(path,profile,overrides,display_name=rel))
        except (AuditError,OSError,RecursionError) as exc:failures.append({"asset":rel,"error":str(exc)})
    return {"schema":SCHEMA,"kind":"scan","profile":profile,"assets":assets,"failures":failures,
            "summary":{"assets":len(assets),"failed":len(failures),"errors":sum(a["issue_counts"]["error"] for a in assets),"warnings":sum(a["issue_counts"]["warning"] for a in assets)}}

def compare_reports(before,after):
    """Calculate metrics deltas by relative asset path; no arbitrary percentage score."""
    if before.get("schema")!=SCHEMA or after.get("schema")!=SCHEMA:raise AuditError("Unsupported report schema")
    def asset_map(report):
        rows=[report] if report.get("kind")=="asset" else report.get("assets")
        if not isinstance(rows,list):raise AuditError("Expected an asset or scan report")
        return {a["asset"]:a for a in rows}
    a=asset_map(before);b=asset_map(after);changes=[]
    for name in sorted(a.keys()|b.keys()):
        if name not in a:changes.append({"asset":name,"change":"added"});continue
        if name not in b:changes.append({"asset":name,"change":"removed"});continue
        prev=a[name]["metrics"];curr=b[name]["metrics"]
        delta={k:curr[k]-prev[k] for k in sorted(prev.keys()&curr.keys()) if type(prev[k]) is int and type(curr[k]) is int and prev[k]!=curr[k]}
        before_codes={(i["severity"],i["code"],i["location"]) for i in a[name]["issues"]}
        after_codes={(i["severity"],i["code"],i["location"]) for i in b[name]["issues"]}
        new=[dict(severity=s,code=c,location=l) for s,c,l in sorted(after_codes-before_codes)]
        changes.append({"asset":name,"change":"modified" if delta or new or a[name]["source_sha256"]!=b[name]["source_sha256"] or a[name]["resource_fingerprint"]!=b[name]["resource_fingerprint"] or a[name]["images"]!=b[name]["images"] or before_codes!=after_codes else "unchanged","delta":delta,"new_issues":new})
    return {"schema":SCHEMA,"kind":"diff","before_profile":before.get("profile"),"after_profile":after.get("profile"),"changes":changes}
