# -*- coding: utf-8 -*-
"""Зберігає лише вибір голосу озвучення; працюючий Speaker не змінюється до перезапуску."""
import json

from config import merge_config, validate_config
from core.atomic_json import AtomicJSONFile
from services.tts.piper_voice import VOICES, readiness


def save_voice_choice(settings, choice):
    """`choice`: 'system' або ключ голосу Piper. Piper приймається лише коли він готовий."""
    if choice != 'system' and choice not in VOICES:
        raise ValueError('Unknown voice')
    if choice != 'system':
        ready, reason = readiness(settings.paths.models_dir, choice)
        if not ready:
            raise RuntimeError(reason)
    path = settings.paths.config_file
    # Strict read: never replace a damaged config with defaults or stale backup.
    raw = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    if not isinstance(raw, dict) or not isinstance(raw.get('tts', {}), dict):
        raise ValueError('Invalid config')
    tts = raw.setdefault('tts', {})
    piper = tts.setdefault('piper', {})
    if not isinstance(piper, dict):
        raise ValueError('Invalid config')
    if choice == 'system':
        tts['engine'] = 'system'
    else:
        tts['engine'] = 'piper'
        piper['voice'] = choice
    validate_config(merge_config(raw))
    AtomicJSONFile(path, {}).save(raw)
