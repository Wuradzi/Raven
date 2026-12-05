# -*- coding: utf-8 -*-
"""Явне завантаження українського голосу Piper у models/piper (не викликається автоматично).

Використання: python tools/download_piper_voice.py [lada|tetiana|mykyta]
Файли ~77 МБ; усі три голоси використовують одну модель uk_UA-ukrainian_tts-medium.
"""
from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.tts.piper_voice import HF_BASE, VOICES, model_paths  # noqa: E402


def download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + '.part')
    with urllib.request.urlopen(url, timeout=60) as response, open(temporary, 'wb') as out:  # noqa: S310
        while chunk := response.read(1 << 20):
            out.write(chunk)
    temporary.replace(target)


def main() -> int:
    parser = argparse.ArgumentParser(description='Завантажити голос Piper')
    parser.add_argument('voice', nargs='?', default='lada', choices=sorted(VOICES))
    args = parser.parse_args()
    info = VOICES[args.voice]
    onnx, config = model_paths(ROOT / 'models', args.voice)
    for target in (onnx, config):
        if target.is_file():
            print(f'Уже є: {target}')
            continue
        url = f'{HF_BASE}/{info.url_dir}/{target.name}'
        print(f'Завантажую {url}')
        download(url, target)
    print('Готово. Оберіть голос у налаштуваннях Raven або tts.engine = "piper" у config.json.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
