"""Media preview and frame selection for the independent face-capture panel."""
import hashlib
import os
import queue
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import bpy
import numpy as np
from bpy.props import IntProperty


HERE = Path(__file__).resolve().parent
ENVIRONMENT = HERE / 'environment'
PREVIEW = 'FaceCapture_表情预览'
VIDEO_EXT = {'.mp4', '.mov', '.avi', '.mkv', '.webm', '.m4v'}
NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
_results = queue.Queue()
_latest = None
_shown = None
_active = False
_cache = None
_precache_process = None
_preview_name = None
_preview_number = 0
error = ''


def _redraw():
    wm = bpy.context.window_manager
    if wm:
        for window in wm.windows:
            for area in window.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()


def _preview(path):
    global _preview_name, _preview_number, error
    old = bpy.data.images.get(_preview_name) if _preview_name else None
    if not path or not Path(path).is_file():
        if old:
            bpy.data.images.remove(old)
        _preview_name = None
        _redraw()
        return
    try:
        source = bpy.data.images.load(str(path), check_existing=False)
        width, height = source.size
        if not width or not height:
            bpy.data.images.remove(source)
            return
        scale = 360 / max(width, height)
        new_width, new_height = max(1, round(width * scale)), max(1, round(height * scale))
        if (width, height) != (new_width, new_height):
            source.scale(new_width, new_height)
        pixels = np.empty(new_width * new_height * 4, dtype=np.float32)
        source.pixels.foreach_get(pixels)
        bpy.data.images.remove(source)
        _preview_number += 1
        image = bpy.data.images.new('%s_%d' % (PREVIEW, _preview_number),
                                    new_width, new_height, alpha=True)
        image.pixels.foreach_set(pixels)
        image.update()
        thumbnail = image.preview_ensure()
        side = max(new_width, new_height)
        square = np.zeros((side, side, 4), dtype=np.float32)
        square[(side - new_height) // 2:(side - new_height) // 2 + new_height,
               (side - new_width) // 2:(side - new_width) // 2 + new_width] = pixels.reshape(new_height, new_width, 4)
        thumbnail.image_size = (side, side)
        thumbnail.image_pixels_float.foreach_set(square.ravel())
        thumbnail.icon_size = (side, side)
        thumbnail.icon_pixels_float.foreach_set(square.ravel())
        _preview_name = image.name
        if old:
            bpy.data.images.remove(old)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        error = '预览失败：%s' % exc
    _redraw()


def _on_frame(scene, _context):
    if scene.mbt_face.is_video:
        request_frame(scene)


def _frame_limit(count):
    bpy.types.Scene.mbt_face_frame = IntProperty(
        name='当前帧', default=1, min=1, max=max(1, count), update=_on_frame,
        description='预览视频中的画面')


def current_frame(scene):
    return max(1, min(scene.mbt_face_frame, max(1, scene.mbt_face.video_frames)))


def load_media(scene, reset=True):
    global _latest, _shown, error
    st = scene.mbt_face
    path = bpy.path.abspath(st.media)
    _latest = _shown = None
    error = ''
    _stop_precache()
    if not Path(path).is_file():
        if reset:
            st.is_video, st.video_frames = False, 0
        _preview('')
        return
    st.is_video = Path(path).suffix.lower() in VIDEO_EXT
    if not st.is_video:
        st.video_frames = 0
        _preview(path)
        return
    try:
        st.video_frames = 0
        clip = bpy.data.movieclips.load(path, check_existing=False)
        try:
            st.video_frames = max(1, clip.frame_duration)
            st.video_fps = clip.fps or 30.0
        finally:
            bpy.data.movieclips.remove(clip)
        frame = 1 if reset else min(current_frame(scene), st.video_frames)
        _frame_limit(st.video_frames)
        _start_precache((path, frame, Path(path).stat().st_mtime_ns), st.video_frames)
        scene.mbt_face_frame = frame
        if reset:
            st.face_start_frame, st.face_end_frame = 1, st.video_frames
        else:
            st.face_start_frame = min(max(1, st.face_start_frame), st.video_frames)
            st.face_end_frame = min(max(st.face_start_frame, st.face_end_frame), st.video_frames)
        request_frame(scene)
    except (OSError, RuntimeError, ValueError) as exc:
        st.video_frames = 0
        error = '无法读取视频：%s' % exc
        _preview('')


def request_frame(scene):
    global _latest, _shown
    path = bpy.path.abspath(scene.mbt_face.media)
    if not Path(path).is_file():
        return
    _latest = (path, current_frame(scene), Path(path).stat().st_mtime_ns)
    cached = _precache_path(_latest)
    if cached and cached.is_file():
        _shown = _latest
        _preview(cached)
        return
    if not bpy.app.timers.is_registered(_poll):
        bpy.app.timers.register(_poll, first_interval=0.12)


def _ensure_cache():
    global _cache
    if _cache is None:
        _cache = Path(tempfile.mkdtemp(prefix='yanlin_face_preview_'))
    return _cache


def _precache_path(key):
    if _cache is None:
        return None
    folder = hashlib.sha256(('%s|%s' % (key[0], key[2])).encode('utf-8')).hexdigest()[:20]
    return _cache / folder / ('%06d.jpg' % key[1])


def _stop_precache():
    global _precache_process
    if _precache_process is not None:
        if _precache_process.poll() is None:
            _precache_process.terminate()
        try:
            _precache_process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            _precache_process.kill()
            _precache_process.wait()
    _precache_process = None


def _start_precache(key, frames):
    global _precache_process
    python = ENVIRONMENT / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    script = HERE / 'face_preview.py'
    if not python.is_file() or not script.is_file():
        return
    folder = _precache_path(key)
    if folder is None:
        _ensure_cache()
        folder = _precache_path(key)
    folder = folder.parent
    if (folder / '.done').is_file():
        return
    folder.mkdir(parents=True, exist_ok=True)
    try:
        _precache_process = subprocess.Popen(
            [str(python), str(script), '--cache', key[0], str(folder), str(frames)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NOWIN)
    except OSError:
        _precache_process = None


def _extract(key, output):
    python = ENVIRONMENT / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not python.is_file():
        _results.put((key, '', '请先在“关于”面板安装表情捕捉环境'))
        return
    try:
        proc = subprocess.run([str(python), str(HERE / 'face_preview.py'), key[0],
                               str(key[1]), str(output)], capture_output=True,
                              text=True, timeout=45, creationflags=NOWIN)
        if proc.returncode or not output.is_file():
            raise RuntimeError(proc.stderr.strip()[-300:] or '无法提取视频帧')
        _results.put((key, str(output), ''))
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        _results.put((key, '', '预览失败：%s' % exc))


def _poll():
    global _active, _shown, error
    while True:
        try:
            key, path, message = _results.get_nowait()
        except queue.Empty:
            break
        _active = False
        if key == _latest:
            _shown = key
            error = message
            _preview(path)
    if _active:
        return 0.1
    if _latest is None or _latest == _shown:
        return None
    key = _latest
    cached = _precache_path(key)
    if cached and cached.is_file():
        _shown = key
        _preview(cached)
        return None
    filename = hashlib.sha256(('%s|%s|%s' % key).encode('utf-8')).hexdigest()[:20] + '.jpg'
    output = _ensure_cache() / filename
    if output.is_file():
        _shown = key
        _preview(output)
        return None
    _active = True
    threading.Thread(target=_extract, args=(key, output), daemon=True).start()
    return 0.1


def preview_image():
    image = bpy.data.images.get(_preview_name) if _preview_name else None
    return image if image and image.preview else None


def clear():
    global _latest, _shown
    _latest = _shown = None
    _preview('')


def unregister():
    global _cache
    clear()
    _stop_precache()
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    if _cache is not None:
        shutil.rmtree(_cache, ignore_errors=True)
        _cache = None
    if hasattr(bpy.types.Scene, 'mbt_face_frame'):
        del bpy.types.Scene.mbt_face_frame


def register():
    _frame_limit(1)
