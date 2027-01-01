"""Independent MediaPipe face capture worker; emits blendshape scores only."""
import json
import math
import os
import shutil
import sys
import tempfile
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks.python import BaseOptions, vision

sys.path.insert(0, str(Path(__file__).resolve().parent))
import face_common as C  # noqa: E402

MODEL = Path(sys.argv[1]).resolve()


def _landmarker(mode):
    return vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(MODEL)),
        running_mode=mode, num_faces=1, output_face_blendshapes=True))


def load():
    if not MODEL.is_file():
        raise FileNotFoundError('缺少表情模型：' + str(MODEL))
    C.emit('status', text='加载表情模型…', percent=20)
    image = _landmarker(vision.RunningMode.IMAGE)
    C.emit('status', text='表情模型已加载', percent=100)
    return {'image': image, 'video': None, 'video_timestamp': -1}


def _scores(result):
    if not result.face_blendshapes:
        return None
    return {c.category_name: round(float(c.score), 5)
            for c in result.face_blendshapes[0] if c.category_name != '_neutral'}


def _mp_image(bgr):
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    return mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))


def run_image(state, cmd):
    bgr = C.read_image(cmd['image'])
    scores = _scores(state['image'].detect(_mp_image(bgr)))
    if scores is None:
        raise RuntimeError('当前画面没有检测到人脸')
    return {'scores': scores}


def run_frame(state, cmd):
    source, temporary = _ascii_path(cmd['video'])
    cap = cv2.VideoCapture(source)
    try:
        if not cap.isOpened():
            raise RuntimeError('无法打开视频：' + cmd['video'])
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(cmd['frame']) - 1))
        ok, bgr = cap.read()
        if not ok:
            raise RuntimeError('无法读取当前视频画面')
        scores = _scores(state['image'].detect(_mp_image(bgr)))
        if scores is None:
            raise RuntimeError('当前画面没有检测到人脸')
        return {'scores': scores}
    finally:
        cap.release()
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def probe_video(state, cmd):
    source, temporary = _ascii_path(cmd['video'])
    cap = cv2.VideoCapture(source)
    try:
        if not cap.isOpened():
            raise RuntimeError('无法打开视频：' + cmd['video'])
        frames = max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if not math.isfinite(fps) or fps <= 0:
            fps = 30.0
        return {'frames': frames, 'fps': fps}
    finally:
        cap.release()
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _ascii_path(path):
    source = Path(path)
    if str(source).isascii():
        return str(source), None
    copy = Path(tempfile.gettempdir()) / ('pose_ay_face_%d%s' % (os.getpid(), source.suffix))
    try:
        os.link(source, copy)
    except OSError:
        shutil.copy2(source, copy)
    return str(copy), copy


def run_video(state, cmd):
    # Keep the VIDEO landmarker warm between captures. MediaPipe requires
    # timestamps to increase for the lifetime of a VIDEO-mode instance, so
    # carry the last timestamp forward even when the next clip starts earlier.
    C.progress(cmd, 1, '准备表情识别器…')
    if state.get('video') is None:
        state['video'] = _landmarker(vision.RunningMode.VIDEO)
    source, temporary = _ascii_path(cmd['video'])
    cap = cv2.VideoCapture(source)
    try:
        if not cap.isOpened():
            raise RuntimeError('无法打开视频：' + cmd['video'])
        C.progress(cmd, 3, '读取视频…')
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if not math.isfinite(fps) or fps <= 0:
            fps = float(cmd.get('fps') or 30.0)
        if not math.isfinite(fps) or fps <= 0:
            fps = 30.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        start = max(1, int(cmd['start']))
        end = min(total, int(cmd['end'])) if total else int(cmd['end'])
        if end < start:
            raise ValueError('视频区间无效')
        cap.set(cv2.CAP_PROP_POS_FRAMES, start - 1)
        frames = []
        count = end - start + 1
        for i in range(count):
            ok, bgr = cap.read()
            if not ok:
                break
            frame_step = max(1, int(round(1000 / fps)))
            timestamp = state['video_timestamp'] + frame_step
            result = state['video'].detect_for_video(_mp_image(bgr), timestamp)
            state['video_timestamp'] = timestamp
            frames.append(_scores(result))
            if i % 5 == 0 or i == count - 1:
                C.progress(cmd, 100 * (i + 1) / count, '识别表情 %d / %d' % (i + 1, count))
        if not any(frames):
            raise RuntimeError('所选视频区间没有检测到人脸')
        # Missing detections are filled from neighbouring frames, without adding
        # a fake neutral expression that would cause a visible jump.
        names = set().union(*(f.keys() for f in frames if f))
        indices = np.arange(len(frames))
        for name in names:
            known = [i for i, f in enumerate(frames) if f and name in f]
            values = np.interp(indices, known, [frames[i][name] for i in known])
            for i, value in enumerate(values):
                if frames[i] is None:
                    frames[i] = {}
                frames[i][name] = round(float(value), 5)
        fd, path = tempfile.mkstemp(prefix='pose_ay_face_', suffix='.json')
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump({'frames': frames, 'source_start': start}, out)
        return {'motion': path, 'frames': len(frames), 'fps': fps}
    finally:
        cap.release()
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    C.serve(load, {'run': run_image, 'run_frame': run_frame,
                   'video': run_video, 'probe': probe_video})
