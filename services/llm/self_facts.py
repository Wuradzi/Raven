"""Правдиві відомості про моделі Raven із чинних налаштувань."""
from __future__ import annotations

_LLM_NAMES = {"gemini": "Gemini від Google (хмара)", "groq": "через хмарний сервіс Groq",
              "openai": "OpenAI (хмара)", "anthropic": "Claude від Anthropic (хмара)",
              "ollama": "Ollama (локально на пристрої)"}


def model_facts(settings, order) -> str:
    """Живий журнал 23.12.2026: модель назвала себе локальною й відмовилася сказати назву."""
    models = getattr(settings, "llm_models", None) or {}
    names = [f"{models.get(name) or name}, {_LLM_NAMES.get(name, name)}" for name in order]
    parts = []
    if names:
        parts.append("основна мовна модель: " + names[0])
    if names[1:]:
        parts.append("резервні мовні моделі: " + "; ".join(names[1:]))
    if getattr(settings, "stt_backend", "") == "groq":
        parts.append(f"розпізнавання мовлення: {settings.stt_groq_model}, через хмарний сервіс Groq")
    if getattr(settings, "tts_engine", "") == "piper":
        parts.append("озвучення: Piper, локально на пристрої")
    if not parts:
        return ""
    return ("\nТвої моделі — " + ". ".join(parts) + ".\nЦе не таємниця. Якщо користувач питає, на якій моделі ти "
            "працюєш, назви їх коротко й точно. Не кажи, що хмарна модель працює локально, "
            "і не додавай відомостей, яких тут немає. Без такого питання про моделі не згадуй.")
