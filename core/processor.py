from __future__ import annotations

import logging
import asyncio
import re
import time

from core.security import redact_user_text

from core.models import CommandContext, SkillResult, TurnEnvelope
from core.recognition_policy import DialogueState
from core.dialogue_decision import DialogueDecision, DecisionKind
from core.action_policy import (PolicyOutcome, knowledge_gap_fallback,
                                knowledge_gap_permission, natural_action_permission,
                                unscored_candidate_permission)
from core.action_proposal import ReplyKind, acceptance_matches, proposal_question, needs_proposal
from core.command_actions import UNSCORED_VOICE_TOOLS, execute_intent
from core.command_intent import CommandIntent, InterpretationUnavailable, MULTI_ACTION, can_interpret, original_search_intent, preserves_search_intent
from core.command_catalog import chat_catalog, local_intent_candidates
from core.natural_turn import (direct_request, application_name_reply, final_request,
                               request_scope,
                               short_clarification, voice_request, window_request)
from core.local_action_resolver import resolve_exact_app
from core.performance import DISABLED_PERFORMANCE
from core.reply_screen import CHAT_MODE_NOTICE, NATURAL_NOTICE, screen, screen_part
from core.reply_screen import claims_local_change as _claims_local_change  # compatibility for tests
from core.speech_text import SpeechBuffer
from core.turn_gate import TurnGate
from services.llm.manager import CHAT_MODE_PROMPT
from services.apps.workplace import CONFIGURE_WORKPLACE, WORK_MODE, WORKPLACE, TASK_STATUS, TASK_RETRY

VOICE_INPUT_PROMPT = (
    "Поточна репліка отримана розпізнаванням мовлення й може містити помилки. "
    "Якщо зміст неясний, коротко перепитай, не вигадуй намір користувача. "
    "Не називай помилки автокорекцією: ти не знаєш їх точної причини."
)

logger = logging.getLogger(__name__)
# Явні друковані команди нотаток і нагадувань (див. _natural_local_shortcut).
NOTE_OR_REMINDER = re.compile(
    r"(?:(?:запиши|створи|прочитай|редагуй|знайди|познач|видали)\s+(?:останню\s+)?нотат\w*"
    r"|(?:нагадай|нагадуй|скасуй нагадування|покажи нагадування)\b).*", re.I | re.S)

COMMAND_PREFIX = re.compile(
    r"^команда\b(?:\s*[:,-]\s*|\s+)?(.*)$",
    re.IGNORECASE,
)
LAST_OPEN_QUESTION = re.compile(
    r"^(?:що|яку програму|який браузер|ти\b).*"
    r"(?:відкрив|відкривав|запустив)"
)
LOCAL_ACTION_TYPES = {
    "agent_workplace",
    "workplace_configured",
    "open_browser",
    "open_application",
    "window_minimize",
    "window_maximize",
    "window_restore",
    "window_choice",
    "window_close",
    "process_terminate",
    "file_open",
    "file_search",
    "file_choice",
    "app_choice",
    "file_delete",
    "media",
    "shutdown",
    "lock",
}
OPEN_ACTION_TYPES = {"open_browser", "open_application", "file_open", "agent_workplace"}
STOP_SPEECH = re.compile(r"^(?:команда\s*[:,]?\s*)?(?:стоп|замовкни|зупини озвучення)[.!?]*$", re.I)
WEB_CORRECTION = re.compile(r"^(?:це не те|не те|ти не те знайшов|не те знайшов)[.!?]*$", re.I)
KNOWLEDGE_SOURCE_QUESTION = re.compile(
    r"(?:(?:а|і|й|та|ну)\s+)?(?:звідки\s+(?:ти\s+)?(?:це\s+)?знаєш|звідки\s+це|яке\s+(?:в\s+тебе\s+)?джерело|"
    r"з\s+якого\s+джерела(?:\s+це)?)[?.!]*", re.I)


FILLER_PHRASE = "Хвилинку."


class _FirstPhraseFiller:
    """One short spoken filler while the model is silent longer than `delay` seconds.

    Voice turns only; never stored in history or the cached reply. 0 disables it.
    """

    def __init__(self, speaker, delay):
        self._heard = asyncio.Event()
        self._speaking = False
        self._task = asyncio.create_task(self._wait(speaker, delay)) if delay > 0 else None

    async def _wait(self, speaker, delay):
        try:
            await asyncio.wait_for(self._heard.wait(), delay)
        except asyncio.TimeoutError:
            self._speaking = True
            await speaker.say(FILLER_PHRASE)

    def heard(self):
        self._heard.set()

    def stop(self):
        """Cancel a pending filler; a phrase already handed to TTS finishes normally."""
        self._heard.set()
        if self._task is not None and not self._task.done() and not self._speaking:
            self._task.cancel()


def _consent_split(entries, consent):
    """(entries a cloud model may see, count of withheld imported files).

    Imported files reach a cloud model only with explicit consent in config.json.
    """
    sendable = [entry for entry in entries if entry.get('source', {}).get('kind') == 'manual'
                or (consent and entry.get('source', {}).get('kind') == 'file')]
    return sendable, len(entries) - len(sendable)


def _date_label(iso):
    day = (iso or '')[:10]
    return '.'.join(reversed(day.split('-'))) if day else 'дата невідома'


def _knowledge_source_label(entry):
    date = _date_label(entry.get('added_at', ''))
    source = entry.get('source', {})
    if source.get('kind') == 'manual':
        return f'додано вами {date}'
    return f"файл «{source.get('name', 'невідомий')}», {date}"


# Голе «пауза» — медіаклавіша (живий журнал 15.11.2026); пауза розмови — лише явна фраза.
PAUSE_CONVERSATION = re.compile(r"^(?:зачекай|пауза розмови|постав розмову на паузу|розмова на паузу)[.!?]*$", re.I)
DIALOGUE_CONTROLS = {
    "продовжуй": "continue", "продовжимо": "continue", "продовж розмову": "continue",
    "повтори": "repeat", "повтори останнє": "repeat", "повтори відповідь": "repeat",
    "коротше": "shorter", "скажи коротше": "shorter", "відповідай коротше": "shorter",
    "поясни простіше": "simpler", "простішими словами": "simpler",
}
CONTROL_PROMPTS = {
    "continue": "Продовж пояснення на ту саму тему після збереженого тексту, без довгого повторення. Якщо тексту немає — відповідай на збережене питання. Не стверджуй, що знаєш, яку частину користувач почув.",
    "shorter": "Скороти збережену відповідь до 1–3 речень, зберігаючи сенс, важливі застереження й невизначеність. Не додавай нових фактів.",
    "simpler": "Поясни збережену відповідь простими словами, без зайвого жаргону. Збережи тему, важливі застереження й невизначеність. Не вигадуй нових фактів.",
}


LOCAL_OFFER_TTL = 90
_OFFER_REFUSAL = re.compile(r'(?:ні|не треба|не потрібно|скасуй|відміна|не роби цього)')


