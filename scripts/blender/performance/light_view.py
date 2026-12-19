"""Toggle a temporary local view. Select a cloth alone or explicitly select what to keep."""

import bpy
from mathutils import Vector


def center(obj):
    # Vehicle origins can be several metres outside the body.
    return obj.matrix_world @ (sum(map(Vector, obj.bound_box), Vector()) / 8)


def targets(visible):
    selected = [o for o in visible if o.select_get()]
    if not selected:
        raise ValueError("请先选中车衣，或多选要保留的物体")
    if len(selected) == 1 and any(m.type == 'CLOTH' for m in selected[0].modifiers):
        cloth = selected[0]
        bodies = [o for o in visible if o.type == 'MESH'
                  and o.display_type not in {'WIRE', 'BOUNDS'}
                  and not any(m.type in {'CLOTH', 'COLLISION'} for m in o.modifiers)
                  and max(o.dimensions) >= 0.5 * max(cloth.dimensions)]
        origin = center(cloth)
        body = min(bodies, key=lambda o: (center(o) - origin).length, default=None)
        if body and (center(body) - origin).length <= 0.5 * max(body.dimensions):
            selected.append(body)
    return set(selected)


def local_toggle():
    if 'FINISHED' not in bpy.ops.view3d.localview(frame_selected=False):
        raise RuntimeError("无法切换局部视图，请检查选择和视图状态")


def toggle(context):
    view = context.space_data
    shading = view.shading
    # Session-only state, independent for each viewport. Never write to the scene.
    key = ('cc_light_view', context.scene.session_uid, view.as_pointer())
    states = bpy.app.driver_namespace.setdefault('cc_light_views', {})
    if key in states:
        local_id, created, removed, settings = states[key]
        if view.local_view and view.local_view.as_pointer() == local_id:
            if created:
                local_toggle()
            else:
                for obj in context.view_layer.objects:
                    if obj.session_uid in removed:
                        obj.local_view_set(view, True)
        shading.type, shading.show_shadows, shading.show_cavity = settings
        del states[key]
    else:
        if context.mode != 'OBJECT':
            raise ValueError("请先切换到物体模式")
        visible = list(context.visible_objects)
        keep = targets(visible)
        settings = (shading.type, shading.show_shadows, shading.show_cavity)
        created = not view.local_view
        if created:
            local_toggle()
        removed = set()
        states[key] = (view.local_view.as_pointer(), created, removed, settings)
        for obj in visible:
            if obj in keep:
                if created:
                    obj.local_view_set(view, True)
            elif not created:
                removed.add(obj.session_uid)
                obj.local_view_set(view, False)
        shading.type = 'SOLID'
        shading.show_shadows = False
        shading.show_cavity = False
    context.area.tag_redraw()


def main():
    c = bpy.context
    area = c.area
    if not area or area.type != 'VIEW_3D':
        area = max((a for a in c.screen.areas if a.type == 'VIEW_3D'),
                   key=lambda a: a.width * a.height, default=None)
    if not area:
        raise ValueError("当前工作区没有 3D 视图")
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with c.temp_override(area=area, region=region):
        toggle(c)


if __name__ == '__main__':
    main()
