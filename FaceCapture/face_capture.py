"""Standalone Face Landmarker capture for Shape Key animation."""
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import zlib
from math import radians
from pathlib import Path

import bpy
from mathutils import Euler, Quaternion
from bpy.app.handlers import persistent
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
                       IntProperty, PointerProperty, StringProperty)

from . import face_mapping as FM
from . import face_media
from . import face_parameter_presets as FP


HERE = Path(__file__).resolve().parent
IMAGE_EXT = {'.jpg', '.jpeg', '.png', '.bmp', '.webp', '.tif', '.tiff'}
VIDEO_EXT = {'.mp4', '.mov', '.avi', '.mkv', '.webm', '.m4v'}
NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
IDLE = 300
_note = ''
_importing_media = False
_import_attempts = 0
_preset_items_cache = []
_parameter_preset_items_cache = []


class _Worker:
    def __init__(self):
        self.proc = None
        self.lines = queue.Queue()
        self.state = 'off'
        self.text = ''
        self.percent = 0
        self.error = ''
        self.log = ''
        self.pending = None
        self.kind = ''
        self.request = 0
        self.queued = None
        self.job = {}
        self.last_used = 0.0


W = _Worker()


def _redraw():
    wm = bpy.context.window_manager
    if wm:
        for window in wm.windows:
            for area in window.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()


def _read_lines(proc, lines):
    for raw in iter(proc.stdout.readline, b''):
        line = raw.decode('utf-8', 'replace').strip()
        if line:
            lines.put(line)


def _stop_worker():
    proc = W.proc
    if proc and proc.poll() is None:
        try:
            proc.stdin.write(b'{"cmd":"quit"}\n')
            proc.stdin.flush()
            proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait()
    W.proc = None
    W.state = 'off'
    W.pending = None
    W.queued = None
    W.text = ''
    W.percent = 0


def _start_worker(settings):
    environment = HERE / 'environment'
    python = environment / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    model = environment / 'models' / 'face_landmarker.task'
    if not (environment / 'installed.json').is_file() or not python.is_file() or not model.is_file():
        raise FileNotFoundError('表情捕捉环境未安装；请在“关于”面板点击“安装表情捕捉环境”')
    W.log = str(Path(tempfile.gettempdir()) / 'yanlin_face.log')
    with open(W.log, 'w', encoding='utf-8', errors='replace') as err:
        W.proc = subprocess.Popen(
            [str(python), '-X', 'utf8', str(HERE / 'face_worker.py'), str(model)],
            cwd=str(HERE), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=err, creationflags=NOWIN)
    W.lines = queue.Queue()
    W.state, W.text, W.percent, W.error = 'loading', '加载表情模型…', 0, ''
    W.last_used = time.monotonic()
    threading.Thread(target=_read_lines, args=(W.proc, W.lines), daemon=True).start()
    _ensure_timer()


def _send(settings, command, kind, job=None):
    if W.proc is None or W.proc.poll() is not None:
        _start_worker(settings)
    if W.state != 'ready':
        W.queued = (command, kind, job or {})
        return
    W.request += 1
    W.pending, W.kind, W.state = W.request, kind, 'busy'
    W.percent, W.text, W.job = 0, '准备中…', job or {}
    W.last_used = time.monotonic()
    command = dict(command, id=W.request)
    try:
        W.proc.stdin.write((json.dumps(command, ensure_ascii=False) + '\n').encode('utf-8'))
        W.proc.stdin.flush()
    except OSError:
        _stop_worker()
        raise
    _ensure_timer()


def _dispatch_queued():
    if W.state == 'ready' and W.queued:
        command, kind, job = W.queued
        W.queued = None
        _send(bpy.context.scene.mbt_face, command, kind, job)


def _ensure_timer():
    if not bpy.app.timers.is_registered(_poll):
        bpy.app.timers.register(_poll, first_interval=0.1)


def _poll():
    for _ in range(100):
        try:
            msg = json.loads(W.lines.get_nowait())
        except queue.Empty:
            break
        except ValueError:
            continue
        kind = msg.get('type')
        if kind == 'status':
            W.text, W.percent = msg.get('text', ''), msg.get('percent', W.percent)
        elif kind == 'ready':
            W.state = 'ready'
            _dispatch_queued()
        elif kind == 'progress' and msg.get('id') == W.pending:
            W.text, W.percent = msg.get('text', ''), msg.get('percent', W.percent)
        elif kind == 'error':
            W.error = msg.get('text', '未知错误')
            W.pending = None
            W.state = 'ready' if msg.get('id') is not None else 'error'
            _dispatch_queued()
        elif kind == 'result' and msg.get('id') == W.pending:
            job, completed_kind = W.job, W.kind
            W.pending, W.state, W.text = None, 'ready', ''
            try:
                if completed_kind == 'probe':
                    scene = bpy.data.scenes.get(job.get('scene', ''))
                    if scene and bpy.path.abspath(scene.mbt_face.media) == job.get('media'):
                        st = scene.mbt_face
                        st.video_frames = int(msg['frames'])
                        st.video_fps = float(msg['fps'])
                        st.face_start_frame = 1
                        st.face_end_frame = max(1, st.video_frames)
                else:
                    _on_face_result(job, msg)
            except Exception as exc:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                W.error = '识别成功，但写入表情时出错：%s' % exc
            _dispatch_queued()
        W.last_used = time.monotonic()
    if W.proc is not None and W.proc.poll() is not None and W.lines.empty():
        if W.state in {'loading', 'busy', 'ready'} and not W.error:
            try:
                detail = Path(W.log).read_text(encoding='utf-8', errors='replace')[-1200:]
            except OSError:
                detail = ''
            W.error = '表情识别程序意外退出。\n' + detail
        W.proc, W.pending, W.queued = None, None, None
        W.state = 'error'
    if W.proc and W.state == 'ready' and not W.queued and time.monotonic() - W.last_used > IDLE:
        _stop_worker()
    _redraw()
    return 0.15 if W.state in {'loading', 'busy'} else (2.0 if W.proc else None)


def _poll_face_mesh(self, ob):
    return ob.type == 'MESH' and ob.data.shape_keys is not None


def _poll_eye_armature(self, ob):
    return ob.type == 'ARMATURE'


def _preset_items(self, context):
    global _preset_items_cache
    items = []
    numbers = set()
    for name in FM.preset_names():
        number = {'DIRECT': 0, 'MMD': 1}.get(name)
        if number is None:
            number = 2 + (zlib.crc32(name.encode('utf-8')) & 0x3fffffff)
            while number in numbers:
                number += 1
        numbers.add(number)
        items.append((name, '同名' if name == 'DIRECT' else name,
                      '按同名 Shape Key 匹配' if name == 'DIRECT' else '表情映射预设',
                      number))
    _preset_items_cache = items
    return _preset_items_cache


def _parameter_preset_items(self, context):
    global _parameter_preset_items_cache
    items = [('NONE', '无', '不应用参数预设', 0)]
    numbers = {0}
    for name in FP.preset_names():
        number = 1 + (zlib.crc32(name.encode('utf-8')) & 0x3fffffff)
        while number in numbers:
            number += 1
        numbers.add(number)
        items.append((name, name, '表情帧与眼部运动帧优化参数', number))
    _parameter_preset_items_cache = items
    return _parameter_preset_items_cache


def _on_parameter_preset_change(self, context):
    if self.parameter_preset == 'NONE':
        return
    try:
        values = FP.load_preset(self.parameter_preset)
    except (OSError, ValueError, TypeError) as exc:
        W.error = '无法读取参数预设：%s' % exc
        return
    for name, value in values.items():
        setattr(self, name, value)


def _apply_face_preset(st):
    mesh = st.face_mesh
    names = [key.name for key in mesh.data.shape_keys.key_blocks] if mesh and mesh.data.shape_keys else []
    try:
        selected = FM.match(st.face_preset, names)
        data = FM.preset_data(st.face_preset)
        saved_ranges = data.get('ranges', {})
        if not isinstance(saved_ranges, dict):
            raise ValueError('表情输入范围格式无效')
        ranges = {}
        for source in FM.SOURCES:
            low, high = map(float, saved_ranges.get(source, (0.0, 1.0)))
            if not 0.0 <= low < high <= 1.0:
                raise ValueError('表情输入范围无效：' + source)
            ranges[source] = (low, high)
        binocular = data.get('binocular', {})
        if not isinstance(binocular, dict):
            raise ValueError('双目映射格式无效')
        candidates = binocular.get('target', '')
        if isinstance(candidates, str):
            candidates = [candidates]
        if not isinstance(candidates, list):
            raise ValueError('双目表情名称格式无效')
        available = {FM.normalize(name): name for name in names if name != 'Basis'}
        binocular_target = next((available[FM.normalize(name)] for name in candidates
                                 if isinstance(name, str) and FM.normalize(name) in available), '')
        binocular_threshold = float(binocular.get('threshold', 0.1))
        if not 0.0 <= binocular_threshold <= 1.0:
            raise ValueError('双目左右差值无效')
    except (OSError, ValueError, TypeError) as exc:
        W.error = '无法读取表情预设：%s' % exc
        return
    st.face_map.clear()
    for source in FM.SOURCES:
        item = st.face_map.add()
        item.source = source
        item.target = selected.get(source, '')
        item.input_min, item.input_max = ranges[source]
    st.binocular_target = binocular_target
    st.binocular_threshold = binocular_threshold
    if 'eye_bone' in data:
        st.eye_bone = str(data['eye_bone'])
    if 'eye_amplitude' in data:
        try:
            st.eye_amplitude = max(0.0, min(2.0, float(data['eye_amplitude'])))
        except (TypeError, ValueError):
            W.error = '预设中的眼部幅度无效'


