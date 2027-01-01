"""
关键帧工具模块
放大关键帧、智能移动关键帧链。
"""
import bpy
from bpy.props import BoolProperty


# ======================== 关键帧核心函数 ========================
def scale_keyframes(obj, scale_factor=2):
    if not obj.animation_data or not obj.animation_data.action:
        return

    action = obj.animation_data.action
    frames = [kp.co.x for fc in action.fcurves for kp in fc.keyframe_points]
    if not frames:
        return

    min_frame = min(frames)

    for fc in action.fcurves:
        for kp in fc.keyframe_points:
            kp.co.x = (kp.co.x - min_frame) * scale_factor + min_frame
            kp.handle_left.x = (kp.handle_left.x - min_frame) * scale_factor + min_frame
            kp.handle_right.x = (kp.handle_right.x - min_frame) * scale_factor + min_frame


def shift_last_in_chain(obj):
    moved_frames = set()
    if not obj.animation_data or not obj.animation_data.action:
        return moved_frames

    action = obj.animation_data.action
    frame_map = {}

    for fc in action.fcurves:
        for kp in fc.keyframe_points:
            frame = round(kp.co.x)
            frame_map.setdefault(frame, []).append((fc, kp))

    all_frames = sorted(frame_map.keys())

    for i in range(len(all_frames) - 2):
        current = all_frames[i]
        next_ = all_frames[i + 1]
        next2 = all_frames[i + 2]

        if next_ - current == 2 and next2 - current != 4:
            for fc, kp in frame_map[current]:
                kp.co.x += 1
                kp.handle_left.x += 1
                kp.handle_right.x += 1
                moved_frames.add(current)

    for fc in action.fcurves:
        for kp in fc.keyframe_points:
            kp.select_control_point = True

    return moved_frames


def process_object(obj, include_children=False):
    moved_total = set()
    moved_total.update(shift_last_in_chain(obj))

    if include_children:
        for child in obj.children:
            moved_total.update(shift_last_in_chain(child))

    return moved_total


# ======================== 运算符 ========================
class KF_OT_Scale(bpy.types.Operator):
    bl_idname = "kf.scale_keyframes"
    bl_label = "放大关键帧"
    bl_description = "将所有关键帧从起始位置放大（x2）"

    def execute(self, context):
        obj = context.active_object
        if not obj:
            self.report({'WARNING'}, "未选中任何物体")
            return {'CANCELLED'}

        scale_keyframes(obj)
        if context.scene.kf_include_children:
            for child in obj.children:
                scale_keyframes(child)

        self.report({'INFO'}, "关键帧已放大")
        return {'FINISHED'}


class KF_OT_ShiftChain(bpy.types.Operator):
    bl_idname = "kf.shift_keyframes"
    bl_label = "智能移动关键帧"
    bl_description = "移动关键帧链中末尾的关键帧"

    def execute(self, context):
        obj = context.active_object
        if not obj:
            self.report({'WARNING'}, "未选中任何物体")
            return {'CANCELLED'}

        moved = process_object(obj, context.scene.kf_include_children)
        if moved:
            moved = sorted(moved)
            print("移动的关键帧帧号：", moved)
            print(f"总共移动了 {len(moved)} 帧")
            self.report({'INFO'}, f"已移动 {len(moved)} 个关键帧")
        else:
            self.report({'INFO'}, "没有需要移动的关键帧")

        def draw(self, context):
            self.layout.label(text="操作已完成！")

        context.window_manager.popup_menu(draw, title="提示", icon='INFO')
        return {'FINISHED'}


# ======================== 面板 ========================
class MMD_PT_KeyframePanel(bpy.types.Panel):
    bl_label = "关键帧工具"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_idname = "YANLIN_PT_MMDKeyframeTools"
    bl_category = "MMD"
    bl_order = 1001
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        layout.prop(context.scene, "kf_include_children", toggle=True)
        layout.operator("kf.scale_keyframes", icon="FULLSCREEN_ENTER")
        layout.operator("kf.shift_keyframes", icon="TIME")


# ======================== 注册 ========================
classes = [
    KF_OT_Scale,
    KF_OT_ShiftChain,
    MMD_PT_KeyframePanel,
]


def register():
    from ._registration import register_classes
    register_classes(classes)
    if not hasattr(bpy.types.Scene, 'kf_include_children'):
        bpy.types.Scene.kf_include_children = BoolProperty(
            name="同时处理子级",
            description="同时处理子级相机",
            default=True,
        )


def unregister():
    from ._registration import remove_scene_property, unregister_classes
    remove_scene_property('kf_include_children')
    unregister_classes(classes)
