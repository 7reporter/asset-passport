"""Asset Passport — inspect scene meshes in Blender without applying modifiers."""
bl_info = {
    "name":"Asset Passport",
    "author":"Hasan Can Aksu",
    "version":(0,1,0),
    "blender":(4,0,0),
    "location":"3D View > Sidebar > Asset Passport",
    "description":"Generate read-only game asset quality and budget reports",
    "category":"Object",
}

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper
from pathlib import Path
import json

PROFILES={
    "MOBILE":{"max_triangles":50_000,"max_vertices":70_000,"max_materials":8,"max_texture_size":2048},
    "DESKTOP":{"max_triangles":200_000,"max_vertices":300_000,"max_materials":16,"max_texture_size":4096},
    "CINEMATIC":{"max_triangles":1_000_000,"max_vertices":1_500_000,"max_materials":64,"max_texture_size":8192},
}

def inspect_scene(context,profile="DESKTOP",selected_only=True):
    """Analyze evaluated meshes without applying modifiers or changing source geometry."""
    if profile not in PROFILES:raise ValueError("Unknown profile")
    budgets=PROFILES[profile]
    objects=context.selected_objects if selected_only else context.scene.objects
    depsgraph=context.evaluated_depsgraph_get()
    rows=[];issues=[];material_ids=set();images={}
    total_triangles=total_vertices=0
    def issue(severity,code,location,message):
        issues.append(dict(severity=severity,code=code,location=location,message=message))
    def collect_images(tree,visited):
        if tree is None or tree.as_pointer() in visited:return
        visited.add(tree.as_pointer())
        for node in tree.nodes:
            if node.type=="TEX_IMAGE" and node.image is not None:
                images[node.image.as_pointer()]=node.image
            elif node.type=="GROUP" and node.node_tree is not None:collect_images(node.node_tree,visited)
    for obj in sorted(objects,key=lambda o:o.name):
        if obj.type!="MESH":continue
        loc=obj.name
        evaluated=obj.evaluated_get(depsgraph)
        mesh=None
        try:
            mesh=evaluated.to_mesh()
            if mesh is None:raise RuntimeError("No evaluated mesh")
            mesh.calc_loop_triangles()
            vertices=len(mesh.vertices);triangles=len(mesh.loop_triangles)
            total_triangles+=triangles;total_vertices+=vertices
            if not mesh.uv_layers:issue("warning","UV_MISSING",loc,"Evaluated mesh has no UV layers")
            if triangles==0:issue("warning","EMPTY_MESH",loc,"Mesh has no evaluated triangles")
            if any(abs(float(v))<1e-8 for v in obj.scale):issue("warning","ZERO_SCALE",loc,"Object scale includes zero")
            elif obj.matrix_world.to_3x3().determinant()<0:issue("warning","MIRRORED_SCALE",loc,"World transform has negative determinant")
            if any(abs(abs(float(v))-1)>1e-4 for v in obj.scale):issue("info","UNAPPLIED_SCALE",loc,"Object has non-unit local scale; confirm export policy")
            if len(set(round(abs(float(v)),5) for v in obj.scale))>1:issue("info","NONUNIFORM_SCALE",loc,"Non-uniform local scale")
            used=[mat for mat in mesh.materials if mat is not None]
            for material in used:
                material_ids.add(material.as_pointer())
                if material.use_nodes:collect_images(material.node_tree,set())
            rows.append({"name":loc,"vertices":vertices,"triangles":triangles,"uv_layers":len(mesh.uv_layers),"material_slots":len(mesh.materials),"modifiers":len(obj.modifiers)})
        except RuntimeError as exc:issue("error","MESH_UNAVAILABLE",loc,str(exc))
        finally:
            if mesh is not None:evaluated.to_mesh_clear()
    image_rows=[];max_texture=0
    for image in sorted(images.values(),key=lambda i:i.name):
        w,h=int(image.size[0]),int(image.size[1])
        max_texture=max(max_texture,w,h)
        image_rows.append({"name":image.name,"width":w,"height":h,"source":image.source})
        if image.source=="FILE" and not image.packed_file:
            try:
                target=Path(bpy.path.abspath(image.filepath,library=image.library))
                if not target.is_file():issue("warning","IMAGE_UNAVAILABLE",image.name,"External texture file missing or inaccessible")
            except (OSError,ValueError):issue("warning","IMAGE_UNAVAILABLE",image.name,"External texture path unavailable")
        if max(w,h)>budgets["max_texture_size"]:issue("warning","TEXTURE_BUDGET",image.name,f"{w}×{h} exceeds {budgets['max_texture_size']} px")
        if not w or not h:issue("warning","IMAGE_DIMENSIONS_UNKNOWN",image.name,"Image dimensions unavailable; image may not be loaded")
    metrics={"mesh_objects":len(rows),"vertices":total_vertices,"triangles":total_triangles,
             "materials":len(material_ids),"images":len(image_rows),"max_texture_size":max_texture}
    for metric,key,code in (("triangles","max_triangles","TRIANGLE_BUDGET"),("vertices","max_vertices","VERTEX_BUDGET"),("materials","max_materials","MATERIAL_BUDGET")):
        if metrics[metric]>budgets[key]:issue("warning",code,"scene",f"{metrics[metric]:,} exceeds {budgets[key]:,}")
    if not rows:issue("info","NO_MESH","scene","No mesh objects in the chosen scope")
    return {"schema":1,"kind":"blender_scene","profile":profile.lower(),"scene":context.scene.name,"scope":"selected" if selected_only else "scene",
            "budgets":budgets,"metrics":metrics,"objects":rows,"images":image_rows,"issues":issues,
            "issue_counts":{s:sum(i["severity"]==s for i in issues) for s in ("error","warning","info")}}