def _on_mapping_change(self, context):
    _apply_face_preset(self)


def _on_media_change(self, context):
    if _importing_media:
        return
    face_media.load_media(self.id_data)


def _on_eye_amplitude_change(self, context):
    _apply_eye_amplitude(self)


class MBT_FaceMapItem(bpy.types.PropertyGroup):
    source: StringProperty(name='来源')
    target: StringProperty(name='目标 Shape Key')
    input_min: FloatProperty(name='输入起点', default=0.0, min=0.0, max=1.0, precision=3)
    input_max: FloatProperty(name='输入终点', default=1.0, min=0.0, max=1.0, precision=3)
    show_range: BoolProperty(name='输入范围', default=False)


class MBT_FaceSettings(bpy.types.PropertyGroup):
    media: StringProperty(name='图片或视频', subtype='FILE_PATH', update=_on_media_change)
    is_video: BoolProperty(default=False)
    video_frames: IntProperty(default=0)
    video_fps: FloatProperty(default=30.0)
    face_task: EnumProperty(name='追踪方式', items=[
        ('RANGE', '视频跟踪（起始帧～末尾帧）', '识别所选视频区间', 'FILE_MOVIE', 0),
        ('FRAME', '图片跟踪（当前帧）', '只识别当前视频画面', 'FILE_IMAGE', 1)],
        default='RANGE')
    face_python: StringProperty(name='旧版 Python 路径', subtype='FILE_PATH',
                                default='', options={'HIDDEN'})
    imported_pose_ay: BoolProperty(default=False, options={'HIDDEN'})
    face_mesh: PointerProperty(name='表情网格', type=bpy.types.Object, poll=_poll_face_mesh,
                               update=_on_mapping_change)
    eye_armature: PointerProperty(name='眼部骨架', type=bpy.types.Object, poll=_poll_eye_armature)
    eye_bone: StringProperty(name='眼部骨骼')
    eye_amplitude: FloatProperty(name='眼部幅度', default=1.0, min=0.0, max=2.0,
                                 description='实时调整捕捉到的眼部运动；1 为最大约 25 度',
                                 update=_on_eye_amplitude_change)
    eye_capture_armature: PointerProperty(type=bpy.types.Object, options={'HIDDEN'})
    eye_capture_bone: StringProperty(options={'HIDDEN'})
    face_preset: EnumProperty(name='捕捉映射预设', items=_preset_items, update=_on_mapping_change)
    parameter_preset: EnumProperty(name='参数预设', items=_parameter_preset_items,
                                   update=_on_parameter_preset_change)
    face_map: CollectionProperty(type=MBT_FaceMapItem)
    binocular_target: StringProperty(name='双目眨眼')
    binocular_threshold: FloatProperty(
        name='左右差值', default=0.1, min=0.0, max=1.0, precision=3,
        description='左右眨眼识别值的差不超过此值时，使用双目表情；超过时使用左右单眼映射')
    show_face_map: BoolProperty(name='表情对应', default=False)
    face_start_frame: IntProperty(name='起始帧', default=1, min=1)
    face_end_frame: IntProperty(name='末尾帧', default=1, min=1)
    face_amplitude: FloatProperty(name='幅度', default=1.0, min=0.0, max=1.0)
    face_threshold: FloatProperty(name='阈值', default=0.0, min=0.0, max=1.0,
                                  description='与上一帧表情的最大变化超过此值才写入关键帧')
    face_optimize_strength: FloatProperty(
        name='优化强度', default=0.5, min=0.0, max=1.0,
        description='0 保留表情峰谷；1 使用原版完整平滑；中间值逐步调整峰谷')
    face_optimize_iterations: IntProperty(name='迭代次数', default=1, min=1, max=10)
    face_optimize_threshold: FloatProperty(
        name='保留阈值', default=0.0, min=0.0, max=1.0,
        description='中间关键帧相对上一保留帧的运动变化超过此值才保留；0 保持原优化结果')
    eye_optimize_strength: FloatProperty(
        name='优化强度', default=0.5, min=0.0, max=1.0,
        description='眼部运动帧的平滑强度')
    eye_optimize_threshold: FloatProperty(
        name='保留阈值', default=0.0, min=0.0, max=1.0,
        description='眼部运动帧相对上一保留帧的变化超过此值才保留')
    eye_optimize_iterations: IntProperty(name='迭代次数', default=1, min=1, max=10)
    face_deepen_threshold: FloatProperty(
        name='阈值', default=0.7, min=0.0, max=1.0, precision=3,
        description='仅将高于此值的表情捕捉关键帧设为最大值')
    face_deepen_max: FloatProperty(
        name='最大值', default=1.0, min=0.0, max=1.0, precision=3,
        description='加深表情后的目标值')


def _copy_pose_settings(scene):
    global _importing_media
    if not hasattr(scene, 'pose_ay'):
        return False
    source, target = scene.pose_ay, scene.mbt_face
    if not source.media and not source.face_mesh:
        return False
    _importing_media = True
    try:
        target.media = source.media
    finally:
        _importing_media = False
    target.is_video = source.is_video
    target.video_frames = source.video_frames
    target.video_fps = source.video_fps
    target.face_start_frame = source.face_start_frame
    target.face_end_frame = source.face_end_frame
    source_task = getattr(source, 'task', 'RANGE')
    target.face_task = source_task if source_task in {'RANGE', 'FRAME'} else 'RANGE'
    target.face_mesh = source.face_mesh
    target.face_preset = source.face_preset
    target.face_map.clear()
    for old in source.face_map:
        item = target.face_map.add()
        item.source, item.target = old.source, old.target
        item.input_min = getattr(old, 'input_min', 0.0)
        item.input_max = getattr(old, 'input_max', 1.0)
    target.binocular_target = getattr(source, 'binocular_target', '')
    target.binocular_threshold = getattr(source, 'binocular_threshold', 0.1)
    if not target.face_map:
        _apply_face_preset(target)
    target.face_amplitude = source.face_amplitude
    target.face_threshold = source.face_threshold
    target.face_optimize_strength = source.face_optimize_strength
    target.face_optimize_iterations = source.face_optimize_iterations
    target.face_optimize_threshold = getattr(source, 'face_optimize_threshold', 0.0)
    target.eye_optimize_strength = target.face_optimize_strength
    target.eye_optimize_iterations = target.face_optimize_iterations
    target.eye_optimize_threshold = target.face_optimize_threshold
    addon = bpy.context.preferences.addons.get('Pose_AY')
    if addon is not None:
        fast_dir = Path(bpy.path.abspath(addon.preferences.fast_dir))
        for python in (fast_dir / 'venv' / 'Scripts' / 'python.exe',
                       fast_dir / 'python.exe', fast_dir / 'Scripts' / 'python.exe'):
            if python.is_file():
                target.face_python = str(python)
                break
    target.imported_pose_ay = True
    face_media.load_media(scene, reset=False)
    if target.is_video and hasattr(scene, 'pose_ay_frame'):
        scene.mbt_face_frame = min(max(1, scene.pose_ay_frame), target.video_frames)
    return True


def _auto_import_pose_settings():
    global _import_attempts
    _import_attempts += 1
    source_available = False
    for scene in bpy.data.scenes:
        if hasattr(scene, 'pose_ay'):
            source_available = True
            target = scene.mbt_face
            if not target.imported_pose_ay and not target.media and not target.face_mesh:
                _copy_pose_settings(scene)
    return 1.0 if not source_available and _import_attempts < 10 else None


@persistent
def _on_load(_dummy):
    global _import_attempts
    _import_attempts = 0
    for scene in bpy.data.scenes:
        st = scene.mbt_face
        for eye_name, face_name in (
                ('eye_optimize_strength', 'face_optimize_strength'),
                ('eye_optimize_threshold', 'face_optimize_threshold'),
                ('eye_optimize_iterations', 'face_optimize_iterations')):
            if not st.is_property_set(eye_name):
                setattr(st, eye_name, getattr(st, face_name))
    if not bpy.app.timers.is_registered(_auto_import_pose_settings):
        bpy.app.timers.register(_auto_import_pose_settings, first_interval=0.5)
    if not bpy.app.timers.is_registered(_restore_media_preview):
        bpy.app.timers.register(_restore_media_preview, first_interval=0.7)
    if not bpy.app.timers.is_registered(_restore_eye_amplitude):
        bpy.app.timers.register(_restore_eye_amplitude, first_interval=0.8)


def _restore_media_preview():
    scene = bpy.context.scene
    if scene and scene.mbt_face.media:
        face_media.load_media(scene, reset=False)
    return None


def _restore_eye_amplitude():
    for scene in bpy.data.scenes:
        st = scene.mbt_face
        _, action, _ = _eye_capture_action(st)
        if action and (st.eye_amplitude == 0.0 or _eye_tracks(action)):
            _apply_eye_amplitude(st)
    return None


def _face_mesh(context):
    st = context.scene.mbt_face
    if st.face_mesh is not None:
        return st.face_mesh
    active = context.active_object
    return active if active is not None and _poll_face_mesh(None, active) else None


