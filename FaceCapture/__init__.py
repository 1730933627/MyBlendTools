bl_info = {
    "name": "表情捕捉",
    "author": "琰凛 (YanLin)",
    "version": (1, 4, 0),
    "blender": (3, 6, 0),
    "location": "3D 视图 > 侧栏 > 表情捕捉",
    "description": "从图片或视频提取表情，映射到角色形态键和眼部骨骼",
    "category": "Animation",
}

import bpy

from . import face_capture
from . import face_environment
from ._registration import register_classes, unregister_classes


class YANLIN_PT_FaceAbout(bpy.types.Panel):
    bl_label = "关于"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "表情捕捉"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        layout.label(text=bl_info["name"], icon='INFO')
        layout.label(text="作者：" + bl_info["author"])
        layout.label(text="版本：" + ".".join(map(str, bl_info["version"])))
        layout.separator()
        layout.operator("mbt.face_environment_install", text="安装表情捕捉环境", icon="IMPORT")
        layout.operator("mbt.face_environment_delete", text="删除表情捕捉环境", icon="TRASH")
        face_environment.draw_status(layout)


_MODULES = (face_capture, face_environment,)
_PANELS = (YANLIN_PT_FaceAbout,)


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
