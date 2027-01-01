"""Small JSON-lines protocol for the standalone face worker."""
import json
import sys

import cv2
import numpy as np

_out = sys.stdout
sys.stdout = sys.stderr


def emit(kind, **data):
    data['type'] = kind
    _out.write(json.dumps(data, ensure_ascii=False) + '\n')
    _out.flush()


def progress(cmd, percent, message):
    emit('progress', id=cmd.get('id'), percent=int(percent), text=message)


def read_image(path):
    image = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise ValueError('读不了这张图片：' + str(path))
    if image.dtype != np.uint8:
        image = (image / 257).astype(np.uint8)
    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    elif image.shape[2] == 4:
        alpha = image[:, :, 3:4].astype(np.float32) / 255
        image = (image[:, :, :3] * alpha + 255 * (1 - alpha)).astype(np.uint8)
    return np.ascontiguousarray(image)


def serve(load, handlers):
    try:
        state = load()
    except Exception as exc:  # noqa: BLE001
        import traceback
        emit('error', text='加载失败：' + str(exc), detail=traceback.format_exc())
        return
    emit('ready')
    for line in sys.stdin:
        try:
            cmd = json.loads(line)
        except ValueError:
            continue
        if cmd.get('cmd') == 'quit':
            break
        handler = handlers.get(cmd.get('cmd'))
        if handler is None:
            continue
        try:
            emit('result', id=cmd.get('id'), **handler(state, cmd))
        except Exception as exc:  # noqa: BLE001
            import traceback
            emit('error', id=cmd.get('id'), text=str(exc), detail=traceback.format_exc())
