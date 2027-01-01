"""Saved smoothing settings for face and eye motion curves."""
import json
import os
import tempfile
from math import isfinite
from pathlib import Path

from . import face_mapping as FM


PRESET_DIR = Path(__file__).with_name('参数预设')
PARAMETERS = (
    ('face_optimize_strength', float, 0.0, 1.0),
    ('face_optimize_threshold', float, 0.0, 1.0),
    ('face_optimize_iterations', int, 1, 10),
    ('eye_optimize_strength', float, 0.0, 1.0),
    ('eye_optimize_threshold', float, 0.0, 1.0),
    ('eye_optimize_iterations', int, 1, 10),
)


def preset_names():
    if not PRESET_DIR.is_dir():
        return []
    return sorted((path.stem for path in PRESET_DIR.glob('*.json')
                   if path.stem.upper() != 'NONE'), key=str.casefold)


def settings_values(settings):
    return {name: getattr(settings, name) for name, _, _, _ in PARAMETERS}


def _validated_values(values):
    if not isinstance(values, dict):
        raise ValueError('参数预设格式无效')
    result = {}
    for name, kind, low, high in PARAMETERS:
        value = values.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError('参数预设缺少或包含无效参数：' + name)
        if kind is int and not isinstance(value, int):
            raise ValueError('迭代次数必须是整数：' + name)
        if not isfinite(value) or not low <= value <= high:
            raise ValueError('参数超出范围：' + name)
        result[name] = kind(value)
    return result


def load_preset(name):
    if name not in preset_names():
        raise FileNotFoundError('参数预设不存在：' + name)
    data = json.loads((PRESET_DIR / (name + '.json')).read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('参数预设格式无效：' + name)
    return _validated_values(data.get('parameters'))


def save_preset(name, values, overwrite=False):
    name = FM.validate_preset_name(name, {'NONE'})
    parameters = _validated_values(values)
    PRESET_DIR.mkdir(parents=True, exist_ok=True)
    path = PRESET_DIR / (name + '.json')
    if path.exists() and not overwrite:
        raise FileExistsError('同名参数预设已存在：' + name)
    fd, temporary = tempfile.mkstemp(prefix='.face_parameters_', suffix='.json', dir=PRESET_DIR)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'parameters': parameters}, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return name


def rename_preset(old, new):
    if old not in preset_names():
        raise FileNotFoundError('参数预设不存在：' + old)
    new = FM.validate_preset_name(new, {'NONE'})
    if new == old:
        return new
    target = PRESET_DIR / (new + '.json')
    if target.exists():
        raise FileExistsError('同名参数预设已存在：' + new)
    (PRESET_DIR / (old + '.json')).rename(target)
    return new


def delete_preset(name):
    if name not in preset_names():
        raise FileNotFoundError('参数预设不存在：' + name)
    (PRESET_DIR / (name + '.json')).unlink()
