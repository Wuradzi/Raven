# Сторонні компоненти

Код Raven поширюється за ліцензією MIT. Зібрана програма містить:

| Компонент | Ліцензія |
| --- | --- |
| Qt і PySide6 (окремі бібліотеки, їх можна замінити) | LGPL-3.0 |
| sherpa-onnx | Apache-2.0 |
| espeak-ng і piper-phonemize у складі бібліотек sherpa-onnx | GPL-3.0 |
| ONNX Runtime, PortAudio, keyring, ddgs, primp | MIT |
| NumPy, httpx, psutil, pypdf | BSD |

Через компоненти GPL-3.0 готові інсталятори поширюються на умовах GPL-3.0.
Raven не використовує espeak-ng для українського голосу, але бібліотека входить до sherpa-onnx.

Моделі програма завантажує окремо під час першого запуску:

| Модель | Ліцензія |
| --- | --- |
| NVIDIA Parakeet TDT 0.6B v3 | CC-BY-4.0 |
| Moonshine Base Ukrainian (за вибором, не типова) | Moonshine Community License, лише некомерційне використання |
| Silero VAD | MIT |
| Piper `uk_UA-ukrainian_tts-medium` | дані CC0 |
