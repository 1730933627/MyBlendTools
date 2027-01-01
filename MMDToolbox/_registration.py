"""Registration helpers for repeated enables and recovery after a failed enable."""
import bpy


def register_classes(classes):
    for cls in classes:
        if not cls.is_registered:
            bpy.utils.register_class(cls)


def unregister_classes(classes):
    for cls in reversed(classes):
        if cls.is_registered:
            bpy.utils.unregister_class(cls)


def remove_scene_property(name):
    if hasattr(bpy.types.Scene, name):
        delattr(bpy.types.Scene, name)
