"""Install and remove an isolated Face Landmarker runtime for FaceCapture."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import bpy

from . import face_capture


HERE = Path(__file__).resolve().parent
ENV = HERE / 'environment'
PYTHON = ENV / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
MODEL = ENV / 'models' / 'face_landmarker.task'
MARKER = ENV / 'installed.json'
MODEL_URL = ('https://storage.googleapis.com/mediapipe-models/'
             'face_landmarker/face_landmarker/float16/1/face_landmarker.task')
MODEL_SHA256 = '64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff'
MODEL_SIZE = 3758596
MEDIAPIPE_VERSION = '1.1.1'
NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

STATUS = {'phase': 'idle', 'message': ''}
_task = None


def _set_status(phase, message):
    STATUS['phase'], STATUS['message'] = phase, message


def _busy():
    return _task is not None and _task.is_alive()


def _installed():
    if not MARKER.is_file() or not PYTHON.is_file() or not MODEL.is_file():
        return False
    try:
        info = json.loads(MARKER.read_text(encoding='utf-8'))
        return (info.get('mediapipe') == MEDIAPIPE_VERSION
                and info.get('model_sha256') == MODEL_SHA256
                and MODEL.stat().st_size == MODEL_SIZE)
    except (OSError, ValueError):
        return False


def _python_candidates(context):
    candidates = []
    if context.scene and hasattr(context.scene, 'mbt_face'):
        saved = bpy.path.abspath(context.scene.mbt_face.face_python)
        if saved:
            candidates.append([saved])
    pose_ay = context.preferences.addons.get('Pose_AY')
    if pose_ay:
        root = Path(bpy.path.abspath(pose_ay.preferences.fast_dir))
        for path in (root / 'venv' / 'Scripts' / 'python.exe', root / 'python.exe',
                     root / 'Scripts' / 'python.exe'):
            candidates.append([str(path)])
    blender_python = getattr(bpy.app, 'binary_path_python', '')
    if blender_python:
        candidates.append([blender_python])
    for path in (Path(sys.prefix) / 'bin' / 'python.exe', Path(sys.prefix) / 'python.exe'):
        candidates.append([str(path)])
    launcher = shutil.which('py')
    if launcher:
        candidates.extend(([launcher, '-3.12'], [launcher, '-3.11'], [launcher, '-3.13']))
    system_python = shutil.which('python')
    if system_python:
        candidates.append([system_python])
    return candidates


def _choose_python(candidates):
    suitable = []
    seen = set()
    for index, command in enumerate(candidates):
        key = tuple(command)
        if key in seen:
            continue
        seen.add(key)
        try:
            result = subprocess.run(command + ['-c',
                'import sys,venv,ensurepip; from pathlib import Path; '
                'print(sys.version_info.major, sys.version_info.minor, '
                'int(any(Path(sys.executable).parent.glob("python*._pth"))))'],
                capture_output=True, text=True, timeout=8, creationflags=NOWIN)
            if result.returncode:
                continue
            major, minor, embedded = (int(part) for part in result.stdout.strip().split()[-3:])
            if major == 3 and 10 <= minor <= 13 and not embedded:
                suitable.append((abs(minor - 12), index, command))
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    if not suitable:
        raise RuntimeError('找不到可创建虚拟环境的 Python 3.10–3.13；请先安装 Python 3.12')
    return min(suitable)[2]


def _run_logged(command, log, timeout):
    with log.open('a', encoding='utf-8', errors='replace') as output:
        result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT,
                                timeout=timeout, creationflags=NOWIN)
    if result.returncode:
        raise RuntimeError('%s 失败（退出码 %d）；详见 %s' % (command[0], result.returncode, log))


def _check_isolation():
    result = subprocess.run(
        [str(PYTHON), '-c', 'import pip,sys; print(sys.prefix); print(pip.__file__)'],
        capture_output=True, text=True, timeout=15, creationflags=NOWIN)
    lines = result.stdout.strip().splitlines()
    if result.returncode or len(lines) < 2:
        raise RuntimeError('虚拟环境无法启动或缺少 pip')
    root = ENV.resolve()
    if Path(lines[-2]).resolve() != root or not Path(lines[-1]).resolve().is_relative_to(root):
        raise RuntimeError('Python 依赖未隔离在 FaceCapture/environment 中')


def _download_model():
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    partial = MODEL.with_suffix('.task.part')
    digest = hashlib.sha256()
    request = urllib.request.Request(MODEL_URL, headers={'User-Agent': 'FaceCapture/1.4'})
    with urllib.request.urlopen(request, timeout=60) as response, partial.open('wb') as output:
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            output.write(block)
            digest.update(block)
    if digest.hexdigest() != MODEL_SHA256:
        partial.unlink(missing_ok=True)
        raise RuntimeError('模型校验失败；下载内容与官方版本不一致')
    partial.replace(MODEL)


def _install(candidates):
    log = ENV / 'install.log'
    try:
        _set_status('installing', '查找 Python 解释器…')
        base = _choose_python(candidates)
        ENV.mkdir()
        _set_status('installing', '创建表情捕捉环境…')
        _run_logged(base + ['-m', 'venv', str(ENV)], log, 180)
        if not PYTHON.is_file():
            raise RuntimeError('虚拟环境创建失败：找不到 ' + str(PYTHON))
        _check_isolation()
        _set_status('installing', '安装 MediaPipe 依赖…')
        _run_logged([str(PYTHON), '-m', 'pip', 'install', '--disable-pip-version-check',
                     '--only-binary=:all:', 'mediapipe==' + MEDIAPIPE_VERSION], log, 1800)
        _set_status('installing', '下载表情识别模型…')
        _download_model()
        _set_status('installing', '验证表情捕捉环境…')
        validation = ('import cv2, mediapipe, numpy; '
                      'from mediapipe.tasks.python import BaseOptions, vision; '
                      'options = vision.FaceLandmarkerOptions('
                      'base_options=BaseOptions(model_asset_path=__import__("sys").argv[1]), '
                      'output_face_blendshapes=True); '
                      'vision.FaceLandmarker.create_from_options(options).close()')
        _run_logged([str(PYTHON), '-c', validation, str(MODEL)], log, 120)
        MARKER.write_text(json.dumps({'mediapipe': MEDIAPIPE_VERSION,
                                      'model_sha256': MODEL_SHA256,
                                      'python': base}, ensure_ascii=False, indent=2), encoding='utf-8')
        _set_status('ready', '表情捕捉环境已安装')
    except Exception as exc:  # noqa: BLE001
        _set_status('error', '安装失败：%s' % exc)


def _delete():
    try:
        target = ENV.resolve()
        expected = HERE.resolve() / 'environment'
        if ENV.is_symlink() or target != expected:
            raise RuntimeError('环境目录是链接或已指向插件外部，已拒绝删除')
        shutil.rmtree(ENV)
        _set_status('deleted', '表情捕捉环境已删除')
    except Exception as exc:  # noqa: BLE001
        _set_status('error', '删除失败：%s' % exc)


def _refresh():
    face_capture._redraw()
    return 0.25 if _busy() else None


def _watch():
    if not bpy.app.timers.is_registered(_refresh):
        bpy.app.timers.register(_refresh, first_interval=0.1)


class MBT_OT_FaceEnvironmentInstall(bpy.types.Operator):
    bl_idname = 'mbt.face_environment_install'
    bl_label = '安装表情捕捉环境'
    bl_description = '在 FaceCapture/environment 创建虚拟环境，下载 MediaPipe 和表情模型'

    @classmethod
    def poll(cls, context):
        return not _busy()

    def execute(self, context):
        global _task
        if _installed():
            self.report({'INFO'}, '表情捕捉环境已安装')
            return {'FINISHED'}
        if ENV.exists():
            self.report({'ERROR'}, '环境目录不完整；请先点击“删除表情捕捉环境”')
            return {'CANCELLED'}
        candidates = _python_candidates(context)
        _set_status('installing', '准备安装…')
        _task = threading.Thread(target=_install, args=(candidates,), daemon=True)
        _task.start()
        _watch()
        return {'FINISHED'}


class MBT_OT_FaceEnvironmentDelete(bpy.types.Operator):
    bl_idname = 'mbt.face_environment_delete'
    bl_label = '删除表情捕捉环境'
    bl_description = '仅删除 FaceCapture/environment；不会删除 Pose_AY 或系统 Python'

    @classmethod
    def poll(cls, context):
        return ENV.exists() and not _busy()

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        global _task
        face_capture._stop_worker()
        _set_status('deleting', '正在删除表情捕捉环境…')
        _task = threading.Thread(target=_delete, daemon=True)
        _task.start()
        _watch()
        return {'FINISHED'}


def draw_status(layout):
    if STATUS['phase'] in {'installing', 'deleting', 'error', 'deleted'}:
        layout.label(text=STATUS['message'][:80],
                     icon='ERROR' if STATUS['phase'] == 'error' else 'INFO')
    elif _installed():
        layout.label(text='表情捕捉环境已安装', icon='CHECKMARK')


CLASSES = (MBT_OT_FaceEnvironmentInstall, MBT_OT_FaceEnvironmentDelete)


def register():
    from ._registration import register_classes
    register_classes(CLASSES)


def unregister():
    from ._registration import unregister_classes
    if bpy.app.timers.is_registered(_refresh):
        bpy.app.timers.unregister(_refresh)
    unregister_classes(CLASSES)
