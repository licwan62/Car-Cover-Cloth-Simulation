import bpy
from mathutils import Vector
from bpy.props import FloatProperty, StringProperty, BoolProperty


# ============================================================
# HELPERS
# ============================================================

def get_descendants(obj):
    result = []

    for child in obj.children:
        result.append(child)
        result.extend(get_descendants(child))

    return result


def get_source_objects():
    selected = list(bpy.context.selected_objects)

    if not selected:
        raise RuntimeError(
            "没有选中对象，请先选中 Sketchfab 模型的 Root / Empty / Mesh。"
        )

    objects = []

    for obj in selected:
        if obj not in objects:
            objects.append(obj)

        for child in get_descendants(obj):
            if child not in objects:
                objects.append(child)

    return objects


def world_bbox(obj):
    return [
        obj.matrix_world @ Vector(corner)
        for corner in obj.bound_box
    ]


def get_world_dimensions(obj):
    bbox = world_bbox(obj)

    xs = [p.x for p in bbox]
    ys = [p.y for p in bbox]
    zs = [p.z for p in bbox]

    return Vector((
        max(xs) - min(xs),
        max(ys) - min(ys),
        max(zs) - min(zs)
    ))


def center_and_ground(obj):
    bbox = world_bbox(obj)

    min_x = min(v.x for v in bbox)
    max_x = max(v.x for v in bbox)

    min_y = min(v.y for v in bbox)
    max_y = max(v.y for v in bbox)

    min_z = min(v.z for v in bbox)

    center_x = (min_x + max_x) / 2
    center_y = (min_y + max_y) / 2

    obj.location.x -= center_x
    obj.location.y -= center_y
    obj.location.z -= min_z

    bpy.context.view_layer.update()


# ============================================================
# OPERATOR
# ============================================================