class CommandProcessor:
    _local_offer = None  # (CommandIntent, deadline): коротке питання після розмовного прохання
    _turn_confirm = None  # None: підтвердження не запитували; True/False: відповідь користувача
    JOURNAL_LIMIT = 30

    def __init__(self, settings, router, llm_manager, speaker, metrics, services):
        self.settings = settings
        self.router = router
        self.llm_manager = llm_manager
        self.speaker = speaker
        self.metrics = metrics
        self.services = services
        self._chat_task = None
        self.conversation_paused = False
        self._last_reply = ""
        self._last_question = ""
        self._reply_interrupted = False
        self._reply_truncated = False
        self._natural_pending = None
        self._last_knowledge_ids = []
        self._last_memory_ids = []
        from core.document_reading import DocumentReading
        self.documents = DocumentReading()

    def _document_options(self, text):
        # Documents inform conversation, never supply arguments for a requested action.
        if direct_request(text, ''):
            return {}
        document = self.documents.document.context(text + '\n' + self._last_question)
        return {'document_context': document} if document else {}

    def _filler(self, source):
        delay = getattr(self.settings, 'llm_filler_seconds', 0)
        valid = isinstance(delay, (int, float)) and not isinstance(delay, bool)
        return _FirstPhraseFiller(self.speaker, delay if source == 'voice' and valid else 0)

    def _cache_reply(self, text):
        # Session-only generated text; not a record of physically heard audio.
        self._reply_truncated = len(text) > 10000
        self._last_reply = text[:10000]

    def interrupt_conversation(self, *, discard_proposal=False):
        """Cancel only tool-free conversation, never a local operation/confirmation."""
        if discard_proposal:
            # Явне «стоп/пауза» знімає й коротке питання. Звичайне нове повідомлення — ні: воно
            # саме може бути відповіддю «так» (текстовий ввід викликає це перед обробкою кожної репліки),
            # а `_local_offer_turn` усе одно використовує пропозицію один раз.
            self._local_offer = None
            self.dialogue_state.proposals.clear()
        if self._chat_task is not None and not self._chat_task.done():
            self.dialogue_state.proposals.clear()
            self._chat_task.cancel()
            return True
        return False

    async def process(self, command: str | TurnEnvelope, confirm, source: str = "voice", *, allow_actions=True,
                      incomplete_input=False) -> SkillResult:
        # Direct string callers (probes/tests) keep their existing API; app always
        # supplies an envelope. Never mint an operational ID in the processor.
        input_turn = command if isinstance(command, TurnEnvelope) else None
        if input_turn is not None:
            command, source = input_turn.text, input_turn.source
        gate = TurnGate.evaluate(input_turn, allow_actions, incomplete_input)
        confirm = self._watch_confirm(confirm)
        started = time.perf_counter()
        raw_text = command.strip()
        normalized = self._normalize(raw_text)
        state = self.services["state"]
        mode = state.get("mode", "chat")
        document_text = COMMAND_PREFIX.sub(r'\1', raw_text) if COMMAND_PREFIX.match(raw_text) else raw_text
        if (mode == 'chat' and 'files' in self.services.get('enabled_skills', set())
                and self.documents.accepts(document_text)):
            if not gate.explicit_local_request:
                self.documents.pending = None
                return SkillResult(True, 'Повторіть прохання прочитати файл повністю або введіть його текстом.')
            context = CommandContext(self.settings, self.services, confirm, source, raw_text=document_text,
                                     turn_id=input_turn.turn_id if input_turn else None)
            result = await self.documents.handle(document_text, context)
            if result is not None:
                self._natural_pending = None
                self.dialogue_state.proposals.clear()
                if self.services.get('tasks') is not None:
                    self.services['tasks'].clear()
                return result
        result = await self._early_reply(raw_text, gate, mode, source, confirm, input_turn)
        if result is not None:
            return result
        proposals = self.dialogue_state.proposals
        session_id = input_turn.session_id if input_turn is not None else proposals.session_id
        proposal_lease = proposals.begin_turn(session_id)
        proposal_generation = proposals.generation
        proposal_quality = gate.proposal_quality
        if (not proposal_quality or self._natural_pending is not None
                or getattr(self.services.get('tasks'), 'pending', None) is not None):
            proposal_lease = None
        permission = gate.outcome(stop_phrase=bool(STOP_SPEECH.fullmatch(raw_text)))
        if permission is not PolicyOutcome.ALLOW:
            return await self._gated_turn_recorded(raw_text, normalized, input_turn, gate, mode, source,
                                                   confirm, state)
        success = True
        provider = "local"
        command_match = COMMAND_PREFIX.match(raw_text)
        local_raw = command_match.group(1).strip() if command_match else None
        local_command = self._normalize(local_raw) if local_raw is not None else None
        control = (DIALOGUE_CONTROLS.get(normalized.rstrip('.!?'))
                   if mode == "chat" and command_match is None else None)
        decision = DialogueDecision(
            DecisionKind.LOCAL_COMMAND if command_match else
            DecisionKind.CONTROL if control else DecisionKind.CHAT,
            turn_id=input_turn.turn_id if input_turn is not None else None)
        if command_match or control or PAUSE_CONVERSATION.fullmatch(raw_text) or STOP_SPEECH.fullmatch(raw_text):
            self._natural_pending = None
        context = CommandContext(
            self.settings,
            self.services,
            confirm,
            source,
            raw_text=local_raw if local_raw is not None else raw_text,
            normalized_text=local_command if local_command is not None else normalized,
            turn_id=input_turn.turn_id if input_turn is not None else None,
        )

        try:
            tasks = self.services.get("tasks")
            selection = await tasks.consume(raw_text, context) if tasks is not None and mode == "chat" else None
            if PAUSE_CONVERSATION.fullmatch(raw_text) and mode == "chat":
                self.conversation_paused = True
                result = SkillResult(True, "Розмова на паузі. Скажіть «продовжуй», коли будете готові.",
                                     {"command_type": "conversation_paused"})
            elif selection is not None:
                result = selection
            elif command_match and not local_command:
                result = SkillResult(
                    True,
                    "Після слова «Команда» назвіть локальну дію.",
                    {"command_type": "empty_command"},
                )
            elif decision.kind is DecisionKind.LOCAL_COMMAND:
                result = await self._local_command(local_raw, local_command, context)
            else:
                result, provider, finished = await self._conversation_turn(
                    raw_text, normalized, control, state, context, source, started,
                    proposal_lease, proposal_generation, session_id, proposal_quality)
                if finished:
                    return result
        except Exception as exc:
            logger.exception("Command failed")
            success = False
            result = SkillResult(True, f"Не вдалося виконати команду: {exc}")

        return self._finish_turn(result, provider, success, raw_text, local_raw, source, started, state)

    async def _early_reply(self, raw_text, gate, mode, source, confirm, input_turn):
        """Відповіді без виклику моделі: пам'ять, потім відповідь на коротке питання про медіа."""
        result = await self._memory_turn(raw_text, gate, mode, source, confirm, input_turn)
        if result is None:
            result = await self._local_offer_turn(raw_text, gate, mode, source, confirm, input_turn)
        return result

    async def _memory_turn(self, raw_text, gate, mode, source, confirm, input_turn):
        """Explicit personal-memory or knowledge-base phrases; None for every other turn."""
        if mode != 'chat' or 'memory' not in self.services.get('enabled_skills', set()):
            return None
        from skills.memory.knowledge import parse_knowledge_request
        from skills.memory.personal import parse_request
        memory_text = COMMAND_PREFIX.sub(r'\1', raw_text) if COMMAND_PREFIX.match(raw_text) else raw_text
        source_reply = self._knowledge_source_reply(memory_text)
        if source_reply is not None:
            return source_reply  # read-only answer from stored entries, no model
        # Knowledge phrases first: «Запам'ятай як довідку» must not become a personal fact.
        knowledge_request = (parse_knowledge_request(memory_text)
                             if self.services.get('knowledge') is not None else None)
        memory_request = None if knowledge_request else parse_request(memory_text)
        knowledge_request, memory_request = self._route_remember(knowledge_request, memory_request)
        if knowledge_request is None and memory_request is None:
            return None
        if not gate.explicit_local_request:
            return SkillResult(True, 'Повторіть запит пам’яті повністю або введіть його текстом.')
        context = CommandContext(self.settings, self.services, confirm, source, raw_text=memory_text,
                                 turn_id=input_turn.turn_id if input_turn else None)
        if knowledge_request is not None:
            return await self._knowledge_turn(knowledge_request, context)
        return await self._personal_memory_turn(memory_request, context)

    def _route_remember(self, knowledge_request, memory_request):
        """«Запам'ятай …» без уточнення: довідка без першої особи йде в базу знань, решта — в особисту пам'ять."""
        if (memory_request is None or memory_request[0] != 'remember'
                or self.services.get('knowledge') is None):
            return knowledge_request, memory_request
        from skills.memory.knowledge import reference_request, remember_destination
        if remember_destination(memory_request[1]) == 'knowledge':
            return reference_request(memory_request[1]), None
        return knowledge_request, memory_request

    async def _knowledge_turn(self, request, context):
        from skills.memory.knowledge import handle_knowledge_request
        try:
            return await handle_knowledge_request(request, context)
        except OSError:
            logger.exception('Knowledge storage operation failed')
            return SkillResult(True, 'Не вдалося завершити зміну бази знань. Перевірте сховище.')

    async def _personal_memory_turn(self, memory_request, context):
        from skills.memory.personal import handle_request
        try:
            result = await handle_request(memory_request, context, self.llm_manager)
        except OSError:
            logger.exception('Memory storage operation failed')
            return SkillResult(True, 'Не вдалося завершити зміну пам’яті. Перевірте сховище.')
        if result.data.get('memory_context_reset'):
            self.documents.clear()
            self._natural_pending = None
            self.dialogue_state.proposals.clear()
            self._last_question = ''
            self._cache_reply('')
            if self.services.get('web_answers') is not None:
                self.services['web_answers'].clear()
        return result

    def _knowledge_source_reply(self, text):
        """«Звідки ти це знаєш?» about local data used in the last reply; None otherwise."""
        if not KNOWLEDGE_SOURCE_QUESTION.fullmatch(text.strip()):
            return None
        parts = [part for part in (self._knowledge_source_part(), self._memory_source_part()) if part]
        if not parts:
            return None  # the model answers about web or its own knowledge
        return SkillResult(True, ' '.join(parts), {'command_type': 'knowledge_source'})

    def _knowledge_source_part(self):
        store = self.services.get('knowledge')
        ids = getattr(self, '_last_knowledge_ids', [])
        entries = store.get(ids) if store is not None and ids else []
        if not entries:
            return ''
        return 'З локальної бази знань: ' + '; '.join(
            f"«{entry['title']}» — {_knowledge_source_label(entry)}" for entry in entries) + '.'

    def _memory_source_part(self):
        """Personal facts given to the model that the last reply actually mentions.

        Live test 06.11.2026: a saved fact was called «загальновідома інформація».
        A fact counts only when it shares a keyword with the last reply.
        """
        ids = set(getattr(self, '_last_memory_ids', []))
        store = self.services.get('memory')
        if not ids or not callable(getattr(store, 'all', None)):
            return ''
        from services.storage.knowledge_store import knowledge_terms
        from skills.memory.personal import fact_text
        said = knowledge_terms(self._last_reply or '')
        facts = [item for item in store.all() if item.get('id') in ids and not item.get('sensitive')
                 and knowledge_terms(f"{item.get('key', '')} {item.get('value', '')}") & said]
        if not facts:
            return ''
        return "З вашої особистої пам'яті: " + '; '.join(
            f"«{fact_text(item['key'], item['value'])[:80]}» — збережено вами {_date_label(item.get('created_at', ''))}"
            for item in facts) + '.'

    def _memory_context(self, normalized):
        """Relevant personal facts for the model; their ids answer a later source question."""
        items = self.services["memory"].relevant(normalized) if normalized else []
        self._last_memory_ids = [item['id'] for item in items if isinstance(item, dict) and 'id' in item]
        return items

    def _knowledge_options(self, text):
        """Matching reference entries for conversation; never for an action request."""
        store = self.services.get('knowledge')
        self._last_knowledge_ids = []
        if store is None or 'memory' not in self.services.get('enabled_skills', set()) or direct_request(text, ''):
            return {}
        try:
            entries = store.search(text)
        except OSError:
            logger.exception('Knowledge search failed')
            return {}
        entries, withheld = _consent_split(entries, getattr(self.settings, 'knowledge_cloud_files', False) is True)
        self._last_knowledge_ids = [entry['id'] for entry in entries]
        # Source and date stay local: the model must not volunteer them.
        context = [{'id': entry['id'], 'title': entry['title'], 'text': entry['text']} for entry in entries]
        if withheld:
            # Only a count: no title, name or text of a file the user did not release to the cloud.
            context.append({'withheld_file_entries': withheld})
        if entries:
            logger.info('Knowledge context entries=%d ids=%s', len(entries), ','.join(self._last_knowledge_ids))
        return {'knowledge_context': context} if context else {}

    async def _gated_turn_recorded(self, raw_text, normalized, input_turn, gate, mode, source, confirm, state):
        """_gated_turn + пам'ять про виконану локальну дію (раніше цей шлях її не записував)."""
        result = await self._gated_turn(raw_text, normalized, input_turn, gate, mode, source, confirm)
        self._remember_local_action(result, "local" if result.data.get("natural_action") else None,
                                    raw_text, None, state)
        return result

    async def _gated_turn(self, raw_text, normalized, input_turn, gate, mode, source, confirm):
        """A turn below the pre-routing gate, by TrustLevel (roadmap phase 1, stage 2).

        UNSCORED_CLEAN Groq voice becomes a restricted candidate turn; DAMAGED or not
        eligible speech gets a tool-free reply only. STT continuation is context, never
        authority for a tool or a pending selection.
        """
        selected = (self._unscored_pause_control(raw_text, normalized, gate, mode)
                    or await self._offer_selection(raw_text, normalized, input_turn, gate, mode, source, confirm))
        if selected is not None:
            return selected
        prior = self._natural_pending
        self._natural_pending = None
        previous_reply = self._last_reply or None
        if self.conversation_paused:
            return SkillResult(True, "", {"command_type": "conversation_paused"})
        lexical_fragment = gate.lexical_fragment and not COMMAND_PREFIX.match(raw_text)
        if gate.incomplete and not lexical_fragment:
            return SkillResult(True, "Схоже, фраза обірвалася. Повторіть її повністю, будь ласка.",
                               {"command_type": "fragment_clarify"})
        notice = ("Для цієї голосової репліки немає оцінки впевненості. Дію не виконано; введіть прохання текстом."
                  if gate.unscored and not lexical_fragment else
                  "Почув фразу частинами. Повторіть повне прохання про дію; нічого не виконано.")
        candidate = gate.groq_candidate(getattr(self.settings, 'natural_actions_enabled', False))
        if mode != "chat" or (COMMAND_PREFIX.match(raw_text) and not candidate):
            return SkillResult(True, notice, {"command_type": "fragment_clarify"})
        if not candidate:
            return await self._reply_only_turn(raw_text, normalized, source, notice)
        return await self._unscored_turn(raw_text, normalized, input_turn, source, confirm, prior, previous_reply,
                                         notice)

    def _unscored_pause_control(self, raw_text, normalized, gate, mode):
        """«Пауза» / «продовжуй» by a clean Groq reply, as on the scored path (07.11.2026).

        Before, a Groq «пауза» went to the model, and a pause set by text could not be
        lifted by Groq voice at all: every gated turn returned the silent paused result.
        Same bar as an offer selection; damaged speech neither pauses nor resumes.
        """
        if mode != "chat" or not gate.may_select_offer:
            return None
        if PAUSE_CONVERSATION.fullmatch(raw_text):
            self.conversation_paused = True
            self._natural_pending = None
            return SkillResult(True, "Розмова на паузі. Скажіть «продовжуй», коли будете готові.",
                               {"command_type": "conversation_paused"})
        if self.conversation_paused and DIALOGUE_CONTROLS.get(normalized.rstrip('.!?')) == "continue":
            self.conversation_paused = False
            return SkillResult(True, "Знову слухаю. Щоб повторити відповідь, скажіть «повтори останнє».",
                               {"command_type": "conversation_resume"})
        return None

    async def _offer_selection(self, raw_text, normalized, input_turn, gate, mode, source, confirm):
        """A clean unscored Groq reply may pick from Raven's own pending offer (06.11.2026).

        Same bar as a Groq confirmation reply: reliable, not truncated or cut off. Only the
        offered entries, once, within their TTL; file stamps and risky types are still checked.
        """
        tasks = self.services.get("tasks")
        if tasks is None or mode != "chat" or not gate.may_select_offer or not tasks.is_selection_reply(raw_text):
            return None
        context = CommandContext(self.settings, self.services, confirm, source, raw_text=raw_text,
                                 normalized_text=normalized,
                                 turn_id=input_turn.turn_id if input_turn is not None else None)
        return await tasks.consume(raw_text, context)

    async def _reply_only_turn(self, raw_text, normalized, source, notice):
        """DAMAGED or not eligible speech: one whole, screened reply; never a tool or a proposal."""
        web = self.services.get("web_answers")
        turn = await self._model_turn(raw_text, normalized, source,
                                      web.dialogue_context() if web is not None else None)
        if turn is None:
            return SkillResult(True, "", {"command_type": "chat_interrupted"})
        return await self._unscored_reply(turn, [], notice)

    async def _unscored_turn(self, raw_text, normalized, input_turn, source, confirm, prior, previous_reply, notice):
        """UNSCORED_CLEAN Groq voice: streamed reply; ACTION / LOOKUP only as a policy candidate."""
        command = COMMAND_PREFIX.match(raw_text)
        candidate_text = command.group(1).strip() if command else raw_text
        scoped_name = self._unscored_app_name(candidate_text, prior)
        # Only fill the missing app name of a recent explicit open request.
        # A conversational 'yes' is not permission and cannot fill this slot.
        model_text = prior['request'] + '\nНазва програми: ' + scoped_name if scoped_name else candidate_text
        web = self.services.get("web_answers")
        streamed_parts = []

        async def speak_preview(phrase):
            await self._say_screened(phrase, streamed_parts)  # same screen as the scored path (phase 1)
            self._cache_reply(' '.join(streamed_parts))

        async def exact_app():
            intent = await self._resolve_exact_app(candidate_text)
            if intent is None:
                return None
            from core.natural_turn import NaturalTurn
            logger.info('Groq proposal route=local_exact; confirmation_required=true')
            return NaturalTurn('action', intent=intent)

        turn = await self._model_turn(model_text, normalized, source,
                                      web.dialogue_context() if web is not None else None,
                                      on_phrase=speak_preview, prelude=exact_app)
        if turn is None:
            return SkillResult(True, "", {"command_type": "chat_interrupted"})
        if turn.kind in {'action', 'lookup'}:
            context = CommandContext(self.settings, self.services, confirm, source, raw_text=candidate_text,
                                     normalized_text=self._normalize(candidate_text), turn_id=input_turn.turn_id)
            # A conversational lead-in must not hide the direct request (J131).
            request = prior['request'] if scoped_name else final_request(voice_request(candidate_text))
            permission = unscored_candidate_permission(
                turn, request, candidate_text, prior if scoped_name else None, bool(scoped_name),
                previous_reply=previous_reply, turn_id=context.turn_id, allowed_tools=UNSCORED_VOICE_TOOLS)
            return await self._run_permission(permission, context)
        self._remember_unscored_question(turn, candidate_text)
        return await self._unscored_reply(turn, streamed_parts, notice)

    @staticmethod
    def _unscored_app_name(candidate_text, prior):
        """The app name that fills a recent Groq open-app clarification; None otherwise."""
        if not (prior and prior.get('groq_scoped') and time.monotonic() < prior['expires']
                and not direct_request(candidate_text, '')):
            return None
        return application_name_reply(candidate_text)

    def _remember_unscored_question(self, turn, candidate_text):
        """Keep only an open-app name slot for the next Groq turn (other tools need a full request)."""
        missing_app_name = bool(re.search(r'\b(?:відкрити|відкрий|запустити|запусти)\s+(?:мені\s+)?програму[.!?\s]*$',
                                          candidate_text, re.I))
        if (request_scope(candidate_text) == 'open_app'
                and (turn.kind == 'clarify' or (turn.kind == 'chat' and missing_app_name))):
            self._natural_pending = {'tool': 'open_app', 'request': candidate_text,
                                     'expires': time.monotonic() + 120, 'groq_scoped': True}

    async def _unscored_reply(self, turn, streamed_parts, notice):
        """Result of a turn below the gate that runs no tool (both trust levels)."""
        if turn.kind == 'unavailable':
            if streamed_parts:
                await self._say_screened(turn.response, streamed_parts)
                self._cache_reply(' '.join(streamed_parts))
                return SkillResult(True, ' '.join(streamed_parts),
                                   {'command_type': 'llm_unavailable', 'response_spoken': True})
            return SkillResult(True, turn.response, {'command_type': 'llm_unavailable'})
        if turn.kind in {'proposal', 'followup'}:
            return SkillResult(True, 'Уточніть повне прохання, якщо хочете виконати дію. Нічого не виконано.',
                               {'command_type': 'intent_clarification'})
        answer = self._screened_answer(turn, streamed_parts) if turn.kind in {"chat", "clarify"} else notice
        return SkillResult(True, answer,
                           {"command_type": "fragment_chat" if turn.kind == "chat" else "fragment_clarify",
                            "response_spoken": bool(streamed_parts)})

    async def _say_screened(self, phrase, spoken):
        """Say one screened streamed piece; a protocol-only piece is skipped, not replaced."""
        phrase = screen_part(phrase)
        if phrase:
            await self.speaker.say(phrase)
            spoken.append(phrase)

    async def _model_turn(self, model_text, normalized, source, web_context, *, on_phrase=None, prelude=None,
                          **options):
        """One cancellable `converse` request shared by both turn paths (roadmap phase 1, step 2).

        on_phrase receives streamed text (None: the reply is checked whole); a `prelude`
        local turn (exact app) skips the model. The filler covers model silence on both
        paths. None means the conversation was interrupted; local operations are not.
        """
        filler = self._filler(source)

        async def on_chunk(chunk):
            filler.heard()
            await on_phrase(chunk)

        async def request():
            turn = await prelude() if prelude is not None else None
            if turn is not None:
                return turn
            return await self.llm_manager.converse(
                model_text, self._memory_context(normalized),
                enabled_skills=self.services.get("enabled_skills", set()), web_context=web_context,
                **self._document_options(model_text), **self._knowledge_options(model_text),
                **({'on_chunk': on_chunk} if on_phrase is not None else {}), **options)

        task = asyncio.create_task(request())
        self._chat_task = task
        try:
            return await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return None
        finally:
            filler.stop()
            self._chat_task = None  # Local operations must not be cancelled by conversation interruption.

    async def _local_command(self, local_raw, local_command, context):
        """«Команда, …» in chat mode: one local action, never compound."""
        if (WORKPLACE.fullmatch(local_raw) or CONFIGURE_WORKPLACE.fullmatch(local_raw) or WORK_MODE.fullmatch(local_raw)
                or TASK_STATUS.fullmatch(local_raw) or TASK_RETRY.fullmatch(local_raw)):
            result = await self._route_local(local_command, context, {"workplace"}, raw_command=local_raw)
        elif MULTI_ACTION.search(local_raw):
            result = SkillResult(True, "Поки виконую одну дію за команду. Розділіть завдання на окремі команди.",
                                 {"command_type": "compound_command"})
        elif local_command == "скасувати":
            result = SkillResult(True, "Команду скасовано.")
        elif local_command == "замовкни":
            await self.speaker.stop()
            result = SkillResult(True, "")
        else:
            result = await self._route_local(
                local_command,
                context,
                raw_command=local_raw,
                interpret=True,
            )
        return result

    async def _conversation_turn(self, raw_text, normalized, control, state, context, source, started,
                                 proposal_lease, proposal_generation, session_id, proposal_quality):
        """Chat-mode turn without «Команда»: controls, natural turn or LLM chat.

        Returns (result, provider, finished). finished=True keeps the former early
        return that skips post-processing and metrics for an interrupted chat.
        """
        provider = "local"
        web_answers = self.services.get("web_answers")
        web_context = web_answers.dialogue_context() if web_answers is not None else None
        if STOP_SPEECH.fullmatch(raw_text):
            await self.speaker.stop()
            return SkillResult(True, "", {"command_type": "speech_stopped"}), provider, False
        result = self._conversation_control_reply(control)
        if result is None:
            result = self._conversation_context_reply(raw_text, normalized, state, web_answers, web_context)
        if result is not None:
            return result, provider, False
        if (control is None and getattr(self.settings, "natural_actions_enabled", False)
                and callable(getattr(self.llm_manager, "converse", None))):
            result = await self._natural_turn(raw_text, normalized, context, web_context,
                proposal_lease=proposal_lease, proposal_generation=proposal_generation,
                session_id=session_id, proposal_quality=proposal_quality)
            provider = "local" if result.data.get("natural_action") else self.llm_manager.active_name
            return result, provider, False
        return await self._chat_turn(raw_text, normalized, control, source, started)

    def _conversation_control_reply(self, control):
        """Local replies to dialogue controls (repeat/continue/rephrase) and pause."""
        if control == "repeat":
            self.conversation_paused = False
            repeated = (("Повторю збережену частину довгої відповіді. " if self._reply_truncated else "") + self._last_reply)
            return SkillResult(True, repeated or "Ще немає розмовної відповіді, яку можна повторити.",
                               {"command_type": "conversation_repeat"})
        if control == "continue" and self.conversation_paused and not self._reply_interrupted:
            self.conversation_paused = False
            return SkillResult(True, "Знову слухаю. Щоб повторити відповідь, скажіть «повтори останнє».",
                               {"command_type": "conversation_resume"})
        if control and (not self._last_question or (control != 'continue' and not self._last_reply)):
            self.conversation_paused = False
            return SkillResult(True, "Слухаю. Про що поговоримо?" if control == "continue"
                               else "Спочатку поставте питання — ще немає відповіді для переформулювання.",
                               {"command_type": "conversation_resume"})
        if self.conversation_paused and control is None:
            return SkillResult(True, "", {"command_type": "conversation_paused"})
        return None

    @staticmethod
    def _conversation_context_reply(raw_text, normalized, state, web_answers, web_context):
        """Local replies about the previous web answer or the last local open."""
        if WEB_CORRECTION.fullmatch(raw_text) and web_context and web_context.get("status") != "expired":
            return web_answers.request_correction()
        if LAST_OPEN_QUESTION.match(normalized):
            last_open = state.get("last_open_action")
            return SkillResult(
                True,
                (
                    f"Останній результат локального відкриття: "
                    f"{last_open['response']}"
                    if last_open
                    else "У цій сесії я ще не відкривав програм або файлів."
                ),
                {"command_type": "last_open_action"},
            )
        return None

    async def _chat_turn(self, raw_text, normalized, control, source, started):
        """Tool-free LLM chat with streamed speech; returns (result, provider, finished)."""
        self.conversation_paused = False
        control_context = None
        if control:
            control_context = {"question": self._last_question, "answer": self._last_reply,
                               "interrupted": self._reply_interrupted, "truncated": self._reply_truncated}
        else:
            self._last_question = raw_text[:2000]
            self._cache_reply("")
        self._reply_interrupted = True
        provider = self.llm_manager.active_name
        buffer = SpeechBuffer()
        spoken_parts: list[str] = []
        saw_tokens = False

        async def emit(parts):
            for part in parts:
                part = screen_part(part, CHAT_MODE_NOTICE)
                if not part:
                    continue
                if not spoken_parts:
                    self.services.get("performance", DISABLED_PERFORMANCE).record(
                        "response.first_phrase_to_tts_queue",
                        (time.perf_counter() - started) * 1000,
                    )
                    self.metrics.record(
                        "first_speech_queued",
                        duration_ms=round((time.perf_counter() - started) * 1000, 2),
                    )
                await self.speaker.say(part)
                spoken_parts.append(part)
                self._cache_reply(" ".join(spoken_parts))

        filler = self._filler(source)

        async def on_chunk(text):
            nonlocal saw_tokens
            saw_tokens = True
            filler.heard()
            await emit(buffer.feed(text))

        system_context, web_options = self._chat_options(control, control_context, source)
        chat_task = asyncio.create_task(self.llm_manager.chat(
            raw_text,
            self._memory_context('' if control else normalized),
            system_context,
            on_chunk=on_chunk,
            **web_options,
            **self._document_options(raw_text),
            **self._knowledge_options(raw_text),
        ))
        self._chat_task = chat_task
        try:
            answer = await chat_task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return SkillResult(True, "", {"command_type": "chat_interrupted"}), provider, True
        finally:
            filler.stop()
            self._chat_task = None
        if saw_tokens:
            await emit(buffer.feed("", final=True))
            answer = " ".join(spoken_parts)
            self.llm_manager.rewrite_last_answer(answer)
        else:
            answer = self._screen_unstreamed_chat_answer(answer)
        result = SkillResult(
            True,
            answer,
            {"command_type": "chat", "response_spoken": bool(spoken_parts)},
        )
        self._cache_reply(answer)
        self._reply_interrupted = False
        return result, provider, False

    def _screen_unstreamed_chat_answer(self, answer):
        """A non-streamed chat answer must not claim a local action or start with a protocol line."""
        screened = screen(answer, CHAT_MODE_NOTICE)
        if screened != answer.strip("*#` "):
            answer = screened
            rewrite = getattr(
                self.llm_manager,
                "rewrite_last_answer",
                None,
            )
            if rewrite:
                rewrite(answer)
        return answer

    def _chat_options(self, control, control_context, source):
        """System prompt and web/dialogue-control options for one chat request."""
        web_answers = self.services.get("web_answers")
        web_options = ({"web_context": web_answers.dialogue_context()}
                       if web_answers is not None else {})
        if control_context is not None:
            web_options = {"dialogue_control": control_context}
        system_context = CHAT_MODE_PROMPT + ("\n" + VOICE_INPUT_PROMPT if source == "voice" else "")
        system_context += "\n" + chat_catalog(self.services.get("enabled_skills", set()))
        if control in CONTROL_PROMPTS:
            system_context += "\n" + CONTROL_PROMPTS[control]
        return system_context, web_options

    def _watch_confirm(self, confirm):
        """Той самий запит підтвердження; лише запам'ятовує для журналу дій, чи його ставили й що відповіли."""
        self._turn_confirm = None

        async def watched(*args, **kwargs):
            answer = await confirm(*args, **kwargs)
            self._turn_confirm = bool(answer)
            return answer
        return watched

    @property
    def action_journal(self):
        """Журнал дій сесії для інтерфейсу: лише в пам'яті, без запису на диск."""
        if not hasattr(self, "_action_journal"):
            self._action_journal = []
        return self._action_journal

    def _journal(self, command, result, command_type):
        data = result.data
        if "cancel" in command_type or self._turn_confirm is False:
            status = "cancelled"
        elif data.get("verified"):
            status = "verified"
        elif data.get("success") is False or data.get("accepted") is False:
            status = "failed"
        else:
            status = "submitted"
        journal = self.action_journal
        journal.append({"time": time.strftime("%H:%M"), "command": redact_user_text(str(command))[:120],
                        "result": redact_user_text(str(result.response))[:200], "status": status,
                        "confirmation": {None: "none", True: "accepted", False: "declined"}[self._turn_confirm]})
        del journal[:-self.JOURNAL_LIMIT]

    def _remember_local_action(self, result, provider, raw_text, local_raw, state):
        """Фактичний результат локальної дії — у стан і в історію моделі (щоб вона не заперечувала виконане)."""
        command_type = result.data.get("command_type", "unknown")
        if (
            provider == "local"
            and (command_type in LOCAL_ACTION_TYPES or result.data.get("natural_action"))
            and result.response
        ):
            action = {
                "command": local_raw or raw_text,
                "response": result.response,
                "command_type": command_type,
            }
            state["last_local_action"] = action
            if command_type in OPEN_ACTION_TYPES and result.data.get("accepted", True):
                state["last_open_action"] = action
            record = getattr(self.llm_manager, "record_local_action", None)
            if record:
                record(action["command"], action["response"])
            self._journal(action["command"], result, command_type)

    def _finish_turn(self, result, provider, success, raw_text, local_raw, source, started, state):
        """Shared post-processing: context resets, last local action, metrics."""
        command_type = result.data.get("command_type", "unknown")
        if provider == "local" or result.data.get("natural_action"):
            logger.info("Local result type=%s status=%s accepted=%s verified=%s", command_type,
                        result.data.get("status", "unspecified"), result.data.get("accepted"), result.data.get("verified"))
        if command_type == "conversation_new":
            self.documents.clear()
            self._natural_pending = None
            if self.services.get("tasks") is not None:
                self.services["tasks"].clear()
            workplace = self.services.get("workplace")
            if workplace is not None:
                workplace.clear_context()
            self._last_question = ""
            self._cache_reply("")
            self._reply_interrupted = False
            self.conversation_paused = False
        elif command_type == "chat_mode_enable":
            self.conversation_paused = False
        self._remember_local_action(result, provider, raw_text, local_raw, state)

        self.metrics.record(
            "command_completed",
            command_type=command_type,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            provider=provider,
            success=success and result.data.get("success", result.data.get("accepted", True)),
            source=source,
        )
        return result

    @property
    def dialogue_state(self):
        # Lazy creation retains direct object.__new__ diagnostic fixtures.
        if not hasattr(self, '_dialogue_state'):
            self._dialogue_state = DialogueState(self.services)
        return self._dialogue_state

    @property
    def _natural_pending(self):
        return self.dialogue_state.pending

    @_natural_pending.setter
    def _natural_pending(self, pending):
        self.dialogue_state.pending = pending

    def stt_scoped_reply(self, text):
        """Compatibility for probes; audio never calls the processor."""
        return self.dialogue_state.scoped_reply(text)

    async def _natural_turn(self, text, normalized, context, web_context, *, proposal_lease=None,
                            proposal_generation=None, session_id=None, proposal_quality=True):
        pending = self._natural_pending
        self._natural_pending = None  # Consume once; later chat must not replay an old request.
        full_request = voice_request(text) if context.source == "voice" else text
        # Gates see the direct request after a conversational lead-in; the model sees all.
        request = final_request(full_request)
        pending, scoped = self._scope_pending(pending, text, request)
        if self._needs_proposal_clarification(text, scoped, proposal_lease):
            return SkillResult(True, 'Уточніть, будь ласка, що саме потрібно зробити.',
                               {'command_type': 'intent_clarification', 'success': False})
        result = await self._natural_window(text, request, pending, scoped, context)
        if result is not None:
            return result
        model_text = self._natural_model_text(text, full_request, pending, scoped)
        result = await self._natural_local_shortcut(request, scoped, context)
        if result is not None:
            return result
        buffer = SpeechBuffer()
        spoken = []
        assistant_offer = self._assistant_offer(proposal_lease)
        self._last_question = text[:2000]
        self._cache_reply("")
        self._reply_interrupted = True

        async def emit(parts):
            for part in parts:
                part = self._screen_natural_part(part)
                if not part:
                    continue
                await self.speaker.say(part)
                spoken.append(part)
                self._cache_reply(" ".join(spoken))

        async def stream(chunk):
            # Explicit CHAT supplies screened sentences; other formats wait for validation.
            await emit(buffer.feed(chunk, final=True))

        turn = await self._model_turn(model_text, normalized, context.source, web_context, on_phrase=stream,
                                      **self._proposal_options(proposal_lease))
        if turn is None:
            return SkillResult(True, "", {"command_type": "chat_interrupted"})
        if turn.kind in {'proposal', 'followup'}:
            return await self._natural_proposal(turn, text, context, scoped, proposal_lease,
                                                proposal_generation, session_id, proposal_quality)
        return await self._natural_decision(turn, text, request, model_text, pending, scoped, context,
                                            emit, buffer, spoken, assistant_offer)

    async def _natural_decision(self, turn, text, request, model_text, pending, scoped, context,
                                emit, buffer, spoken, assistant_offer=None):
        """ACTION goes through policy; CHAT/CLARIFY only speak and may keep a scoped question."""
        turn = DialogueDecision.from_natural(turn, context.turn_id)
        logger.info("Natural decision kind=%s tool=%s scoped=%s", turn.kind.value,
                    turn.intent.tool if turn.intent is not None else None, scoped)
        if turn.kind == "action":
            return await self._natural_action(turn, request, text, pending, scoped, context, assistant_offer)
        if turn.kind == "lookup":
            self._reply_interrupted = False
            return await self._run_permission(knowledge_gap_permission(turn, text), context)
        if turn.kind == 'unavailable' and spoken:
            # Preserve partial speech, surface failure, and never rewrite older history.
            await emit([turn.response])
            answer = " ".join(spoken)
            self._cache_reply(answer)
            self._reply_interrupted = True
            return SkillResult(True, answer, {"command_type": "chat", "response_spoken": True})
        await emit(buffer.feed("", final=True))
        answer = self._natural_answer(turn, spoken)
        self._remember_natural_question(turn, answer, request, model_text, pending, scoped)
        return SkillResult(True, answer, {"command_type": "chat", "response_spoken": bool(spoken)})

    @staticmethod
    def _scope_pending(pending, text, request):
        """(pending, scoped): a short live reply continues the pending tool request."""
        scoped = bool(pending and time.monotonic() < pending["expires"]
                      and pending.get("tool") and short_clarification(text)
                      and not direct_request(request, ""))
        if pending and not scoped and pending.get("tool"):
            pending = None
        return pending, scoped

    @staticmethod
    def _screen_natural_part(part):
        return screen_part(part)

    def _needs_proposal_clarification(self, text, scoped, proposal_lease):
        return not scoped and not self.dialogue_state.proposals.current(proposal_lease) and needs_proposal(text)

    def _proposal_options(self, proposal_lease):
        if self.dialogue_state.proposals.current(proposal_lease):
            return {'proposal_context': proposal_lease.proposal.model_context()}
        return {}

    async def _natural_proposal(self, turn, text, context, scoped, proposal_lease,
                                proposal_generation, session_id, proposal_quality):
        if asyncio.current_task().cancelling():
            self.dialogue_state.proposals.clear()
            raise asyncio.CancelledError
        self._reply_interrupted = False
        if not proposal_quality or scoped:
            return SkillResult(True, 'Повторіть повне прохання або уточніть поточний запит; нічого не виконано.',
                               {'command_type': 'intent_clarification', 'success': False})
        return await self._resolve_proposal(turn, text, context, proposal_lease,
                                            proposal_generation, session_id)

    async def _natural_window(self, text, request, pending, scoped, context):
        """Window control from a direct request or a scoped name reply; None if not a window turn."""
        window = window_request(request) if direct_request(request, "window_control") else None
        # Only a pending local window request carries window_action; a model clarification
        # for «закрий / перейди» (07.11.2026) continues through the model instead.
        if scoped and pending["tool"] == "window_control" and "window_action" in pending:
            name = application_name_reply(text)
            if name is None:
                self._natural_pending = pending
                return SkillResult(True, "Назвіть програму або заголовок вікна. Самого «так» недостатньо.",
                                   {"command_type": "intent_clarification", "success": False})
            window = (pending["window_action"], name)
        if window is None:
            return None
        if "windows" not in self.services.get("enabled_skills", set()):
            return SkillResult(True, "Керування вікнами недоступне в цій сесії.",
                               {"command_type": "window_unavailable", "success": False})
        action, name = window
        if not name:
            self._natural_pending = {"expires": time.monotonic() + 120, "tool": "window_control",
                                     "window_action": action, "request": request}
            return SkillResult(True, "Назвіть програму або заголовок вікна.",
                               {"command_type": "intent_clarification", "success": False})
        result = await execute_intent(CommandIntent("window_control", {"name": name, "action": action}), context)
        result.data["natural_action"] = True
        return result

    @staticmethod
    def _natural_model_text(text, request, pending, scoped):
        """Model prompt; a scoped reply continues the pending request instead of starting anew."""
        if not scoped:
            return request
        return (pending["request"] + "\nУточнення користувача: " + text
                + "\nПопереднє уточнювальне питання: " + pending.get("question", "")
                + "\nЦе продовження одного запиту. Запропонуй тільки " + pending["tool"]
                + "; не вигадуй відсутніх параметрів. Дозвіл на виконання запитає локальна система.")

    async def _natural_local_shortcut(self, request, scoped, context):
        """Exact workplace/app requests that need no model; None when the model must decide."""
        # Exact saved-workplace requests need no model permission dialogue.
        local_request = re.sub(r"^(?:рейвен|рейвене|raven)[, ]+", "", request.strip(), flags=re.I)
        if (WORK_MODE.fullmatch(local_request) or local_request.lower().rstrip('.!?') in
                {"підготуй робоче місце", "підготуй мене до роботи", "включи режим робота"}):
            result = await execute_intent(CommandIntent("prepare_workplace", {}), context)
            result.data["natural_action"] = True
            return result
        # Нотатки й нагадування: явна друкована команда йде до власних навичок (без моделі),
        # як і з префіксом «Команда». Голос сюди не потрапляє: пошкоджене STT нічого не записує.
        if (context.source != "voice" and not scoped and NOTE_OR_REMINDER.match(local_request)
                and not MULTI_ACTION.search(local_request)):
            allowed = {"notes", "reminders"} & set(self.services.get("enabled_skills", set()))
            if allowed:
                result = await self._route_local(local_request.lower(), context, allowed, raw_command=local_request)
                if result.handled:
                    result.data["natural_action"] = True
                    return result
        # A complete, literal installed-app request does not need model inference.
        # No speculative launch: the SAME validator, approval and result checks run.
        intent = await self._resolve_exact_app(request) if not scoped else None
        if intent is not None:
            logger.info("Natural decision kind=action tool=open_app route=local_exact")
            result = await asyncio.wait_for(execute_intent(intent, context), timeout=120)
            result.data["natural_action"] = True
            result.data["intent_route"] = "local_exact"
            return result
        return None

    def _assistant_offer(self, proposal_lease):
        """Raven's previous reply, which may have offered a next action in plain CHAT.

        A live structured proposal is resolved through FOLLOWUP instead.
        """
        if self.dialogue_state.proposals.current(proposal_lease):
            return None
        return self._last_reply or None

    async def _natural_action(self, turn, request, text, pending, scoped, context, assistant_offer=None):
        self._reply_interrupted = False
        permission = natural_action_permission(turn, request, text, pending, scoped,
                                               assistant_offer=assistant_offer)
        permission = knowledge_gap_fallback(permission, turn, request, text, scoped)
        result = await self._run_permission(permission, context)
        self._reply_interrupted = False
        return result

    def _offer_action(self, permission):
        """Розмовне прохання без певного збігу з фільтром: коротке питання, виконання лише після «так».

        Пропозиція локальна, на один наступний хід і лише для інструментів зі списку OFFER_ON_DOUBT;
        вона нічого не виконує, а «так» проходить ті самі перевірки довіри, що й вибір із пропозиції.
        """
        self._local_offer = (permission.intent, time.monotonic() + LOCAL_OFFER_TTL)
        question = proposal_question(permission.intent)
        self._cache_reply(question)
        return SkillResult(True, question, {'command_type': 'action_offer', 'success': False})

    async def _local_offer_turn(self, raw_text, gate, mode, source, confirm, input_turn):
        """Відповідь на коротке питання з _offer_action: лише наступний хід, лише чиста мова."""
        offer, self._local_offer = self._local_offer, None
        if (offer is None or mode != 'chat' or time.monotonic() >= offer[1]
                or not (gate.caller_allows and gate.reliable and (gate.allow_actions or gate.may_select_offer))):
            return None
        intent = offer[0]
        if acceptance_matches(raw_text, intent.tool):
            context = CommandContext(self.settings, self.services, confirm, source, raw_text=raw_text,
                                     normalized_text=raw_text,
                                     turn_id=input_turn.turn_id if input_turn is not None else None)
            result = await asyncio.wait_for(execute_intent(intent, context), timeout=120)
            result.data['natural_action'] = True
            result.data['intent_route'] = 'local_offer'
            return result
        if _OFFER_REFUSAL.fullmatch(raw_text.strip().casefold().rstrip('.!')):
            return SkillResult(True, 'Добре, не виконую.', {'command_type': 'offer_rejected'})
        return None

    async def _run_permission(self, permission, context):
        """Shared ALLOW/refusal handling; the executor validates and confirms state changes."""
        if permission.route == 'offer':
            return self._offer_action(permission)
        if permission.outcome is not PolicyOutcome.ALLOW:
            return SkillResult(True, permission.response,
                               {"command_type": "intent_clarification", "success": False})
        if permission.intent.tool == "web_search":
            # A web search runs without a «так»: say the exact query first. After a
            # knowledge gap the notice is kept in history, so the model knows it searched.
            notice = f"Шукаю в інтернеті «{permission.intent.arguments['query']}»."
            await self.speaker.say(notice)
            if permission.route == "knowledge_gap":
                self._remember_notice(context.raw_text, notice)
        result = await asyncio.wait_for(execute_intent(permission.intent, context), timeout=120)
        result.data["natural_action"] = True
        if permission.route != "direct":
            result.data["intent_route"] = permission.route
        return result

    def _remember_notice(self, user_text, notice):
        """Record a locally spoken notice as Raven's reply in session state and history."""
        self._cache_reply(notice)
        record = getattr(self.llm_manager, "record_local_action", None)
        if callable(record):
            record(user_text, notice)

    def _screened_answer(self, turn, spoken):
        """Final CHAT/CLARIFY text on both turn paths: spoken parts win, claims are replaced,
        and the stored history keeps what Raven actually said, not the model's claim."""
        answer = " ".join(spoken) if spoken else screen(turn.response)
        if _claims_local_change(answer):
            answer = NATURAL_NOTICE
        rewrite = getattr(self.llm_manager, "rewrite_last_answer", None)
        if answer != turn.response and callable(rewrite):
            rewrite(answer)
        return answer

    def _natural_answer(self, turn, spoken):
        answer = self._screened_answer(turn, spoken)
        self._cache_reply(answer)
        self._reply_interrupted = False
        return answer

    def _remember_natural_question(self, turn, answer, request, model_text, pending, scoped):
        """Keep a scoped clarification so a short follow-up can complete the same request."""
        scope = pending["tool"] if scoped else request_scope(request)
        generic = re.search(r"чим (?:ще )?(?:можу допомогти|займемося)", answer, re.I)
        if scope and (turn.kind == "clarify" or (turn.kind == "chat" and "?" in answer and not generic)):
            self._natural_pending = {"expires": time.monotonic() + 120, "tool": scope,
                                     "request": model_text[:1600] if scoped else request,
                                     "question": answer[:500]}

    async def _resolve_proposal(self, turn, text, context, lease, generation, session_id):
        proposals = self.dialogue_state.proposals
        unclear = SkillResult(True, 'Уточніть, будь ласка, яку саме дію ви хочете виконати; нічого не виконано.',
                              {'command_type': 'intent_clarification', 'success': False})
        if turn.kind == 'proposal':
            proposal = proposals.offer(turn.intent, context.turn_id, session_id,
                                       self.services.get('enabled_skills', set()), generation)
            if proposal is None:
                return unclear
            question = proposal_question(proposal.intent)
            self._cache_reply(question)
            return SkillResult(True, question, {'command_type': 'action_proposal'})
        reply = turn.proposal_reply
        if not (reply and proposals.current(lease) and reply.proposal_id == lease.proposal.proposal_id):
            logger.info('Contextual reply rejected: stale_or_missing_proposal')
            return unclear
        logger.info('Contextual reply resolution=%s origin_turn=%s turn_id=%s',
                    reply.kind.value, lease.proposal.origin_turn_id, context.turn_id)
        if reply.kind is ReplyKind.REJECT:
            proposals.consume(lease)
            return SkillResult(True, 'Добре, запропоновану дію не виконую.', {'command_type': 'proposal_rejected'})
        if reply.kind is ReplyKind.MODIFY:
            original = proposals.consume(lease)
            if original is None:
                return unclear
            proposal = proposals.offer(CommandIntent(original.tool, dict(reply.arguments)), context.turn_id,
                                       session_id, self.services.get('enabled_skills', set()), proposals.generation)
            if proposal is None:
                return unclear
            question = proposal_question(proposal.intent)
            self._cache_reply(question)
            return SkillResult(True, question, {'command_type': 'action_proposal_modified'})
        if reply.kind is not ReplyKind.ACCEPT:
            proposals.consume(lease)
            return unclear
        proposal = lease.proposal
        candidate = DialogueDecision(DecisionKind.ACTION_CANDIDATE, intent=proposal.intent,
            turn_id=context.turn_id, origin='contextual_followup', proposal_id=proposal.proposal_id)
        permission = natural_action_permission(candidate, text, text, None, False,
                                                contextual_proposal=proposal)
        if permission.outcome is not PolicyOutcome.ALLOW or proposals.consume(lease) is None:
            return unclear
        # Same executor, validation, approval and verification as explicit actions.
        result = await asyncio.wait_for(execute_intent(permission.intent, context), timeout=120)
        result.data['natural_action'] = True
        result.data['intent_route'] = 'contextual_followup'
        return result

    async def _resolve_exact_app(self, request: str) -> CommandIntent | None:
        with self.services.get('performance', DISABLED_PERFORMANCE).span('command.local_app_lookup'):
            return await resolve_exact_app(
                request, getattr(self.services.get('apps'), 'has_exact_name', None),
                apps_enabled='apps' in self.services.get('enabled_skills', set()))

    async def _route_local(
        self,
        command: str,
        context: CommandContext,
        allowed_skills: set[str] | None = None,
        raw_command: str | None = None,
        *,
        interpret: bool = False,
    ) -> SkillResult:
        command = re.sub(r"[?.!,;:]+$", "", command).strip()
        context.raw_text = (raw_command if raw_command is not None else command).strip()
        context.normalized_text = command
        result = await self.router.route(command, context, allowed_skills)
        if result.handled:
            return result
        if interpret and can_interpret(context.raw_text):
            candidates = local_intent_candidates(context.raw_text, context.services.get("enabled_skills", set()))
            if len(candidates) == 1:
                return await execute_intent(CommandIntent(candidates[0], {}), context)
            if len(candidates) > 1:
                return SkillResult(True, "Є кілька можливих дій. Уточніть, що саме потрібно зробити; нічого не виконано.",
                                   {"command_type": "intent_clarification", "success": False})
        if (interpret and getattr(self.settings, "command_interpretation_enabled", False)
                and can_interpret(context.raw_text)):
            try:
                intent = await self.llm_manager.interpret_command(context.raw_text)
            except InterpretationUnavailable as exc:
                return SkillResult(True, str(exc), {"command_type": "interpretation_unavailable", "success": False})
            if intent is not None:
                intent = original_search_intent(context.raw_text, intent)
                if not preserves_search_intent(context.raw_text, intent):
                    return SkillResult(True, "Не можу надійно зберегти зміст пошукового запиту. "
                                       "Скажіть: Команда, знайди в інтернеті, і точний запит.",
                                       {"command_type": "interpretation_invalid", "success": False})
                try:
                    return await asyncio.wait_for(execute_intent(intent, context), timeout=120)
                except asyncio.TimeoutError:
                    return SkillResult(True, "Час виконання дії минув. Результат невідомий; автоматично не повторюю.",
                                       {"command_type": "skill_timeout", "success": False})
            return SkillResult(True, "Не вдалося надійно розібрати команду. Дію не виконано; уточніть запит.",
                               {"command_type": "interpretation_invalid", "success": False})
        return SkillResult(
            True,
            "Команду не розпізнано. Використайте одну з налаштованих команд.",
            {"command_type": "unknown_command"},
        )

    @staticmethod
    def _normalize(text: str) -> str:
        return " ".join(text.lower().strip().split())