def _eye_gaze(scores):
    score = lambda name: float(scores.get(name, 0.0))
    horizontal = (score('eyeLookInLeft') + score('eyeLookOutRight')
                  - score('eyeLookOutLeft') - score('eyeLookInRight')) * 0.5
    vertical = (score('eyeLookUpLeft') + score('eyeLookUpRight')
                - score('eyeLookDownLeft') - score('eyeLookDownRight')) * 0.5
    return max(-1.0, min(1.0, horizontal)), max(-1.0, min(1.0, vertical))


def _eye_rotation(bone):
    mode = bone.rotation_mode
    if mode == 'QUATERNION':
        return list(bone.rotation_quaternion)
    if mode == 'AXIS_ANGLE':
        return list(bone.rotation_axis_angle)
    return list(bone.rotation_euler)


def _set_eye_rotation(bone, values):
    if bone.rotation_mode == 'QUATERNION':
        bone.rotation_quaternion = values
    elif bone.rotation_mode == 'AXIS_ANGLE':
        bone.rotation_axis_angle = values
    else:
        bone.rotation_euler = values


def _eye_rotation_path(bone, mode):
    channel = ('rotation_quaternion' if mode == 'QUATERNION' else
               'rotation_axis_angle' if mode == 'AXIS_ANGLE' else 'rotation_euler')
    return bone.path_from_id() + '.' + channel


def _eye_capture_action(st):
    rig = st.eye_capture_armature
    ad = rig.animation_data if rig else None
    action = ad.action if ad else None
    if not action or not action.get('mbt_face_eye_capture'):
        return None, None, None
    slot = ad.action_slot if hasattr(ad, 'action_slot') else None
    return rig, action, slot


def _eye_curves(action, slot, path=None):
    return [fc for fc in _face_action_curves(action, slot)
            if fc.data_path.startswith('pose.bones[')
            and fc.data_path.rsplit('.', 1)[-1] in {
                'rotation_quaternion', 'rotation_axis_angle', 'rotation_euler'}
            and (fc.data_path == path if path is not None else
                 fc.group is not None and fc.group.name == '表情眼部')]


def _eye_tracks(action):
    try:
        tracks = json.loads(action.get('mbt_face_eye_tracks', '{}'))
    except (TypeError, ValueError):
        return {}
    return tracks if isinstance(tracks, dict) else {}


def _eye_quaternion(mode, values):
    if mode == 'QUATERNION':
        rotation = Quaternion(values)
        rotation.normalize()
        return rotation
    if mode == 'AXIS_ANGLE':
        return Quaternion(values[1:4], values[0])
    return Euler(values, mode).to_quaternion()


def _eye_rotation_samples(curves, count):
    by_index = {fc.array_index: fc for fc in curves}
    if any(index not in by_index for index in range(count)):
        return []
    points = [{point.co.x: point.co.y for point in by_index[index].keyframe_points}
              for index in range(count)]
    frames = sorted(set.intersection(*(set(channel) for channel in points)))
    return [[frame, *(channel[frame] for channel in points)] for frame in frames]


def _legacy_eye_tracks(rig, action, slot):
    name = action.get('mbt_face_eye_bone', '')
    bone = rig.pose.bones.get(name)
    mode = action.get('mbt_face_eye_original_mode', '')
    if bone is None or bone.rotation_mode != mode:
        return {}
    curves = _eye_curves(action, slot, _eye_rotation_path(bone, mode))
    count = 4 if mode in {'QUATERNION', 'AXIS_ANGLE'} else 3
    rotations = _eye_rotation_samples(curves, count)
    if not rotations:
        return {}
    try:
        original = json.loads(action.get('mbt_face_eye_original_rotation', '[]'))
        base = _eye_quaternion(mode, original)
    except (TypeError, ValueError, IndexError):
        return {}
    reference = float(action.get('mbt_face_eye_amplitude', 1.0))
    return {name: {'base': list(base), 'mode': mode, 'rotations': rotations,
                   'reference_amplitude': reference if reference > 0 else 1.0}}


def _capture_eye_curves(rig, action, slot, tracks):
    result = list(_eye_curves(action, slot))
    seen = {(fc.data_path, fc.array_index) for fc in result}
    for name, track in tracks.items():
        bone = rig.pose.bones.get(name)
        if bone is None:
            continue
        path = _eye_rotation_path(bone, track.get('mode'))
        for fc in _eye_curves(action, slot, path):
            identity = (fc.data_path, fc.array_index)
            if identity not in seen:
                result.append(fc)
                seen.add(identity)
    return result


def _apply_eye_amplitude(st):
    rig, action, slot = _eye_capture_action(st)
    if action is None:
        return
    tracks = _eye_tracks(action)
    if not tracks:
        tracks = _legacy_eye_tracks(rig, action, slot)
        if tracks:
            action['mbt_face_eye_tracks'] = json.dumps(tracks)
    amplitude = max(0.0, min(2.0, st.eye_amplitude))
    changed = False
    for name, track in tracks.items():
        bone = rig.pose.bones.get(name)
        if bone is None or bone.rotation_mode != track.get('mode'):
            continue
        mode = track['mode']
        path = _eye_rotation_path(bone, mode)
        curves = {fc.array_index: fc for fc in _eye_curves(action, slot, path)}
        count = 4 if mode in {'QUATERNION', 'AXIS_ANGLE'} else 3
        if len(curves) != count or any(index not in curves for index in range(count)):
            continue
        samples = track.get('samples') or track.get('rotations', [])
        sample_frames = {sample[0] for sample in samples}
        if not action.get('mbt_face_eye_isolated'):
            for fc in curves.values():
                points_in_curve = fc.keyframe_points
                for index in range(len(points_in_curve) - 1, -1, -1):
                    if points_in_curve[index].co.x not in sample_frames:
                        points_in_curve.remove(points_in_curve[index], fast=True)
                        changed = True
        points = {index: {point.co.x: point for point in fc.keyframe_points}
                  for index, fc in curves.items()}
        base = Quaternion(track['base'])
        previous_euler = None
        for sample in samples:
            frame = sample[0]
            if 'samples' in track:
                horizontal, vertical = sample[1:3]
                angle = radians(25.0) * amplitude
                rotation = (base @ Quaternion((0.0, 0.0, 1.0), -horizontal * angle)
                            @ Quaternion((1.0, 0.0, 0.0), vertical * angle))
            else:
                captured = _eye_quaternion(mode, sample[1:])
                axis, angle = (base.inverted() @ captured).to_axis_angle()
                rotation = base @ Quaternion(axis, angle * amplitude /
                                              track['reference_amplitude'])
            if mode == 'QUATERNION':
                values = list(rotation)
            elif mode == 'AXIS_ANGLE':
                axis, turn = rotation.to_axis_angle()
                values = [turn, *axis]
            else:
                previous_euler = (rotation.to_euler(mode, previous_euler) if previous_euler
                                  else rotation.to_euler(mode))
                values = list(previous_euler)
            for index, value in enumerate(values):
                point = points[index].get(frame)
                if point is None:
                    continue
                delta = value - point.co.y
                point.co.y = value
                point.handle_left.y += delta
                point.handle_right.y += delta
                point.interpolation = 'LINEAR'
                changed = True
        for fc in curves.values():
            fc.update()
    if changed:
        action['mbt_face_eye_isolated'] = True
        scene = st.id_data
        scene.frame_set(scene.frame_current)
        _redraw()


def _write_eye_motion(job, frames, first, is_video):
    rig = bpy.data.objects.get(job['eye_armature'])
    bone = rig.pose.bones.get(job['eye_bone']) if rig and rig.type == 'ARMATURE' else None
    if bone is None:
        raise RuntimeError('眼部骨架或骨骼已被移除')
    ad = rig.animation_data_create()
    original_action = ad.action
    original_slot = ad.action_slot if hasattr(ad, 'action_slot') else None
    original_values = _eye_rotation(bone)
    original_mode = bone.rotation_mode
    base = bone.matrix_basis.to_quaternion()
    angle = radians(25.0) * max(0.0, min(2.0, float(job['eye_amplitude'])))
    threshold = float(job['threshold']) if is_video else 0.0
    working = None
    try:
        working = original_action.copy() if original_action else bpy.data.actions.new(rig.name + '_眼部表情动画')
        working.name = rig.name + '_眼部表情动画'
        ad.action = working
        if original_slot is not None:
            ad.action_slot = working.slots[original_slot.identifier]
        curves = _face_action_curves(working, ad.action_slot if hasattr(ad, 'action_slot') else None)
        prefix = bone.path_from_id() + '.'
        for fc in list(curves):
            if fc.data_path.startswith(prefix) and fc.data_path.rsplit('.', 1)[-1] in {
                    'rotation_quaternion', 'rotation_axis_angle', 'rotation_euler'}:
                curves.remove(fc)
        previous = None
        previous_euler = bone.rotation_euler.copy() if original_mode not in {'QUATERNION', 'AXIS_ANGLE'} else None
        written = 0
        gaze_samples = []
        for index, scores in enumerate(frames):
            gaze = _eye_gaze(scores)
            changed = previous is None or max(abs(a - b) for a, b in zip(gaze, previous)) > threshold
            previous = gaze
            if not changed:
                continue
            rotation = (base @ Quaternion((0.0, 0.0, 1.0), -gaze[0] * angle)
                        @ Quaternion((1.0, 0.0, 0.0), gaze[1] * angle))
            if original_mode == 'QUATERNION':
                bone.rotation_quaternion = rotation
                data_path = 'rotation_quaternion'
            elif original_mode == 'AXIS_ANGLE':
                axis, turn = rotation.to_axis_angle()
                bone.rotation_axis_angle = (turn, *axis)
                data_path = 'rotation_axis_angle'
            else:
                previous_euler = rotation.to_euler(original_mode, previous_euler)
                bone.rotation_euler = previous_euler
                data_path = 'rotation_euler'
            if not bone.keyframe_insert(data_path=data_path, frame=first + index, group='表情眼部'):
                raise RuntimeError('无法写入眼部骨骼关键帧：' + bone.name)
            gaze_samples.append([first + index, *gaze])
            written += 1
        working['mbt_face_eye_capture'] = True
        working['mbt_face_eye_backup_action'] = original_action.name if original_action else ''
        working['mbt_face_eye_backup_slot'] = original_slot.identifier if original_slot else ''
        working['mbt_face_eye_original_mode'] = original_mode
        working['mbt_face_eye_original_rotation'] = json.dumps(original_values)
        working['mbt_face_eye_bone'] = bone.name
        working['mbt_face_eye_amplitude'] = float(job['eye_amplitude'])
        working['mbt_face_eye_isolated'] = True
        tracks = _eye_tracks(original_action) if original_action and original_action.get('mbt_face_eye_capture') else {}
        tracks[bone.name] = {'base': list(base), 'mode': original_mode, 'samples': gaze_samples}
        working['mbt_face_eye_tracks'] = json.dumps(tracks)
        if original_action and original_action.users == 0:
            original_action.use_fake_user = True
            original_action.name = rig.name + '_眼部动作备份'
            working['mbt_face_eye_backup_action'] = original_action.name
        scene = bpy.data.scenes.get(job['scene'])
        if scene:
            scene.mbt_face.eye_capture_armature = rig
            scene.mbt_face.eye_capture_bone = bone.name
        return written
    except Exception:
        ad.action = original_action
        if original_slot is not None:
            ad.action_slot = original_slot
        bone.rotation_mode = original_mode
        _set_eye_rotation(bone, original_values)
        if working is not None and working.users == 0:
            bpy.data.actions.remove(working)
        raise


