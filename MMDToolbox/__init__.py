bl_info = {
    "name": "MMD 动画工具箱",
    "author": "琰凛 (YanLin)",
    "version": (1, 4, 0),
    "blender": (3, 6, 0),
    "location": "3D 视图 > 侧栏 > MMD",
    "description": "批量处理关键帧、MMD 骨骼、顶点组和形态键",
    "category": "Animation",
}

import bpy

from . import keyframe
from . import bone
from . import vertexgroup
from . import shapekey
from ._registration import register_classes, unregister_classes


class YANLIN_PT_MMDAbout(bpy.types.Panel):
    bl_label = "关于"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_idname = "YANLIN_PT_MMDInfo"
    bl_category = "MMD"
    bl_order = 1000
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        layout.label(text=bl_info["name"], icon='INFO')
        layout.label(text="作者：" + bl_info["author"])
        layout.label(text="版本：" + ".".join(map(str, bl_info["version"])))


_MODULES = (keyframe, bone, vertexgroup, shapekey,)
_PANELS = (YANLIN_PT_MMDAbout,)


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
