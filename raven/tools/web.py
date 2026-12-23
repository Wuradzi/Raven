"""Інтернет: пошук, читання сторінок, погода."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from raven.tools.base import Context, Result, Risk, Tool, ToolError
from raven.tools.computer import guarded, integer, text

logger = logging.getLogger(__name__)
AGENT = {"User-Agent": "Mozilla/5.0 (compatible; RavenAssistant/0.5)", "Accept-Language": "uk,en;q=0.7"}
MAX_PAGE = 2_000_000
# Пошуковики періодично відмовляють, тому пробуємо незалежні групи по черзі.
ENGINES = ("yahoo,mojeek", "duckduckgo,brave", "startpage,wikipedia", "auto")
WEATHER = {0: "ясно", 1: "майже ясно", 2: "мінлива хмарність", 3: "хмарно", 45: "туман", 48: "туман з памороззю",
           51: "легка мряка", 53: "мряка", 55: "густа мряка", 56: "крижана мряка", 57: "крижана мряка",
           61: "невеликий дощ", 63: "дощ", 65: "сильний дощ", 66: "крижаний дощ", 67: "крижаний дощ",
           71: "невеликий сніг", 73: "сніг", 75: "сильний сніг", 77: "снігова крупа", 80: "короткий дощ",
           81: "злива", 82: "сильна злива", 85: "сніг", 86: "сильний сніг", 95: "гроза", 96: "гроза з градом",
           99: "гроза з градом"}


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg", "nav", "footer", "header", "aside", "form", "button"}
    BLOCK = {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4", "section", "article", "td"}

    def __init__(self):
        super().__init__()
        self.title, self.parts, self._skip, self._title = "", [], [], False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip.append(tag)
        elif tag == "title":
            self._title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._title = False
        elif tag in self._skip:
            while self._skip.pop() != tag:
                pass

    def handle_data(self, data):
        if self._title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def page_text(html: str) -> tuple[str, str]:
    parser = _Text()
    parser.feed(html)
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return " ".join(parser.title.split()), "\n".join(line for line in lines if line)


async def ensure_public(url: str) -> None:
    """Сторінка не може скерувати Raven до роутера чи інших пристроїв домашньої мережі."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        raise ToolError("Відкриваю лише звичайні адреси http і https.")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
        found = await asyncio.get_running_loop().getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
    except (OSError, ValueError, UnicodeError) as error:
        raise ToolError("Такого сайту не знайдено.") from error
    if not all(ipaddress.ip_address(item[4][0].split("%")[0]).is_global for item in found):
        raise ToolError("Адреси локальної мережі я не читаю.")


async def fetch(client: httpx.AsyncClient, url: str) -> tuple[str, str, str]:
    for _ in range(5):
        await ensure_public(url)
        try:
            async with client.stream("GET", url, headers=AGENT, timeout=httpx.Timeout(8, connect=4)) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                if response.status_code != 200:
                    raise ToolError(f"Сайт відповів помилкою {response.status_code}.")
                kind = response.headers.get("content-type", "")
                if "html" not in kind and "text/plain" not in kind:
                    raise ToolError("Це не текстова сторінка.")
                body = b""
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_PAGE:
                        break
                html = body.decode(response.charset_encoding or "utf-8", "replace")
                title, value = page_text(html) if "html" in kind else ("", html)
                return url, title, value
        except httpx.HTTPError as error:
            raise ToolError("Сайт не відповідає.") from error
    raise ToolError("Забагато переспрямувань.")


class Search:
    def __init__(self, client: httpx.AsyncClient, secrets):
        self._client, self._secrets = client, secrets
        self._grounding_after = 0.0

    async def _google(self, query: str) -> Result | None:
        """Пошук Google через Gemini; на безкоштовному тарифі квоти часто немає, тоді звичайний пошук."""
        key = self._secrets.get("gemini") if self._secrets else ""
        if not key or time.monotonic() < self._grounding_after:
            return None
        try:
            response = await self._client.post(
                "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
                headers={"x-goog-api-key": key}, timeout=12,
                json={"contents": [{"role": "user", "parts": [{"text": query}]}], "tools": [{"google_search": {}}]})
            if response.status_code != 200:
                self._grounding_after = time.monotonic() + (6 * 3600 if response.status_code in (403, 429) else 60)
                return None
            candidate = response.json()["candidates"][0]
            answer = "".join(part.get("text", "") for part in candidate["content"]["parts"])
            chunks = (candidate.get("groundingMetadata") or {}).get("groundingChunks") or []
            sources = [(item["web"].get("title", ""), item["web"]["uri"]) for item in chunks if item.get("web")]
            # Без джерел це відповідь із пам'яті моделі, а не пошук.
            return Result("Результат пошуку Google:\n" + answer, True, sources[:5]) if answer and sources else None
        except (httpx.HTTPError, ValueError, KeyError, IndexError):
            return None

    @staticmethod
    def _ddgs(query: str, engines: str) -> list[dict]:
        from ddgs import DDGS

        with DDGS(timeout=6) as session:
            return list(session.text(query, region="ua-uk", max_results=6, backend=engines))

    async def _engines(self, query: str) -> list[dict]:
        for engines in ENGINES:
            try:
                found = await asyncio.wait_for(asyncio.to_thread(self._ddgs, query, engines), 9)
                found = [item for item in found if item.get("href", "").startswith("http")]
                if found:
                    return found
            except Exception as error:  # ddgs кидає різні типи; наступна група незалежна
                logger.info("search group failed: %s", type(error).__name__)
        return []

    async def __call__(self, query: str) -> Result:
        grounded = await self._google(query)
        if grounded:
            return grounded
        found = await self._engines(query)
        if not found:
            raise ToolError("Пошукові сервіси зараз не відповідають. Скажи користувачу, що пошук не вдався, "
                            "і не видавай відповідь із пам'яті за свіжу.")

        async def body(item: dict) -> str:
            try:
                return (await asyncio.wait_for(fetch(self._client, item["href"]), 6))[2][:1800]
            except (ToolError, TimeoutError):
                return ""

        bodies = await asyncio.gather(*(body(item) for item in found[:3]))
        blocks = []
        for number, item in enumerate(found):
            extra = bodies[number] if number < len(bodies) else ""
            head = f"[{number + 1}] {item.get('title', '')}\n{item['href']}"
            blocks.append(f"{head}\n{item.get('body', '')}\n{extra}".strip())
        return Result("\n\n".join(blocks), True, [(item.get("title", ""), item["href"]) for item in found[:5]])


