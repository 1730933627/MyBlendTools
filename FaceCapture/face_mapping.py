"""Face Landmarker output names and editable target Shape Key presets."""
import json
import os
import tempfile
from pathlib import Path


# Names emitted by face_landmarker.task; _neutral is deliberately excluded.
SOURCES = (
    'browDownLeft', 'browDownRight', 'browInnerUp', 'browOuterUpLeft', 'browOuterUpRight',
    'cheekPuff', 'cheekSquintLeft', 'cheekSquintRight',
    'eyeBlinkLeft', 'eyeBlinkRight', 'eyeLookDownLeft', 'eyeLookDownRight',
    'eyeLookInLeft', 'eyeLookInRight', 'eyeLookOutLeft', 'eyeLookOutRight',
    'eyeLookUpLeft', 'eyeLookUpRight', 'eyeSquintLeft', 'eyeSquintRight',
    'eyeWideLeft', 'eyeWideRight', 'jawForward', 'jawLeft', 'jawOpen', 'jawRight',
    'mouthClose', 'mouthDimpleLeft', 'mouthDimpleRight', 'mouthFrownLeft', 'mouthFrownRight',
    'mouthFunnel', 'mouthLeft', 'mouthLowerDownLeft', 'mouthLowerDownRight',
    'mouthPressLeft', 'mouthPressRight', 'mouthPucker', 'mouthRight', 'mouthRollLower',
    'mouthRollUpper', 'mouthShrugLower', 'mouthShrugUpper', 'mouthSmileLeft',
    'mouthSmileRight', 'mouthStretchLeft', 'mouthStretchRight',
    'mouthUpperUpLeft', 'mouthUpperUpRight', 'noseSneerLeft', 'noseSneerRight',
)

GROUPS = (
    ('眼部', tuple(source for source in SOURCES if source.startswith('eye'))),
    ('嘴部', tuple(source for source in SOURCES if source.startswith(('mouth', 'jaw')))),
    ('眉毛', tuple(source for source in SOURCES if source.startswith('brow'))),
    ('其他', tuple(source for source in SOURCES if source.startswith(('cheek', 'nose')))),
)
PRESET_DIR = Path(__file__).with_name('表情预设')


def preset_names():
    names = ['DIRECT', 'MMD']
    if PRESET_DIR.is_dir():
        names.extend(sorted((path.stem for path in PRESET_DIR.glob('*.json')
                             if path.stem.upper() not in {'DIRECT', 'MMD'}), key=str.casefold))
    return names


def preset_data(preset):
    if preset == 'DIRECT':
        return {'mapping': {source: [source] for source in SOURCES}}
    if preset not in preset_names():
        raise ValueError('未知表情预设：' + preset)
    data = json.loads((PRESET_DIR / (preset + '.json')).read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not isinstance(data.get('mapping'), dict):
        raise ValueError('表情预设格式无效：' + preset)
    return data


def validate_preset_name(name, reserved=()):
    if not isinstance(name, str):
        raise ValueError('预设名称无效')
    name = name.strip()
    if (not name or len(name) > 64 or name.upper() in reserved
            or name.endswith(('.', ' ')) or any(ord(char) < 32 or char in '<>:"/\\|?*' for char in name)
            or name.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL',
                                               *(f'COM{i}' for i in range(1, 10)),
                                               *(f'LPT{i}' for i in range(1, 10))}):
        raise ValueError('预设名称不能使用保留名称或路径字符')
    return name


def save_preset(name, mapping, eye_bone='', eye_amplitude=1.0, overwrite=False,
                ranges=None, binocular=None):
    name = validate_preset_name(name, {'DIRECT', 'MMD'})
    PRESET_DIR.mkdir(parents=True, exist_ok=True)
    path = PRESET_DIR / (name + '.json')
    if path.exists() and not overwrite:
        raise FileExistsError('同名预设已存在：' + name)
    ranges = ranges or {}
    saved_ranges = {}
    for source, bounds in ranges.items():
        if source not in SOURCES:
            continue
        low, high = map(float, bounds)
        if not 0.0 <= low < high <= 1.0:
            raise ValueError('表情输入范围无效：' + source)
        if low != 0.0 or high != 1.0:
            saved_ranges[source] = [low, high]
    data = {'name': name,
            'mapping': {source: [target] for source, target in mapping.items()
                        if source in SOURCES and target},
            'ranges': saved_ranges,
            'binocular': binocular or {'target': '', 'threshold': 0.1},
            'eye_bone': eye_bone,
            'eye_amplitude': float(eye_amplitude)}
    fd, temporary = tempfile.mkstemp(prefix='.face_preset_', suffix='.json', dir=PRESET_DIR)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return name


def delete_preset(name):
    if name in {'DIRECT', 'MMD'}:
        raise ValueError('内置映射预设不能删除')
    if name not in preset_names():
        raise FileNotFoundError('映射预设不存在：' + name)
    (PRESET_DIR / (name + '.json')).unlink()


def normalize(name):
    return ''.join(char for char in name.casefold() if char.isalnum())


def suggestions(preset):
    result = {}
    for source, names in preset_data(preset)['mapping'].items():
        if source in SOURCES:
            if isinstance(names, str):
                names = [names]
            if isinstance(names, list):
                result[source] = [name for name in names if isinstance(name, str)]
    return result


def match(preset, key_names):
    available = {normalize(name): name for name in key_names if name != 'Basis'}
    return {source: next((available[normalize(name)] for name in names
                          if normalize(name) in available), '')
            for source, names in suggestions(preset).items()}


def combine(scores, mapping, ranges=None, binocular=None):
    """Merge channels targeting one key; average symmetric facial controls."""
    grouped = {}
    ranges = ranges or {}
    binocular = binocular or {}
    left, right = 'eyeBlinkLeft', 'eyeBlinkRight'
    binocular_target = binocular.get('target', '')
    paired = bool(binocular_target and mapping.get(left) and mapping.get(right))
    use_binocular = (paired and left in scores and right in scores and
                     abs(float(scores[left]) - float(scores[right])) <=
                     float(binocular.get('threshold', 0.1)))

    def remap(source):
        low, high = ranges.get(source, (0.0, 1.0))
        return max(0.0, min(1.0, (float(scores[source]) - low) / (high - low)))

    for source, target in mapping.items():
        if target and source in scores and not (use_binocular and source in (left, right)):
            grouped.setdefault(target, []).append(remap(source))
    if use_binocular:
        grouped.setdefault(binocular_target, []).append((remap(left) + remap(right)) * 0.5)
    result = {target: sum(values) / len(values) for target, values in grouped.items()}
    if paired:
        for target in (mapping[left], mapping[right], binocular_target):
            result.setdefault(target, 0.0)
    return result