def _on_face_result(job, msg):
    global _note
    path = Path(msg['motion']) if msg.get('motion') else None
    try:
        frames = json.loads(path.read_text(encoding='utf-8'))['frames'] if path else [msg['scores']]
    finally:
        if path:
            path.unlink(missing_ok=True)
    mesh = bpy.data.objects.get(job.get('mesh', ''))
    if mesh is None or mesh.type != 'MESH' or mesh.data.shape_keys is None:
        raise RuntimeError('目标表情网格已被移除')
    if not frames:
        raise RuntimeError('没有可写入的表情帧')
    keys = mesh.data.shape_keys
    mapping = job['mapping']
    ranges = job.get('ranges', {})
    binocular_target = job.get('binocular_target', '')
    if binocular_target and binocular_target not in keys.key_blocks:
        raise RuntimeError('双目表情键已被移除：' + binocular_target)
    matched = {source: keys.key_blocks[target] for source, target in mapping.items()
               if target in keys.key_blocks and source in frames[0]}
    eye_enabled = bool(job.get('eye_armature') and job.get('eye_bone'))
    if not matched and not eye_enabled:
        raise RuntimeError('没有可用的表情对应；请选择预设或手动选择目标 Shape Key')
    original_values = {key.name: key.value for key in matched.values()}
    if binocular_target:
        original_values[binocular_target] = keys.key_blocks[binocular_target].value
    ad = keys.animation_data_create() if matched else None
    original_action = ad.action if ad else None
    original_slot = ad.action_slot if ad and hasattr(ad, 'action_slot') else None
    working_action = None
    first = job['frame'] if path else job['still_frame']
    frame_indices = []
    eye_frames = 0
    try:
        if matched:
            working_action = original_action.copy() if original_action else bpy.data.actions.new(mesh.name + '_表情动画')
            working_action.name = mesh.name + '_表情动画'
            working_action['pose_ay_face_capture'] = True
            working_action['pose_ay_face_backup_action'] = original_action.name if original_action else ''
            working_action['pose_ay_face_backup_slot'] = original_slot.identifier if original_slot else ''
            working_action['pose_ay_face_original_values'] = json.dumps(original_values, ensure_ascii=False)
            ad.action = working_action
            if original_slot is not None:
                ad.action_slot = working_action.slots[original_slot.identifier]
            amplitude = max(0.0, min(1.0, float(job.get('amplitude', 1.0))))
            threshold = max(0.0, min(1.0, float(job.get('threshold', 0.0)))) if path else 0.0
            target_names = set(original_values)
            previous_values = None
            for index, scores in enumerate(frames):
                values = dict(previous_values) if previous_values is not None else {
                    name: keys.key_blocks[name].value for name in target_names}
                values.update({name: max(0.0, min(1.0, value * amplitude))
                               for name, value in FM.combine(
                                   scores, {source: key.name for source, key in matched.items()},
                                   ranges, {'target': binocular_target,
                                            'threshold': job.get('binocular_threshold', 0.1)}).items()})
                changed = previous_values is None or max(
                    (abs(values[name] - previous_values[name]) for name in target_names), default=0.0) > threshold
                if changed:
                    for name in target_names:
                        key = keys.key_blocks[name]
                        key.value = values[name]
                        if not key.keyframe_insert(data_path='value', frame=first + index, group='表情捕捉'):
                            raise RuntimeError('无法写入 Shape Key：' + key.name)
                    frame_indices.append(index)
                previous_values = values
            if original_action and original_action.users == 0:
                original_action.use_fake_user = True
                original_action.name = mesh.name + '_表情备份'
                working_action['pose_ay_face_backup_action'] = original_action.name
        if eye_enabled:
            eye_frames = _write_eye_motion(job, frames, first, bool(path))
        scene = bpy.data.scenes.get(job['scene'])
        if scene:
            if path and scene.frame_end < first + len(frames) - 1:
                scene.frame_end = first + len(frames) - 1
            scene.frame_set(scene.frame_current)
        _note = '%s：%d 个表情帧、%d 个眼部帧' % (mesh.name, len(frame_indices), eye_frames)
    except Exception:
        if working_action is not None:
            ad.action = original_action
            if original_slot is not None:
                ad.action_slot = original_slot
            if working_action.users == 0:
                bpy.data.actions.remove(working_action)
        for name, value in original_values.items():
            keys.key_blocks[name].value = value
        raise


def _face_action_curves(action, slot=None):
    if action is None:
        return []
    try:
        from bpy_extras import anim_utils
        bag = anim_utils.action_get_channelbag_for_slot(action, slot)
        return bag.fcurves if bag else []
    except (ImportError, AttributeError, TypeError):
        return getattr(action, 'fcurves', [])


def _simplify_face_indices(frames, values, anchors, error_limit):
    keep = set(anchors)
    ordered = sorted(keep)
    stack = list(zip(ordered, ordered[1:]))
    while stack:
        start, end = stack.pop()
        if end - start < 2:
            continue
        x0, y0 = frames[start], values[start]
        x1, y1 = frames[end], values[end]
        span = x1 - x0
        worst_error, worst_index = 0.0, None
        for index in range(start + 1, end):
            expected = y0 + (y1 - y0) * ((frames[index] - x0) / span) if span else y0
            deviation = abs(values[index] - expected)
            if deviation > worst_error:
                worst_error, worst_index = deviation, index
        if worst_error > error_limit:
            keep.add(worst_index)
            stack.extend(((start, worst_index), (worst_index, end)))
    return keep


def _threshold_keep_indices(channels, keep, threshold):
    if threshold <= 0 or len(keep) <= 2:
        return keep
    ordered = sorted(keep)
    selected = {ordered[0], ordered[-1]}
    previous = ordered[0]
    for index in ordered[1:-1]:
        if max(abs(values[index] - values[previous]) for values in channels) > threshold:
            selected.add(index)
            previous = index
    return selected


def _face_extreme_indices(frames, values, prominence):
    last = len(values) - 1
    protected = {0, last}
    for extreme in (min(values), max(values)):
        matches = [index for index, value in enumerate(values) if value == extreme]
        protected.update((matches[0], matches[-1]))
    raw_shape = _simplify_face_indices(frames, values, protected, prominence)
    for index in raw_shape:
        if index == 0 or index == last:
            continue
        before, value, after = values[index - 1:index + 2]
        peak = (value > before and value >= after) or (value >= before and value > after)
        trough = (value < before and value <= after) or (value <= before and value < after)
        if peak or trough:
            protected.add(index)
    return protected


def _smooth_face_values(values, filter_passes, iterations, protected):
    smoothed = list(values)
    for _ in range(iterations):
        for _ in range(filter_passes):
            updated = list(smoothed)
            for index in range(1, len(values) - 1):
                if index not in protected:
                    updated[index] = sorted(smoothed[index - 1:index + 2])[1]
            smoothed = updated
        updated = list(smoothed)
        for index in range(1, len(values) - 1):
            if index not in protected:
                updated[index] = (smoothed[index - 1] + 2 * smoothed[index] + smoothed[index + 1]) * 0.25
        smoothed = updated
    return smoothed


