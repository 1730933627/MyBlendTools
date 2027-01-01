"""
顶点组工具模块
多选顶点组（勾选框=Ctrl单选 / 范围选中按钮=Shift连选），批量锁定、删除。
锁定操作 Blender 原生 lock_weight 属性，与属性编辑器顶点组面板同步。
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
class VG_Item(PropertyGroup):
    """顶点组列表中的单项（selected 为插件多选状态，锁定状态读原生 lock_weight）"""
    name: StringProperty(name="顶点组名")
    selected: BoolProperty(name="选中", default=False)


class VG_ToolProps(PropertyGroup):
    target_object: PointerProperty(
        name="目标物体",
        type=bpy.types.Object,
        poll=lambda self, obj: obj.type == 'MESH',
        description="要操作顶点组的网格物体",
    )
    items: CollectionProperty(type=VG_Item)
    active_index: IntProperty(default=0)


# =============================================================================
# 工具函数
# =============================================================================
def _get_object(context):
    props = context.scene.vg_tool_props
    obj = props.target_object
    if obj and obj.type == 'MESH':
        return obj
    obj = context.active_object
    if obj and obj.type == 'MESH':
        return obj
    return None


def _is_locked(obj, name):
    """读取顶点组原生 lock_weight 状态"""
    vg = obj.vertex_groups.get(name)
    return vg.lock_weight if vg else False


# =============================================================================
# UIList
# =============================================================================
class VG_UL_VertexGroups(UIList):
    def draw_item(self, context, layout, data, item, icon,
                  active_data, active_propname, index):
        obj = _get_object(context)
        row = layout.row(align=True)
        row.prop(item, "selected", text="")
        # 锁定状态从原生 lock_weight 读取
        if obj and _is_locked(obj, item.name):
            row.label(text="", icon='LOCKED')
        else:
            row.label(text="", icon='BLANK1')
        row.label(text=item.name, icon='GROUP_VERTEX')

    def filter_items(self, context, data, propname):
        return [], []


# =============================================================================
# 运算符
# =============================================================================
class VG_OT_PickObject(Operator):
    bl_idname = "vg.pick_object"
    bl_label = "吸取物体"
    bl_description = "将当前激活物体设为目标物体，并读取其顶点组"

    def execute(self, context):
        obj = context.active_object
        props = context.scene.vg_tool_props
        if obj and obj.type == 'MESH':
            props.target_object = obj
            bpy.ops.vg.refresh()
            self.report({'INFO'}, f"目标物体: {obj.name}")
        else:
            self.report({'WARNING'}, "请先选中一个网格(Mesh)物体")
            return {'CANCELLED'}
        return {'FINISHED'}


class VG_OT_Refresh(Operator):
    bl_idname = "vg.refresh"
    bl_label = "刷新列表"
    bl_description = "重新读取目标物体的顶点组列表"

    def execute(self, context):
        props = context.scene.vg_tool_props
        obj = _get_object(context)
        if not obj:
            self.report({'WARNING'}, "没有有效的网格物体")
            return {'CANCELLED'}
        props.items.clear()

        if not obj.vertex_groups:
            self.report({'INFO'}, "目标物体没有顶点组")
            return {'FINISHED'}

        for vg in obj.vertex_groups:
            item = props.items.add()
            item.name = vg.name
            item.selected = False

        self.report({'INFO'}, f"已加载 {len(props.items)} 个顶点组")
        return {'FINISHED'}


class VG_OT_SelectAll(Operator):
    bl_idname = "vg.select_all"
    bl_label = "全选"
    bl_description = "勾选列表中所有顶点组"

    def execute(self, context):
        for item in context.scene.vg_tool_props.items:
            item.selected = True
        return {'FINISHED'}


class VG_OT_SelectNone(Operator):
    bl_idname = "vg.select_none"
    bl_label = "全不选"
    bl_description = "取消勾选列表中所有顶点组"

    def execute(self, context):
        for item in context.scene.vg_tool_props.items:
            item.selected = False
        return {'FINISHED'}


class VG_OT_RangeSelect(Operator):
    bl_idname = "vg.range_select"
    bl_label = "范围选中"
    bl_description = "Shift连选：从第一个已勾选项到当前高亮项，连续全部勾选"

    def execute(self, context):
        props = context.scene.vg_tool_props
        if len(props.items) == 0:
            self.report({'INFO'}, "列表为空")
            return {'CANCELLED'}

        active_idx = props.active_index
        first_selected = -1
        for i, item in enumerate(props.items):
            if item.selected:
                first_selected = i
                break
        if first_selected == -1:
            first_selected = 0

        start = min(first_selected, active_idx)
        end = max(first_selected, active_idx)
        for i in range(start, end + 1):
            props.items[i].selected = True

        self.report({'INFO'}, f"已范围选中 {end - start + 1} 项")
        return {'FINISHED'}


class VG_OT_LockSelected(Operator):
    """切换已勾选顶点组的原生 lock_weight 锁定状态"""
    bl_idname = "vg.lock_selected"
    bl_label = "锁定选中"
    bl_description = "切换已勾选顶点组的锁定状态（操作原生 lock_weight，与属性面板同步）"

    def execute(self, context):
        props = context.scene.vg_tool_props
        obj = _get_object(context)
        if not obj:
            self.report({'ERROR'}, "没有有效的目标物体")
            return {'CANCELLED'}

        selected = [it for it in props.items if it.selected]
        if not selected:
            self.report({'INFO'}, "请先勾选顶点组")
            return {'CANCELLED'}

        # 判断：有未锁定的就全部锁定，否则全部解锁
        has_unlocked = any(
            not _is_locked(obj, it.name) for it in selected
        )
        count = 0
        for it in selected:
            vg = obj.vertex_groups.get(it.name)
            if vg:
                vg.lock_weight = has_unlocked
                count += 1

        action = "锁定" if has_unlocked else "解锁"
        self.report({'INFO'}, f"已{action} {count} 个顶点组的权重")
        return {'FINISHED'}


class VG_OT_DeleteSelected(Operator):
    """删除已勾选且未锁定的顶点组"""
    bl_idname = "vg.delete_selected"
    bl_label = "删除选中"
    bl_description = "删除已勾选且未锁定的顶点组（已锁定的会被跳过）"

    def execute(self, context):
        props = context.scene.vg_tool_props
        obj = _get_object(context)
        if not obj:
            self.report({'ERROR'}, "没有有效的目标物体")
            return {'CANCELLED'}

        to_delete = []
        skipped = []
        for it in props.items:
            if not it.selected:
                continue
            if _is_locked(obj, it.name):
                skipped.append(it.name)
            else:
                to_delete.append(it.name)

        if not to_delete:
            if skipped:
                self.report({'INFO'}, f"选中项全部已锁定，跳过删除（{len(skipped)}项）")
            else:
                self.report({'INFO'}, "请先勾选要删除的顶点组")
            return {'CANCELLED'}

        # 从物体上删除顶点组
        removed = 0
        for name in to_delete:
            vg = obj.vertex_groups.get(name)
            if vg:
                obj.vertex_groups.remove(vg)
                removed += 1

        # 刷新列表
        bpy.ops.vg.refresh()

        msg = f"已删除 {removed} 个顶点组"
        if skipped:
            msg += f"，跳过 {len(skipped)} 个锁定项"
        self.report({'INFO'}, msg)
        return {'FINISHED'}


# =============================================================================
# 面板
# =============================================================================
class MMD_PT_VertexGroupPanel(Panel):
    bl_label = "顶点组工具"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_idname = "YANLIN_PT_MMDVertexGroup"
    bl_category = "MMD"
    bl_order = 1003
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        props = context.scene.vg_tool_props
        obj = _get_object(context)

        # 目标物体选择 + 吸取
        row = layout.row(align=True)
        row.prop(props, "target_object", text="物体")
        row.operator("vg.pick_object", text="", icon='EYEDROPPER')

        layout.separator()

        if obj and obj.type == 'MESH':
            # 顶点组列表 + 右侧刷新按钮
            row = layout.row()
            row.template_list(
                "VG_UL_VertexGroups", "vg_list",
                props, "items",
                props, "active_index",
                rows=6,
            )
            col = row.column(align=True)
            col.operator("vg.refresh", text="", icon='FILE_REFRESH')

            # 范围选中
            layout.operator("vg.range_select",
                            text="范围选中", icon='SELECT_EXTEND')

            # 全选 / 全不选
            row = layout.row(align=True)
            row.operator("vg.select_all", text="全选", icon='CHECKBOX_HLT')
            row.operator("vg.select_none", text="全不选",
                         icon='CHECKBOX_DEHLT')

            layout.separator()

            # 统计信息（锁定状态从原生属性读取）
            selected_count = sum(1 for it in props.items if it.selected)
            locked_count = sum(
                1 for it in props.items if _is_locked(obj, it.name)
            )
            layout.label(
                text=f"共 {len(props.items)} 项 | 已选 {selected_count} | 已锁 {locked_count}"
            )

            # 锁定 / 删除
            row = layout.row(align=True)
            row.operator("vg.lock_selected", text="锁定选中", icon='LOCKED')
            row.operator("vg.delete_selected", text="删除选中", icon='TRASH')
        else:
            layout.label(text="请选择或吸取一个网格物体", icon='INFO')


# =============================================================================
# 注册
# =============================================================================
classes = [
    VG_Item,
    VG_ToolProps,
    VG_UL_VertexGroups,
    VG_OT_PickObject,
    VG_OT_Refresh,
    VG_OT_SelectAll,
    VG_OT_SelectNone,
    VG_OT_RangeSelect,
    VG_OT_LockSelected,
    VG_OT_DeleteSelected,
    MMD_PT_VertexGroupPanel,
]


def register():
    from ._registration import register_classes
    register_classes(classes)
    if not hasattr(bpy.types.Scene, 'vg_tool_props'):
        bpy.types.Scene.vg_tool_props = PointerProperty(type=VG_ToolProps)


def unregister():
    from ._registration import remove_scene_property, unregister_classes
    remove_scene_property('vg_tool_props')
    unregister_classes(classes)
