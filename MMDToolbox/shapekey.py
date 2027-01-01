"""
形态键工具模块
通过表面形变(Surface Deform)修改器，将目标网格的形态键转移到要修改网格。
"""
import bpy
from bpy.props import (
    PointerProperty, BoolProperty, StringProperty,
    CollectionProperty, IntProperty,
)
from bpy.types import PropertyGroup, Operator, Panel, UIList


# =============================================================================
# 属性组
# =============================================================================
class SK_ShapeKeyItem(PropertyGroup):
    """形态键列表中的单项"""
    name: StringProperty(name="形态键名")
    selected: BoolProperty(name="选中", default=True)


class SK_ToolProps(PropertyGroup):
    """形态键工具的场景属性"""
    source_mesh: PointerProperty(
        name="要修改网格",
        type=bpy.types.Object,
        poll=lambda self, obj: obj.type == 'MESH',
        description="将被添加表面形变修改器、并接收形态键的网格",
    )
    target_mesh: PointerProperty(
        name="目标网格",
        type=bpy.types.Object,
        poll=lambda self, obj: obj.type == 'MESH',
        description="提供形态键来源、作为表面形变目标的网格",
    )
    shapekey_items: CollectionProperty(type=SK_ShapeKeyItem)
    shapekey_index: IntProperty(default=0)

    keep_modifier: BoolProperty(
        name="保留表面形变修改器",
        default=False,
        description="转移完成后保留表面形变修改器（默认移除）",
    )


# =============================================================================
# UIList：目标网格形态键多选列表
# =============================================================================
class SK_UL_ShapeKeys(UIList):
    def draw_item(self, context, layout, data, item, icon,
                  active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, "selected", text="")
        row.label(text=item.name, icon='SHAPEKEY_DATA')

    def filter_items(self, context, data, propname):
        # 不做过滤/排序，保持原顺序
        flt_flags = []
        flt_neworder = []
        return flt_flags, flt_neworder


# =============================================================================
# 运算符
# =============================================================================
class SK_OT_PickSource(Operator):
    """吸取当前选中物体为要修改网格"""
    bl_idname = "sk.pick_source"
    bl_label = "吸取要修改网格"
    bl_description = "将当前激活物体设为要修改网格"

    def execute(self, context):
        obj = context.active_object
        props = context.scene.sk_tool_props
        if obj and obj.type == 'MESH':
            props.source_mesh = obj
            self.report({'INFO'}, f"要修改网格: {obj.name}")
        else:
            self.report({'WARNING'}, "请先选中一个网格(Mesh)物体")
            return {'CANCELLED'}
        return {'FINISHED'}


class SK_OT_PickTarget(Operator):
    """吸取当前选中物体为目标网格，并刷新形态键列表"""
    bl_idname = "sk.pick_target"
    bl_label = "吸取目标网格"
    bl_description = "将当前激活物体设为目标网格，并自动读取其形态键"

    def execute(self, context):
        obj = context.active_object
        props = context.scene.sk_tool_props
        if obj and obj.type == 'MESH':
            props.target_mesh = obj
            bpy.ops.sk.refresh_shapekeys()
            self.report({'INFO'}, f"目标网格: {obj.name}")
        else:
            self.report({'WARNING'}, "请先选中一个网格(Mesh)物体")
            return {'CANCELLED'}
        return {'FINISHED'}


class SK_OT_RefreshShapeKeys(Operator):
    """从目标网格读取形态键列表"""
    bl_idname = "sk.refresh_shapekeys"
    bl_label = "刷新形态键"
    bl_description = "重新读取目标网格的形态键列表（自动跳过 Basis）"

    @classmethod
    def poll(cls, context):
        return context.scene.sk_tool_props.target_mesh is not None

    def execute(self, context):
        props = context.scene.sk_tool_props
        target = props.target_mesh
        props.shapekey_items.clear()

        if not target.data.shape_keys:
            self.report({'INFO'}, "目标网格没有形态键")
            return {'FINISHED'}

        ref_name = target.data.shape_keys.reference_key.name
        count = 0
        for kb in target.data.shape_keys.key_blocks:
            if kb.name == ref_name:
                continue  # 跳过基础形态键
            item = props.shapekey_items.add()
            item.name = kb.name
            item.selected = True
            count += 1

        self.report({'INFO'}, f"已加载 {count} 个形态键")
        return {'FINISHED'}


