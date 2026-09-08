bl_info = {
    "name": "常用工具",
    "version": (1, 4, 0),
    "blender": (3, 6, 0),
    "category": "Object",
}

import bpy

# 导入各功能模块（每个模块自管理类注册与场景属性）
from . import keyframe
from . import bone
from . import vertexgroup
from . import shapekey
from . import monitor


# =========================================================
# 关于面板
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
        layout.label(text="版本: 1.4.0")
        layout.separator()
        layout.operator("rendermonitor.install_deps",
                        text="安装渲染监视依赖", icon="IMPORT")


# =========================================================
# 注册
# 按调用顺序决定面板在侧边栏的显示顺序：
#   关键帧 → 骨骼 → 顶点组 → 形态键 → 渲染监视 → 关于
# =========================================================
def register():
    keyframe.register()
    bone.register()
    vertexgroup.register()
    shapekey.register()
    monitor.register()

    bpy.utils.register_class(MMD_PT_InfoPanel)


def unregister():
    bpy.utils.unregister_class(MMD_PT_InfoPanel)

    monitor.unregister()
    shapekey.unregister()
    vertexgroup.unregister()
    bone.unregister()
    keyframe.unregister()


if __name__ == "__main__":
    register()
