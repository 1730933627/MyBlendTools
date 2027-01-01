"""
MMD骨骼工具模块
生成控制骨骼与曲线、添加样条线IK、勾选骨骼相连项。
"""
import bpy
from bpy.props import PointerProperty, IntProperty
from mathutils import Vector, Euler
from math import radians


# ======================== 属性组 ========================
class MMDToolsProperties(bpy.types.PropertyGroup):
    mmd_armature: PointerProperty(
        name="MMD骨骼",
        type=bpy.types.Object,
        poll=lambda self, obj: obj.type == 'ARMATURE'
    )
    rig_armature: PointerProperty(
        name="Rig骨骼",
        type=bpy.types.Object,
        poll=lambda self, obj: obj.type == 'ARMATURE'
    )
    bone_group_index: IntProperty(
        name="骨骼组",
        default=0
    )


# ======================== 骨骼组列表 ========================
class MMD_UL_bone_groups(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        layout.label(text=item.name)


# ======================== 工具函数 ========================
def world_head(arm, bone):
    return arm.matrix_world @ bone.head


def world_tail(arm, bone):
    return arm.matrix_world @ bone.tail


def create_new_circle():
    bpy.ops.mesh.primitive_circle_add(vertices=32, radius=0.2, enter_editmode=False, align='WORLD')
    circle = bpy.context.active_object
    return circle


# ======================== 生成骨骼与曲线 ========================
class MMD_OT_generate_ctrl_bones(bpy.types.Operator):
    bl_idname = "mmd.generate_ctrl_bones"
    bl_label = "生成控制骨骼与曲线"

    def execute(self, context):
        props = context.scene.mmd_tools_props
        mmd_arm = props.mmd_armature
        rig_arm = props.rig_armature
        idx = props.bone_group_index

        if not mmd_arm or not rig_arm:
            self.report({'ERROR'}, "请选择MMD骨骼和Rig骨骼")
            return {'CANCELLED'}

        bones = [b for b in mmd_arm.pose.bones if b.bone_group == mmd_arm.pose.bone_groups[idx]]
        bones.sort(key=lambda b: world_head(mmd_arm, b).y)

        pos_top = world_tail(mmd_arm, bones[0])
        pos_mid = world_head(mmd_arm, bones[len(bones)//2])
        pos_bot = world_head(mmd_arm, bones[-1])

        bpy.context.view_layer.objects.active = rig_arm
        bpy.ops.object.mode_set(mode='EDIT')

        # 创建骨骼
        b_top = rig_arm.data.edit_bones.new("top")
        b_top.head = pos_top
        b_top.tail = pos_top + Vector((0, 0.1, 0))

        b_mid = rig_arm.data.edit_bones.new("middle")
        b_mid.head = pos_mid
        b_mid.tail = pos_mid + Vector((0, 0.1, 0))

        b_bot = rig_arm.data.edit_bones.new("bottom")
        b_bot.head = pos_bot
        b_bot.tail = pos_bot + Vector((0, 0.1, 0))

        # 父级设置
        if "root" in rig_arm.data.edit_bones:
            b_top.parent = rig_arm.data.edit_bones["root"]
            b_mid.parent = rig_arm.data.edit_bones["root"]
        if "torso" in rig_arm.data.edit_bones:
            b_bot.parent = rig_arm.data.edit_bones["torso"]

        bpy.ops.object.mode_set(mode='POSE')

        # 控制器
        shape = create_new_circle()
        rot = Euler((radians(90), 0, 0))
        for name in ["top", "middle", "bottom"]:
            pb = rig_arm.pose.bones[name]
            pb.custom_shape = shape
            pb.custom_shape_rotation_euler = rot
            pb.custom_shape_scale_xyz = (1.5, 1.5, 1.5)

        # 集合
        coll_name = "WGTS_MMR_Rig_relative3"
        coll = bpy.data.collections.get(coll_name)
        if not coll:
            coll = bpy.data.collections.new(coll_name)
            context.scene.collection.children.link(coll)

        for c in shape.users_collection:
            c.objects.unlink(shape)
        coll.objects.link(shape)

        # 曲线（已反转）
        cu = bpy.data.curves.new("Spline_MMD", 'CURVE')
        cu.dimensions = '3D'
        sp = cu.splines.new('BEZIER')
        sp.bezier_points.add(2)

        sp.bezier_points[0].co = pos_bot
        sp.bezier_points[1].co = pos_mid
        sp.bezier_points[2].co = pos_top

        for p in sp.bezier_points:
            p.handle_left_type = 'AUTO'
            p.handle_right_type = 'AUTO'

        curve_obj = bpy.data.objects.new("Spline_MMD", cu)
        bpy.context.collection.objects.link(curve_obj)

        # 挂钩
        orig_obj = context.active_object
        bpy.context.view_layer.objects.active = curve_obj
        bpy.ops.object.mode_set(mode='EDIT')

        bindings = [("bottom", 0), ("middle", 1), ("top", 2)]
        for bone_name, i in bindings:
            bpy.ops.curve.select_all(action='DESELECT')
            bezier_point = curve_obj.data.splines[0].bezier_points[i]
            bezier_point.select_control_point = True
            bezier_point.select_left_handle = True
            bezier_point.select_right_handle = True

            mod = curve_obj.modifiers.new(f"Hook_{bone_name}", 'HOOK')
            mod.object = rig_arm
            mod.subtarget = bone_name
            bpy.ops.object.hook_assign(modifier=mod.name)
            bpy.ops.object.hook_recenter(modifier=mod.name)

        bpy.ops.object.mode_set(mode='OBJECT')
        bpy.context.view_layer.objects.active = orig_obj

        # 绑定全部完成后，再改控制柄为 ALIGNED
        if curve_obj and curve_obj.type == 'CURVE':
            curve = curve_obj.data
            for spline in curve.splines:
                if spline.type == 'BEZIER':
                    for bp in spline.bezier_points:
                        bp.handle_left_type = 'ALIGNED'
                        bp.handle_right_type = 'ALIGNED'

        self.report({'INFO'}, "✅ 骨骼与曲线生成完成")
        return {'FINISHED'}


# ======================== 添加样条线IK ========================
class MMD_OT_add_spline_ik(bpy.types.Operator):
    bl_idname = "mmd.add_spline_ik"
    bl_label = "添加样条线IK"

    def execute(self, context):
        props = context.scene.mmd_tools_props
        mmd_arm = props.mmd_armature
        idx = props.bone_group_index

        if not mmd_arm:
            self.report({'ERROR'}, "请选择MMD骨骼")
            return {'CANCELLED'}

        curve = bpy.data.objects.get("Spline_MMD")
        if not curve:
            self.report({'ERROR'}, "先生成曲线")
            return {'CANCELLED'}

        group = mmd_arm.pose.bone_groups[idx]
        bones = [b for b in mmd_arm.pose.bones if b.bone_group == group]
        if not bones:
            self.report({'ERROR'}, "骨骼组为空")
            return {'CANCELLED'}

        bones.sort(key=lambda b: world_head(mmd_arm, b).y)
        ik_bone = bones[0]  # 最底部骨骼
        bone_count = len(bones)

        context.view_layer.objects.active = mmd_arm
        bpy.ops.object.mode_set(mode='POSE')

        con = ik_bone.constraints.new(type='SPLINE_IK')
        con.target = curve
        con.chain_count = bone_count

        con.y_scale_mode = 'BONE_ORIGINAL'
        con.xz_scale_mode = 'BONE_ORIGINAL'

        bpy.ops.object.mode_set(mode='OBJECT')
        self.report({'INFO'}, "✅ IK 添加完成")
        return {'FINISHED'}


# ======================== 勾选骨骼相连项 ========================
class MMD_OT_enable_bone_connected(bpy.types.Operator):
    bl_idname = "mmd.enable_bone_connected"
    bl_label = "勾选选中骨骼的相连项"
    bl_description = "给选中的骨骼（若有父级）勾选「相连」选项"

    def execute(self, context):
        armature = context.active_object
        if not armature or armature.type != 'ARMATURE':
            self.report({'ERROR'}, "请先选择骨骼对象（ARMATURE）")
            return {'CANCELLED'}

        prev_mode = armature.mode
        bpy.ops.object.mode_set(mode='EDIT')

        modified_count = 0
        for edit_bone in armature.data.edit_bones:
            if edit_bone.select:
                if edit_bone.parent and not edit_bone.use_connect:
                    edit_bone.use_connect = True
                    modified_count += 1

        bpy.ops.object.mode_set(mode=prev_mode)
        if modified_count > 0:
            self.report({'INFO'}, f"✅ 成功为 {modified_count} 个骨骼勾选相连项")
        else:
            self.report({'INFO'}, "ℹ️ 没有需要修改的骨骼（无父级/已勾选相连）")
        return {'FINISHED'}


# ======================== 面板 ========================
class MMD_PT_BonePanel(bpy.types.Panel):
    bl_label = "MMD骨骼工具"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_idname = "YANLIN_PT_MMDBoneTools"
    bl_category = "MMD"
    bl_order = 1002
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        props = context.scene.mmd_tools_props

        layout.prop(props, "mmd_armature")

        if props.mmd_armature:
            layout.template_list(
                "MMD_UL_bone_groups", "",
                props.mmd_armature.pose, "bone_groups",
                props, "bone_group_index",
                rows=4
            )

        layout.prop(props, "rig_armature")
        layout.operator("mmd.generate_ctrl_bones")
        layout.operator("mmd.add_spline_ik")
        layout.operator("mmd.enable_bone_connected", icon="LINKED")


# ======================== 注册 ========================
classes = [
    MMDToolsProperties,
    MMD_UL_bone_groups,
    MMD_OT_generate_ctrl_bones,
    MMD_OT_add_spline_ik,
    MMD_OT_enable_bone_connected,
    MMD_PT_BonePanel,
]


def register():
    from ._registration import register_classes
    register_classes(classes)
    if not hasattr(bpy.types.Scene, 'mmd_tools_props'):
        bpy.types.Scene.mmd_tools_props = PointerProperty(type=MMDToolsProperties)


def unregister():
    from ._registration import remove_scene_property, unregister_classes
    remove_scene_property('mmd_tools_props')
    unregister_classes(classes)
