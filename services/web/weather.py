from __future__ import annotations

import re

import httpx
from urllib.parse import quote


class WeatherService:
    async def get(self, city: str) -> dict:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
            response = await client.get(
                f"https://wttr.in/{quote(city, safe='')}",
                params={"format": "j1", "lang": "uk"},
                headers={"User-Agent": "Raven/0.1"},
            )
            response.raise_for_status()
            return response.json()

    @staticmethod
    def summarize(data: dict, city: str, period: str = "now") -> str:
        if period != "now":
            index = 1 if period == "tomorrow" else 0
            days = data.get("weather", [])
            if len(days) <= index:
                raise ValueError("Прогноз на потрібний день відсутній")
            day = days[index]
            label = "завтра" if index else "сьогодні"
            return (
                f"Прогноз для міста {city} на {label}, {day['date']}: "
                f"від {day['mintempC']} до {day['maxtempC']} градусів. "
                "Джерело: сервіс wttr.in."
            )
        current = data["current_condition"][0]
        description = ((current.get("lang_uk") or current.get("weatherDesc") or [{}])[0].get("value") or "").strip()
        # Живий тест 11.12.2026: без lang_uk сервіс дає англійське «Patchy rain», яке озвучувалось
        # українським голосом. Не вигадуємо перекладу: без українського опису пропускаємо його.
        description = f"{description}. " if re.search(r"[а-яіїєґ]", description, re.I) else ""
        return (
            f"Погода для міста {city}: зараз {current['temp_C']} градусів, "
            f"відчувається як {current.get('FeelsLikeC', '?')}. "
            f"{description}"
            f"Вологість {current.get('humidity', '?')} відсотків. "
            "Джерело: сервіс wttr.in."
        )
