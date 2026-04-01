"""
作者: 琰凛(YanLin)
版本: 1.2.0
"""
bl_info = {
    "name": "常用工具",
    "version": (1, 2, 0),
    "blender": (3, 6, 0),
    "category": "Object",
}

import bpy
from bpy.props import BoolProperty, PointerProperty

# 导入模块化代码
from . import keyframe
from . import bone

# ======================== 折叠面板1：关键帧工具 ========================
class MMD_PT_KeyframePanel(bpy.types.Panel):
    bl_label = "关键帧工具"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "MMD工具"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        layout.prop(context.scene, "kf_include_children", toggle=True)
        layout.operator("kf.scale_keyframes", icon="FULLSCREEN_ENTER")
        layout.operator("kf.shift_keyframes", icon="TIME")

# ======================== 折叠面板2：MMD骨骼工具 ========================
class MMD_PT_BonePanel(bpy.types.Panel):
    bl_label = "MMD骨骼工具"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "MMD工具"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        props = context.scene.mmd_tools_props

        layout.prop(props, "mmd_armature")
        if props.mmd_armature:
            layout.template_list("MMD_UL_bone_groups", "",
                props.mmd_armature.pose, "bone_groups",
                props, "bone_group_index", rows=4)

        layout.prop(props, "rig_armature")
        layout.operator("mmd.generate_ctrl_bones")
        layout.operator("mmd.add_spline_ik")

# ======================== 底部信息面板（可折叠） ========================
class MMD_PT_InfoPanel(bpy.types.Panel):
    bl_label = "关于"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "MMD工具"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        layout.label(text="作者: 琰凛(YanLin)")
        layout.label(text="版本: 1.2.0")

# ======================== 注册 ========================
classes = [
    # 关键帧
    keyframe.KF_OT_Scale,
    keyframe.KF_OT_ShiftChain,
    # 骨骼
    bone.MMDToolsProperties,
    bone.MMD_UL_bone_groups,
    bone.MMD_OT_generate_ctrl_bones,
    bone.MMD_OT_add_spline_ik,
    # 面板
    MMD_PT_KeyframePanel,
    MMD_PT_BonePanel,
    MMD_PT_InfoPanel,
]

def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.kf_include_children = BoolProperty(
        name="同时处理子级",
        description="同时处理子级相机",
        default=True
    )
    bpy.types.Scene.mmd_tools_props = PointerProperty(type=bone.MMDToolsProperties)

def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    del bpy.types.Scene.kf_include_children
    del bpy.types.Scene.mmd_tools_props

if __name__ == "__main__":
    register()