def _optimized_face_values(frames, values, strength, iterations):
    strength = min(max(float(strength), 0.0), 1.0)
    iterations = min(max(int(iterations), 1), 10)
    filter_passes = 1 + round(strength * 4)
    error_limit = 0.005 + strength * 0.04
    protected = (_face_extreme_indices(frames, values, max(0.02, error_limit * 2))
                 if strength < 1.0 else {0, len(values) - 1})
    if strength == 1.0:
        smoothed = _smooth_face_values(values, filter_passes, iterations, set())
    else:
        preserved = _smooth_face_values(values, filter_passes, iterations, protected)
        if strength == 0.0:
            smoothed = preserved
        else:
            legacy = _smooth_face_values(values, filter_passes, iterations, set())
            smoothed = [safe + strength * (old - safe)
                        for safe, old in zip(preserved, legacy)]
    return smoothed, protected, error_limit


def _optimize_face_curve(fc, strength=0.5, iterations=1, threshold=0.0):
    points = fc.keyframe_points
    if len(points) < 3:
        return 0, 0
    frames = [point.co.x for point in points]
    values = [point.co.y for point in points]
    smoothed, protected, error_limit = _optimized_face_values(
        frames, values, strength, iterations)
    repaired = sum(abs(old - new) > 1e-5 for old, new in zip(values, smoothed))
    for point, value in zip(points, smoothed):
        point.co.y = value
    keep = _simplify_face_indices(frames, smoothed, protected, error_limit)
    keep = _threshold_keep_indices([smoothed], keep, threshold)
    removed = len(points) - len(keep)
    for index in range(len(points) - 1, -1, -1):
        if index not in keep:
            points.remove(points[index], fast=True)
    for point in points:
        point.interpolation = 'LINEAR'
    fc.update()
    return repaired, removed


def _optimize_eye_tracks(rig, action, slot, tracks, strength, iterations, threshold=0.0):
    repaired = removed = 0
    handled = set()
    for name, track in tracks.items():
        bone = rig.pose.bones.get(name)
        samples = track.get('samples', [])
        if bone is None or len(samples) < 3:
            continue
        frames = [sample[0] for sample in samples]
        axes = [[sample[axis] for sample in samples] for axis in (1, 2)]
        smoothed = []
        keep = set()
        fixed = 0
        for values in axes:
            result, protected, limit = _optimized_face_values(frames, values, strength, iterations)
            smoothed.append(result)
            keep.update(_simplify_face_indices(frames, result, protected, limit))
            fixed += sum(abs(old - new) > 1e-5 for old, new in zip(values, result))
        keep = _threshold_keep_indices(smoothed, keep, threshold)
        mode = track.get('mode')
        path = _eye_rotation_path(bone, mode)
        curves = _eye_curves(action, slot, path)
        if not curves:
            continue
        repaired += fixed
        dropped_frames = {frames[index] for index in range(len(frames)) if index not in keep}
        for fc in curves:
            points = fc.keyframe_points
            for index in range(len(points) - 1, -1, -1):
                if points[index].co.x in dropped_frames:
                    points.remove(points[index], fast=True)
                    removed += 1
            for point in fc.keyframe_points:
                point.interpolation = 'LINEAR'
            fc.update()
        track['samples'] = [[frames[index], smoothed[0][index], smoothed[1][index]]
                            for index in sorted(keep)]
        handled.add(path)
    return repaired, removed, handled


def _optimize_eye_curve_group(curves, strength, iterations, threshold=0.0):
    if not curves or len(curves[0].keyframe_points) < 3:
        return 0, 0
    frames = [point.co.x for point in curves[0].keyframe_points]
    if any([point.co.x for point in fc.keyframe_points] != frames for fc in curves[1:]):
        return 0, 0
    smoothed = []
    keep = set()
    repaired = 0
    for fc in curves:
        values = [point.co.y for point in fc.keyframe_points]
        result, protected, limit = _optimized_face_values(frames, values, strength, iterations)
        smoothed.append(result)
        keep.update(_simplify_face_indices(frames, result, protected, limit))
        repaired += sum(abs(old - new) > 1e-5 for old, new in zip(values, result))
    channel = curves[0].data_path.rsplit('.', 1)[-1]
    by_index = {fc.array_index: index for index, fc in enumerate(curves)}
    if channel == 'rotation_quaternion' and len(by_index) == 4:
        for sample in range(len(frames)):
            values = [smoothed[by_index[index]][sample] for index in range(4)]
            rotation = Quaternion(values)
            rotation.normalize()
            for index, value in enumerate(rotation):
                smoothed[by_index[index]][sample] = value
    elif channel == 'rotation_axis_angle' and len(by_index) == 4:
        for sample in range(len(frames)):
            axis = [smoothed[by_index[index]][sample] for index in (1, 2, 3)]
            norm = sum(value * value for value in axis) ** 0.5
            if norm > 1e-8:
                for index in (1, 2, 3):
                    smoothed[by_index[index]][sample] /= norm
    keep = _threshold_keep_indices(smoothed, keep, threshold)
    removed = 0
    for fc, values in zip(curves, smoothed):
        points = fc.keyframe_points
        for point, value in zip(points, values):
            point.co.y = value
        for index in range(len(points) - 1, -1, -1):
            if index not in keep:
                points.remove(points[index], fast=True)
                removed += 1
        for point in points:
            point.interpolation = 'LINEAR'
        fc.update()
    return repaired, removed


class MBT_OT_FacePickMedia(bpy.types.Operator):
    bl_idname = 'mbt.face_pick_media'
    bl_label = '选择图片或视频'
    bl_description = '选择表情捕捉素材'
    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default=';'.join('*' + ext for ext in sorted(IMAGE_EXT | VIDEO_EXT)),
                                options={'HIDDEN'})

    def invoke(self, context, event):
        if self.filepath:
            return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        path = bpy.path.abspath(self.filepath)
        if Path(path).suffix.lower() not in IMAGE_EXT | VIDEO_EXT or not Path(path).is_file():
            self.report({'ERROR'}, '不是可读取的图片或视频文件')
            return {'CANCELLED'}
        context.scene.mbt_face.media = path
        return {'FINISHED'}


if hasattr(bpy.types, 'FileHandler'):
    class MBT_FH_FaceMedia(bpy.types.FileHandler):
        bl_idname = 'MBT_FH_face_media'
        bl_label = '表情捕捉素材'
        bl_import_operator = 'mbt.face_pick_media'
        bl_file_extensions = ';'.join(sorted(IMAGE_EXT | VIDEO_EXT))

        @classmethod
        def poll_drop(cls, context):
            return context.area is not None and context.area.type == 'VIEW_3D'
else:
    MBT_FH_FaceMedia = None