class OBJECT_OT_standardize_vehicle(bpy.types.Operator):
    bl_idname = "object.standardize_vehicle"
    bl_label = "合并车身并按真实车长缩放"
    bl_description = "合并 Sketchfab Mesh，并按照真实车长进行等比例缩放"
    bl_options = {'REGISTER', 'UNDO'}

    target_length_mm: FloatProperty(
        name="真实车长",
        description="车辆真实长度，单位 mm",
        default=4963.0,
        min=100.0,
        max=30000.0
    )

    output_name: StringProperty(
        name="输出名称",
        description="合并后 Mesh 对象名称",
        default="CAR_MEASURE"
    )

    center_ground: BoolProperty(
        name="居中并落地",
        description="XY 居中，并让模型最低点位于 Z=0",
        default=True
    )

    def execute(self, context):

        try:

            # ============================================================
            # 1. Object Mode
            # ============================================================

            if context.object and context.object.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')


            # ============================================================
            # 2. 获取选择范围
            # ============================================================

            source_objects = get_source_objects()

            mesh_objects = [
                obj for obj in source_objects
                if obj.type == 'MESH'
            ]

            if not mesh_objects:
                self.report({'ERROR'}, "选择范围内没有找到 Mesh")
                return {'CANCELLED'}


            print("\n")
            print("=" * 70)
            print("CAR MEASUREMENT PREPROCESS")
            print("=" * 70)

            print(f"找到 Mesh 数量: {len(mesh_objects)}")


            # ============================================================
            # 3. 清除 Parent，保持世界坐标
            # ============================================================

            for obj in mesh_objects:

                matrix_world = obj.matrix_world.copy()

                obj.parent = None
                obj.matrix_world = matrix_world

                obj.hide_set(False)
                obj.hide_viewport = False


            context.view_layer.update()


            # ============================================================
            # 4. 合并全部 Mesh
            # ============================================================

            bpy.ops.object.select_all(action='DESELECT')

            for obj in mesh_objects:
                obj.select_set(True)

            active_obj = mesh_objects[0]

            context.view_layer.objects.active = active_obj

            bpy.ops.object.join()

            car = context.active_object
            car.name = self.output_name


            # ============================================================
            # 5. Apply Rotation + Scale
            # ============================================================

            bpy.ops.object.transform_apply(
                location=False,
                rotation=True,
                scale=True
            )

            context.view_layer.update()


            # ============================================================
            # 6. 当前包围盒尺寸
            # ============================================================

            dims_before = get_world_dimensions(car)

            xyz_before = [
                dims_before.x,
                dims_before.y,
                dims_before.z
            ]

            current_length = max(xyz_before)

            if current_length <= 0:
                self.report({'ERROR'}, "无法计算当前模型长度")
                return {'CANCELLED'}


            # ============================================================
            # 7. Scene Unit
            # ============================================================

            scene = context.scene

            scale_length = scene.unit_settings.scale_length

            if scale_length == 0:
                scale_length = 1.0


            # mm → m → Blender Unit
            target_length_bu = (
                self.target_length_mm / 1000.0
            ) / scale_length


            # ============================================================
            # 8. 等比例缩放
            # ============================================================

            scale_factor = target_length_bu / current_length

            car.scale = (
                scale_factor,
                scale_factor,
                scale_factor
            )

            context.view_layer.update()


            # ============================================================
            # 9. Apply Scale
            # ============================================================

            context.view_layer.objects.active = car
            car.select_set(True)

            bpy.ops.object.transform_apply(
                location=False,
                rotation=False,
                scale=True
            )

            context.view_layer.update()


            # ============================================================
            # 10. Origin
            # ============================================================

            bpy.ops.object.origin_set(
                type='ORIGIN_GEOMETRY',
                center='BOUNDS'
            )


            # ============================================================
            # 11. Center + Ground
            # ============================================================

            if self.center_ground:
                center_and_ground(car)


            # ============================================================
            # 12. 最终尺寸
            # ============================================================

            dims = get_world_dimensions(car)

            x_mm = dims.x * scale_length * 1000
            y_mm = dims.y * scale_length * 1000
            z_mm = dims.z * scale_length * 1000

            sorted_dims = sorted(
                [x_mm, y_mm, z_mm],
                reverse=True
            )

            length_mm = sorted_dims[0]
            width_mm = sorted_dims[1]
            height_mm = sorted_dims[2]


            # ============================================================
            # OUTPUT
            # ============================================================

            print("\n")
            print("=" * 70)
            print("FINAL VEHICLE DIMENSIONS")
            print("=" * 70)

            print(f"Object: {car.name}")

            print("\nWorld XYZ:")
            print(f"X: {x_mm:.1f} mm")
            print(f"Y: {y_mm:.1f} mm")
            print(f"Z: {z_mm:.1f} mm")

            print("\nInferred Vehicle Dimensions:")
            print(f"Length : {length_mm:.1f} mm")
            print(f"Width  : {width_mm:.1f} mm")
            print(f"Height : {height_mm:.1f} mm")

            print(
                f"\nL × W × H = "
                f"{length_mm:.1f} × "
                f"{width_mm:.1f} × "
                f"{height_mm:.1f} mm"
            )

            print(f"\nScale Factor: {scale_factor:.6f}")

            print("=" * 70)


            self.report(
                {'INFO'},
                f"{car.name}: "
                f"{length_mm:.0f} × "
                f"{width_mm:.0f} × "
                f"{height_mm:.0f} mm"
            )

            return {'FINISHED'}


        except Exception as e:

            self.report({'ERROR'}, str(e))

            print("\nERROR:")
            print(e)

            return {'CANCELLED'}


    def invoke(self, context, event):

        return context.window_manager.invoke_props_dialog(
            self,
            width=420
        )


    def draw(self, context):

        layout = self.layout

        col = layout.column(align=True)

        col.label(text="车辆尺寸标准化")

        col.separator()

        col.prop(
            self,
            "target_length_mm",
            text="真实车长 mm"
        )

        col.prop(
            self,
            "output_name"
        )

        col.separator()

        col.prop(
            self,
            "center_ground"
        )


# ============================================================
# REGISTER
# ============================================================

classes = (
    OBJECT_OT_standardize_vehicle,
)


def register():

    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":

    previous = getattr(bpy.types, OBJECT_OT_standardize_vehicle.__name__, None)
    if previous is not None:
        bpy.utils.unregister_class(previous)

    register()

    bpy.ops.object.standardize_vehicle('INVOKE_DEFAULT')
