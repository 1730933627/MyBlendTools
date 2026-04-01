import bpy
from bpy.props import BoolProperty

# ======================== 关键帧核心函数 ========================
# 放大关键帧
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

# 智能移动关键帧
def shift_last_in_chain(obj):
    moved_frames = set()
    if not obj.animation_data or not obj.animation_data.action:
        return moved_frames

    action = obj.animation_data.action
    frame_map = {}

    # 收集关键帧位置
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

    # 全部选中用于可视化
    for fc in action.fcurves:
        for kp in fc.keyframe_points:
            kp.select_control_point = True

    return moved_frames

# 处理对象（包含子级选项）
def process_object(obj, include_children=False):
    moved_total = set()
    moved_total.update(shift_last_in_chain(obj))

    if include_children:
        for child in obj.children:
            moved_total.update(shift_last_in_chain(child))

    return moved_total

# ======================== 关键帧操作类 ========================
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

        # 弹窗提示
        def draw(self, context):
            self.layout.label(text="操作已完成！")

        context.window_manager.popup_menu(draw, title="提示", icon='INFO')
        return {'FINISHED'}