_PASTE_PS = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$clip = [System.Windows.Forms.Clipboard]
if ($clip::ContainsImage()) { $clip::GetImage().Save($env:MBT_FACE_PASTE, [System.Drawing.Imaging.ImageFormat]::Png); 'IMG' }
elseif ($clip::ContainsFileDropList()) { foreach ($file in $clip::GetFileDropList()) { 'FILE:' + $file } }
elseif ($clip::ContainsText()) { 'TEXT:' + $clip::GetText().Trim() }
"""


class MBT_OT_FacePasteMedia(bpy.types.Operator):
    bl_idname = 'mbt.face_paste_media'
    bl_label = '粘贴图片或素材路径'
    bl_description = '从剪贴板读取图片、视频文件或文件路径'

    def execute(self, context):
        path = None
        if os.name == 'nt':
            destination = Path(tempfile.gettempdir()) / ('mbt_face_paste_%d.png' % time.time_ns())
            environment = dict(os.environ, MBT_FACE_PASTE=str(destination))
            try:
                output = subprocess.run(['powershell', '-NoProfile', '-STA', '-Command', _PASTE_PS],
                                        env=environment, capture_output=True, timeout=15,
                                        creationflags=NOWIN).stdout
                for encoding in ('utf-8-sig', 'gbk'):
                    try:
                        content = output.decode(encoding)
                        break
                    except UnicodeDecodeError:
                        continue
                else:
                    content = ''
                for line in content.splitlines():
                    line = line.strip()
                    if line.strip() == 'IMG' and destination.is_file():
                        path = str(destination)
                        break
                    if line.startswith(('FILE:', 'TEXT:')):
                        candidate = line.split(':', 1)[1].strip().strip('"')
                        if Path(candidate).suffix.lower() in IMAGE_EXT | VIDEO_EXT and Path(candidate).is_file():
                            path = candidate
                            break
            except (OSError, subprocess.SubprocessError):
                pass
        else:
            candidate = context.window_manager.clipboard.strip().strip('"')
            if Path(candidate).suffix.lower() in IMAGE_EXT | VIDEO_EXT and Path(candidate).is_file():
                path = candidate
        if not path:
            self.report({'WARNING'}, '剪贴板中没有可用的图片或视频')
            return {'CANCELLED'}
        context.scene.mbt_face.media = path
        return {'FINISHED'}


class MBT_OT_FaceSetRange(bpy.types.Operator):
    bl_idname = 'mbt.face_set_range'
    bl_label = '取当前帧'
    bl_description = '将当前预览画面设为起始帧或末尾帧'
    which: EnumProperty(items=[('START', '起始帧', ''), ('END', '末尾帧', '')])

    def execute(self, context):
        st = context.scene.mbt_face
        frame = face_media.current_frame(context.scene)
        if self.which == 'START':
            st.face_start_frame = frame
            st.face_end_frame = max(frame, st.face_end_frame)
        else:
            st.face_end_frame = frame
            st.face_start_frame = min(frame, st.face_start_frame)
        return {'FINISHED'}


class MBT_OT_FaceCapture(bpy.types.Operator):
    bl_idname = 'mbt.face_capture'
    bl_label = '捕捉表情'
    bl_description = '识别图片或视频区间并写入 Shape Keys 与选定的眼部骨骼'

    @classmethod
    def poll(cls, context):
        st = context.scene.mbt_face
        return bool(st.media) and W.pending is None and not W.queued

    def execute(self, context):
        global _note
        st = context.scene.mbt_face
        mesh = _face_mesh(context)
        if mesh is None:
            self.report({'ERROR'}, '请选择有表情 Shape Keys 的目标网格')
            return {'CANCELLED'}
        if st.face_mesh != mesh:
            st.face_mesh = mesh
        if not st.face_map:
            _apply_face_preset(st)
        mapping = {item.source: item.target for item in st.face_map if item.target}
        if st.binocular_target:
            if st.binocular_target not in mesh.data.shape_keys.key_blocks:
                self.report({'ERROR'}, '双目表情键不存在：' + st.binocular_target)
                return {'CANCELLED'}
            if not all(mapping.get(source) in mesh.data.shape_keys.key_blocks
                       for source in ('eyeBlinkLeft', 'eyeBlinkRight')):
                self.report({'ERROR'}, '双目模式需要先设置左右眨眼的默认表情')
                return {'CANCELLED'}
        invalid = next((item.source for item in st.face_map if item.target and
                        not 0.0 <= item.input_min < item.input_max <= 1.0), None)
        if invalid:
            self.report({'ERROR'}, '输入范围的终点必须大于起点：' + invalid)
            return {'CANCELLED'}
        ranges = {item.source: (item.input_min, item.input_max)
                  for item in st.face_map if item.target}
        eye_rig = st.eye_armature
        if st.eye_bone and (eye_rig is None or st.eye_bone not in eye_rig.pose.bones):
            self.report({'ERROR'}, '请选择有效的眼部骨架和骨骼')
            return {'CANCELLED'}
        if not mapping and not st.eye_bone:
            self.report({'ERROR'}, '没有匹配的表情键或眼部骨骼')
            return {'CANCELLED'}
        path = bpy.path.abspath(st.media)
        if not Path(path).is_file():
            self.report({'ERROR'}, '素材文件不存在：' + path)
            return {'CANCELLED'}
        W.error, _note = '', ''
        job = {'mesh': mesh.name, 'scene': context.scene.name,
               'frame': context.scene.frame_start, 'still_frame': context.scene.frame_current,
               'mapping': mapping, 'ranges': ranges,
               'binocular_target': st.binocular_target,
               'binocular_threshold': st.binocular_threshold,
               'amplitude': st.face_amplitude, 'threshold': st.face_threshold,
               'eye_armature': eye_rig.name if eye_rig and st.eye_bone else '',
               'eye_bone': st.eye_bone, 'eye_amplitude': st.eye_amplitude}
        try:
            if st.is_video:
                if st.video_frames < 1:
                    raise ValueError('无法读取视频帧数')
                if st.face_task == 'FRAME':
                    _send(st, {'cmd': 'run_frame', 'video': path,
                               'frame': face_media.current_frame(context.scene)}, 'run', job)
                else:
                    if st.face_end_frame < st.face_start_frame or st.face_end_frame > st.video_frames:
                        raise ValueError('请检查起始帧和末尾帧')
                    _send(st, {'cmd': 'video', 'video': path, 'start': st.face_start_frame,
                               'end': st.face_end_frame, 'fps': st.video_fps}, 'video', job)
            elif Path(path).suffix.lower() in IMAGE_EXT:
                _send(st, {'cmd': 'run', 'image': path}, 'run', job)
            else:
                raise ValueError('不支持此素材格式：' + Path(path).suffix)
        except Exception as exc:  # noqa: BLE001
            W.error = str(exc)
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class MBT_OT_FaceStop(bpy.types.Operator):
    bl_idname = 'mbt.face_stop'
    bl_label = '停止表情捕捉'

    def execute(self, context):
        _stop_worker()
        _redraw()
        return {'FINISHED'}


class MBT_OT_FaceMatch(bpy.types.Operator):
    bl_idname = 'mbt.face_match'
    bl_label = '按捕捉映射预设重新匹配'
    bl_options = {'UNDO'}

    def execute(self, context):
        _apply_face_preset(context.scene.mbt_face)
        return {'FINISHED'}


class MBT_OT_FacePresetSave(bpy.types.Operator):
    bl_idname = 'mbt.face_preset_save'
    bl_label = '保存捕捉映射预设'
    bl_description = '保存当前表情对应、输入范围和眼部骨骼设置；内置预设会另存为新文件'
    name: StringProperty(name='预设名称')

    def invoke(self, context, event):
        if context.scene.mbt_face.face_preset in {'DIRECT', 'MMD'}:
            self.name = '我的预设'
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def execute(self, context):
        st = context.scene.mbt_face
        builtin = st.face_preset in {'DIRECT', 'MMD'}
        name = self.name if builtin else st.face_preset
        mapping = {item.source: item.target for item in st.face_map if item.target}
        ranges = {item.source: (item.input_min, item.input_max)
                  for item in st.face_map}
        try:
            saved = FM.save_preset(name, mapping, st.eye_bone, st.eye_amplitude,
                                   overwrite=not builtin, ranges=ranges,
                                   binocular={'target': st.binocular_target,
                                              'threshold': st.binocular_threshold})
        except (OSError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        if builtin:
            st.face_preset = saved
        self.report({'INFO'}, '已保存预设：' + saved)
        return {'FINISHED'}


class MBT_OT_FacePresetNew(bpy.types.Operator):
    bl_idname = 'mbt.face_preset_new'
    bl_label = '新建捕捉映射预设'
    bl_description = '新建空白表情映射；设置对应后点击保存'
    name: StringProperty(name='预设名称', default='新预设')

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        try:
            created = FM.save_preset(self.name, {}, overwrite=False)
        except (OSError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        context.scene.mbt_face.face_preset = created
        self.report({'INFO'}, '已新建预设：' + created)
        return {'FINISHED'}


class MBT_OT_FacePresetDelete(bpy.types.Operator):
    bl_idname = 'mbt.face_preset_delete'
    bl_label = '删除捕捉映射预设'
    bl_description = '删除当前自定义捕捉映射预设；操作前需要确认'

    @classmethod
    def poll(cls, context):
        return context.scene.mbt_face.face_preset not in {'DIRECT', 'MMD'}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        name = context.scene.mbt_face.face_preset
        selected = []
        for scene in bpy.data.scenes:
            st = scene.mbt_face
            if st.face_preset == name:
                mapping = [(item.source, item.target, item.input_min, item.input_max)
                           for item in st.face_map]
                selected.append((st, mapping, st.binocular_target, st.binocular_threshold))
        try:
            FM.delete_preset(name)
        except (OSError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        for st, mapping, binocular_target, binocular_threshold in selected:
            st.face_preset = 'DIRECT'
            st.face_map.clear()
            for source, target, low, high in mapping:
                item = st.face_map.add()
                item.source, item.target = source, target
                item.input_min, item.input_max = low, high
            st.binocular_target = binocular_target
            st.binocular_threshold = binocular_threshold
        self.report({'INFO'}, '已删除映射预设：' + name)
        return {'FINISHED'}


class MBT_OT_FaceParameterSave(bpy.types.Operator):
    bl_idname = 'mbt.face_parameter_save'
    bl_label = '保存参数预设'
    bl_description = '保存表情帧和眼部运动帧的六个优化参数'
    name: StringProperty(name='预设名称')

    def invoke(self, context, event):
        if context.scene.mbt_face.parameter_preset == 'NONE':
            self.name = '我的参数'
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def execute(self, context):
        st = context.scene.mbt_face
        creating = st.parameter_preset == 'NONE'
        name = self.name if creating else st.parameter_preset
        try:
            saved = FP.save_preset(name, FP.settings_values(st), overwrite=not creating)
        except (OSError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        if creating:
            st.parameter_preset = saved
        self.report({'INFO'}, '已保存参数预设：' + saved)
        return {'FINISHED'}


class MBT_OT_FaceParameterNew(bpy.types.Operator):
    bl_idname = 'mbt.face_parameter_new'
    bl_label = '新建参数预设'
    bl_description = '以当前优化参数新建预设'
    name: StringProperty(name='预设名称', default='新参数预设')

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        st = context.scene.mbt_face
        try:
            created = FP.save_preset(self.name, FP.settings_values(st))
        except (OSError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        st.parameter_preset = created
        self.report({'INFO'}, '已新建参数预设：' + created)
        return {'FINISHED'}


class MBT_OT_FaceParameterRename(bpy.types.Operator):
    bl_idname = 'mbt.face_parameter_rename'
    bl_label = '重命名参数预设'
    name: StringProperty(name='新名称')

    @classmethod
    def poll(cls, context):
        return context.scene.mbt_face.parameter_preset != 'NONE'

    def invoke(self, context, event):
        self.name = context.scene.mbt_face.parameter_preset
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        old = context.scene.mbt_face.parameter_preset
        selected = [(scene.mbt_face, FP.settings_values(scene.mbt_face))
                    for scene in bpy.data.scenes if scene.mbt_face.parameter_preset == old]
        try:
            renamed = FP.rename_preset(old, self.name)
        except (OSError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        for st, values in selected:
            st.parameter_preset = renamed
            for key, value in values.items():
                setattr(st, key, value)
        self.report({'INFO'}, '已重命名参数预设：' + renamed)
        return {'FINISHED'}


class MBT_OT_FaceParameterDelete(bpy.types.Operator):
    bl_idname = 'mbt.face_parameter_delete'
    bl_label = '删除参数预设'
    bl_description = '删除当前参数预设；操作前需要确认，当前参数值不会改变'

    @classmethod
    def poll(cls, context):
        return context.scene.mbt_face.parameter_preset != 'NONE'

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        name = context.scene.mbt_face.parameter_preset
        selected = [scene.mbt_face for scene in bpy.data.scenes
                    if scene.mbt_face.parameter_preset == name]
        try:
            FP.delete_preset(name)
        except (OSError, ValueError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        for st in selected:
            st.parameter_preset = 'NONE'
        self.report({'INFO'}, '已删除参数预设：' + name)
        return {'FINISHED'}


class MBT_OT_FaceImport(bpy.types.Operator):
    bl_idname = 'mbt.face_import_pose_ay'
    bl_label = '从 Pose_AY 导入表情设置'
    bl_description = '复制当前场景的表情素材、映射和参数；不会更改 Pose_AY 设置'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return hasattr(context.scene, 'pose_ay')

    def execute(self, context):
        if not _copy_pose_settings(context.scene):
            self.report({'INFO'}, 'Pose_AY 当前场景没有可导入的表情设置')
            return {'CANCELLED'}
        self.report({'INFO'}, '已导入 Pose_AY 当前场景的表情设置')
        return {'FINISHED'}


class MBT_OT_FaceOptimize(bpy.types.Operator):
    bl_idname = 'mbt.face_optimize'
    bl_label = '优化表情帧'
    bl_description = '按优化强度与迭代次数平滑抖动并精简关键帧'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        mesh = context.scene.mbt_face.face_mesh
        return bool(mesh and mesh.data.shape_keys and mesh.data.shape_keys.animation_data
                    and mesh.data.shape_keys.animation_data.action)

    def execute(self, context):
        st = context.scene.mbt_face
        ad = st.face_mesh.data.shape_keys.animation_data
        slot = ad.action_slot if hasattr(ad, 'action_slot') else None
        curves = _face_action_curves(ad.action, slot)
        face_curves = [fc for fc in curves if fc.group and fc.group.name == '表情捕捉'
                       and fc.data_path.startswith('key_blocks[')]
        if not face_curves:
            self.report({'WARNING'}, '当前动作中没有可优化的表情捕捉曲线')
            return {'CANCELLED'}
        repaired = removed = 0
        for fc in face_curves:
            fixed, dropped = _optimize_face_curve(fc, st.face_optimize_strength,
                                                  st.face_optimize_iterations,
                                                  st.face_optimize_threshold)
            repaired += fixed
            removed += dropped
        if not repaired and not removed:
            self.report({'INFO'}, '表情关键帧较少，无需优化')
            return {'CANCELLED'}
        self.report({'INFO'}, '已修复 %d 处抖动，移除 %d 个冗余关键帧' % (repaired, removed))
        return {'FINISHED'}


class MBT_OT_FaceDeepen(bpy.types.Operator):
    bl_idname = 'mbt.face_deepen'
    bl_label = '加深表情'
    bl_description = '将高于阈值的表情捕捉关键帧直接设为最大值'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        mesh = context.scene.mbt_face.face_mesh
        return bool(mesh and mesh.data.shape_keys and mesh.data.shape_keys.animation_data
                    and mesh.data.shape_keys.animation_data.action)

    def execute(self, context):
        st = context.scene.mbt_face
        if st.face_deepen_max <= st.face_deepen_threshold:
            self.report({'ERROR'}, '最大值必须高于阈值')
            return {'CANCELLED'}
        ad = st.face_mesh.data.shape_keys.animation_data
        slot = ad.action_slot if hasattr(ad, 'action_slot') else None
        curves = [fc for fc in _face_action_curves(ad.action, slot)
                  if fc.group and fc.group.name == '表情捕捉'
                  and fc.data_path.startswith('key_blocks[')
                  and fc.data_path.endswith('].value')]
        if not curves:
            self.report({'WARNING'}, '当前动作中没有表情捕捉曲线')
            return {'CANCELLED'}
        changed = 0
        for fc in curves:
            curve_changed = False
            for point in fc.keyframe_points:
                current = point.co.y
                if current > st.face_deepen_threshold and abs(current - st.face_deepen_max) > 1e-6:
                    delta = st.face_deepen_max - current
                    point.co.y = st.face_deepen_max
                    point.handle_left.y += delta
                    point.handle_right.y += delta
                    changed += 1
                    curve_changed = True
            if curve_changed:
                fc.update()
        if not changed:
            self.report({'INFO'}, '没有高于阈值且需要调整的表情关键帧')
            return {'CANCELLED'}
        context.scene.frame_set(context.scene.frame_current)
        self.report({'INFO'}, '已加深 %d 个表情关键帧' % changed)
        return {'FINISHED'}


class MBT_OT_EyeOptimize(bpy.types.Operator):
    bl_idname = 'mbt.eye_optimize'
    bl_label = '优化眼部运动帧'
    bl_description = '使用独立的眼部优化参数，平滑所有捕捉的眼部骨骼运动'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        rig, action, slot = _eye_capture_action(context.scene.mbt_face)
        if not action:
            return False
        tracks = _eye_tracks(action) or _legacy_eye_tracks(rig, action, slot)
        return bool(_capture_eye_curves(rig, action, slot, tracks))

    def execute(self, context):
        st = context.scene.mbt_face
        rig, action, slot = _eye_capture_action(st)
        tracks = _eye_tracks(action) or _legacy_eye_tracks(rig, action, slot)
        repaired, removed, handled = _optimize_eye_tracks(
            rig, action, slot, tracks, st.eye_optimize_strength, st.eye_optimize_iterations,
            st.eye_optimize_threshold)
        grouped = {}
        for fc in _capture_eye_curves(rig, action, slot, tracks):
            if fc.data_path not in handled:
                grouped.setdefault(fc.data_path, []).append(fc)
        for curves in grouped.values():
            fixed, dropped = _optimize_eye_curve_group(
                curves, st.eye_optimize_strength, st.eye_optimize_iterations,
                st.eye_optimize_threshold)
            repaired += fixed
            removed += dropped
        if not repaired and not removed:
            self.report({'INFO'}, '眼部运动关键帧较少，无需优化')
            return {'CANCELLED'}
        for name, track in tracks.items():
            if 'rotations' not in track:
                continue
            bone = rig.pose.bones.get(name)
            if bone is None:
                continue
            path = _eye_rotation_path(bone, track['mode'])
            if path in grouped and st.eye_amplitude > 0:
                count = 4 if track['mode'] in {'QUATERNION', 'AXIS_ANGLE'} else 3
                track['rotations'] = _eye_rotation_samples(grouped[path], count)
                track['reference_amplitude'] = st.eye_amplitude
        if tracks:
            action['mbt_face_eye_tracks'] = json.dumps(tracks)
            _apply_eye_amplitude(st)
        else:
            context.scene.frame_set(context.scene.frame_current)
        self.report({'INFO'}, '已修复 %d 处眼部抖动，移除 %d 个冗余关键帧' % (repaired, removed))
        return {'FINISHED'}


def _clear_eye_capture(st):
    rig = st.eye_capture_armature
    ad = rig.animation_data if rig else None
    action = ad.action if ad else None
    if not action or not action.get('mbt_face_eye_capture'):
        return False
    bone_name = action.get('mbt_face_eye_bone', st.eye_capture_bone)
    bone = rig.pose.bones.get(bone_name)
    backup_name = action.get('mbt_face_eye_backup_action', '')
    backup = bpy.data.actions.get(backup_name) if backup_name else None
    backup_slot = action.get('mbt_face_eye_backup_slot', '')
    ad.action = backup
    if backup and backup_slot and hasattr(ad, 'action_slot'):
        slot = backup.slots.get(backup_slot)
        if slot:
            ad.action_slot = slot
    if bone:
        bone.rotation_mode = action.get('mbt_face_eye_original_mode', bone.rotation_mode)
        _set_eye_rotation(bone, json.loads(action.get('mbt_face_eye_original_rotation', '[]')))
    if action.users == 0:
        bpy.data.actions.remove(action)
    st.eye_capture_armature = None
    st.eye_capture_bone = ''
    return True


class MBT_OT_FaceClear(bpy.types.Operator):
    bl_idname = 'mbt.face_clear'
    bl_label = '清除表情数据'
    bl_description = '恢复捕捉前的 Shape Key 与眼部骨骼动作和值'
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        st = context.scene.mbt_face
        mesh = st.face_mesh
        return bool((mesh and mesh.data.shape_keys) or st.eye_capture_armature)

    def execute(self, context):
        global _note
        st = context.scene.mbt_face
        mesh = st.face_mesh
        keys = mesh.data.shape_keys if mesh and mesh.data.shape_keys else None
        ad = keys.animation_data if keys else None
        action = ad.action if ad else None
        cleared = []
        if action and action.get('pose_ay_face_capture'):
            backup_name = action.get('pose_ay_face_backup_action', '')
            try:
                original_values = json.loads(action.get('pose_ay_face_original_values', '{}'))
            except (TypeError, ValueError):
                original_values = {}
            backup = bpy.data.actions.get(backup_name) if backup_name else None
            backup_slot = action.get('pose_ay_face_backup_slot', '')
            ad.action = backup
            if backup and backup_slot and hasattr(ad, 'action_slot'):
                slot = backup.slots.get(backup_slot)
                if slot:
                    ad.action_slot = slot
            for name, value in original_values.items():
                if name in keys.key_blocks:
                    keys.key_blocks[name].value = value
            if action.users == 0:
                bpy.data.actions.remove(action)
            cleared.append('表情动作')
        elif action:
            slot = ad.action_slot if hasattr(ad, 'action_slot') else None
            curves = _face_action_curves(action, slot)
            face_curves = [fc for fc in curves if fc.group and fc.group.name == '表情捕捉']
            for fc in face_curves:
                curves.remove(fc)
            if face_curves:
                cleared.append('%d 条旧版表情曲线' % len(face_curves))
        if _clear_eye_capture(st):
            cleared.append('眼部骨骼动作')
        if not cleared:
            self.report({'INFO'}, '当前没有可清除的表情捕捉数据')
            return {'CANCELLED'}
        self.report({'INFO'}, '已清除' + '、'.join(cleared))
        _note = ''
        return {'FINISHED'}


class MBT_PT_FaceCapture(bpy.types.Panel):
    bl_label = '表情捕捉'
    bl_idname = 'MBT_PT_face_capture'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '表情捕捉'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        st = context.scene.mbt_face
        lay = self.layout
        media_box = lay.box()
        row = media_box.row(align=True)
        path = bpy.path.abspath(st.media) if st.media else ''
        row.label(text=Path(path).name if path else '选择图片或视频…',
                  icon=('FILE_MOVIE' if st.is_video else 'FILE_IMAGE') if path else 'NONE')
        row.operator('mbt.face_paste_media', text='', icon='PASTEDOWN')
        row.operator('mbt.face_pick_media', text='', icon='FILEBROWSER')
        preview = face_media.preview_image()
        if preview and path:
            media_box.template_icon(icon_value=preview.preview.icon_id, scale=9)
        if st.is_video and st.video_frames:
            media_box.prop(context.scene, 'mbt_face_frame', slider=True,
                           text='当前帧（共 %d 帧 · %.2f 秒）' % (
                               st.video_frames, (face_media.current_frame(context.scene) - 1) /
                               max(st.video_fps, 1.0)))
            row = media_box.row(align=True)
            row.operator('mbt.face_set_range', text='起始帧').which = 'START'
            row.prop(st, 'face_start_frame', text='')
            row.separator()
            row.operator('mbt.face_set_range', text='末尾帧').which = 'END'
            row.prop(st, 'face_end_frame', text='')
            media_box.prop(st, 'face_task', expand=True)
        if face_media.error:
            media_box.label(text=face_media.error[:80], icon='ERROR')
        row = lay.row(align=True)
        row.prop(st, 'face_preset', text='捕捉映射预设')
        row.operator('mbt.face_match', text='', icon='FILE_REFRESH')
        row.operator('mbt.face_preset_save', text='', icon='FILE_TICK')
        row.operator('mbt.face_preset_new', text='', icon='ADD')
        row.operator('mbt.face_preset_delete', text='', icon='TRASH')
        mesh = st.face_mesh
        if mesh and mesh.data.shape_keys:
            count = sum(1 for item in st.face_map if item.target in mesh.data.shape_keys.key_blocks)
            row = lay.row(align=True)
            row.prop(st, 'show_face_map', text='表情对应 %d / %d' % (count, len(FM.SOURCES)),
                     icon='TRIA_DOWN' if st.show_face_map else 'TRIA_RIGHT', emboss=False)
            if st.show_face_map:
                col = lay.column(align=True)
                for group_name, sources in FM.GROUPS:
                    group_col = col.column(align=True)
                    icon = {'眼部': 'HIDE_OFF', '嘴部': 'OUTLINER_OB_MESH',
                            '眉毛': 'HIDE_ON'}.get(group_name, 'DOT')
                    group_col.label(text=group_name, icon=icon)
                    if group_name == '眼部':
                        row = group_col.row(align=True)
                        row.label(text='双目眨眼')
                        row.prop_search(st, 'binocular_target', mesh.data.shape_keys,
                                        'key_blocks', text='')
                        group_col.prop(st, 'binocular_threshold')
                    for item in st.face_map:
                        if item.source in sources:
                            row = group_col.row(align=True)
                            row.label(text=item.source, translate=False)
                            row.prop_search(item, 'target', mesh.data.shape_keys, 'key_blocks', text='')
                            row.prop(item, 'show_range', text='', emboss=False,
                                     icon='TRIA_DOWN' if item.show_range else 'TRIA_RIGHT')
                            if item.show_range:
                                range_row = group_col.row(align=True)
                                range_row.prop(item, 'input_min')
                                range_row.prop(item, 'input_max')
        lay.prop(st, 'face_mesh')
        lay.prop(st, 'eye_armature')
        eye_row = lay.row()
        eye_row.enabled = st.eye_armature is not None
        if st.eye_armature:
            eye_row.prop_search(st, 'eye_bone', st.eye_armature.data, 'bones', text='眼部骨骼')
        else:
            eye_row.prop(st, 'eye_bone', text='眼部骨骼')
        lay.prop(st, 'eye_amplitude', slider=True)
        row = lay.row(align=True)
        row.prop(st, 'parameter_preset', text='参数预设')
        row.operator('mbt.face_parameter_save', text='', icon='FILE_TICK')
        row.operator('mbt.face_parameter_new', text='', icon='ADD')
        row.operator('mbt.face_parameter_rename', text='', icon='GREASEPENCIL')
        row.operator('mbt.face_parameter_delete', text='', icon='TRASH')
        row = lay.row(align=True)
        row.prop(st, 'face_amplitude')
        row.prop(st, 'face_threshold')
        if W.pending is not None or W.queued:
            if W.state == 'busy' and hasattr(lay, 'progress'):
                lay.progress(factor=(W.percent or 0) / 100, text=W.text[:26])
            else:
                lay.label(text=W.text or '加载中…', icon='TIME')
            lay.operator('mbt.face_stop', icon='CANCEL')
        else:
            lay.operator('mbt.face_capture', icon='PLAY')
        lay.operator('mbt.face_clear', icon='X')
        lay.label(text='表情帧')
        row = lay.row(align=True)
        row.prop(st, 'face_optimize_strength', text='强度', slider=True)
        row.prop(st, 'face_optimize_threshold', text='保留阈值', slider=True)
        row.prop(st, 'face_optimize_iterations', text='迭代')
        lay.operator('mbt.face_optimize', icon='IPO_EASE_IN_OUT')
        row = lay.row(align=True)
        row.prop(st, 'face_deepen_threshold')
        row.prop(st, 'face_deepen_max')
        row.operator('mbt.face_deepen', icon='TRIA_UP')
        lay.label(text='眼部运动帧')
        row = lay.row(align=True)
        row.prop(st, 'eye_optimize_strength', text='强度', slider=True)
        row.prop(st, 'eye_optimize_threshold', text='保留阈值', slider=True)
        row.prop(st, 'eye_optimize_iterations', text='迭代')
        lay.operator('mbt.eye_optimize', icon='IPO_EASE_IN_OUT')
        if W.error:
            lay.label(text=W.error[:80], icon='ERROR')
        elif _note:
            lay.label(text=_note, icon='CHECKMARK')


CLASSES = (MBT_FaceMapItem, MBT_FaceSettings, MBT_OT_FacePickMedia,
           MBT_OT_FacePasteMedia, MBT_OT_FaceSetRange, MBT_OT_FaceCapture, MBT_OT_FaceStop,
           MBT_OT_FaceMatch, MBT_OT_FacePresetSave, MBT_OT_FacePresetNew,
           MBT_OT_FacePresetDelete, MBT_OT_FaceParameterSave,
           MBT_OT_FaceParameterNew, MBT_OT_FaceParameterRename,
           MBT_OT_FaceParameterDelete, MBT_OT_FaceImport,
           MBT_OT_FaceOptimize, MBT_OT_FaceDeepen,
           MBT_OT_EyeOptimize, MBT_OT_FaceClear,
           MBT_PT_FaceCapture)
if MBT_FH_FaceMedia is not None:
    CLASSES += (MBT_FH_FaceMedia,)


def _initialize_after_register():
    # Add-on registration runs with restricted scene access.
    if not hasattr(bpy.data, 'scenes'):
        return 0.1
    _on_load(None)
    return None


def register():
    from ._registration import register_classes
    if not hasattr(bpy.types.Scene, 'mbt_face_frame'):
        face_media.register()
    register_classes(CLASSES)
    if not hasattr(bpy.types.Scene, 'mbt_face'):
        bpy.types.Scene.mbt_face = PointerProperty(type=MBT_FaceSettings)
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)
    if not bpy.app.timers.is_registered(_initialize_after_register):
        bpy.app.timers.register(_initialize_after_register, first_interval=0.1)


def unregister():
    from ._registration import remove_scene_property, unregister_classes
    _stop_worker()
    if bpy.app.timers.is_registered(_initialize_after_register):
        bpy.app.timers.unregister(_initialize_after_register)
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    if bpy.app.timers.is_registered(_auto_import_pose_settings):
        bpy.app.timers.unregister(_auto_import_pose_settings)
    if bpy.app.timers.is_registered(_restore_media_preview):
        bpy.app.timers.unregister(_restore_media_preview)
    if bpy.app.timers.is_registered(_restore_eye_amplitude):
        bpy.app.timers.unregister(_restore_eye_amplitude)
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    remove_scene_property('mbt_face')
    unregister_classes(CLASSES)
    face_media.unregister()
