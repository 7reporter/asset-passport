import base64
import copy
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from asset_passport import audit_asset, scan_assets, compare_reports, AuditError
from asset_passport.audit import image_dimensions
from asset_passport.cli import main

def gltf_document(triangles=2):
    # Two-triangle plane with explicit normals, UVs and 16-bit indices.
    points=struct.pack("<12f",-1,0,-1,1,0,-1,1,0,1,-1,0,1)
    normals=struct.pack("<12f",*(0,1,0)*4)
    uvs=struct.pack("<8f",0,0,1,0,1,1,0,1)
    indices=struct.pack("<"+"H"*(triangles*3),*([0,1,2,0,2,3]*((triangles+1)//2))[:triangles*3])
    blob=points+normals+uvs+indices
    doc={"asset":{"version":"2.0"},"scene":0,"scenes":[{"nodes":[0]}],"nodes":[{"mesh":0}],
         "buffers":[{"byteLength":len(blob),"uri":"data:application/octet-stream;base64,"+base64.b64encode(blob).decode()}],
         "bufferViews":[{"buffer":0,"byteOffset":0,"byteLength":48,"target":34962},{"buffer":0,"byteOffset":48,"byteLength":48,"target":34962},{"buffer":0,"byteOffset":96,"byteLength":32,"target":34962},{"buffer":0,"byteOffset":128,"byteLength":len(indices),"target":34963}],
         "accessors":[{"bufferView":0,"componentType":5126,"count":4,"type":"VEC3","min":[-1,0,-1],"max":[1,0,1]},
                      {"bufferView":1,"componentType":5126,"count":4,"type":"VEC3"},
                      {"bufferView":2,"componentType":5126,"count":4,"type":"VEC2"},
                      {"bufferView":3,"componentType":5123,"count":triangles*3,"type":"SCALAR"}],
         "meshes":[{"name":"Original quad","primitives":[{"attributes":{"POSITION":0,"NORMAL":1,"TEXCOORD_0":2},"indices":3}]}]}
    return doc,blob

def save(path,doc):
    path.write_text(json.dumps(doc),encoding="utf-8");return path

def to_glb(doc,bin_data):
    data=copy.deepcopy(doc);del data["buffers"][0]["uri"]
    raw=json.dumps(data,separators=(",",":")).encode()
    raw+=b" "*((-len(raw))%4);bin_data+=b"\0"*((-len(bin_data))%4)
    chunks=struct.pack("<I4s",len(raw),b"JSON")+raw+struct.pack("<I4s",len(bin_data),b"BIN\0")+bin_data
    return struct.pack("<4sII",b"glTF",2,12+len(chunks))+chunks

class AuditTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.doc,self.blob=gltf_document()
    def tearDown(self):self.temp.cleanup()
    def test_valid_gltf(self):
        p=save(self.root/"quad.gltf",self.doc);r=audit_asset(p)
        self.assertEqual(r["metrics"]["triangles"],2);self.assertEqual(r["metrics"]["vertices"],4)
        self.assertEqual(r["issue_counts"]["error"],0);self.assertEqual(r["issue_counts"]["warning"],0)
        self.assertEqual(r,audit_asset(p))
    def test_valid_glb(self):
        p=self.root/"quad.glb";p.write_bytes(to_glb(self.doc,self.blob))
        r=audit_asset(p);self.assertEqual(r["metrics"]["triangles"],2);self.assertEqual(r["issue_counts"]["error"],0)
    def test_invalid_glb(self):
        p=self.root/"bad.glb";p.write_bytes(b"glTF"+b"\0"*30)
        with self.assertRaises(AuditError):audit_asset(p)
    def test_budget_gate_and_diff(self):
        p=save(self.root/"quad.gltf",self.doc);a=audit_asset(p,overrides={"max_triangles":1})
        bigger,_=gltf_document(4);save(p,bigger);b=audit_asset(p,overrides={"max_triangles":1})
        self.assertIn("TRIANGLE_BUDGET",[i["code"] for i in b["issues"]])
        self.assertEqual(compare_reports(a,b)["changes"][0]["delta"]["triangles"],2)
        self.assertEqual(main(["audit",str(p),"--output",str(self.root/"r.json"),"--budgets",str(save(self.root/"b.json",{"max_triangles":1})),"--fail-on","warning"]),1)
    def test_external_uri_safety_and_failure_scan(self):
        self.doc["buffers"][0]["uri"]="../escape.bin"
        save(self.root/"bad.gltf",self.doc)
        (self.root/"corrupt.glb").write_bytes(b"bad")
        r=scan_assets(self.root)
        self.assertEqual(r["summary"]["failed"],1)
        self.assertGreater(r["summary"]["errors"],0)
        self.assertIn("BUFFER_UNAVAILABLE",[i["code"] for i in r["assets"][0]["issues"]])
        self.doc["buffers"][0]["uri"]="https://example.com/foo.bin"
        p=save(self.root/"bad.gltf",self.doc)
        self.assertIn("will not be fetched",str(audit_asset(p)["issues"]))
    def test_texture_headers_and_external_fingerprint(self):
        header=b"\x89PNG\r\n\x1a\n"+struct.pack(">I",13)+b"IHDR"+struct.pack(">II",4096,2048)
        self.assertEqual(image_dimensions(header),(4096,2048))
        # Header-only fixture deliberately tests metadata probe, not validity of PNG pixels.
        (self.root/"tex.png").write_bytes(header)
        self.doc["images"]=[{"uri":"tex.png"}]
        p=save(self.root/"quad.gltf",self.doc)
        a=audit_asset(p,"mobile")
        self.assertEqual(a["metrics"]["max_texture_size"],4096)
        self.assertIn("TEXTURE_BUDGET",[i["code"] for i in a["issues"]])
        (self.root/"tex.png").write_bytes(header+b"different")
        b=audit_asset(p,"mobile")
        self.assertNotEqual(a["resource_fingerprint"],b["resource_fingerprint"])
        self.assertEqual(a["source_sha256"],b["source_sha256"])
        self.assertEqual(compare_reports(a,b)["changes"][0]["change"],"modified")
    def test_html_escapes_asset_names(self):
        p=save(self.root/"quad.gltf",self.doc)
        self.doc["meshes"][0]["primitives"][0]["attributes"]["<script>"]=99;save(p,self.doc)
        out=self.root/"report.html"; rc=main(["audit",str(p),"--output",str(out)])
        self.assertEqual(rc,1);self.assertIn("&lt;script&gt;",out.read_text());self.assertNotIn("<script>",out.read_text())
    def test_instance_triangle_estimate(self):
        self.doc["nodes"].append({"mesh":0,"scale":[-1,1,1]})
        r=audit_asset(save(self.root/"quad.gltf",self.doc))
        self.assertEqual(r["metrics"]["triangles"],2);self.assertEqual(r["metrics"]["instance_triangles"],4)
        self.assertIn("MIRRORED_SCALE",[i["code"] for i in r["issues"]])
    def test_safe_output_extension(self):
        p=save(self.root/"quad.gltf",self.doc);source=p.read_bytes()
        self.assertEqual(main(["audit",str(p),"--output",str(p)]),2)
        self.assertEqual(p.read_bytes(),source)
    def test_real_mcp_subprocess_and_root_boundary(self):
        save(self.root/"quad.gltf",self.doc)
        requests=[{"id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}},{"id":2,"method":"tools/list"},{"id":3,"method":"tools/call","params":{"name":"asset_passport_audit","arguments":{"path":"quad.gltf"}}},{"id":4,"method":"tools/call","params":{"name":"asset_passport_scan","arguments":{"path":".."}}}]
        wire="\n".join(json.dumps({"jsonrpc":"2.0",**r}) for r in requests)+"\n"
        proc=subprocess.run([sys.executable,"-m","asset_passport.mcp","--root",str(self.root)],input=wire,text=True,capture_output=True,timeout=10,check=True)
        responses=[json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(responses[0]["result"]["protocolVersion"],"2025-11-25")
        self.assertEqual(len(responses[1]["result"]["tools"]),2)
        self.assertFalse(responses[2]["result"]["isError"])
        self.assertTrue(responses[3]["result"]["isError"])
