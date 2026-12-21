"""Run using Blender: blender -b --factory-startup --python tests/blender_smoke.py."""
import sys
from pathlib import Path
import tempfile
import json
import bpy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"blender"))
import asset_passport_addon as addon
addon.register()
try:
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mesh.primitive_cube_add()
    cube=bpy.context.object;cube.name="PassportDemoCube"
    modifier=cube.modifiers.new("Subdivision","SUBSURF");modifier.levels=1
    before_vertices=len(cube.data.vertices)
    report=addon.inspect_scene(bpy.context,"MOBILE",True)
    assert report["metrics"]["mesh_objects"]==1,report
    assert report["metrics"]["triangles"]==48,report
    assert len(cube.data.vertices)==before_vertices==8
    assert len(cube.modifiers)==1
    assert bpy.ops.asset_passport.audit()=={"FINISHED"}
    text=bpy.data.texts[bpy.context.scene.ap_last_report]
    assert json.loads(text.as_string())["metrics"]["triangles"]==48
    with tempfile.TemporaryDirectory() as d:
        target=Path(d)/"passport.json"
        assert bpy.ops.asset_passport.export_json(filepath=str(target))=={"FINISHED"}
        assert json.loads(target.read_text())["kind"]=="blender_scene"
    print("BLENDER_SMOKE_PASS")
finally:
    addon.unregister()
