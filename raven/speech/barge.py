"""Чи говорить хтось поверх Raven: порівнює гучність мікрофона з очікуваним відлунням динаміків.

Повноцінного придушення відлуння немає. Замість нього Raven за підозри робить коротку паузу
й дослухає: у тиші слово «стоп» розпізнається надійно, а поверх мови — майже ніколи.
"""

from __future__ import annotations

from collections import deque

import numpy as np

CALIBRATION = 25  # ~0,8 с власної мови, щоб дізнатися рівень відлуння
FLOOR = 0.008


class OverlapDetector:
    def __init__(self) -> None:
        self._ratios: deque[float] = deque(maxlen=150)
        self._loud: deque[bool] = deque(maxlen=6)
        self._margin = 1.6

    def feed(self, block: np.ndarray, played: float) -> bool:
        """`played` — найбільша гучність відтвореного за останні пів секунди."""
        if played < 0.01:
            self._loud.clear()
            return False
        level = float(np.sqrt(np.mean(block ** 2)))
        ready = len(self._ratios) >= CALIBRATION
        loud = ready and level > max(FLOOR, self._margin * played * float(np.percentile(self._ratios, 95)))
        self._loud.append(loud)
        if not loud:
            self._ratios.append(level / played)
        if sum(self._loud) >= 4:
            self._loud.clear()
            return True
        return False

    def false_alarm(self) -> None:
        """Пауза була даремною: далі потрібна більша різниця."""
        self._margin = min(3.0, self._margin * 1.2)