class SK_OT_TransferShapeKeys(Operator):
    """
    转移形态键核心逻辑：
    1. 给要修改网格添加 Surface Deform 修改器，目标设为目标网格
    2. 执行绑定
    3. 逐个激活目标形态键 → 将修改器形变烘焙为形态键 → 重命名
    4. 清理修改器、恢复目标形态键原值
    """
    bl_idname = "sk.transfer_shapekeys"
    bl_label = "转移形态键"
    bl_description = "通过表面形变修改器将选中的形态键转移到要修改网格"

    @classmethod
    def poll(cls, context):
        props = context.scene.sk_tool_props
        return (props.source_mesh is not None
                and props.target_mesh is not None
                and len(props.shapekey_items) > 0)

    def execute(self, context):
        props = context.scene.sk_tool_props
        source = props.source_mesh
        target = props.target_mesh

        # 收集勾选的形态键名
        selected_names = [it.name for it in props.shapekey_items if it.selected]
        if not selected_names:
            self.report({'WARNING'}, "请至少勾选一个形态键")
            return {'CANCELLED'}

        if source == target:
            self.report({'WARNING'}, "要修改网格和目标网格不能是同一个物体")
            return {'CANCELLED'}

        if not target.data.shape_keys:
            self.report({'ERROR'}, "目标网格没有形态键")
            return {'CANCELLED'}

        # ---- 保存现场 ----
        prev_active = context.active_object
        prev_selected = [o for o in context.selected_objects]
        prev_mode = source.mode if source else 'OBJECT'

        # 确保 source 有基础形态键
        if not source.data.shape_keys:
            source.shape_key_add(name='Basis')

        # 记录并归零目标网格所有形态键值
        target_sk = target.data.shape_keys
        original_values = {}
        for kb in target_sk.key_blocks:
            original_values[kb.name] = kb.value
            kb.value = 0.0

        # ---- 切到 OBJECT 模式，激活 source ----
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for o in context.selected_objects:
            o.select_set(False)
        source.select_set(True)
        context.view_layer.objects.active = source

        # ---- 添加 Surface Deform 修改器 ----
        mod_name = "SKTransfer_SurfaceDeform"
        # 清理同名旧修改器
        for m in list(source.modifiers):
            if m.name == mod_name:
                source.modifiers.remove(m)

        mod = source.modifiers.new(name=mod_name, type='SURFACE_DEFORM')
        mod.target = target

        # ---- 绑定 ----
        context.view_layer.update()
        try:
            bpy.ops.object.surfacedeform_bind(modifier=mod_name)
        except RuntimeError as e:
            self.report({'ERROR'}, f"表面形变绑定失败: {e}")
            self._cleanup(source, mod, target_sk, original_values,
                          prev_active, prev_selected, prev_mode)
            return {'CANCELLED'}

        if not mod.is_bound:
            self.report({'ERROR'},
                        "绑定失败：请检查两网格是否靠近、拓扑是否兼容，"
                        "或调大修改器的 Falloff 后手动绑定重试")
            source.modifiers.remove(mod)
            self._restore_target(target_sk, original_values)
            self._restore_selection(prev_active, prev_selected, prev_mode, source)
            return {'CANCELLED'}

        # ---- 逐个转移形态键 ----
        transferred = []
        failed = []
        for sk_name in selected_names:
            if sk_name not in target_sk.key_blocks:
                failed.append(sk_name)
                continue

            # 激活当前形态键
            target_sk.key_blocks[sk_name].value = 1.0
            context.view_layer.update()

            # 将修改器当前形变烘焙为形态键（保留修改器以便继续生成）
            try:
                bpy.ops.object.modifier_apply_as_shapekey(
                    keep_modifier=True,
                    modifier=mod_name,
                )
            except RuntimeError as e:
                self.report({'WARNING'}, f"形态键「{sk_name}」烘焙失败: {e}")
                failed.append(sk_name)
                target_sk.key_blocks[sk_name].value = 0.0
                continue

            # 找到刚生成的形态键（最后一个）并重命名
            new_kb = source.data.shape_keys.key_blocks[-1]
            # 若重名，先删旧的
            if sk_name in source.data.shape_keys.key_blocks:
                old_kb = source.data.shape_keys.key_blocks[sk_name]
                if old_kb != new_kb:
                    source.shape_key_remove(old_kb)
            new_kb.name = sk_name
            new_kb.value = 0.0  # 默认不启用
            transferred.append(sk_name)

            # 归零，准备下一个
            target_sk.key_blocks[sk_name].value = 0.0

        # ---- 收尾 ----
        if not props.keep_modifier:
            source.modifiers.remove(mod)

        self._restore_target(target_sk, original_values)
        self._restore_selection(prev_active, prev_selected, prev_mode, source)

        msg = f"成功转移 {len(transferred)} 个形态键"
        if failed:
            msg += f"，失败 {len(failed)} 个: {', '.join(failed)}"
        self.report({'INFO'}, msg)
        return {'FINISHED'}

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    def _restore_target(self, target_sk, original_values):
        for kb in target_sk.key_blocks:
            if kb.name in original_values:
                kb.value = original_values[kb.name]

    def _restore_selection(self, prev_active, prev_selected, prev_mode, source):
        for o in bpy.context.selected_objects:
            o.select_set(False)
        for o in prev_selected:
            o.select_set(True)
        if prev_active:
            bpy.context.view_layer.objects.active = prev_active
        # 尝试恢复模式
        try:
            if prev_mode != 'OBJECT' and source:
                bpy.context.view_layer.objects.active = source
                bpy.ops.object.mode_set(mode=prev_mode)
                if prev_active:
                    bpy.context.view_layer.objects.active = prev_active
        except Exception:
            pass

    def _cleanup(self, source, mod, target_sk, original_values,
                 prev_active, prev_selected, prev_mode):
        try:
            source.modifiers.remove(mod)
        except Exception:
            pass
        self._restore_target(target_sk, original_values)
        self._restore_selection(prev_active, prev_selected, prev_mode, source)


