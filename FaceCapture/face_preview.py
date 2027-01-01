"""Extract small video frames for the FaceCapture face-capture preview."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

import cv2


def _source_path(path):
    source = Path(path)
    if str(source).isascii():
        return source, None
    temporary = Path(tempfile.gettempdir()) / ('mbt_preview_%d%s' % (os.getpid(), source.suffix))
    try:
        os.link(source, temporary)
    except OSError:
        shutil.copy2(source, temporary)
    return temporary, temporary


def _small_image(image):
    height, width = image.shape[:2]
    if max(width, height) <= 360:
        return image
    ratio = 360 / max(width, height)
    return cv2.resize(image, (max(1, round(width * ratio)),
                              max(1, round(height * ratio))))


def _write(image, destination):
    if not cv2.imwrite(str(destination), _small_image(image),
                       [cv2.IMWRITE_JPEG_QUALITY, 75]):
        raise RuntimeError('无法保存预览帧')


def main(argv):
    batch = argv[1] == '--cache'
    source, temporary = _source_path(argv[2] if batch else argv[1])
    try:
        capture = cv2.VideoCapture(str(source))
        try:
            if not capture.isOpened():
                raise RuntimeError('无法打开视频')
            if batch:
                folder = Path(argv[3])
                count = max(1, int(argv[4]))
                folder.mkdir(parents=True, exist_ok=True)
                for frame in range(1, count + 1):
                    ok, image = capture.read()
                    if not ok:
                        break
                    destination = folder / ('%06d.jpg' % frame)
                    temporary_frame = folder / ('%06d.tmp.jpg' % frame)
                    _write(image, temporary_frame)
                    temporary_frame.replace(destination)
                (folder / '.done').write_text('ok', encoding='ascii')
            else:
                frame = max(1, int(argv[2]))
                capture.set(cv2.CAP_PROP_POS_FRAMES, frame - 1)
                ok, image = capture.read()
                if not ok:
                    raise RuntimeError('无法读取第 %d 帧' % frame)
                _write(image, Path(argv[3]))
        finally:
            capture.release()
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    main(sys.argv)