def _write_text(report):
    text=bpy.data.texts.new("Asset Passport Report")
    text.write(json.dumps(report,indent=2,ensure_ascii=False))
    return text

class AP_OT_audit(bpy.types.Operator):
    bl_idname="asset_passport.audit"
    bl_label="Inspect assets"
    bl_description="Analyze evaluated mesh counts and budget findings"
    def execute(self,context):
        report=inspect_scene(context,context.scene.ap_profile,context.scene.ap_selected)
        text=_write_text(report)
        context.scene.ap_last_report=text.name
        m=report["metrics"];c=report["issue_counts"]
        context.scene.ap_summary=f'{m["mesh_objects"]} meshes · {m["triangles"]:,} tris · {c["warning"]} warnings · {c["error"]} errors'
        self.report({"WARNING"} if c["error"] else {"INFO"},context.scene.ap_summary)
        return {"FINISHED"}

class AP_OT_export(bpy.types.Operator,ExportHelper):
    bl_idname="asset_passport.export_json"
    bl_label="Export passport JSON"
    filename_ext=".json"
    filter_glob:StringProperty(default="*.json",options={"HIDDEN"})
    def execute(self,context):
        report=inspect_scene(context,context.scene.ap_profile,context.scene.ap_selected)
        try:
            Path(self.filepath).write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
        except OSError as exc:
            self.report({"ERROR"},str(exc));return {"CANCELLED"}
        self.report({"INFO"},"Asset Passport report exported")
        return {"FINISHED"}

class AP_PT_panel(bpy.types.Panel):
    bl_label="Asset Passport"
    bl_idname="AP_PT_asset_passport"
    bl_space_type="VIEW_3D"
    bl_region_type="UI"
    bl_category="Asset Passport"
    def draw(self,context):
        layout=self.layout;scene=context.scene
        layout.prop(scene,"ap_profile")
        layout.prop(scene,"ap_selected")
        layout.operator("asset_passport.audit",icon="CHECKMARK")
        layout.operator("asset_passport.export_json",icon="EXPORT")
        if scene.ap_summary:
            box=layout.box()
            for line in scene.ap_summary.split(" · "):box.label(text=line)
            if scene.ap_last_report:box.label(text=scene.ap_last_report,icon="TEXT")

classes=(AP_OT_audit,AP_OT_export,AP_PT_panel)

def register():
    for cls in classes:bpy.utils.register_class(cls)
    bpy.types.Scene.ap_profile=EnumProperty(name="Profile",items=[("MOBILE","Mobile","Conservative prototype budget"),("DESKTOP","Desktop","Desktop prototype budget"),("CINEMATIC","Cinematic","Higher fidelity prototype budget")],default="DESKTOP")
    bpy.types.Scene.ap_selected=BoolProperty(name="Selected meshes only",default=True)
    bpy.types.Scene.ap_summary=StringProperty(name="Audit summary")
    bpy.types.Scene.ap_last_report=StringProperty(name="Last report")

def unregister():
    for name in ("ap_profile","ap_selected","ap_summary","ap_last_report"):
        if hasattr(bpy.types.Scene,name):delattr(bpy.types.Scene,name)
    for cls in reversed(classes):bpy.utils.unregister_class(cls)

if __name__=="__main__":register()