# =============================================================================
# 面板
# =============================================================================
class MMD_PT_ShapeKeyPanel(Panel):
    bl_label = "形态键工具"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_idname = "YANLIN_PT_MMDShapeKey"
    bl_category = "MMD"
    bl_order = 1004
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        props = context.scene.sk_tool_props

        # ---- 要修改网格 ----
        row = layout.row(align=True)
        row.prop(props, "source_mesh", text="要修改")
        row.operator("sk.pick_source", text="", icon='EYEDROPPER')

        # ---- 目标网格 ----
        row = layout.row(align=True)
        row.prop(props, "target_mesh", text="目标")
        row.operator("sk.pick_target", text="", icon='EYEDROPPER')

        layout.separator()

        # ---- 目标网格形态键多选列表 ----
        if props.target_mesh:
            row = layout.row()
            row.template_list(
                "SK_UL_ShapeKeys", "sk_shapekey_list",
                props, "shapekey_items",
                props, "shapekey_index",
                rows=6,
            )
            row = layout.row(align=True)
            row.operator("sk.refresh_shapekeys", text="刷新列表",
                         icon='FILE_REFRESH')
            # 全选/全不选
            row.operator("sk.select_all", text="全选", icon='CHECKBOX_HLT')
            row.operator("sk.select_none", text="全不选",
                         icon='CHECKBOX_DEHLT')
        else:
            layout.label(text="请先选择目标网格", icon='INFO')

        layout.separator()
        layout.prop(props, "keep_modifier", toggle=True)

        # ---- 转移按钮 ----
        layout.operator("sk.transfer_shapekeys",
                        text="转移形态键", icon='SHAPEKEY_DATA')


# =============================================================================
# 辅助运算符：全选 / 全不选
# =============================================================================
class SK_OT_SelectAll(Operator):
    bl_idname = "sk.select_all"
    bl_label = "全选"
    bl_description = "勾选列表中所有形态键"

    def execute(self, context):
        for item in context.scene.sk_tool_props.shapekey_items:
            item.selected = True
        return {'FINISHED'}


class SK_OT_SelectNone(Operator):
    bl_idname = "sk.select_none"
    bl_label = "全不选"
    bl_description = "取消勾选列表中所有形态键"

    def execute(self, context):
        for item in context.scene.sk_tool_props.shapekey_items:
            item.selected = False
        return {'FINISHED'}


# =============================================================================
# 注册
# =============================================================================
classes = [
    SK_ShapeKeyItem,
    SK_ToolProps,
    SK_UL_ShapeKeys,
    SK_OT_PickSource,
    SK_OT_PickTarget,
    SK_OT_RefreshShapeKeys,
    SK_OT_SelectAll,
    SK_OT_SelectNone,
    SK_OT_TransferShapeKeys,
    MMD_PT_ShapeKeyPanel,
]


def register():
    from ._registration import register_classes
    register_classes(classes)
    if not hasattr(bpy.types.Scene, 'sk_tool_props'):
        bpy.types.Scene.sk_tool_props = PointerProperty(type=SK_ToolProps)


def unregister():
    from ._registration import remove_scene_property, unregister_classes
    remove_scene_property('sk_tool_props')
    unregister_classes(classes)
