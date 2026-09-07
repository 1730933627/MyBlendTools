bl_info = {
    "name": "常用工具",
    "version": (1, 3, 0),
    "blender": (3, 6, 0),
    "category": "Object",
}

import bpy
from bpy.props import BoolProperty, PointerProperty, EnumProperty

# 导入模块化代码
from . import keyframe
from . import bone
from . import monitor   # ⭐ 新增 Render Monitor

# =========================================================
# 关键帧工具面板（保持不变）
# =========================================================
class MMD_PT_KeyframePanel(bpy.types.Panel):
    bl_label = "关键帧工具"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "MMD工具"

    def draw(self, context):
        layout = self.layout
        layout.prop(context.scene, "kf_include_children", toggle=True)
        layout.operator("kf.scale_keyframes", icon="FULLSCREEN_ENTER")
        layout.operator("kf.shift_keyframes", icon="TIME")


# =========================================================
# 骨骼工具面板（保持不变）
# =========================================================
class MMD_PT_BonePanel(bpy.types.Panel):
    bl_label = "MMD骨骼工具"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "MMD工具"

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


# =========================================================
# ⭐ Render Monitor 面板（修复后）
# =========================================================
class MMD_PT_RenderMonitorPanel(bpy.types.Panel):
    bl_label = "渲染监视"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "MMD工具"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        props = scene.render_monitor

        layout.label(text=f"启动服务需要安装模块,默认端口8765")

        # =================================================
        # 状态灯
        # =================================================
        is_running = monitor.STATE.get("running", False)

        row = layout.row()
        if is_running:
            row.alert = False
            row.label(text="RUNNING", icon='CHECKMARK')
        else:
            row.alert = True
            row.label(text="STOPPED", icon='X')

        # =================================================
        # 模式 + 控制
        # =================================================
        layout.prop(props, "mode")
        layout.separator()
        
        row = layout.row()
        row.operator("rendermonitor.start", icon="PLAY")
        row.operator("rendermonitor.stop", icon="PAUSE")
        layout.separator()

        # 1. 渲染引擎
        engine = monitor.STATE.get('engine', scene.render.engine)
        layout.label(text=f"渲染引擎：{engine}")

        # 2. 当前帧
        frame_current = monitor.STATE.get('frame_current', scene.frame_current)
        layout.label(text=f"当前帧：{frame_current}")

        # 3. 起始 / 结束帧
        frame_start = monitor.STATE.get('frame_start', scene.frame_start)
        frame_end = monitor.STATE.get('frame_end', scene.frame_end)
        layout.label(text=f"帧范围：{frame_start} / {frame_end}")

        # 4. 进度
        progress = monitor.STATE.get("frame_progress", 0.0)
        layout.label(text=f"进度：{progress:.2f}%")

        # 5. 帧渲染时间
        frame_time = monitor.STATE.get("frame_time_sec", 0.0)
        if frame_time > 0:
            layout.label(text=f"当前帧耗时：{monitor.format_time(frame_time)}")
        else:
            layout.label(text="当前帧耗时：00:00:00")

        # 6. ETA（预计剩余时间）
        eta_str = monitor.STATE.get("eta_str", "N/A")
        layout.label(text=f"预计剩余时间（ETA）：{eta_str}")

        layout.separator()
        layout.label(text="渲染完成后操作设置：")
        props = scene.render_monitor
        layout.prop(props, "auto_save_after_render", toggle=True)
        layout.prop(props, "auto_shutdown_after_render", toggle=True)


# =========================================================
# 关于面板（保持不变）
# =========================================================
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
        # 安装依赖按钮（核心功能）
        layout.separator()
        layout.operator("rendermonitor.install_deps", text="安装渲染监视依赖", icon="IMPORT")


# =========================================================
# Render Monitor 属性（保持不变）
# =========================================================
class RenderMonitorProps(bpy.types.PropertyGroup):
    mode: EnumProperty(
        name="Mode",
        items=[
            ("HTTP", "HTTP", ""),
            ("WS", "WebSocket", ""),
        ],
        default="HTTP"
    )
    auto_save_after_render: BoolProperty(
        name="渲染完成自动保存",
        default=False,
        description="勾选：渲染全部完成自动保存工程；取消勾选：不保存"
    )
    auto_shutdown_after_render: BoolProperty(
        name="渲染完成自动关机",
        default=False,
        description="勾选：渲染全部完成自动关机；取消勾选：不关机"
    )


# =========================================================
# Render Monitor Operator（保持不变）
# =========================================================
class RENDERMONITOR_OT_start(bpy.types.Operator):
    bl_idname = "rendermonitor.start"
    bl_label = "Start"

    def execute(self, context):
        monitor.STATE["mode"] = context.scene.render_monitor.mode
        monitor.start()
        self.report({'INFO'}, f"Render Monitor Started ({monitor.STATE['mode']} mode)")
        return {"FINISHED"}


class RENDERMONITOR_OT_stop(bpy.types.Operator):
    bl_idname = "rendermonitor.stop"
    bl_label = "Stop"

    def execute(self, context):
        monitor.stop()
        self.report({'INFO'}, "Render Monitor Stopped")
        return {"FINISHED"}


# =========================================================
# 安装依赖（新增）
# =========================================================
class RENDERMONITOR_OT_InstallDeps(bpy.types.Operator):
    bl_idname = "rendermonitor.install_deps"
    bl_label = "安装依赖"
    bl_description = "自动安装Flask和WebSockets依赖库"

    def execute(self, context):
        from . import download
        msg = download.check_and_install_dependencies()
        self.report({'INFO'}, msg)
        return {'FINISHED'}


# =========================================================
# 注册（保持不变）
# =========================================================
classes = [
    # keyframe
    keyframe.KF_OT_Scale,
    keyframe.KF_OT_ShiftChain,

    # bone
    bone.MMDToolsProperties,
    bone.MMD_UL_bone_groups,
    bone.MMD_OT_generate_ctrl_bones,
    bone.MMD_OT_add_spline_ik,
    bone.MMD_OT_enable_bone_connected,

    # render monitor props + ops
    RenderMonitorProps,
    RENDERMONITOR_OT_start,
    RENDERMONITOR_OT_stop,
    RENDERMONITOR_OT_InstallDeps,

    # panels
    MMD_PT_KeyframePanel,
    MMD_PT_BonePanel,
    MMD_PT_RenderMonitorPanel,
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

    # ⭐ Render Monitor scene property
    bpy.types.Scene.render_monitor = PointerProperty(type=RenderMonitorProps)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)

    del bpy.types.Scene.kf_include_children
    del bpy.types.Scene.mmd_tools_props
    del bpy.types.Scene.render_monitor


if __name__ == "__main__":
    register()