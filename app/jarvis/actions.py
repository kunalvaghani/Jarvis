from .paths import state_file
from .telemetry.ledger import timed_task
import ctypes
from ctypes import wintypes
import json
import re
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time


# Requests worth a spoken "queued" acknowledgement (not keystrokes or UI clicks).
QUEUED_ANNOUNCED = {'task', 'code_task', 'clarified_task', 'resume_task', 'open', 'browse', 'browser_search',
                    'compose_text', 'write_text',
                    'play_media', 'media_search', 'open_folder', 'open_file', 'open_project', 'toolkit',
                    'windows_command', 'run_command', 'create', 'create_in_folder', 'modify_in_folder', 'delete_in_folder'}


TYPING_INTERVAL = 0.01  # Seconds between typed characters.


class Desktop:
    """Unicode typing without touching the clipboard, bound to one window."""
    def __init__(self):
        if os.name != "nt":
            raise RuntimeError("Desktop actions require Windows.")
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user.IsWindow.argtypes = [wintypes.HWND]
        self.user.IsWindowVisible.argtypes = [wintypes.HWND]
        self.user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.target = None

    def capture(self, expected=None):
        hwnd = self.user.GetForegroundWindow()
        pid = wintypes.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not hwnd or pid.value == os.getpid():
            raise ValueError("Click the app you want me to write in first.")
        if expected:
            handle = self.kernel.OpenProcess(0x1000, False, pid.value)
            if not handle:
                raise ValueError("Could not verify destination app.")
            try:
                length = wintypes.DWORD(32768)
                path = ctypes.create_unicode_buffer(length.value)
                if not self.kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)):
                    raise ValueError("Could not verify destination app.")
                if Path(path.value).name.lower() != expected.lower():
                    raise ValueError("Waiting for the requested app to take focus.")
            finally:
                self.kernel.CloseHandle(handle)
        self.target = hwnd

    def type(self, text, cancelled):
        if self.target is None:
            self.capture()

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class UNION(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", UNION)]

        encoded = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-16-le")
        for offset in range(0, len(encoded), 2):
            if cancelled():
                return
            pointer = wintypes.POINT()
            if self.user.GetCursorPos(ctypes.byref(pointer)):
                right, bottom = self.user.GetSystemMetrics(0) - 1, self.user.GetSystemMetrics(1) - 1
                if pointer.x in (0, right) and pointer.y in (0, bottom):
                    raise ValueError("Typing halted: mouse is in a screen corner.")
            if self.user.GetForegroundWindow() != self.target:
                raise ValueError("The window changed while typing, so typing stopped. Nothing more was typed.")
            code = int.from_bytes(encoded[offset:offset + 2], "little")
            if code == 10:
                # Shift+Enter: a new line in editors, email bodies and chat boxes, where a
                # plain Enter would send the message or submit the form.
                events = (INPUT * 4)(INPUT(1, UNION(ki=KEYBDINPUT(0x10, 0, 0, 0, 0))), INPUT(1, UNION(ki=KEYBDINPUT(0x0D, 0, 0, 0, 0))),
                                     INPUT(1, UNION(ki=KEYBDINPUT(0x0D, 0, 2, 0, 0))), INPUT(1, UNION(ki=KEYBDINPUT(0x10, 0, 2, 0, 0))))
            else:
                events = (INPUT * 2)(INPUT(1, UNION(ki=KEYBDINPUT(0, code, 4, 0, 0))), INPUT(1, UNION(ki=KEYBDINPUT(0, code, 6, 0, 0))))
            if self.user.SendInput(len(events), events, ctypes.sizeof(INPUT)) != len(events):
                raise RuntimeError("Windows blocked typing. Select a normal, non-administrator app.")
            # Windows 11 Notepad (WinUI) drops or repeats characters that arrive with no gap
            # ("abc jarvis" became "abc zzzzz"); 10 ms per character typed it exactly.
            time.sleep(TYPING_INTERVAL)


# Player controls and answers to prompts are not worth remembering as conversation turns.
QUIET_KINDS = {"media_control", "spotify_control", "spotify_volume", "click_control", "choose_control",
               "confirm_suggestion", "select_context", "island_choice", "approval_answer", "cancel_current",
               "queue_status", "memory_list", "memory_conversations", "list_controls", "ask"}


def media_session_open(actions):
    """Whether a bare "pause"/"play" belongs to Spotify or Jarvis's YouTube rather than a visible button."""
    if getattr(actions, "last_media", None):
        return True
    from .media_player import spotify_now, youtube_state
    return bool(spotify_now() or youtube_state(actions))


class Actions:
    def __init__(self, config, base, report, desktop=None, recycler=None):
        self.base = Path(base).resolve()
        self.config = config
        self._discovered_tools = set()
        self.root = (Path(base) / config["files_root"]).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.apps = dict(config["apps"])
        from .catalog import Catalog
        self.catalog = Catalog(config, base)
        from .projects import Projects
        self.projects = Projects(base, config.get("project_roots", [r"D:\Phython Project", "D:\\"]))
        from .task_state import TaskState
        self.task_state = TaskState(base, read_only=bool(config.get('_ui_verification', False)))
        from collections import deque
        from .intent_handlers import filter_report
        from .voice_runtime import ResponseReports
        responses = ResponseReports(report, lambda: getattr(self, 'generation', 0))
        self.response_reports = responses
        def filtered(kind, message=""):
            if not responses.accepts(kind):
                return
            kind, message = filter_report(self, kind, message)  # Quiet/private modes.
            if kind in {"spoken_reply", "answer"} and isinstance(message, str) and message.strip():
                self.last_spoken = message  # "Say that again".
            cognition = getattr(self, "cognition", None)
            if cognition is not None and isinstance(message, str) and message and (
                    "alert" in kind or kind in {"warning", "repair", "whatsapp_message", "incoming_call"}):
                cognition.perceive(kind, "sensor", message, .7)  # Background sensors -> perception.
            awareness = getattr(self, "awareness", None)
            if awareness is not None:
                awareness.observe_report(kind, message)  # Nonblocking; never changes the report.
            projects = getattr(self, "project_intel", None)
            if projects is not None and kind in {"task_decision", "task_report"}:
                try:
                    projects.observe_report(kind, message)
                except Exception as exc:
                    responses("warning", "Project intelligence could not record that: " + type(exc).__name__)
            responses(kind, message)
        self.report = filtered
        self.session_style = {}  # "short", "simple", "serious" answers asked for in this session.
        self.task_history = deque(maxlen=40)  # Finished/failed queued work, for "what did you do while I was away".
        self.command_history = deque(maxlen=20)
        self.last_spoken = ""  # Set by the app for "say that again".
        self.last_typed = ""
        self.chat_only_until = 0.  # "I'm just thinking aloud": unrecognised speech is conversation until then.
        self.quiet_alerts = False
        self.private_mode = False
        self.desktop = desktop
        self.ui_controls = None
        self.browser_automation = None
        self._control = None  # Browser/PC control routes (jarvis/control), started on first use.
        self.development_tools = None
        self.external_handle = lambda: 0
        self.pending_open = None
        self.pending_question = None
        from .ui_memory import UIMemory
        from .knowledge import Knowledge
        from .obsidian_memory import ObsidianMemory
        self.ui_memory = UIMemory(state_file("ui_memory.json", base))
        self.memory = ObsidianMemory(base, config.get("memory"))
        self.catalog.memory = self.memory
        from .skill_memory import SkillMemory
        self.memory.engineering_options = config.get('engineering_judgment', {})
        from .flags import enabled as flag_enabled
        self.skills = SkillMemory(self.memory, discovery=flag_enabled(config, 'lab', 'enabled'))
        from .engineering_judgment import EngineeringJudgmentEngine
        self.engineering = EngineeringJudgmentEngine(self, config.get('engineering_judgment', {}))
        self.skills.task_id_provider = self.task_state.running_identity  # Living-skill telemetry per running task.
        self.memory.skills = self.skills
        self.task_state.on_finish = self.skills.safe_record
        interrupted = self.task_state.snapshot()
        if (interrupted and interrupted.get('status') == 'interrupted'
                and not config.get('_ui_verification', False)):
            self.skills.experiences.safe_record(interrupted)
        self._learning_local = threading.local()
        self.knowledge = Knowledge(config.get("knowledge", {}), report)
        if not config.get('_ui_verification', False):
            self.knowledge.attach_conversations(Path(base) / '.jarvis-runtime/conversations.sqlite3',
                config.get('memory', {}).get('conversation_sessions', {}))
            self.knowledge.attach_selector(config.get('context_selector', {'enabled': False}))
        self.knowledge.memory = self.memory
        self.knowledge.client.memory = self.memory
        from .memory_curator import MemoryCurator
        long_term = dict(config.get("memory", {}).get("long_term", {}))
        long_term["enabled"] = bool(self.memory.enabled and long_term.get("enabled", True))
        self.curator = MemoryCurator(self.memory.vault, long_term)
        self.memory.curator = self.curator
        self.knowledge.curator = self.curator
        self.weather_watch = None
        from .repo_learning import RepoLearner, REGISTRY
        self.repo_learner = RepoLearner(self, config.get("repo_learning", {}))
        self.repo_learner.enabled = bool(self.repo_learner.enabled and self.memory.enabled)
        REGISTRY["learner"] = self.repo_learner
        from .documents import Library, REGISTRY as DOCUMENTS
        self.documents = Library(self, config.get("documents", {}))  # Files dropped on the island (file_drop.py).
        DOCUMENTS["library"] = self.documents
        self.closing = False
        from .repo_abilities import AbilityForge, REGISTRY as ABILITIES
        self.ability_forge = AbilityForge(self, config.get("repo_abilities", {}))  # Learned repos become new commands.
        self.ability_forge.enabled = bool(self.ability_forge.enabled and self.repo_learner.enabled)
        ABILITIES["forge"] = self.ability_forge
        from .gods_eye import GodsEye
        self.gods_eye = GodsEye(self, config.get("gods_eye", {}))
        from .cognition import Cognition
        self.cognition = Cognition(self, config.get("cognition", {}))  # Perceive -> remember -> reason -> act -> learn.
        from .deliberation import Deliberation
        self.deliberation = Deliberation(self, config.get("deliberation", {}))  # Opinion, recommendation, decision layer.
        self.pending_opinion = None  # A recommendation voiced and awaiting the user's go-ahead/rejection.
        from .screen_awareness import ScreenAwareness
        self.screen = ScreenAwareness(self, config.get("screen_awareness", {}))  # Offers help for the app in front.
        from .knowledge_acquisition import Acquisition
        self.acquisition = Acquisition(self)
        self.memory.app_knowledge = self.screen.knowledge
        def completed_task(task):
            from .engineering_judgment import learning_view
            task = learning_view(task)
            self.skills.safe_record(task)
            try:
                from .small_model import Outcomes
                Outcomes(Path(base) / '.jarvis-runtime/model-outcomes.sqlite3').record(task)
            except Exception:
                pass  # Advisory statistics must never change a verified task.
            try:
                self.acquisition.finished(task)
            except (ValueError, OSError):
                pass  # Learning failure never changes an independently verified task.
            learning = getattr(self, 'learning', None)
            if learning is not None:
                learning.learn_from_task(task)  # ReasoningBank strategies/anti-patterns; never raises.
        self.task_state.on_finish = completed_task
        self.hands_free = self.hands_free_state = None  # Set by the app while the microphone is on.
        from .context_hub import prompt_block
        self.memory.situation = lambda question="": prompt_block(self, question)  # Several live contexts at once.
        from .quick_answers import QuickAnswers
        self.knowledge.quick = QuickAnswers(self.memory, config.get("weather", {}), settings=config)
        from .brain import Brain
        self.brain = Brain(self, base, config.get("brain", {}))
        from .tools import ToolRegistry
        ToolRegistry(self).self_model([])  # Reconcile the persisted metadata view at startup.
        self.brain.client.context_provider = self.knowledge.planning_context
        self.brain.client.engineering = self.engineering
        self.brain.client.task_result_provider = lambda: self.ingress.scheduler.current_inputs() if getattr(self, 'ingress', None) else []
        from .learning_memory import LearningMemory
        # ReasoningBank lessons, OpenViking vault index and isolated exploration (each optional).
        self.learning = LearningMemory(self, config).attach()
        from .live_app_context import LiveAppContext
        self.live_app = LiveAppContext()
        self.brain.client.app_context_provider = self.live_app.snapshot
        self.knowledge.app_snapshot_provider = self.live_app.snapshot
        self.knowledge.live_app_provider = lambda cancelled: self.live_app.refresh(self._ui(),cancelled)
        self.task_active = False
        self.suggest_enabled = False
        self.suggest_until = 0
        self.dictation_active = False
        self.next_suggestion = 0
        self.recycler = recycler
        self.queue = queue.Queue(maxsize=128)
        # Tasks wait in order; each has its own cancel token so one can be skipped.
        self.queue_lock = threading.Lock()
        self.pending_tasks = []
        self.current_item = None
        self.last_media = None  # "youtube" or "spotify": where an unqualified "play X" goes.
        self.whatsapp_prompts = []  # Questions a WhatsApp step is waiting on (contact choice, preview, call).
        self.approvals_waiting = 0
        self.decision_handler = None  # Set by the app: answers the island approval card by voice.
        self.whatsapp_watcher = None
        self.generation = 0
        self.superseded_generations = set()
        self.closed = threading.Event()
        self.typing_failed = False
        self.open_target_pending = False
        self.last_created = None
        self.last_modified = None
        self.last_deleted = None
        self.last_command = None
        self.approval_handler = None
        self.gods_eye_view = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        from .anticipation import Anticipation
        anticipation_options = dict(config.get('anticipation', {}))
        if config.get('_ui_verification', False):
            anticipation_options['enabled'] = False
        self.anticipation = Anticipation(self.base, anticipation_options, report,
            busy=lambda: (self.closed.is_set() or self.queue.unfinished_tasks > 0
                or self.knowledge.queue.unfinished_tasks > 0 or self.task_active
                or self.dictation_active or bool(self.pending_question)
                or bool(self.pending_open) or bool(self.projects.pending)
                or bool(self.ui_controls and self.ui_controls.pending)),
            model=config.get('brain', {}).get('planner', 'qwen3.5:4b'))
        self.knowledge.on_request = self.anticipation.observe_request
        from .realtime import Realtime
        realtime_options = dict(config.get('realtime', {}))
        if config.get('_ui_verification', False):
            realtime_options['enabled'] = False
        self.realtime = Realtime(self.base, realtime_options, report,
            busy=lambda: self.anticipation.busy())
        self.knowledge.realtime = self.realtime
        self.brain.client.realtime_provider = lambda goal, cancelled: self.realtime.context(goal, cancelled, refresh=False)
        from .self_evolution import SelfEvolution
        self_evolution_options = dict(config.get('self_evolution', {}))
        if config.get('_ui_verification', False):
            self_evolution_options['enabled'] = False
        self.self_evolution = SelfEvolution(self, self_evolution_options,
            notify=lambda kind, message: report(kind, message),
            busy=lambda: self.anticipation.busy())  # Idle-only capability expansion (docs/self-evolution.md).

        self.ingress = None
        if config.get('task_queue', {}).get('enabled', False) and not config.get('_ui_verification', False):
            from .task_ingress import TaskIngress
            self.ingress = TaskIngress(self, self.base / '.jarvis-runtime' / 'task-queue.sqlite3', config.get('task_queue', {}))
            self.queue = self.ingress.scheduler
            self.task_state.on_checkpoint = self.ingress.checkpoint
        from .awareness import AwarenessEngine
        awareness_options = dict(config.get('awareness', {}))
        if config.get('_ui_verification', False):
            awareness_options['enabled'] = False
        try:
            self.awareness = AwarenessEngine(self, awareness_options)  # Additive layer (docs/cognitive-awareness.md).
        except (OSError, ValueError) as exc:
            self.awareness = AwarenessEngine(self, {'enabled': False})
            report('warning', 'Cognitive awareness is off: ' + str(exc)[:200])
        from .pcide import ParallelCodeIntelligence
        code_options = dict(config.get('pcide', {}))
        if config.get('_ui_verification', False):
            code_options['enabled'] = False
        try:
            self.code_intel = ParallelCodeIntelligence(self, code_options)  # docs/parallel-code-intelligence.md
        except (OSError, ValueError) as exc:
            self.code_intel = ParallelCodeIntelligence(self, {'enabled': False})
            report('warning', 'Parallel code intelligence is off: ' + str(exc)[:200])
        from .project_intel import ProjectIntelligence
        project_options = dict(config.get('project_intelligence', {}))
        if config.get('_ui_verification', False):
            project_options['enabled'] = False
        try:
            self.project_intel = ProjectIntelligence(self, project_options)  # docs/project-intelligence.md
        except (OSError, ValueError) as exc:
            self.project_intel = ProjectIntelligence(self, {'enabled': False})
            report('warning', 'Project intelligence is off: ' + str(exc)[:200])

    def start(self):
        try:
            self.skills.sync()
        except (OSError, ValueError) as exc:
            self.memory.error = "Skill sync: " + str(exc)
        from .memory_index import installed_windows_apps
        for app in installed_windows_apps():
            executable = app["locations"].get("executable")
            if executable and Path(executable).is_file():
                self.apps.setdefault(app["name"].casefold(), [executable])
        try:
            self.memory.start()
            self.memory.ensure_index(self.config)
        except OSError as exc:
            self.memory.error = str(exc)
            self.memory.enabled = False
            self.report("warning", "Obsidian memory could not start: " + str(exc))
        self.knowledge.start()
        self._warm_intent_model()
        if self.ingress is not None:
            self.ingress.start()
        self.thread.start()
        self.anticipation.start()
        self.realtime.start()
        self.self_evolution.start()
        self._start_mail_replies()

    def _warm_intent_model(self):
        """Load the CPU conversation-or-task model now, so the first unclear request is not a 3.7 s cold load."""
        from .conversation_intent import model_kind
        options = {'model': self.config.get('context_selector', {}).get('model', 'qwen3.5:0.8b'), 'timeout_seconds': 30.0}
        threading.Thread(target=model_kind, args=('hello', options, self.closed.is_set), daemon=True,
                         name='Jarvis intent warm-up').start()

    def _start_mail_replies(self):
        """Reply drafts on their own (jarvis/mail_replies.py; config mail_replies.enabled): never sends."""
        options = (self.config or {}).get('mail_replies') if isinstance(getattr(self, 'config', None), dict) else None
        if not isinstance(options, dict) or options.get('enabled') is not True:
            return
        from . import gmail_api
        if gmail_api.status(self.base) != 'connected':
            self.report('warning', 'Reply drafts are on, but Gmail API is not connected for your account: '
                        + gmail_api.unavailable(self.base))
            return
        from .mail_replies import MailReplies
        self.mail_replies = MailReplies(self, options)
        self.mail_replies.start()

    def cancel(self):
        ingress = getattr(self, 'ingress', None)
        if ingress is not None and not ingress.closed.is_set():
            ingress.scheduler.control('cancel')
        realtime = getattr(self, 'realtime', None)
        if realtime is not None:
            realtime.cancel()
        anticipation = getattr(self, 'anticipation', None)
        if anticipation is not None:
            anticipation.cancel()
        self.generation += 1  # Running and queued work all belong to older generations.
        lock = getattr(self, 'queue_lock', None)
        if lock is not None:
            with lock:
                self.pending_tasks.clear()
        self.pending_open = None
        self.pending_question = None
        self.knowledge.cancel()
        self.projects.pending = None
        self.suggest_enabled = False
        self.dictation_active = False
        if self.ui_controls:
            self.ui_controls.clear_pending()
        self.report("question", "")

    def submit(self, command, expected_generation=None):
        from .flags import enabled as flag_enabled
        if flag_enabled(getattr(self, 'config', {}), 'lab', 'enabled'):
            from .discovery.integration import route_command
            from .discovery.speech_units import normalize_command
            command = normalize_command(command)
            command = route_command(command)
            from .discovery.c1 import route_command as c1_route
            command = c1_route(command)
            from .discovery.c2 import route_command as c2_route
            command = c2_route(command)
            from .discovery.c3 import route_command as c3_route
            command = c3_route(command)
            from .discovery.c4 import route_command as c4_route
            command = c4_route(command)
            from .discovery.d import route_command as d_route
            command = d_route(command)
            from .discovery.d2 import route_command as d2_route
            command = d2_route(command)
        if command.kind in {'ask', 'task'} and not command.extra and (expected_generation is None or expected_generation == self.generation):
            from .engineering_judgment import engine_for
            engineering = engine_for(self)
            explanation = engineering.explain(command.value) if engineering else None
            if explanation is not None:
                self.report('answer', explanation)
                return
        if command.kind in {'ask','task'} and not command.extra:
            from .commands import cloud_command
            command = cloud_command(command.value) or command
        ingress = getattr(self, 'ingress', None)
        from .task_ingress import TaskIngress
        if isinstance(ingress, TaskIngress):
            # Explicit answers and emergency controls never wait for classification.
            if command.kind in {'cloud_control','approval_answer','whatsapp_answer','stop_speaking','cancel_all','cancel_current','sleep','end_conversation'}:
                return Actions._submit(self, command, expected_generation)
            if self._answer_now(command):
                return Actions._submit(self, command, expected_generation)
            return ingress.submit(command, expected_generation)
        return Actions._submit(self, command, expected_generation)

    def _answer_now(self, command):
        """The user's conversation is answered on the spot; only tasks go through the durable queue.

        2026-11-24: every "how are you" was journalled, classified on the single ingress thread, then waited for
        the question lane: 5-9 s before the answer even started, and a question typed before a restart was answered
        24 minutes later. Talk has no side effects, so it goes straight to the conversation worker (its own queue,
        cancelled by the generation like before). Unparsed speech is classified first, off this thread: chat comes
        back here, a task goes to the queue. Replies Jarvis is waiting for (a pending question or open) keep the
        queued path that resolves them.
        """
        if command.kind == 'ask':
            return command.extra in ('', 'web')
        return (command.kind == 'task' and command.extra == 'unparsed'
                and not (getattr(self, 'pending_question', None) or getattr(self, 'pending_open', None)))

    def _submit(self, command, expected_generation=None):
        submission_generation = getattr(self, 'generation', 0)
        if expected_generation is not None and expected_generation != submission_generation:
            return
        if command.kind in {'ask', 'task'} and not command.extra:
            from .commands import cloud_command
            command = cloud_command(command.value) or command
        if command.kind == 'cloud_control':
            from .hybrid_inference import control
            if command.value == 'offline':
                self.knowledge.cancel()
            try:
                reply = control(self.base, command.value)
            except ValueError as exc:
                reply = str(exc)
            self.report('answer', reply)
            return  # Explicit settings bypass chat, pending replies and busy action queues.
        from .whatsapp import answer_prompt
        from .task_ingress import TaskIngress
        ingress = getattr(self, 'ingress', None)
        independent = isinstance(ingress, TaskIngress) and getattr(ingress.local, 'new_task', False)
        # Awareness-submitted work is never a reply to a waiting prompt, user activity or user speech.
        proactive = isinstance(ingress, TaskIngress) and ingress.proactive_origin()
        independent = independent or proactive
        if not independent and answer_prompt(self, command):
            return  # A reply to a waiting WhatsApp question (contact choice, preview approval, call).
        screen = getattr(self, 'screen', None)
        if not independent and screen is not None and command.kind != 'screen_act' and screen.answer(command):
            return  # A reply to a screen offer ("yes", "no", or the detail such as a word from a video title).
        if command.kind in {'approval_answer', 'whatsapp_answer'}:
            if self.approvals_waiting and self.decision_handler:
                self.decision_handler(command.value == 'yes')
            else:
                self.report('spoken_reply', 'Nothing is waiting for your approval right now.')
            return
        from .intent_handlers import IMMEDIATE, STATUS, execute as intent_execute
        cognition = getattr(self, 'cognition', None)  # Used below for every command, generated or not.
        if not proactive:
            self.last_command_at = time.monotonic()  # Background ability building waits until the user is idle.
            if command.kind not in {'island_choice', 'memory_choice'} and hasattr(self, 'command_history'):
                self.command_history.append((command.value or command.kind.replace('_', ' ')).splitlines()[0][:120] if command.value or command.kind else '')
            if cognition is not None:
                cognition.perceive_command(command)
            evolution = getattr(self, 'self_evolution', None)
            if evolution is not None:
                evolution.note_activity()  # Any user command preempts idle learning immediately.
        projects = getattr(self, 'project_intel', None)
        if projects is not None and not proactive and not independent and projects.claims(command):
            self.report('spoken_reply', projects.handle(command))  # Same project, live requirement updates.
            return
        if not independent and getattr(self, 'pending_opinion', None) and command.kind in {'task', 'ask'} and command.extra != 'approved_plan':
            if self._handle_opinion_feedback(command):
                return  # A reply to a recommendation Jarvis is waiting on (go ahead / no / you decide).
        if command.kind == 'stop_speaking':
            self.report('stop_speech', '')
            self.report('state', 'Listening; go ahead.')
            return
        if command.kind in IMMEDIATE:
            try:
                reply = intent_execute(self, command)
                if command.kind == 'behavior' and self.config.get('knowledge', {}).get('natural_conversation', {}).get('enabled', False):
                    self.knowledge.submit_natural('Explain how you handle ' + command.value.replace('_', ' ') + '.', str(reply or ''))
                    return
            except ValueError as exc:
                reply = str(exc)
            if reply:
                self.report('spoken_reply', reply)
            return
        if command.kind in STATUS:
            if getattr(self, 'ingress', None) is not None:
                self.ingress.enqueue((self.generation, command, threading.Event()))
                return
            status_generation = self.generation
            def status_answer():
                responses = getattr(self, 'response_reports', None)
                if responses is not None:
                    responses.bind(status_generation)
                try:
                    reply = intent_execute(self, command)
                    if reply:
                        self.report('spoken_reply', reply)
                except Exception as exc:
                    self.report('spoken_reply', "I couldn't check that: " + str(exc)[:160])
            threading.Thread(target=status_answer, name='Jarvis status answer', daemon=True).start()
            return
        if command.kind == 'task' and command.extra == 'unparsed':
            from .commands import Command
            if time.monotonic() < getattr(self, 'chat_only_until', 0.):
                command = Command('ask', command.value)  # "I'm just thinking aloud": conversation, never a task.
            elif not independent and (self.pending_question or self.pending_open):
                command = Command('task', command.value)  # Likely an answer; keep the reply path.
            else:
                # Conversation or task? Decide off the audio thread; a tiny model may be needed.
                if getattr(self, 'ingress', None) is not None and getattr(self.ingress.local, 'identity', None):
                    self._route_unparsed(command.value, self.generation)
                else:
                    threading.Thread(target=self._route_unparsed, args=(command.value, self.generation),
                                     name='Jarvis intent', daemon=True).start()
                return
        question = cognition.deliberate(command) if cognition is not None and command.kind in {'whatsapp_send', 'messenger_send'} else None
        if question:
            self.report('spoken_reply', question)  # Executive control: never guess who a message goes to.
            return
        if command.kind == 'cancel_task':
            # Matching may consult a tiny model; keep it off the audio thread.
            threading.Thread(target=lambda: self.report('spoken_reply', self._cancel_task(command)),
                             name='Jarvis cancel task', daemon=True).start()
            return
        if command.kind in {'end_conversation', 'cancel_current', 'cancel_all', 'queue_status'}:
            self.report('spoken_reply', self._queue_control(command.kind))
            if command.kind == 'end_conversation':
                self.report('state', 'Listening for Jarvis')
            return
        realtime = getattr(self, 'realtime', None)
        if realtime is not None:
            realtime.cancel()
            if command.kind in {'ask', 'task', 'realtime'}:
                reply = realtime.controls(command.value)
                if reply is not None:
                    self.report('answer', reply)
                    return
        anticipation = getattr(self, 'anticipation', None)
        if anticipation is not None:
            if command.kind in {'ask', 'task'}:
                from .anticipation import command as anticipation_command
                control = anticipation_command(command.value)
                if control:
                    from .commands import Command
                    command = Command('anticipation', control)
            if command.kind == 'anticipation':
                message = anticipation.handle(command.value, command.extra)
                self.report('anticipation_reply', message)
                if command.value in {'show', 'accept'}:
                    self.report('island_navigation', ('Prepared', ''))
                return
            anticipation.observe_request(command.kind, command.value)
        from .island_choices import navigation, task_answer
        local = navigation(command.value) if command.kind in {'task', 'ask', 'play_media', 'open'} else None
        if local:
            self.report('island_navigation', local)
            return  # Games/view changes never supersede a background task.
        answer = task_answer(getattr(self, 'task_state', None), command.value) if command.kind in {'ask','task'} else None
        if answer is not None:
            if getattr(self, 'knowledge', None) is not None:
                self.knowledge.record_pair(command.value, answer)
            self.report('answer', answer)
            return
        if command.kind == 'memory_choice':
            try:
                self.knowledge.choose_memory(command.extra, int(command.value))
            except (ValueError, TypeError) as exc:
                self.report('question', str(exc))
            return
        if not independent and getattr(getattr(self, 'knowledge', None), 'pending_memory', None):
            try:
                if self.knowledge.memory_reply(command):
                    return
            except ValueError as exc:
                self.report('question', str(exc))
                return
        if command.kind == 'island_choice' and self.task_active:
            self.report('question', 'The task is still running. Select its option once it pauses for an answer.')
            return
        from .spotify_host import enabled as spotify_connector_enabled
        if command.kind=='spotify_control' and command.value=='status' and not spotify_connector_enabled(self):
            self.report('island_navigation',('Music',''))
            return
        if command.kind=='spotify_control' and (self.task_active or command.extra=='island') and not spotify_connector_enabled(self):
            from .island_media import TRANSPORT
            if command.value in TRANSPORT:
                from .agent_events import check_policy
                try:
                    check_policy(self,'spotify_control')
                except ValueError as exc:
                    self.report('warning',str(exc))
                    return
                self.report('island_transport',command.value)
                return
        if command.kind in {'play_media','media_search'} and command.extra=='spotify':
            self.report('island_music_request',command.value)
        elif command.kind=='task':
            import re
            music = re.fullmatch(r'(?:play|put on|start playing) (.+?) (?:on|from|in|using) spotify',command.value,re.I)
            if music:
                self.report('island_music_request',music[1])
        self.memory.ensure_index(self.config)
        if not (getattr(self, 'ingress', None) and getattr(self.ingress.local, 'new_task', False)):
            command = self._resolve_reply(command)
        if command.kind not in {"ask", "forget_chat", "clarification_blocked"}:
            self.memory.record("Jarvis request", f"{command.kind}: {command.value}")
        if self.task_active and command.kind == "resume_task":
            self.report("repair", "The current task is still running; it has not been forgotten.")
            return
        if command.kind == "ask":
            if submission_generation != getattr(self, 'generation', 0):
                return
            from .conversation_intent import needs_page
            if needs_page(command.value):
                # A question about a named website can only be answered by reading the page (live D12/D14).
                from .commands import Command
                return self.submit(Command('task', command.value), expected_generation)
            self.pending_open = None
            if self.ui_controls:
                self.ui_controls.clear_pending()
            self.report("question", "")
            documents = getattr(self, "documents", None)
            document = documents.wants(command.value) if documents is not None and command.extra != "web" else None
            if document is not None:
                # A question about the file dropped on the island (session memory; see documents.py).
                threading.Thread(target=self._answer_document, args=(document, command.value), daemon=True,
                                 name="Jarvis document answer").start()
                return
            if getattr(self, 'ingress', None) is not None and getattr(self.ingress.local, 'identity', None):
                # Already admitted (a workflow or awareness question): it keeps its durable question lane.
                self.ingress.local.overrides = {**getattr(self.ingress.local, 'overrides', {}), 'lane': 'question',
                    'locks': ['conversation'], 'read_only': True, 'unattended': True}
                self.ingress.enqueue((submission_generation, command, threading.Event()))
            else:
                self.knowledge.submit(command.value, command.extra == "web")
            return
        if command.kind == "forget_chat":
            self.knowledge.forget()
            self.report("answer", "New conversation started. Previous sessions remain in saved memory.")
            return
        if command.kind == "sleep":
            if anticipation is not None:
                anticipation.handle('pause')
            self.report("state", "Voice asleep; background tasks continue")
            return
        if command.kind in {'write_text', 'compose_text'}:
            command = self._with_write_target(command)
        # A new request never replaces running work: it waits its turn while questions
        # and conversation continue on their own worker.
        token = threading.Event()
        with self.queue_lock:
            if submission_generation != self.generation:
                return
            ahead = len(self.pending_tasks) + (self.current_item is not None)
            self.pending_tasks.append((token, command))
        try:
            if command.kind in {'task', 'code_task', 'clarified_task', 'resume_task'}:
                self.knowledge.prepare_context(command.value)
            if getattr(self, 'ingress', None) is not None:
                self.ingress.enqueue((submission_generation, command, token))
            else:
                self.queue.put_nowait((submission_generation, command, token))
        except queue.Full:
            with self.queue_lock:
                self.pending_tasks = [item for item in self.pending_tasks if item[0] is not token]
            self.report("warning", "The task queue is full; that request was not added.")
            return
        if ahead and command.kind in QUEUED_ANNOUNCED:
            self.report("spoken_reply", "Okay, I'll do that next." if ahead == 1 else
                        "Okay, that's queued. " + str(ahead) + " tasks are ahead of it.")

    def _with_write_target(self, command):
        """Remember the window the user was in when asking; a queued write still lands there."""
        from .commands import Command
        data = json.loads(command.extra or '{}')
        if not data.get('target') and self.desktop is not None:
            try:
                hwnd = self.desktop.user.GetForegroundWindow()
                pid = ctypes.c_ulong()
                self.desktop.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if hwnd and pid.value != os.getpid():
                    data['hwnd'] = int(hwnd)
            except (AttributeError, OSError):
                pass
        return Command(command.kind, command.value, json.dumps(data))

    def _route_unparsed(self, text, generation=None):
        generation = self.generation if generation is None else generation
        cancelled = lambda: self.closed.is_set() or generation != self.generation
        from .commands import Command
        from .conversation_intent import quick_kind, model_kind, stripped
        from .commands import parse
        # "So I'll just cancel the task": without the lead-in it is a command Jarvis already knows. Running it as
        # that command beats both a chat reply (what happened) and a free-form task plan.
        # A request lead-in ("can you", "please") may give any known command; a first-person one ("I'll ...") only
        # cancel/stop, because "I will call you later" is a statement about the user's plans.
        whole = text.strip(' .!?').casefold()
        for core, allowed in ((stripped(text, requests_only=True), None),
                              (stripped(text), {'cancel_task', 'cancel_current', 'cancel_all', 'stop_speaking'})):
            core = core.strip(' .!?')
            if not core or core.casefold() == whole:
                continue
            try:
                known = parse(core)
            except ValueError:
                continue
            if known.kind != 'ask' and (allowed is None or known.kind in allowed) and not cancelled():
                self.submit(known, expected_generation=generation)
                return
        kind = quick_kind(text)
        if kind is None:
            # 5 s covers a cold load of the CPU model (3.7 s measured); the model is warmed at startup.
            options = {'model': self.config.get('context_selector', {}).get('model', 'qwen3.5:0.8b'), 'timeout_seconds': 5.0}
            kind = model_kind(text, options, cancelled)
        if not cancelled():
            self.submit(Command('ask' if kind == 'chat' else 'task', text), expected_generation=generation)

    def _handle_opinion_feedback(self, command):
        """Interpret a reply to a pending recommendation; returns True if it consumed the turn."""
        from .commands import Command
        pending = self.pending_opinion
        engine = getattr(self, 'deliberation', None)
        if pending is None or engine is None:
            return False
        verdict = engine.interpret_feedback(command.value or '')['verdict']
        goal, opinion = pending['goal'], pending['opinion']
        if verdict == 'reject' and re.fullmatch(r"(?:no|nope|nah|stop|cancel(?: that)?|do not|don't)[.! ]*", (command.value or '').strip(), re.I):
            self.pending_opinion = None
            engine.record_outcome(pending.get('decision_id'), False, 'user declined')
            self.report('spoken_reply', 'Cancelled. No action was taken.')
            return True
        if verdict == 'approve':
            self.pending_opinion = None
            self._agreed_approach = opinion.get('recommendation') or ''
            self._agreed_decision_id = pending.get('decision_id')  # The real outcome is recorded when the task finishes.
            self.submit(Command('task', goal, 'approved_plan'))
            return True
        if verdict == 'vague':
            if engine._risk_rank(opinion.get('risk')) >= engine._risk_rank(engine.ask_min_risk):
                self.report('spoken_reply', "This one is consequential, so I'd rather you confirm: "
                            + (opinion.get('recommendation') or goal).rstrip('.') + ". Go ahead?")
                return True  # Keep pending; wait for an explicit yes/no on a high-risk action.
            self.pending_opinion = None
            self._agreed_approach = opinion.get('recommendation') or ''
            self._agreed_decision_id = pending.get('decision_id')
            self.report('spoken_reply', "I'll go with "
                        + (opinion.get('recommendation') or 'the approach I recommended').rstrip('.') + ".")
            self.submit(Command('task', goal, 'approved_plan'))
            return True
        refine_hint = command.value if verdict in {'reject', 'refine'} else ''
        looks_like_feedback = verdict == 'reject' or re.search(r'\b(instead|rather|use|try|prefer|without|not)\b',
                                                               command.value or '', re.I)
        if verdict == 'refine' and not looks_like_feedback:
            self.pending_opinion = None  # A brand-new request, not feedback; let normal routing handle it.
            return False
        engine.record_outcome(pending.get('decision_id'), False, 'user rejected: ' + (command.value or '')[:120])
        self.report('state', 'Rethinking the approach...')
        threading.Thread(target=self._repropose, args=(goal, opinion, refine_hint),
                         name='Jarvis repropose', daemon=True).start()
        return True

    def _repropose(self, goal, prior_opinion, refine_hint):
        """Generate a meaningfully different alternative after a rejection, off the audio thread."""
        from .commands import Command
        engine = self.deliberation
        exclude = [prior_opinion.get('recommendation', '')] + [a.get('approach', '')
                   for a in prior_opinion.get('alternatives', [])]
        goal_for_model = goal + ("\n\nUser feedback on the previous idea: " + refine_hint if refine_hint else "")
        opinion = engine.form_opinion(goal_for_model, Command('task', goal), self.closed.is_set, exclude=exclude)
        decision = engine.decide(opinion)
        if not opinion.get('recommendation'):
            self.pending_opinion = None
            self.report('spoken_reply', "I don't have a meaningfully different approach yet. "
                        "Tell me what you'd prefer and I'll work from that.")
            return
        decision_id = engine.record(opinion, decision, opinion.get('recommendation'), 'proposed')
        self.pending_opinion = {'goal': goal, 'opinion': opinion, 'decision_id': decision_id}
        self.report('spoken_reply', decision.get('message') or
                    ("I'd try instead: " + opinion['recommendation'].rstrip('.') + ". Go ahead?"))

    def _should_deliberate(self, goal):
        """Recognize exact workflows before paying for an opinion model call."""
        from .commands import Command
        from .deliberation import execution_path
        config = getattr(self, 'config', {})
        return execution_path(Command('task', goal), config.get('agent_runtime', {}),
                              getattr(self, 'apps', {}))['path'] == 'DEEP'

    def _form_task_opinion(self, command, cancelled):
        """Form an opinion before a task. Returns a message to wait on, or None to proceed."""
        engine = self.deliberation
        try:
            opinion = engine.form_opinion(command.value, command, cancelled)
            decision = engine.decide(opinion)
        except Exception:
            self._agreed_approach = None
            if cancelled():
                raise ValueError('Deliberation cancelled.')
            from .deliberation import BULK_DESTRUCTIVE
            if BULK_DESTRUCTIVE.search(command.value):
                opinion = engine._heuristic_opinion(command.value,command,'high',{})
                decision = engine.decide(opinion)
                decision_id = engine.record(opinion,decision,'','proposed')
                self.pending_opinion = {'goal':command.value,'opinion':opinion,'decision_id':decision_id}
                return decision['message']
            return None  # Deliberation never blocks a task; proceed normally on any error.
        if decision['propose']:
            decision_id = engine.record(opinion, decision, opinion.get('recommendation'), 'proposed')
            self.pending_opinion = {'goal': command.value, 'opinion': opinion, 'decision_id': decision_id}
            message = decision['message'] or "Want me to go ahead with that?"
            self.report('spoken_reply', message)
            return message
        if decision['note']:
            engine.record(opinion, decision, opinion.get('recommendation'), 'auto_proceed_with_note')
            self.report('spoken_reply', decision['message'])
            self._agreed_approach = decision.get('chosen') or None
        else:
            self._agreed_approach = None
        return None

    def _suggest_recovery(self, goal, result, cancelled):
        """On a failed/paused task, offer one alternative approach without replaying anything."""
        engine = self.deliberation
        from .commands import Command
        try:
            opinion = engine.form_opinion(goal + "\n\n(The previous attempt did not succeed.)",
                                          Command('task', goal), cancelled)
        except Exception:
            return result
        recommendation = opinion.get('recommendation')
        if not recommendation:
            return result
        decision_id = engine.record(opinion, {'risk': opinion.get('risk')}, recommendation, 'recovery_proposed')
        self.pending_opinion = {'goal': goal, 'opinion': opinion, 'decision_id': decision_id}
        offer = " I can try a different approach: " + recommendation.rstrip('.') + ". Want me to?"
        self.report('spoken_reply', offer.strip())
        return (result or "") + offer

    def _cancel_task(self, command):
        """Cancel the queued or running task the user described; never guess between ties."""
        from .task_queue import match, describe, model_choice
        with self.queue_lock:
            current, pending = self.current_item, list(self.pending_tasks)
        items = ([current] if current else []) + pending
        if not items:
            return "There are no tasks to cancel."
        options = {'model': self.config.get('context_selector', {}).get('model', 'qwen3.5:0.8b'), 'timeout_seconds': 3.0}
        verdict, found = match(command.value, current[1] if current else None, [c for _, c in pending], model_choice(options))
        if verdict == 'ambiguous':
            return ("I'm not sure which one you mean: " + "; or ".join(describe(items[i][1]) for i in found[:3]) +
                    ". Say a bit more, or its number from the queue.")
        if verdict == 'none':
            return "I couldn't find a task matching " + command.value[:60] + ". Say \"what's in the queue\" to hear them."
        chosen = items[found]
        if command.extra == 'except':
            keep = chosen[0]
            stopped = [item for item in items if item[0] is not keep]
        else:
            stopped = [chosen]
        with self.queue_lock:
            for token, _ in stopped:
                token.set()  # A waiting task is skipped when reached; the running one stops.
            self.pending_tasks = [item for item in self.pending_tasks if item[0] not in {t for t, _ in stopped}]
        if command.extra == 'except':
            return ("Okay, I cancelled everything except " + describe(chosen[1]) + "." if stopped
                    else "That is the only task, so nothing else was cancelled.")
        running = current is not None and chosen[0] is current[0]
        return ("Stopped " if running else "Removed ") + describe(chosen[1]) + (
            "." if running else " from the queue.")

    def _queue_control(self, kind):
        """Spoken queue controls: cancel one task, cancel all, report, or end the call."""
        def describe(command):
            return (command.value or command.kind.replace('_', ' ')).splitlines()[0][:80]
        with self.queue_lock:
            current, pending = self.current_item, list(self.pending_tasks)
        if kind == 'queue_status':
            if not current and not pending:
                return "Nothing is running and the queue is empty."
            parts = (["Working on: " + describe(current[1]) + "."] if current else [])
            if pending:
                # Numbered so "remove number 2" refers to what was heard.
                parts.append("Waiting: " + "; ".join(str(i) + ", " + describe(command) for i, (_, command)
                                                    in enumerate(pending[:5], 1)) +
                             ("; and " + str(len(pending) - 5) + " more." if len(pending) > 5 else "."))
            return " ".join(parts)
        if kind == 'cancel_current':
            if not current:
                return "Nothing is running right now."
            current[0].set()
            return "Stopped " + describe(current[1]) + "." + (" Moving on to the next task." if pending else "")
        if kind == 'cancel_all':
            self.cancel()
            with self.queue_lock:
                for token, _ in self.pending_tasks:
                    token.set()
                self.pending_tasks.clear()
                if self.current_item:
                    self.current_item[0].set()
            return "Stopped all tasks and cleared the queue." if current or pending else "There were no tasks to stop."
        count = len(pending) + (current is not None)
        return "Okay, talk to you later." + (
            " I'll keep working on " + str(count) + (" task" if count == 1 else " tasks") + " in the background." if count else "")

    def _resolve_reply(self, command, task_pending=None):
        """Route answers before the general-question worker can consume them."""
        from .commands import Command
        from .clarification import choice_index, short_reply
        if command.kind == 'island_choice':
            return command  # Validate again when the action worker executes it.
        groups = []
        if self.pending_open:
            groups.append((self.pending_open, 45, [c.value for c in self.pending_open["choices"]]))
        if self.projects.pending:
            groups.append((self.projects.pending, 180, [p.name for p in self.projects.pending["choices"]]))
        if self.ui_controls and self.ui_controls.pending:
            groups.append((self.ui_controls.pending, 45, [c["name"] for c in self.ui_controls.pending["choices"]]))
        for pending, lifetime, labels in ([] if task_pending else groups):
            if command.kind in {"task", "ask", "click_control", "choose_control", "select_context", "open", "open_folder", "open_project"}:
                index = choice_index(command.value, labels)
                if time.monotonic() - pending["time"] > lifetime:
                    if index is not None or command.kind in {"choose_control", "select_context"}:
                        self.report("question", "Those choices expired. Repeat the original request to get a fresh list.")
                        return Command("clarification_blocked", "Those choices expired. Repeat the original request.")
                    continue
                if command.kind == "select_context" and command.value.endswith(":option") and command.value.split(":")[0].isdigit():
                    index = int(command.value.split(":")[0]) - 1
                if index is not None:
                    if not 0 <= index < len(labels):
                        self.report("question", "That number is not in the list. Choose 1 through " + str(len(labels)) + ".")
                        return Command("clarification_blocked", "That number is not in the list; your choices are still available.")
                    from .island_choices import dismiss
                    dismiss(self)  # A spoken choice answers the card just as a click does.
                    return Command("choose_control", str(index + 1))
        pending = task_pending or self.pending_question
        folder_reply = bool(pending and pending["slot"] == "folder" and command.kind == "open_folder")
        if pending and time.monotonic() - pending["time"] > 180:
            self.pending_question = None
            if short_reply(command) or folder_reply:
                self.report("question", "That task question expired. Repeat the original request.")
                return Command("clarification_blocked", "That task question expired. Repeat the original request.")
            pending = None
        if pending and (short_reply(command) or folder_reply):
            self.pending_question = None
            answer = command.value.strip()
            if command.kind == "confirm_suggestion" and answer == "no":
                return Command("sleep")
            source = pending["source"]
            blocker = self.task_state.resume_blocker(source)
            if blocker:
                self.report("question", "Task still paused: " + blocker)
                return Command("clarification_blocked", blocker)
            if pending["slot"] == "folder":
                # Resolve before generating a new plan; an answer never authorizes a guessed path.
                import re
                answer = re.sub(r"^(?:(?:please\s+)?(?:use|in|inside)\s+|(?:the\s+)?folder\s+is\s+)", "", answer, flags=re.I).strip()
                answer = re.sub(r"^the\s+(?=folder\b|[a-z]:[\\/])", "", answer, flags=re.I).strip().strip('\"\'')
                choices = pending.get("choices", [])
                index = choice_index(answer, choices) if choices else None
                if index is not None:
                    if not 0 <= index < len(choices):
                        self.pending_question = pending
                        self.report("question", pending["question"])
                        return Command("clarification_blocked", "That folder number is not in the list.")
                    answer = choices[index]
                try:
                    answer = self.catalog.resolve(answer, "folder")
                except ValueError as exc:
                    self.pending_question = pending
                    self.report("question", "I could not resolve that folder. Say its full path. " + str(exc))
                    return Command("clarification_blocked", "Waiting for a valid destination folder.")
                goal = "In folder " + answer + ", " + pending["goal"]
            elif pending["slot"] == "python_purpose":
                goal = "Create a Python file with " + answer + " code. Original request: " + pending["goal"]
            else:
                goal = pending["goal"] + "\nClarification question: " + pending["question"] + "\nYour answer: " + answer
            return Command("clarified_task", goal, json.dumps(source))
        if command.kind not in {"choose_control", "confirm_suggestion"}:
            self.pending_question = None
        return command

    def close(self):
        ingress = getattr(self, 'ingress', None)
        if ingress is not None:
            ingress.close()
        control = getattr(self, '_control', None)
        if control is not None:
            control.close()
        blender_jobs = getattr(self, '_blender_jobs', None)
        if blender_jobs is not None:
            blender_jobs.close()
        blender_mcp = getattr(self, '_blender_mcp', None)
        if blender_mcp is not None:
            blender_mcp.close()
        spotify_mcp = getattr(self, '_spotify_mcp', None)
        if spotify_mcp is not None:
            spotify_mcp.close()
        from .utility_host import OwnedServer
        watcher = getattr(self, 'whatsapp_watcher', None)
        if watcher is not None:
            watcher.close()
        weather = getattr(self, 'weather_watch', None)
        if weather is not None:
            weather.close()
        learner = getattr(self, 'repo_learner', None)
        if learner is not None:
            learner.close()
        forge = getattr(self, 'ability_forge', None)
        if forge is not None:
            forge.close()  # Stops the builder and its child process; an unfinished build is simply not merged.
        documents = getattr(self, 'documents', None)
        if documents is not None:
            documents.close()  # The session ends: documents asked about are saved to long-term memory.
        eye = getattr(self, 'gods_eye', None)
        if eye is not None:
            eye.close()
        awareness = getattr(self, 'awareness', None)
        if awareness is not None:
            awareness.close()
        projects = getattr(self, 'project_intel', None)
        if projects is not None:
            projects.close()
        intel = getattr(self, 'code_intel', None)
        if intel is not None:
            intel.close()
        cognition = getattr(self, 'cognition', None)
        if cognition is not None:
            cognition.close()
        curator = getattr(self, 'curator', None)
        if curator is not None and curator.thread is not None:
            # Summarise the open conversation into Obsidian, bounded so shutdown never hangs.
            closing = threading.Thread(target=curator.close, name='Jarvis memory close', daemon=True)
            closing.start()
            closing.join(45)
        utility_server=getattr(self,'utility_server',None)
        if isinstance(utility_server,OwnedServer):utility_server.close();self.utility_server=None
        realtime = getattr(self, 'realtime', None)
        if realtime is not None:
            realtime.close()
        anticipation = getattr(self, 'anticipation', None)
        if anticipation is not None:
            anticipation.close()
        evolution = getattr(self, 'self_evolution', None)
        if evolution is not None:
            evolution.close()
        self.skills.close()
        if self.development_tools:
            self.development_tools.close()
        self.cancel()
        if self.gods_eye_view:
            self.gods_eye_view.close()
        self.knowledge.close()
        self.memory.close()
        self.closed.set()
        if self.ui_controls:
            self.ui_controls.close()
        if self.browser_automation:
            self.browser_automation.close()
        if self.thread.is_alive():
            self.thread.join(timeout=3)
        if ingress is not None:
            ingress.close_storage()
        self.brain.client.close()

    def _ui(self):
        if self.ui_controls is None:
            from .ui_controls import UIControls
            self.ui_controls = UIControls(self.desktop, memory=self.ui_memory,
                external_handle=lambda: self.external_handle())
            self.ui_controls.live_app = getattr(self,'live_app',None)
        return self.ui_controls

    def ui_healthy(self):
        return self.ui_controls is None or self.ui_controls.healthy()

    def repair_ui(self):
        return not self.closed.is_set() and (self.ui_controls is None or self.ui_controls.repair())

    def control(self):
        """The control service (browser, Windows apps, vision, files) with island progress and host approvals."""
        if self._control is None:
            from .control.service import ControlService
            from .control.settings import load
            from .island_control import IslandProgress

            def approve(action):
                detail = {'action': action.name, 'target': action.goal[:200], 'route': action.route.value,
                          'fields': {k: v for k, v in action.params.items() if k in ('ref', 'url', 'value', 'text', 'target', 'app')}}
                try:
                    from .tools import redact
                    self._approve('control_' + action.name, redact(json.dumps(detail, ensure_ascii=False)),
                                  lambda: action.cancel.cancelled)
                    return True
                except ValueError:
                    return False
            self._control = ControlService(load(self.base, self.config if isinstance(self.config, dict) else None),
                                           approve, IslandProgress(self))
        return self._control

    def _browser(self):
        if self.browser_automation is None:
            from .browser_automation import BrowserAutomation
            self.browser_automation = BrowserAutomation(self.apps, self.base)
            media = self.config.get("media", {}) if isinstance(self.config, dict) else {}
            # Skippable YouTube ads are skipped automatically in Jarvis's own browser unless media.youtube_auto_skip_ads is false.
            self.browser_automation.settings["auto_skip_ads"] = not (isinstance(media, dict) and media.get("youtube_auto_skip_ads") is False)
        from .youtube_chrome import profile_only
        self.browser_automation.settings['youtube_profile_only'] = profile_only(self)
        return self.browser_automation

    def browser_healthy(self):
        return self.browser_automation is None or self.browser_automation.healthy()

    def repair_browser(self):
        return not self.closed.is_set() and (self.browser_automation is None or self.browser_automation.repair())

    def _suggest(self):
        if self.projects.pending and time.monotonic() - self.projects.pending["time"] >= 180:
            self.projects.pending = None
        if (self.pending_open and time.monotonic() - self.pending_open["time"] < 45) or self.projects.pending:
            return
        if time.monotonic() > self.suggest_until:
            self.suggest_enabled = False
        if not self.suggest_enabled or self.dictation_active or time.monotonic() < self.next_suggestion:
            return
        self.next_suggestion = time.monotonic() + 10
        generation = self.generation
        cancelled = lambda: (self.closed.is_set() or generation != self.generation
                             or not self.suggest_enabled or not self.queue.empty())
        try:
            question = self._ui().suggest(cancelled)
            if question and not cancelled():
                self.report("question", question)
        except Exception:
            # A background suggestion must not interrupt explicit commands.
            self.next_suggestion = time.monotonic() + 30

    def _path(self, name):
        from .commands import filename
        if filename(name) != name:
            raise ValueError("Invalid filename")
        path = self.root / name
        if path.is_symlink() or path.resolve().parent != self.root:
            raise ValueError("File must be directly inside the configured JarvisFiles folder.")
        return path

    def _answer_document(self, document, question):
        from .file_drop import card
        self.report("media_card", card("thinking", document.name, question[:110]))
        try:
            reply = self.documents.answer(question, document)
            self.report("answer", reply)
            self.report("media_card", card("happy", document.name, question[:110], "Answered from the document"))
        except Exception as exc:
            self.report("answer_error", "I couldn't answer from " + document.name + ": " + str(exc)[:200])
            self.report("media_card", card("sad", document.name, str(exc)[:110]))

    def request_demonstration(self, action_name, handle, cancelled=lambda: False):
        """Show Me Once: ask by voice, record one consented click in that window, keep it for verification."""
        settings = self.config.get('demonstration', {}) if isinstance(self.config, dict) else {}
        if not settings.get('enabled', False):
            return None
        from .demonstration import DemonstrationSession
        session = DemonstrationSession(self.base, self._approve, lambda text: self.report('spoken_reply', text))
        try:
            session.request(str(action_name)[:80], handle, cancelled)
            session.start_hook(cancelled=cancelled)
            steps = session.pump(timeout=90, cancelled=cancelled)
        except ValueError as exc:
            self.report('repair', 'Demonstration not recorded: ' + str(exc)[:200])
            return None
        finally:
            if session.hook is not None or session.state.get('status') == 'recording':
                session.stop('cancelled' if cancelled() else 'failed')
        if session.state.get('status') != 'complete':
            self.report('spoken_reply', 'No completed demonstration was recorded.')
            return None
        self.report('spoken_reply', ('Thanks. I recorded that ' + str(action_name)[:60] + ' action and will verify it before '
                                     'trusting it.') if steps else 'No demonstration was recorded.')
        return session

    def _approve(self, kind, detail, cancelled):
        if self.approval_handler is None:
            raise ValueError("Open the Jarvis app to approve this action.")
        self.approvals_waiting += 1  # "approve" / "don't send" by voice answers the card too.
        try:
            approved = not cancelled() and self.approval_handler(kind, detail, cancelled) is True and not cancelled()
        finally:
            self.approvals_waiting -= 1
        if not approved:
            raise ValueError("Action cancelled; approval was not given.")

    def start_background_memory(self):
        """Long-term memory curator, repository learning and bad-weather watch (all off the response path)."""
        if self.curator.enabled:
            self.curator.start()
        if self.repo_learner.enabled:
            self.repo_learner.start()
        if self.ability_forge.enabled:
            self.ability_forge.start()  # Resumes builds a quit interrupted.
        if self.gods_eye.enabled:
            self.gods_eye.start()  # God's Eye server plus the 25-mile side-thread feed and its alerts.
        self.cognition.start()  # The cognitive loop (docs/cognitive-architecture.md).
        self.awareness.start()  # Event-driven awareness; submits only through the durable queue.
        settings = self.config.get("weather_alerts", {})
        if settings.get("enabled", True):
            from .weather_watch import WeatherWatch
            self.weather_watch = WeatherWatch(self, settings).start()

    def start_whatsapp_watch(self):
        """New-message and incoming-call watcher (config whatsapp.watch_messages / watch_calls)."""
        settings = self.config.get("whatsapp", {})
        if settings.get("enabled", True) and (settings.get("watch_messages", True) or settings.get("watch_calls", True)):
            from .whatsapp import Watcher
            self.whatsapp_watcher = Watcher(self, float(settings.get("poll_seconds", 2))).start()

    def _task_folder(self, folder_name, cancelled):
        from .clarification import TaskClarification
        from .catalog import AmbiguousName
        folder_name = folder_name.strip()
        if folder_name.casefold() in {"here", "this folder", "current folder", "the open folder", "selected folder"}:
            try:
                ui = self._ui()
                return ui.runner({"operation": "folder", "handle": ui._handle(), "owner_pid": os.getpid()}, cancelled)["folder"]
            except ValueError as exc:
                raise TaskClarification("Which destination folder should I use? Say Downloads or a full folder path. " + str(exc), "folder") from exc
        if folder_name:
            try:
                return self.catalog.resolve(folder_name, "folder")
            except ValueError as exc:
                if not isinstance(exc, AmbiguousName):
                    matches = self.memory.project_matches(folder_name)
                    if len(matches) == 1:
                        return matches[0]
                    if len(matches) > 1:
                        exc = AmbiguousName(folder_name, matches)
                question = "Which destination folder should I use? Say its full path. " + str(exc)
                error = TaskClarification(question, "folder")
                error.choices = exc.matches if isinstance(exc, AmbiguousName) else []
                if error.choices:
                    error.args = ("Which folder? " + "; ".join(f"{i}. {path}" for i, path in enumerate(error.choices, 1)),)
                raise error from exc
        raise TaskClarification("Name a destination folder or select one in File Explorer.", "folder")

    def _resolve_project(self, name):
        from .catalog import AmbiguousName
        matches = self.memory.project_matches(name)
        if len(matches) > 1:
            raise AmbiguousName(name, matches)
        return Path(matches[0]) if matches else self.projects.resolve(name)

    @timed_task  # Upgrade v2 timing ledger (flag telemetry.timing_ledger, default off).
    def execute(self, command, cancelled=lambda: False):
        """Run one command; after a task, Jarvis's own browser tabs are closed (unless showing the page was the task)."""
        try:
            return self._execute_command(command, cancelled)
        finally:
            control = getattr(self, '_control', None)
            if command.kind == "task" and control is not None:
                try:
                    control.end_task(command.value)
                except Exception:
                    pass  # Tidying tabs must never change the task's outcome.

    def _execute_command(self, command, cancelled=lambda: False):
        """Brain shadow hook (neural.mode shadow; off by default), then the audited legacy path."""
        from .flags import enabled as flag_enabled
        if command.kind in {'task','ask'} and re.match(r'^\s*lab (?:audit integration|memory wire|export|source drive|portal read|read long|background|choose|jobs)\b',command.value,re.I):
            from .neural import brain_mode
            if not flag_enabled(getattr(self,'config',{}),'lab','enabled') or brain_mode(getattr(self,'config',{}))!='on':
                raise ValueError('Lab integration inspection requires the enabled Lab and existing brain; no planner fallback')
        if command.kind in {'task','ask'} and re.match(r'^\s*lab optimize\b',command.value,re.I) and not (
                flag_enabled(getattr(self,'config',{}),'lab','enabled') and flag_enabled(getattr(self,'config',{}),'lab','sim')):
            raise ValueError('Lab optimization is disabled; queued studies never fall back to the general planner')
        if flag_enabled(getattr(self, 'config', {}), 'lab', 'enabled'):
            from .discovery.integration import route_command
            from .discovery.speech_units import normalize_command
            command = normalize_command(command)
            command = route_command(command)
            from .discovery.c1 import route_command as c1_route
            command = c1_route(command)
            from .discovery.c2 import route_command as c2_route
            command = c2_route(command)
            from .discovery.c3 import route_command as c3_route
            command = c3_route(command)
            from .discovery.c4 import route_command as c4_route
            command = c4_route(command)
            from .discovery.d import route_command as d_route
            command = d_route(command)
            from .discovery.d2 import route_command as d2_route
            command = d2_route(command)
        if command.kind in {"task", "open", "run_command", "click_control", "write_text", "compose_text"}:
            from .request_safety import refusal
            refused = refusal(command.value)  # Before the brain or any plan: no step is ever tried.
            if refused:
                raise ValueError(refused)
        from .neural.service import act, shadow_begin, shadow_end
        if command.kind == "task":
            answer = act(self, command.value, cancelled)  # Brain mode on and a known workflow; else None.
            if answer is not None:
                return answer
        goal_id = shadow_begin(self, command.value) if command.kind == "task" else None
        if goal_id is None:
            return self._execute_audited(command, cancelled)
        outcome = "failed"
        try:
            result = self._execute_audited(command, cancelled)
            outcome = "cancelled" if cancelled() else "completed"
            return result
        finally:
            shadow_end(goal_id, outcome)

    def _execute_audited(self, command, cancelled=lambda: False):
        """Audit outer direct commands without duplicating nested task execution."""
        if command.kind in {"task", "open", "run_command", "click_control", "write_text", "compose_text"}:
            from .request_safety import refusal
            refused = refusal(command.value)  # Before planning or opening anything: no step is ever tried.
            if refused:
                raise ValueError(refused)
        projects, ingress = getattr(self, "project_intel", None), getattr(self, "ingress", None)
        if projects is not None and ingress is not None:
            # A project task superseded by a newer requirement version is refused before it writes anything.
            projects.dispatch_guard(getattr(ingress.scheduler.local, "identity", None))
        local = getattr(self, "_learning_local", None)
        if local is None or getattr(local, "active", False):
            return self._execute(command, cancelled)
        local.active = True
        local.observation = None
        from .experience_memory import observe_conditions
        initial_conditions = observe_conditions(self)
        before = self.task_state.snapshot()
        result, status = None, "completed"
        cognition = getattr(self, "cognition", None)
        try:
            run = lambda: self._execute(command, cancelled)
            result = cognition.act(command, run) if cognition is not None else run()  # Predict, act, evaluate, feed back.
            if cancelled():
                status = "cancelled"
            return result
        except Exception as exc:
            result, status = str(exc), "cancelled" if cancelled() else "failed"
            raise
        finally:
            local.active = False
            after = self.task_state.snapshot()
            # TaskState.finish already recorded a new managed task, including errors.
            if (after or {}).get("started_at") == (before or {}).get("started_at"):
                checkpoints = [{"stage": "action_attempted", "action": command.kind,
                                "target": command.value}]
                outcome = local.observation
                if outcome:
                    checkpoints.append({'stage': 'outcome_observed', 'action': command.kind,
                                        'source': outcome['source'], 'evidence': outcome['evidence']})
                    # The named target may differ from the foreground observed before dispatch.
                    initial_conditions = {**outcome['conditions'],
                        **({'tool_fingerprint': initial_conditions['tool_fingerprint']}
                           if initial_conditions.get('tool_fingerprint') else {})}
                    if outcome.get('verified') and status == 'completed':
                        checkpoints.append({'stage': 'goal_verified', 'source': outcome['source'],
                                            'evidence': outcome['evidence']})
                self.skills.safe_record({"goal": command.kind.replace('_', ' ') + ' ' + command.value,
                    "kind": command.kind, "status": status, "result": result,
                    'conditions': initial_conditions, "checkpoints": checkpoints})

    def _execute(self, command, cancelled=lambda: False):
        from .commands import Command
        if cancelled():
            return
        if command.kind == 'cloud_control':
            from .hybrid_inference import control
            if command.value == 'offline': self.knowledge.cancel()
            return control(self.base, command.value)
        if (command.kind in {"spotify_control", "spotify_volume"} and command.extra == "auto") or (
                command.kind == "click_control" and command.extra == "click" and command.value in {"play", "pause"}
                and media_session_open(self)):
            # No service named: control whichever of Spotify/YouTube is actually playing.
            from .media_player import resolve
            command = resolve(self, command)
            self.media_resolved = command  # The island card shows the service that was actually controlled.
        from .spotify_host import route as spotify_route
        from .blender_host import route as blender_route
        handled, blender_evidence = blender_route(self, command, cancelled)
        if handled:
            return blender_evidence
        handled, spotify_evidence = spotify_route(self, command, cancelled)
        if handled:
            return spotify_evidence
        if command.kind == "media_control" and not command.extra:
            # "pause", "next", "play it again": whichever service is playing (or Jarvis last played on).
            from .media_player import active_service
            if active_service(self) == "spotify":
                from .spotify import control
                if command.value == "restart":
                    control("seek_-36000", cancelled)
                    return "Playing it again from the start on Spotify."
                return control(command.value, cancelled)
            command = Command("media_control", command.value, "youtube")
        if command.kind in {'windows_catalog', 'windows_command'}:
            from .windows_commands import catalog, search, execute as windows_execute
            if command.kind == 'windows_catalog':
                return json.dumps(search(command.value) if command.value != '.' else {
                    'commands':493, 'categories':sorted({r['category'] for r in catalog()}),
                    'usage':'search windows commands camera; windows command 1; windows command 137 {"path1":"D:\\notes.txt"}'},ensure_ascii=False)
            return windows_execute(self,json.loads(command.value),json.loads(command.extra or '{}'),cancelled)
        if command.kind == 'island_choice':
            from .island_choices import resolve
            return self.execute(resolve(self, command.extra, int(command.value)), cancelled)
        if command.kind == 'island_control_choice':
            from .island_choices import snapshot
            current = snapshot(self)
            if not current or current['token']!=command.extra or current['kind']!='control':
                raise ValueError('Those choices changed or expired. Get a fresh list.')
            from .island_choices import dismiss
            dismiss(self, command.extra)  # Revalidated against the live window; now the card is answered.
            return self._ui().execute(Command('choose_control',str(int(command.value)+1),'island_bound'),cancelled)
        if command.kind == "open" and command.value.casefold() in {"jarvis browser", "automation browser"}:
            return str(self._browser().request("reset", cancelled))
        if command.kind == 'open':
            from .windows_commands import match as windows_match, execute as windows_execute
            ident=windows_match('open '+command.value)
            # Websites always open in Google Chrome, never the Windows default browser; YouTube uses the
            # Jarvis-controlled Chrome so "select the second video" and playback controls can act on that page.
            site = {87: 'google', 88: 'youtube', 89: 'gmail', 90: 'github', 91: 'drive.google.com', 92: 'chatgpt'}.get(ident)
            if site:
                from .commands import Command
                return self._execute(Command('browse', site, 'chrome'), cancelled)
            if ident and ident<=94 and command.value.casefold() not in self.apps:
                self.open_target_pending=True
                self.typing_failed=True
                return windows_execute(self,[ident],{},cancelled)
        if command.kind == "select_context":
            # "play the second one / third playlist / number 3": the exact item from the YouTube results Jarvis showed.
            from .media_player import play_result, recent_results
            ordinal, _, category = command.value.partition(":")
            youtube_last = getattr(self, "last_media_search", None) == "youtube"
            if (recent_results(self) is not None and (ordinal.isdigit() or ordinal == "last")
                    and (category in {"playlist", "video", "result", "one"} or (category == "track" and youtube_last))):
                return play_result(self, -1 if ordinal == "last" else int(ordinal), category, cancelled)
        from .youtube_chrome import profile_only as youtube_profile_only
        if (command.kind == "media_control" and command.extra == "youtube"
                and (getattr(self, "youtube_target", "") == "user_chrome"
                     or youtube_profile_only(self))):
            from .media_player import control_user_chrome
            return control_user_chrome(self, command.value, cancelled)
        browser = getattr(self, "browser_automation", None)
        if browser is not None and command.kind in {"context_search", "media_search", "media_control", "select_context", "click_control"}:
            handle = self.external_handle() or (self.desktop.user.GetForegroundWindow() if self.desktop else None)
            owned_player = (command.kind == "media_control" and command.extra == "youtube"
                            and getattr(self, "last_media", None) == "youtube" and "youtube.com/watch" in browser.last_url)
            if (owned_player or browser.owns_handle(handle)) and "youtube.com" in browser.last_url:
                if command.kind == "media_search" and command.extra == "youtube":
                    from .media_player import search_youtube
                    return search_youtube(self, command.value, cancelled)
                if command.kind == "context_search":
                    return browser.request("search", cancelled, value=command.value)["message"]
                if command.kind == "select_context":
                    ordinal, category = command.value.split(":", 1)
                    if ordinal.isdigit() and category in {"video", "result"}:
                        return browser.request("select_video", cancelled, value="", position=int(ordinal))["message"]
                if command.kind == "media_control" and command.extra == "youtube":
                    return browser.request("control", cancelled, value=command.value)["message"]
                if command.kind == "click_control" and command.value.casefold() in {"play", "pause", "mute", "unmute"}:
                    return browser.request("control", cancelled, value=command.value.casefold())["message"]
        if command.kind == "clarification_blocked":
            return command.value
        if command.kind == "clarified_task":
            self.resume_source = json.loads(command.extra)
            try:
                return self.execute(Command("task", command.value), cancelled)
            finally:
                self.resume_source = None
        if command.kind == "toolkit":
            from .tools import ToolRegistry
            params = json.loads(command.extra)
            self.task_active = True
            self.task_state.start(command.value, "toolkit")
            try:
                result = ToolRegistry(self).execute({"action": command.value,
                    "value": params.get("value", "."), "folder": params.get("folder", ""),
                    "content": params.get("content", "")}, cancelled).evidence
                self.task_state.finish("completed", result)
                return result
            except Exception as exc:
                self.task_state.finish("cancelled" if cancelled() else "failed", exc)
                raise
            finally:
                self.task_active = False
        pending_project = self.projects.pending
        if pending_project and time.monotonic() - pending_project["time"] < 180:
            selected = None
            if command.kind == "choose_control":
                index = int(command.value) - 1
                if 0 <= index < len(pending_project["choices"]):
                    selected = pending_project["choices"][index]
                else:
                    raise ValueError("That project number is not in the list.")
            elif command.kind in {"task", "open", "open_project", "open_folder"}:
                from .names import rank
                names = [path.name for path in pending_project["choices"]]
                matched = rank(command.value.removeprefix("project "), names)
                choices = [path for path in pending_project["choices"] if path.name in matched]
                if len(choices) == 1:
                    selected = choices[0]
            if selected:
                self.projects.pending = None
                self.report("question", "")
                return self._open_project(selected, cancelled)
        elif pending_project:
            self.projects.pending = None
        if command.kind == "resume_task":
            source = self.task_state.unfinished(automatic=command.extra == "automatic")
            if not source:
                return "No interrupted task needs resuming."
            blocker = self.task_state.resume_blocker(source)
            if blocker:
                self.report("repair", "Retained task: " + source["goal"] + ". " + blocker)
                return "Task paused: " + blocker
            self.report("repair", "Resuming saved goal from fresh state: " + source["goal"])
            self.resume_source = source
            try:
                return self.execute(Command(source["kind"], source["goal"], source.get("project") or ""), cancelled)
            finally:
                self.resume_source = None
        if command.kind == "task":
            from .deliberation import execution_path
            route = execution_path(command, self.config.get('agent_runtime', {}),
                                   getattr(self, 'apps', {}), bool(getattr(self, 'resume_source', None)))
            self.last_execution_route = route
            engine = getattr(self, 'deliberation', None)
            approach = None
            decision_id = None
            if command.extra == 'approved_plan':
                approach = getattr(self, '_agreed_approach', None)
                decision_id = getattr(self, '_agreed_decision_id', None)
                self._agreed_approach = None
                self._agreed_decision_id = None
            elif (engine is not None and getattr(engine, 'enabled', False) and not self.pending_question
                  and not getattr(self, 'resume_source', None) and route['path'] == 'DEEP'):
                proposal = self._form_task_opinion(command, cancelled)
                if proposal is not None:
                    return proposal  # Recommendation voiced; waiting for the user's go-ahead before acting.
                approach = getattr(self, '_agreed_approach', None)
                self._agreed_approach = None
            self.pending_open = None
            self.projects.pending = None
            self.last_created = None
            self.last_modified = None
            self.last_deleted = None
            self.last_command = None
            if self.ui_controls:
                self.ui_controls.clear_pending()
            self.report("question", "")
            self.task_active = True
            owned_task_id = ''  # A failed checkpoint start must not finish an older task.
            try:
                owned_task_id = self.task_state.start(command.value, "task")
                self.task_state.checkpoint('executive_route', source='deterministic_grammar',
                                           evidence=route['path'] + ':' + route['reason'])
                result = None
                if self.config.get('agent_runtime', {}).get('direct_execution', False):
                    from .direct_execution import run as run_direct
                    result = run_direct(self, command.value, cancelled)
                if result is None and self.config.get("agent_runtime", {}).get("fast_workflows", False):
                    from .fast_workflows import run
                    result = run(self, command.value, cancelled)
                if result is None:
                    result = (self.brain.run(command.value, cancelled, approach=approach) if approach
                              else self.brain.run(command.value, cancelled))
                from .gmail_workflows import UnreadSearchResult
                paused = result and not isinstance(result, UnreadSearchResult) and any(word in result.casefold() for word in
                    ("paused", "not verified", "could not be verified", "playback is not active", "stopped", "multiple play buttons"))
                self.task_state.finish("paused" if paused else "completed", result, task_id=owned_task_id)
                durable = self.task_state.snapshot()
                if durable.get('task_id', durable.get('started_at')) == owned_task_id and durable.get('status') == 'paused':
                    paused = True
                    result = durable['result']
                if decision_id is not None and engine is not None:
                    engine.record_outcome(decision_id, not paused, (result or "")[:160])
                if paused and engine is not None and getattr(engine, 'enabled', False) and command.extra != 'approved_plan' and not cancelled():
                    result = self._suggest_recovery(command.value, result, cancelled)
                return result
            except Exception as exc:
                from .clarification import TaskClarification
                if isinstance(exc, TaskClarification) and not cancelled():
                    self.task_state.finish("paused", exc, task_id=owned_task_id)
                    self.pending_question = {"time": time.monotonic(), "goal": command.value,
                        "question": str(exc), "slot": exc.slot, "choices": getattr(exc, "choices", []), "source": self.task_state.snapshot()}
                    self.report("question", str(exc))
                    self.report("spoken_reply", str(exc))
                    return "Task paused, waiting for your answer: " + str(exc)
                self.task_state.finish("cancelled" if cancelled() else
                    "paused" if str(exc).startswith("Task paused") else "failed", exc, task_id=owned_task_id)
                raise
            finally:
                self.task_active = False
        if command.kind == "project_step":
            return self.project_intel.run_step(command.value, cancelled)
        if command.kind == "code_task":
            from .coder import Coder
            selected=bool(command.extra and Path(command.extra).is_absolute())
            project = Path(command.extra).resolve(strict=True) if selected else self._resolve_project(command.extra)
            self.task_active = True
            try:
                self.task_state.start(command.value, "code_task", project)
                projects=getattr(self,'project_intel',None)
                ingress=getattr(self,'ingress',None)
                from .project_intel import ProjectIntelligence
                from .task_ingress import TaskIngress
                reused=projects.verified_objective_checkpoint(getattr(ingress.scheduler.local,'identity',None)) if isinstance(projects,ProjectIntelligence) and isinstance(ingress,TaskIngress) else None
                if reused:
                    self.task_state.finish('completed',reused)
                    return reused
                coder = Coder(self, self.brain.client)
                intel = getattr(self, 'code_intel', None)
                if intel is not None and intel.enabled:
                    # Memory-first: saved repository knowledge and the code library now; online research runs in
                    # parallel on the queue's research lane and reaches the coder between turns.
                    try:
                        coder.reference_repositories = [ref for _, name, _ in self.repo_learner.relevant(command.value)
                                                        for ref in [self.repo_learner.reference(name, command.value)] if ref][:2]
                    except Exception:
                        coder.reference_repositories = []
                    try:
                        intel.prepare(project, command.value, cancelled=cancelled)
                    except Exception as exc:
                        self.report("warning", "Code intelligence unavailable for this task: " + str(exc)[:160])
                else:
                    # Learned repositories for this kind of task: saved memory first, otherwise GitHub (then saved).
                    try:
                        coder.reference_repositories = self.repo_learner.prepare(command.value, cancelled)
                    except Exception as exc:
                        coder.reference_repositories = []
                        self.report("warning", "Coding without repository references: " + str(exc)[:160])
                try:
                    result = coder.run(project, command.value, cancelled, selected=selected)
                except Exception:
                    if intel is not None and intel.enabled:
                        intel.cancel_for(project, 'coding task ended without success')
                    raise
                if intel is not None and intel.enabled:
                    try:
                        intel.after_coding(project, command.value, result)
                    except Exception as exc:
                        self.report("warning", "Verified code memory was not updated: " + str(exc)[:160])
                if result and "stopped" not in result.casefold() and 'in VS Code.' not in result and re.search(
                        r'\b(?:vs ?code|visual studio code)\b', command.value, re.I):
                    # The user asked for VS Code: show the finished project there, in its own window (never
                    # --reuse-window: that replaced whatever project the user had open).
                    try:
                        from .app_adapters import vscode
                        vscode(['--new-window', str(project)], cancelled)
                        result += '\nOpened ' + str(project) + ' in VS Code.'
                    except Exception as exc:
                        self.report("warning", "VS Code did not open the project: " + str(exc)[:160])
                self.task_state.finish("paused" if result and "stopped" in result.casefold() else "completed", result)
                return result
            except Exception as exc:
                self.task_state.finish("cancelled" if cancelled() else "failed", exc)
                raise
            finally:
                self.task_active = False
        self.report("question", "")
        if command.kind == "show_command_prompt":
            self.report("show_command_prompt", "")
            return "Opened Jarvis command prompt"
        if command.kind == "project_recent":
            path, remembered = self.projects.last()
            source = "The last project I opened for you" if remembered else "The most recently active project folder I found"
            return f"{source} is {path.name} at {path}. Say open project {path.name} to open it."
        if command.kind == "project_list":
            choices = self.projects.list()
            if not choices:
                raise ValueError("No project folders found. Add their parent folders to project_roots in config.json.")
            self.projects.pending = {"time": time.monotonic(), "choices": choices}
            message = "Recent project folders (pending work is not inferred): " + "; ".join(f"{i}. {p.name}" for i, p in enumerate(choices, 1)) + ". Say a project name or option number."
            self.report("question", message)
            return message
        if command.kind == "open_project_root":
            root = next((Path(raw) for raw in self.projects.roots if Path(raw).parent != Path(raw) and Path(raw).is_dir()), None)
            if root is None:
                raise ValueError("No configured project folder is available.")
            os.startfile(str(root))
            self.catalog.folders.record_open(str(root), 'project root')
            return f"Opened {root}"
        if command.kind == "open_project":
            return self._open_project(self._resolve_project(command.value), cancelled)
        if command.kind == "gods_eye_view":
            from .browser import browser_args
            from .gods_eye_view import GodsEyeView
            if self.gods_eye_view is None:
                self.gods_eye_view = GodsEyeView()
            url = self.gods_eye_view.start(cancelled)
            if cancelled():
                return
            subprocess.Popen([*browser_args(self.apps, command.extra or "chrome"), url], shell=False)
            self.open_target_pending = self.typing_failed = True
            if self.desktop:
                self.desktop.target = None
            return f"Opened God's Eye View in {command.extra or 'chrome'}. Its public live data is available without an AI API key."
        if command.kind == "choose_control" and self.pending_open:
            pending, self.pending_open = self.pending_open, None
            if time.monotonic() - pending["time"] > 45:
                raise ValueError("Those file/app choices expired. Repeat the open command.")
            index = int(command.value) - 1
            if not 0 <= index < len(pending["choices"]):
                raise ValueError("That number is not in the list.")
            return self.execute(pending["choices"][index], cancelled)
        self.pending_open = None
        if command.kind in {"click_control", "select_context", "choose_control", "list_controls", "confirm_suggestion", "suggest_control", "forget_ui_memory"}:
            brain = getattr(self, 'brain', None)
            fallback = getattr(brain, 'visual_fallback', None)
            if command.kind == 'click_control' and fallback is not None and fallback.enabled is True:
                from .targeting import scoped_matches
                ui = self._ui()
                # Only a read-only preflight can select the fallback. Never catch an action failure here.
                try:
                    handle = ui._handle()
                    snapshot = ui.runner({'operation': 'list', 'handle': handle, 'owner_pid': os.getpid()}, cancelled)
                    missing = not scoped_matches(snapshot.get('controls', []), command.value)
                except ValueError:
                    missing = True
                if missing:
                    return self.execute(Command('task', 'Click ' + command.value), cancelled)
            result = self._ui().execute(command, cancelled)
            if command.kind == "suggest_control" or (command.kind == "confirm_suggestion" and command.value == "no"):
                self.report("question", result)
            return result
        if self.ui_controls:
            self.ui_controls.clear_pending()
        if command.kind == "close_app":
            from .control.backends import pc_backend
            if pc_backend(getattr(self, 'config', {})) == 'agent_desktop' and command.value.lower() not in ('this app', 'it'):
                from .control.pc.fast_paths import run as pc_fast_path
                closed = pc_fast_path(f'close {command.value}', lambda kind, detail: False)
                if closed is not None:
                    return closed  # graceful close through the app's own Close button, read back (live C08)
            from .desktop_tasks import close_app
            from .task_state import TaskState
            outcome = {}
            result = close_app(self.desktop, self.apps, command.value, cancelled, observed=outcome.update)
            if outcome:
                local = getattr(self, '_learning_local', None)
                if local is not None:
                    local.observation = outcome
                if isinstance(getattr(self, 'task_state', None), TaskState):
                    self.task_state.checkpoint('outcome_observed', action='close_app',
                        source=outcome['source'], evidence=outcome['evidence'])
            return result
        if command.kind == "create_in_folder":
            from .desktop_tasks import write_new_file
            data = json.loads(command.extra)
            folder = self._task_folder(data["folder"], cancelled)
            path = write_new_file(folder, command.value, data["content"], cancelled)
            self.last_created = (path, data["content"]) if path else None
            return f"Created {path} and wrote {len(data['content'])} characters" if path else "File task cancelled"
        if command.kind == "modify_in_folder":
            from .desktop_tasks import modify_text_file
            data = json.loads(command.extra)
            folder = self._task_folder(data["folder"], cancelled)
            path = modify_text_file(folder, command.value, data.get("find", ""), data["content"], cancelled)
            self.last_modified = path
            return f"Modified {path}" if path else "File edit cancelled"
        if command.kind == "delete_in_folder":
            from .commands import filename
            folder = Path(self._task_folder(command.extra, cancelled)).resolve(strict=True)
            path = folder / filename(command.value)
            if path.is_symlink() or path.resolve().parent != folder or not path.is_file():
                raise ValueError("Only an existing, individually named regular file can be deleted.")
            before = path.stat()
            self._approve("delete", str(path), cancelled)
            if path.is_symlink() or not path.is_file() or path.stat().st_size != before.st_size or path.stat().st_mtime_ns != before.st_mtime_ns:
                raise ValueError("The file changed while awaiting approval; nothing was deleted.")
            if self.recycler is None:
                from send2trash import send2trash
                self.recycler = send2trash
            self.recycler(str(path))
            self.last_deleted = path
            return f"Moved {path} to Recycle Bin"
        if command.kind == "run_command":
            command_text = command.value.strip()
            if not command_text or len(command_text) > 2000 or "\n" in command_text or "\r" in command_text:
                raise ValueError("Enter one command on a single line (maximum 2,000 characters).")
            self._approve("command", command_text, cancelled)
            from .coding_processes import Processes
            from uuid import uuid4
            run=Path(self.base)/'.jarvis-runtime/commands'/uuid4().hex;run.mkdir(parents=True)
            commands=Processes(self.root,run,self.report,cancelled)
            try:
                result=commands.start(['cmd.exe','/d','/s','/c',command_text],timeout_seconds=60,trusted=True)
                chunks=[result['output']]
                while result['running']:
                    result=commands.poll(result['session_id']);chunks.append(result['output'])
                output=''.join(chunks)[-12000:];exit_code=result['exit_code']
            finally:commands.close()
            self.report("command_output", f"> {command_text}\n{output}\nExit code: {exit_code}")
            self.last_command = (command_text, exit_code, output[-2000:])
            return f"Command finished with exit code {exit_code}"
        if command.kind == "spotify_control":
            from .spotify import control
            return control(command.value, cancelled)
        if command.kind == "media_control":
            from .media_ui import control
            if command.extra == 'spotify':
                from .spotify import control as spotify_control, volume
                if command.value in {'play', 'pause', 'next', 'previous', 'status', 'shuffle_on', 'shuffle_off', 'repeat_off', 'repeat_one', 'repeat_all'} or command.value.startswith('seek_'):
                    return spotify_control(command.value, cancelled)
                if command.value in {'mute', 'unmute'} or command.value.startswith('volume_'):
                    return volume(command.value.removeprefix('volume_'), cancelled)
            return control(self._ui(), command.extra, command.value, cancelled)
        if command.kind == 'context_search':
            from .media_ui import snapshot_for, platform_of
            platform = None
            try:
                _, current = snapshot_for(self._ui(), cancelled)
                platform = platform_of(current)
            except ValueError:
                if cancelled():
                    return
            return self.execute(Command('media_search', command.value, platform), cancelled) if platform else self.execute(Command('browser_search', command.value, 'chrome'), cancelled)
        if command.kind == "spotify_volume":
            from .spotify import volume
            return volume(command.value, cancelled)
        if command.kind == "spotify_search":
            from .spotify import search
            return search(command.value, cancelled)
        if command.kind == "spotify_open_playlist":
            return self.execute(Command("task", f"Open playlist {command.value} on Spotify"), cancelled)
        if command.kind in {"whatsapp_send", "whatsapp_reply"}:
            from . import whatsapp
            data = whatsapp.request_data(command.value, command.extra or "{}")
            self.task_state.start(command.kind.replace("_", " ") + " " + command.value, command.kind)
            try:
                if command.kind == "whatsapp_send":
                    return whatsapp.send_message(self, command.value, data.get("instruction", ""), bool(data.get("verbatim")), cancelled)
                if data.get("auto"):
                    return whatsapp.auto_reply(self, command.value, data.get("preview", ""), cancelled)
                return whatsapp.reply_unread(self, command.value, data.get("instruction", ""), cancelled)
            except whatsapp.WhatsAppError as exc:
                self.report("media_card", whatsapp.card("error", command.value or "WhatsApp", str(exc)[:90]))
                raise
        if command.kind in {"memory_save", "memory_forget", "memory_list", "memory_conversations"}:
            from .memory_curator import execute as memory_execute
            answer = memory_execute(self, command)
            if command.kind == "memory_list" and not command.value:
                profile = self.memory.profile_text()
                basics = [line[2:] for line in profile.splitlines() if line.startswith("- ")][:6]
                if basics:
                    answer = "From your profile: " + "; ".join(basics) + ". " + answer
            return answer
        from .intent_handlers import QUEUED as INTENT_QUEUED
        if command.kind in INTENT_QUEUED:
            from .intent_handlers import execute as intent_execute
            return intent_execute(self, command, cancelled)
        if command.kind in {"gods_eye_show", "gods_eye_explain", "gods_eye_status", "gods_eye_update", "gods_eye_cameras"}:
            from .gods_eye import execute as gods_eye_execute
            return gods_eye_execute(self, command, cancelled)
        if command.kind in {"repo_learn", "repo_list", "repo_explain", "repo_forget"}:
            from .repo_learning import execute as repo_execute
            return repo_execute(self, command, cancelled)
        from .documents import KINDS as DOCUMENT_KINDS
        if command.kind in DOCUMENT_KINDS:
            from .documents import execute as document_execute
            return document_execute(self, command, cancelled)
        if command.kind == "file_drop":
            from .file_drop import parse_paths, start
            start(self, parse_paths(command.value))
            return ""
        from .repo_abilities import KINDS as ABILITY_KINDS
        if command.kind in ABILITY_KINDS:
            from .repo_abilities import execute as ability_execute
            return ability_execute(self, command, cancelled)
        if command.kind == "api_health":
            from .capability_guide import check_apis
            return check_apis(self, cancelled)
        if command.kind == "weather_alerts":
            from .weather_watch import WeatherWatch
            watch = self.weather_watch or WeatherWatch(self, self.config.get("weather_alerts", {}))
            return watch.summary()
        if command.kind == "messenger_send":
            from .messengers import send
            return send(self, command.value, json.loads(command.extra or "{}"), cancelled)
        if command.kind == "play_media":
            # Search, choose, play and verify directly (no planning model); see media_player.py.
            from .media_player import play
            return play(self, command.value, command.extra or None, cancelled)
        if command.kind == "media_search":
            if command.extra == "spotify":
                from .spotify import search
                result = search(command.value, cancelled)
                self.open_target_pending = self.typing_failed = True
                if self.desktop:
                    self.desktop.target = None
                return result
            if command.extra == "youtube":
                # Your Chrome profile first (media.youtube_browser), Jarvis's browser as fallback; results are remembered.
                from .media_player import search_youtube
                return search_youtube(self, command.value, cancelled)
            from .browser import browser_args, music_search_url
            from .media_ui import search_current
            current = search_current(self._ui(), 'youtube', command.value, cancelled)
            if current is not None:
                return current
            url = music_search_url(command.value, command.extra)
            args = browser_args(self.apps, "chrome")
            if cancelled():
                return
            subprocess.Popen([*args, url], shell=False)
            self.open_target_pending = self.typing_failed = True
            if self.desktop:
                self.desktop.target = None
            return f"Opened {command.extra} search for {command.value}; playback has not started yet."
        if command.kind in {"browse", "browser_search"}:
            from .browser import browser_args, url_for
            if command.kind == 'browse':
                from .youtube_chrome import open_requested
                pinned = open_requested(self, command.value, cancelled)
                if pinned is not None:
                    return pinned['message']
            if (command.kind == "browse" and command.value.casefold() == "youtube"
                    and command.extra in {"", "chrome", "google chrome"}):
                from . import youtube_chrome
                profile = youtube_chrome.settings(self)
                if profile is not None:
                    try:
                        youtube_chrome.open_url(self, "https://www.youtube.com/", profile, cancelled)
                        self.last_media, self.youtube_target = "youtube", "user_chrome"
                        return "Opened YouTube in your Chrome."
                    except youtube_chrome.ChromeUnavailable as exc:
                        self.report("brain", "Your Chrome could not open YouTube (" + str(exc)[:100] + "); using Jarvis's browser.")
                if profile is not None or self.config.get("agent_runtime", {}).get("dom_browser", False):
                    self.last_media, self.youtube_target = "youtube", "jarvis"
                    return self._browser().request("navigate", cancelled, value="youtube", new_task=True)["message"]
            args = browser_args(self.apps, command.extra or "chrome")
            url = url_for(command.value, command.kind == "browser_search")
            if cancelled():
                return
            subprocess.Popen([*args, url], shell=False)
            self.open_target_pending = self.typing_failed = True
            if self.desktop:
                self.desktop.target = None
                # Focus the browser so the next observation inspects the page, not the old window.
                from urllib.parse import urlsplit
                from .window_focus import focus_app
                host = (urlsplit(url).hostname or '').removeprefix('www.').split('.')[0]
                hwnd = focus_app(Path(args[0]).name, host, cancelled=cancelled)
                if hwnd:
                    self.desktop.target = hwnd
            return f"Opened {url} in {command.extra or 'chrome'}"
        if command.kind == "open_drive":
            if len(command.value) != 1 or not command.value.isalpha():
                raise ValueError("Invalid drive letter.")
            path = Path(command.value.upper() + ":\\")
            if not path.is_dir():
                raise ValueError(f"Drive {command.value} is not available.")
            os.startfile(str(path))
            self.open_target_pending = self.typing_failed = True
            return f"Opened {path}"
        if command.kind == "create":
            path = self._path(command.value)
            with path.open("x", encoding="utf-8") as file:
                file.write(command.extra)
            from .task_scheduler import ScheduledQueue
            if isinstance(getattr(self, 'queue', None), ScheduledQueue):
                import hashlib
                observed = path.read_bytes()
                expected = command.extra.replace('\n', os.linesep).encode('utf-8')
                if observed != expected:raise ValueError('Created file readback differs; inspect before continuing')
                self.queue.record_effect({'kind':'file','operation':'created','path':str(path),
                    'bytes':len(observed),'sha256':hashlib.sha256(observed).hexdigest(),'verification':'fresh byte readback'})
            return f"Created {command.value}"
        if command.kind == "modify":
            from .desktop_tasks import modify_text_file
            data = json.loads(command.extra)
            path = modify_text_file(self.root, command.value, data["find"], data["content"], cancelled)
            self.last_modified = path
            return f"Modified {path}" if path else "File edit cancelled"
        if command.kind == "rename":
            source, target = self._path(command.value), self._path(command.extra)
            if not source.is_file():
                raise ValueError("Source file does not exist.")
            if target.exists():
                raise ValueError("Destination already exists; no file was overwritten.")
            source.rename(target)
            return f"Renamed {command.value} to {command.extra}"
        if command.kind == "delete":
            path = self._path(command.value)
            if not path.is_file():
                raise ValueError("Only an existing, individually named file can be deleted.")
            before = path.stat()
            self._approve("delete", str(path), cancelled)
            if path.is_symlink() or not path.is_file() or path.stat().st_size != before.st_size or path.stat().st_mtime_ns != before.st_mtime_ns:
                raise ValueError("The file changed while awaiting approval; nothing was deleted.")
            if self.recycler is None:
                from send2trash import send2trash
                self.recycler = send2trash
            self.recycler(str(path))
            self.last_deleted = path
            return f"Moved {command.value} to Recycle Bin"
        if command.kind in {"open_file", "open_folder"}:
            from .catalog import AmbiguousName
            from .commands import Command
            try:
                if command.kind == "open_folder" and not Path(command.value).is_absolute():
                    try:
                        path = self.catalog.resolve(command.value, 'folder', prefer_usage=True)
                    except AmbiguousName:
                        raise
                    except ValueError:
                        from .folder_lookup import folder_request
                        _, drive = folder_request(command.value)
                        if drive:
                            raise
                        path = str(self._resolve_project(command.value))
                else:
                    path = self.catalog.resolve(command.value, command.kind.removeprefix("open_"))
            except AmbiguousName as exc:
                return self._offer_open([Command(command.kind, path) for path in exc.matches[:20]])
            if cancelled():
                return
            os.startfile(path)
            if command.kind == 'open_folder':
                self.catalog.folders.record_open(path, command.value)
            self.open_target_pending = True
            self.typing_failed = True
            return f"Opened {path}."
        if command.kind == "open":
            from .names import rank_spelling, common
            from .commands import Command
            from .browser import SITES
            # Spotify exists in both the app and site catalogs. Prefer its
            # registered native app; browser requests still use browse.
            if common(command.value) == 'spotify' and 'spotify' not in self.apps:
                from .spotify import open_app
                self.last_media = "spotify"
                return open_app(cancelled)
            if common(command.value) in SITES and common(command.value) != 'spotify':
                return self.execute(Command("browse", command.value, "chrome"), cancelled)
            aliases = rank_spelling(command.value, self.apps)
            # An exact configured name ('chrome') wins over longer matches ('google chrome').
            aliases = [alias for alias in aliases if common(alias) == common(command.value)][:1] or aliases
            memory_args = None
            if not aliases:
                # Exact saved app names only; a stale path never becomes a guessed command.
                saved = self.memory.program_matches(command.value)
                if len(saved) > 1:
                    raise ValueError('Multiple saved programs match ' + command.value + '; specify its executable path.')
                if saved:
                    memory_args = saved[0]['launcher']
            if not aliases:
                sites = rank_spelling(command.value, SITES)
                if len(sites) == 1:
                    self.report("state", "Understood '" + command.value + "' as " + sites[0])
                    return self.execute(Command("browse", sites[0], "chrome"), cancelled)
            unique = []
            for alias in aliases:
                if not any(self.apps[alias] == self.apps[other] for other in unique):
                    unique.append(alias)
            if len(unique) > 1:
                return self._offer_open([Command("open", alias) for alias in unique[:20]])
            if memory_args is not None:
                pass
            elif unique:
                if common(command.value) != common(unique[0]):
                    self.report("state", "Understood '" + command.value + "' as " + unique[0])
                command = Command("open", unique[0])
            else:
                # Generic 'open my report' also searches the existing file catalog.
                from .catalog import AmbiguousName
                choices = []
                for kind in ("file", "folder"):
                    try:
                        path = self.catalog.resolve(command.value, kind, prefer_usage=kind == 'folder')
                        choices.append(Command("open_" + kind, path))
                    except AmbiguousName as exc:
                        choices.extend(Command("open_" + kind, path) for path in exc.matches[:20])
                    except ValueError:
                        pass
                for path in self.memory.project_matches(command.value):
                    choice = Command("open_folder", path)
                    if choice not in choices:
                        choices.append(choice)
                if len(choices) == 1:
                    return self.execute(choices[0], cancelled)
                if choices:
                    return self._offer_open(choices[:20])
                if re.search(r"\s(?:and|then)\s", str(command.value)):
                    # "open registry editor and delete the run key": a compound request, not an app name.
                    return self.brain.run('open ' + str(command.value), cancelled)
                raise ValueError(f"No matching app, file, or folder for '{command.value}'. Try another word from its name.")
            self.open_target_pending = True
            self.typing_failed = True
            args = memory_args if memory_args is not None else self.apps.get(command.value)
            expected = None
            if isinstance(args, dict):
                if args.get("shortcut"):
                    if not Path(args["shortcut"]).is_file():
                        raise ValueError("App shortcut no longer exists; rerun scan_pc.ps1.")
                    os.startfile(args["shortcut"])
                    expected = Path(args["executable"]).name if args.get("executable") else None
                elif args.get("shell_id"):
                    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + args["shell_id"]], shell=False)
                    if command.value == 'spotify':
                        return 'Opened the native Spotify app.'
                else:
                    raise ValueError("Invalid application catalog entry.")
                if expected is None:
                    return f"Launched {command.value}."
            else:
                if not isinstance(args, list) or not args or not all(isinstance(x, str) for x in args):
                    raise ValueError(f"Unknown app '{command.value}'. Add its executable to config/config.json or run scan_pc.ps1.")
                subprocess.Popen(args, shell=False)
                expected = Path(args[0]).name
            # Give the new app a chance to take focus. Never type into the old one.
            for attempt in range(50):
                if cancelled():
                    return
                if attempt in {8, 25}:
                    # Focus-stealing prevention can leave the old window in front.
                    from .window_focus import windows, focus
                    rows = windows(expected)
                    if rows:
                        focus(rows[0][0])
                try:
                    self.desktop.capture(expected=expected)
                    # The app can own the foreground before its editor is ready.
                    time.sleep(0.3)
                    self.desktop.capture(expected=expected)
                    self.typing_failed = False
                    return f"Opened {command.value}"
                except ValueError:
                    pass
                time.sleep(0.1)
            self.typing_failed = True
            return f"Opened {command.value}; it has not come to the front yet."
        if command.kind == "write_help":
            from .writing import HELP
            if command.value == "start" and getattr(self, "hands_free", None) is not None:
                return self.screen.command("dictate")  # Hands-free writing into the app in front.
            if command.value == "stop":
                state = getattr(self, "hands_free_state", None)
                if state is not None and state() is not None:
                    self.hands_free(False)
                    return "Stopped writing."
                return "I'm not writing anything right now."
            return HELP
        if command.kind in {"write_text", "compose_text"}:
            # No dictation mode: one composed or verbatim piece of text, then back to normal.
            from .writing import write_exact, compose
            self.open_target_pending = False
            self.typing_failed = False
            self.desktop.target = None
            return (write_exact if command.kind == "write_text" else compose)(self, command, cancelled)
        if command.kind == "type":
            self.desktop.type(command.value, cancelled)
            return f"Typed {len(command.value.split())} words"
        raise ValueError(f"Unsupported action: {command.kind}")

    def _offer_open(self, choices):
        self.pending_open = {"time": time.monotonic(), "choices": choices}
        message = "Which one? Say select option number: " + "; ".join(f"{i}. {c.value}" for i, c in enumerate(choices, 1))
        self.report("question", message)
        return message

    def _open_project(self, path, cancelled):
        from .browser import browser_args, url_for
        import shutil
        path = Path(path).resolve(strict=True)
        if not path.is_dir():
            raise ValueError("That project folder is no longer available.")
        chrome = browser_args(self.apps, "chrome")
        codex = shutil.which("codex")
        if not codex:
            raise ValueError("Codex CLI was not found on PATH; reinstall Codex or set its launcher on PATH.")
        if cancelled():
            return "Project opening cancelled"
        os.startfile(str(path))
        self.catalog.folders.record_open(str(path), 'project ' + path.name)
        if cancelled():
            return f"Opened {path} in File Explorer; remaining launches cancelled."
        subprocess.Popen([codex, "app", str(path)], shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if cancelled():
            return f"Opened {path} in File Explorer and sent it to Codex; YouTube launch cancelled."
        from . import youtube_chrome
        if youtube_chrome.profile_only(self):
            youtube_chrome.open_requested(self, 'youtube', cancelled)
        else:
            subprocess.Popen([*chrome, url_for("youtube")], shell=False)
        self.projects.remember(path)
        return f"Opened {path.name} in File Explorer and Codex, and opened YouTube in Chrome."

    def _run(self):
        while not self.closed.is_set():
            try:
                generation, command, token = self.queue.get(timeout=0.2)
                if getattr(self, 'response_reports', None) is not None:
                    self.response_reports.bind(generation, lambda generation=generation, token=token:
                        not self.closed.is_set() and generation == self.generation and not token.is_set())
            except queue.Empty:
                self._suggest()
                continue
            with self.queue_lock:
                self.pending_tasks = [item for item in self.pending_tasks if item[0] is not token]
                self.current_item = (token, command)
            try:
                def cancelled():
                    if getattr(self, 'ingress', None) is not None:
                        self.queue.touch()
                    return self.closed.is_set() or generation != self.generation or token.is_set()
                if not cancelled():
                    from .progress import status
                    phases = {'open': 'Opening', 'open_folder': 'Opening folder', 'open_file': 'Opening file',
                              'code_task': 'Preparing code', 'task': 'Planning task', 'clarified_task': 'Resuming task', 'browse': 'Opening website',
                              'media_search': 'Searching', 'run_command': 'Running command'}
                    status(self.report, phases.get(command.kind, 'Working'),
                           '' if command.kind in {'type', 'dictate', 'run_command'} else command.value)
                    result = self.execute(command, cancelled)
                    if getattr(self, 'ingress', None) is not None:
                        state = (self.task_state.snapshot() or {}) if command.kind in {'task','code_task','clarified_task','resume_task'} else {}
                        outcome = ('COMPLETED' if state.get('status') == 'completed' else 'WAITING_USER' if state.get('status') == 'paused' else 'PARTIAL') if state else ('COMPLETED' if result else 'PARTIAL')
                        evidence = {'tool_checkpoint': state}
                        pending = getattr(self, 'pending_question', None)
                        if outcome == 'WAITING_USER' and pending and pending.get('source', {}).get('task_id') == state.get('task_id'):
                            evidence['clarification'] = {key:value for key,value in pending.items() if key != 'time'}
                        self.queue.outcome(outcome, result, evidence)
                    if result and not cancelled() and (command.kind in {"media_control", "spotify_control", "spotify_volume"} or (
                            command.kind == "click_control" and command.value in {"play", "pause"}
                            and getattr(self, "media_resolved", None))):
                        from .media_player import control_card
                        threading.Thread(target=control_card, args=(self, command), daemon=True,
                                         name="jarvis-media-card").start()
                    if result and not cancelled():
                        history_status = 'done'
                        if command.kind in {'task', 'code_task', 'clarified_task', 'resume_task'}:
                            state = self.task_state.snapshot() or {}
                            history_status = 'done' if state.get('status') == 'completed' else state.get('status', 'paused')
                            self.knowledge.record_pair(state.get('goal') or command.value, str(result), kind='task')
                        elif command.kind not in QUIET_KINDS:
                            from .memory_curator import describe
                            self.knowledge.record_pair(describe(command), str(result), kind='task')
                        self.report("action", result)
                        getattr(self, "task_history", []).append({"what": (command.value or command.kind).splitlines()[0][:80] if command.kind not in {
                            "gods_eye_show", "gods_eye_camera"} else command.kind.replace("_", " "), "status": history_status,
                                                  "result": str(result)[:400], "at": time.time()})
                        if command.kind == "write_text":
                            self.last_typed = command.value
                        from .intent_handlers import SPOKEN as INTENT_SPOKEN
                        if (command.kind in INTENT_SPOKEN and not result) or command.kind == "write_help" and not result:
                            pass  # Nothing to say (the action already spoke, or asked a follow-up).
                        elif command.kind in INTENT_SPOKEN or command.kind in {"gods_eye_show", "gods_eye_explain", "gods_eye_status",
                                                                              "gods_eye_update", "gods_eye_cameras", "memory_save", "memory_forget", "memory_list",
                                                                              "memory_conversations", "repo_learn", "repo_list", "repo_explain",
                                                                              "repo_forget", "api_health", "weather_alerts", "whatsapp_send",
                                                                              "ability_run", "ability_list", "ability_approve", "ability_disable", "ability_deny", "ability_review", "ability_repo",
                                                                              "doc_ask", "doc_end", "doc_list", "doc_open",
                                                                              "ability_enable", "ability_forget", "ability_build", "ability_help",
                                                                              "whatsapp_reply", "messenger_send", "media_search"}:
                            self.report("spoken_reply", str(result)[:600])
                        elif command.kind in {"task", "code_task", "clarified_task", "resume_task", "open", "browse", "browser_search",
                                            "create", "create_in_folder", "modify_in_folder", "delete_in_folder",
                                            "play_media", "spotify_control", "spotify_open_playlist", "close_app",
                                            "write_help", "write_text", "compose_text"} or (
                                command.kind == "media_control" and command.value == "status"):
                            if not str(result).startswith("Task paused, waiting for your answer"):
                                self.report("spoken_reply", result)  # The question itself was already spoken.
            except Exception as exc:
                if getattr(self, 'ingress', None) is not None:
                    self.queue.outcome('CANCELLED' if token.is_set() or generation != self.generation else 'FAILED', str(exc),
                                       {'uncertain': True, 'tool_checkpoint': self.task_state.snapshot() or {}})
                if generation in self.superseded_generations and generation != self.generation:
                    self.report("state", "Previous task replaced by your newer request.")
                    self.superseded_generations.discard(generation)
                elif token.is_set() or generation != self.generation:
                    self.report("state", "Task cancelled.")
                else:
                    self.report("warning", str(exc))
                    getattr(self, "task_history", []).append({"what": (command.value or command.kind).splitlines()[0][:80], "status": "failed",
                                              "result": str(exc)[:400], "at": time.time()})
                    if command.kind in QUEUED_ANNOUNCED:
                        # In a spoken conversation an unexplained silence is a failure too.
                        title = (command.value or "that").splitlines()[0][:80]
                        self.report("spoken_reply", "I couldn't finish " + title + ". " + str(exc)[:200])
            finally:
                from .progress import status
                with self.queue_lock:
                    self.current_item = None
                status(self.report, 'Ready' if generation == self.generation and not token.is_set() else 'Cancelled', active=False)
                self.superseded_generations.discard(generation)
                self.queue.task_done()
                if getattr(self, 'response_reports', None) is not None:
                    self.response_reports.unbind()