class Weather:
    def __init__(self, client: httpx.AsyncClient, settings):
        self._client, self._settings = client, settings

    async def _json(self, url: str, **parameters) -> dict:
        try:
            response = await self._client.get(url, params=parameters, timeout=httpx.Timeout(8, connect=4))
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise ToolError("Сервіс погоди не відповідає.") from error

    async def __call__(self, city: str = "", days: int = 2) -> Result:
        city = city or self._settings().city
        if not city:
            raise ToolError("Місто не вказано. Спитай користувача, для якого міста потрібна погода.")
        places = (await self._json("https://geocoding-api.open-meteo.com/v1/search", name=city, count=1,
                                   language="uk")).get("results")
        if not places:
            raise ToolError(f"Не знайшов міста «{city}».")
        place = places[0]
        data = await self._json(
            "https://api.open-meteo.com/v1/forecast", latitude=place["latitude"], longitude=place["longitude"],
            current="temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            daily="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,wind_speed_10m_max",
            wind_speed_unit="ms", timezone="auto", forecast_days=days)
        now, daily = data["current"], data["daily"]
        lines = [f"{place['name']}, {place.get('country', '')}. Зараз {now['temperature_2m']:.0f} °C, відчувається як "
                 f"{now['apparent_temperature']:.0f} °C, {WEATHER.get(now['weather_code'], 'без опису')}, "
                 f"вітер {now['wind_speed_10m']:.0f} м/с."]
        for index, date in enumerate(daily["time"]):
            chance = daily["precipitation_probability_max"][index]
            lines.append(f"{date}: від {daily['temperature_2m_min'][index]:.0f} до "
                         f"{daily['temperature_2m_max'][index]:.0f} °C, "
                         f"{WEATHER.get(daily['weather_code'][index], 'без опису')}"
                         + (f", ймовірність опадів {chance}%" if chance is not None else "")
                         + f", вітер до {daily['wind_speed_10m_max'][index]:.0f} м/с")
        return Result("\n".join(lines), sources=[("Open-Meteo", "https://open-meteo.com/")])


def web_tools(context: Context) -> list[Tool]:
    async def read_page(url: str) -> Result:
        final, title, value = await fetch(context.client, url if "://" in url else "https://" + url)
        if not value.strip():
            raise ToolError("На сторінці немає тексту.")
        return Result(f"{title}\n{final}\n{value[:12000]}", True, [(title or final, final)])

    def open_website(url: str) -> str:
        url = url if re.match(r"https?://", url, re.IGNORECASE) else "https://" + url
        parts = urlsplit(url)
        if not parts.hostname or "." not in parts.hostname or parts.username:
            raise ToolError("Це не схоже на адресу сайту.")
        context.system.open_url(url)
        return f"Відкриваю {parts.hostname} у браузері."

    return [
        Tool("web_search", "Знайти свіжу або перевірену інформацію в інтернеті: новини, ціни, курси, події, "
             "факти, у яких ти не впевнений.", Search(context.client, context.secrets).__call__,
             {"query": text("Стислий самодостатній запит")}, ("query",), status="Шукаю в інтернеті"),
        Tool("read_page", "Прочитати текст сторінки за адресою.", read_page, {"url": text("Адреса")}, ("url",),
             status="Читаю сторінку"),
        Tool("open_website", "Відкрити сайт у браузері користувача.", guarded(open_website),
             {"url": text("Адреса сайту")}, ("url",), Risk.ACT),
        Tool("weather", "Погода зараз і прогноз.", Weather(context.client, context.settings).__call__,
             {"city": text("Місто; не вказуй, якщо користувач його не назвав"),
              "days": integer("Скільки днів, рахуючи сьогодні", 1, 14)},
             status="Дивлюся погоду"),
    ]
