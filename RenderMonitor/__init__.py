bl_info = {
    "name": "渲染监视器",
    "author": "琰凛 (YanLin)",
    "version": (1, 4, 0),
    "blender": (3, 6, 0),
    "location": "3D 视图 > 侧栏 > 渲染监视",
    "description": "通过网页或 WebSocket 查看渲染进度和预计剩余时间",
    "category": "Render",
}

import bpy

from . import monitor
from ._registration import register_classes, unregister_classes


class YANLIN_PT_RenderAbout(bpy.types.Panel):
    bl_label = "关于"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "渲染监视"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        layout.label(text=bl_info["name"], icon='INFO')
        layout.label(text="作者：" + bl_info["author"])
        layout.label(text="版本：" + ".".join(map(str, bl_info["version"])))
        layout.separator()
        layout.operator("rendermonitor.install_deps", text="安装渲染监视依赖", icon="IMPORT")


_MODULES = (monitor,)
_PANELS = (YANLIN_PT_RenderAbout,)


def register():
    try:
        for module in _MODULES:
            module.register()
        register_classes(_PANELS)
    except Exception:
        try:
            unregister()
        except Exception:
            import traceback
            traceback.print_exc()
        raise


def unregister():
    first_error = None
    cleanup = [lambda: unregister_classes(_PANELS)]
    cleanup.extend(module.unregister for module in reversed(_MODULES))
    for callback in cleanup:
        try:
            callback()
        except Exception as exc:
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error
