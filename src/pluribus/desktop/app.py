"""Main window: QML home screen (0.5) plus the classic Memória, Inteligências and Configurações pages."""
import logging
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu,
    QPushButton, QScrollArea, QSplitter, QTextBrowser, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)
from PySide6.QtCore import QByteArray, QLockFile, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QCursor, QDesktopServices, QFont, QIcon, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import QGridLayout
from pluribus.intelligences.models import (
    DiscoveryState, EnvironmentObservation, EnvironmentState, EvidenceState, Surface,
)
from pluribus.intelligences.catalog import ClockIntegrityError
from pluribus.intelligences.contracts import Availability, AvailabilityState
from pluribus.intelligences.policies import PolicyClass
from pluribus.intelligences.service import IntelligenceCatalogService
from pluribus.memory import HIERARCHY, MemoryDocument, MemoryService
from pluribus.settings import (
    DEFAULT_NAME, VOICE_SPEEDS, InMemorySettingsStore, SettingsStore, UserSettings, valid_assistant_name,
)
from pluribus.desktop.downloads import latest
from pluribus.desktop.day import DayBridge, DayContext
from pluribus.desktop.first_steps import FirstSteps, documents_folder, find_brain, is_brain
from pluribus.desktop.home import HomeBridge, create_home_widget
from pluribus.desktop.system_prefs import effective_reduce_motion, windows_animations_disabled
from pluribus.desktop.viewmodels import build_home_view_model, platform_card
from pluribus.desktop.flow import FlowBridge, FlowContext, FlowImageProvider, create_flow_widget
from pluribus.desktop.canvas import CanvasBridge, create_canvas_widget
from pluribus.desktop.team_talk import PIPE_VARIABLE, TeamTalk, prepare_folder
from pluribus.desktop.terminals import EXTRA_ENVIRONMENT, TerminalManager
from pluribus.advanced.workspace import InMemoryWorkspaceStore, WorkspaceStore
from pluribus.desktop.launcher import AppLauncher
from pluribus.desktop.ai_service import PLATFORM_COMMANDS, AiService
from pluribus.desktop import support
from pluribus.desktop.assistant import AssistantBridge, AssistantContext
from pluribus.desktop.attachments import FILTER
from pluribus.desktop.copied_image import FILE_FILTER
from pluribus.desktop.brain_gate import WriteRequests, write_dialog
from pluribus.desktop.brain_writer import BrainWriter
from pluribus.desktop.logs import start_logging
from pluribus.desktop.toast import Toast
from pluribus.desktop.neural_voice import VOICES as NEURAL_VOICES
from pluribus.desktop.neural_voice import NeuralMouth, engine_installed, voice_by_key, voice_ready
from pluribus.desktop.voice import Voice, models_folder
from pluribus.desktop.cloud_voice import CLOUD_KEY, CloudAccount, CloudMouth, CloudVoice
from pluribus.desktop.cloud_voice_box import CloudVoiceBox
from pluribus.desktop.connections import MANUAL, ConnectionCheck, ConnectionsBox
from pluribus.desktop.conversations import KEY_VARIABLES, use_keys
from pluribus.memory.starter import NAME as BRAIN_NAME, create_brain
from pluribus.desktop.secret_store import MemorySecrets, default_secrets
from pluribus.assistant.chat import ChatStore
from pluribus.assistant.intents import Action
from pluribus.memory.ia_context import ia_contexts, learned
from pluribus.memory.pending import Reviewed, pending_items
from pluribus.memory.keeper import BrainKeeper, KeeperError
from pluribus.memory.retrieval import brain_note, context_for
from pluribus.orchestration.day import DayLog, lesson_note
from pluribus.orchestration.history import DemandStore
from pluribus.orchestration.page import with_images
from pluribus.desktop import copied_image
from pluribus.desktop.assisted import OWN_FORMAT
from pluribus.desktop.projects import (
    IMAGES, inside, latest_page, new_folder, page_at, save_image, save_project, slug, write_files,
)
from pluribus.bridge.gateway import AppGateway
from pluribus.bridge.outbox import McpOutbox
from pluribus.bridge.protocol import pipe_name
from pluribus.bridge.server import BridgeServer
from pluribus.orchestration import AREA_LEVEL_LABELS, AreaLevel, build_team, ceo_options
from pluribus.orchestration.brain import ROOT_AREA, BrainIndex, build_brain_index, level_for
from PySide6.QtWidgets import QComboBox
from dataclasses import replace


log = logging.getLogger(__name__)

NAV_PAGES = (
    ("home", "Início"),
    ("flow", "Demandas"),
    ("integrate", "Integrar IAs"),
    ("intelligences", "Inteligências"),
    ("memory", "Cérebro"),
    ("settings", "Configurações"),
)


APP_ICON = Path(__file__).resolve().parent / "assets" / "pluribus.ico"


# Segoe Fluent Icons, the same ones as in qml/Theme.qml.
_NAV_GLYPHS = {"home": "\uE80F", "flow": "\uE8BD", "integrate": "\uE71B",
               "intelligences": "\uE99A", "memory": "\uE8F1", "settings": "\uE713"}


def _nav_icon(key: str) -> QIcon:
    pixmap = QPixmap(36, 36)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    font = QFont("Segoe Fluent Icons")
    font.setPixelSize(11)
    painter.setFont(font)
    painter.setPen(QColor("#c7bad8"))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, _NAV_GLYPHS[key])
    painter.end()
    return QIcon(pixmap)


VOICE_SAMPLE = "Oi! Eu sou {name}. Posso ler suas respostas, avisar das demandas e conversar com você."

NAME_HINT = "É como ele se apresenta e como você pode chamá-lo. Vazio, volta a ser Pluribus."


def downloads_folder() -> Path | None:
    from PySide6.QtCore import QStandardPaths
    place = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    return Path(place) if place else None


MAX_READ_CHARS = 100_000       # of a document of the memory, for a terminal


class MainWindow(QMainWindow):
    def __init__(self, memory_service: MemoryService | None = None,
                 intelligence_service: IntelligenceCatalogService | None = None,
                 settings_store: SettingsStore | InMemorySettingsStore | None = None,
                 system_animations_disabled=windows_animations_disabled,
                 app_launcher: AppLauncher | None = None, bridge_name: str | None = None,
                 workspace_store: WorkspaceStore | InMemoryWorkspaceStore | None = None,
                 terminals: TerminalManager | None = None, terminals_available: bool = False,
                 ai: AiService | None = None, voice: Voice | None = None,
                 data_folder: Path | None = None, cloud_account: CloudAccount | None = None) -> None:
        super().__init__()
        self.setWindowTitle("PLURIBUS — Central de Inteligência Pessoal")
        self.resize(1440, 900)
        self.setMinimumSize(1200, 720)
        # Without an explicit store nothing is persisted (tests, previews); main() passes the real one.
        self.settings_store = settings_store or InMemorySettingsStore()
        self.workspace_store = workspace_store or InMemoryWorkspaceStore()
        loaded = self.settings_store.load()
        self.settings: UserSettings = loaded.settings
        self.settings_problems = loaded.problems
        self.memory = memory_service or MemoryService(self.settings.memory_path, self.settings.memory_layout)
        self.intelligence_service = intelligence_service or IntelligenceCatalogService()
        # 1.0: the command-line IAs, and what is kept on this PC (nothing, without a folder: tests, previews).
        self.ai = ai or AiService(which=lambda _name: None)
        if self.ai.parent() is None:
            self.ai.setParent(self)
        self.voice = voice
        self.cloud_account = cloud_account or CloudAccount(MemorySecrets())     # main() passes the one that lasts
        self.cloud_account.setParent(self)
        self.secrets = self.cloud_account.secrets
        use_keys(lambda command: self.secrets.get(f"{command}-api"))
        self.data_folder = data_folder
        self._temporary = None
        if data_folder is None:
            import tempfile
            self._temporary = tempfile.TemporaryDirectory(prefix="pluribus-")
        self.backups_folder = (data_folder or Path(self._temporary.name)) / "backups"
        self.reviewed = Reviewed(data_folder / "inbox-revisados.json" if data_folder else None)
        self.write_requests = WriteRequests(self.keeper, self._ask_write, parent=self)
        self.write_requests.saved.connect(self._announce_saved)
        self.brain_writer = BrainWriter(self.keeper, lambda: self.memory, self._area_levels, self.ai, parent=self)
        self.brain_writer.saved.connect(self._on_brain_saved)
        self.brain_writer.refused.connect(self._on_brain_refused)
        self.brain_writer.busyChanged.connect(self._on_brain_busy)
        self._last_kept: tuple[str, str, bool] = ("", "", False)
        self._hear_when_ready = False
        root = QWidget()
        shell = QVBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        # Classic sidebar for the older pages; the QML home brings its own sidebar.
        self.nav_panel = QWidget()
        self.nav_panel.setFixedWidth(236)  # same width as the QML sidebar
        nav = QVBoxLayout(self.nav_panel)
        nav.setContentsMargins(16, 16, 16, 16)
        nav.setSpacing(6)
        self.nav_panel.setObjectName("navPanel")
        self.nav_panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        brand_row = QHBoxLayout()
        brand_row.setSpacing(9)
        symbol = QLabel("\u221e")
        symbol.setObjectName("brandSymbol")
        names = QVBoxLayout()
        names.setSpacing(0)
        brand = QLabel("PLURIBUS")
        brand.setObjectName("brand")
        tagline = QLabel("Central de Inteligência Pessoal")
        tagline.setObjectName("brandTagline")
        names.addWidget(brand)
        names.addWidget(tagline)
        brand_row.addWidget(symbol)
        brand_row.addLayout(names, 1)
        nav.addLayout(brand_row)
        nav.addSpacing(24)
        self.nav_buttons = {}
        # Same names as the QML sidebar, so both menus read the same.
        for key, label in NAV_PAGES:
            item = QPushButton(label)
            item.setObjectName("navItem")
            item.setIcon(_nav_icon(key))
            item.setIconSize(QSize(18, 18))
            item.setFixedHeight(48)
            item.setCheckable(True)
            item.setAutoExclusive(True)
            nav.addWidget(item)
            self.nav_buttons[key] = item
        nav.addStretch()
        row.addWidget(self.nav_panel, 1)
        self.pages = QVBoxLayout()
        self.system_animations_disabled = system_animations_disabled()
        self.home_bridge = HomeBridge(
            lambda: build_home_view_model(self.intelligence_service.catalog.all(), self.memory, self.reviewed), self,
            reduce_motion=effective_reduce_motion(self.settings.reduce_motion, self.system_animations_disabled))
        self.home_bridge.navigationRequested.connect(self._on_home_navigation)
        self.home_bridge.memoryChoiceRequested.connect(self._choose_memory_from_home)
        self.home_bridge.newBrainRequested.connect(self._create_brain)
        # Once, after some hours of real use, and never in the middle of something.
        self.usage = support.Usage(data_folder / "uso.json" if data_folder else None)
        self._usage_timer = QTimer(self)
        self._usage_timer.setInterval(60_000)
        self._usage_timer.timeout.connect(self._count_use)
        if not self.usage.settled:
            self._usage_timer.start()
        self.home_bridge.foundBrainAccepted.connect(lambda: self._use_brain(self._found_brain))
        self.home_bridge.documentRequested.connect(self._open_memory_document)
        self.home_bridge.reviewed.connect(self._mark_reviewed)
        self.first_steps = FirstSteps(self.ai, self._names, self._change_key,
                                      lambda pid: bool(self.secrets.get(f"{PLATFORM_COMMANDS[pid]}-api")), parent=self)
        self._found_brain = None if self.memory.configured else find_brain(documents_folder())
        self.home_bridge.set_first_steps(self.first_steps, self._found_brain.name if self._found_brain else "")
        qml_home, self.home_load_errors = create_home_widget(self.home_bridge)
        self.home_is_qml = qml_home is not None
        self.home = qml_home or self._build_classic_home()
        self.pages.addWidget(self.home)
        # The probe of installed apps runs only when the user first opens an IA from a demand.
        self.app_launcher = app_launcher or AppLauncher(
            {record.platform_id: record.adapter.config.launch_url for record in self.intelligence_service.catalog.all()})
        # 0.7: the local bridge to the Claude Desktop extension; it listens only while the user chose it.
        self.mcp_outbox = McpOutbox()
        self.bridge_server = BridgeServer(self.mcp_outbox, name=bridge_name, parent=self,
                                          gateway=AppGateway(self._consult, self._keep_for_claude, self._start_demand))
        self.flow_bridge = FlowBridge(FlowContext(
            memory=lambda: self.memory,
            area_levels=self._area_levels, brain_open=lambda: self.settings.brain_open,
            team=self._team,
            saved_ceo=lambda: self.settings.ceo_platform,
            save_ceo=self._save_ceo,
            open_app=self.app_launcher.open,
            outbox=self.mcp_outbox,
            claude_delivery=lambda: self.settings.claude_delivery,
            extension_ready=lambda: self.bridge_server.listening,
            ai=self.ai,
            store=DemandStore(data_folder / "demandas") if data_folder else None, lessons=self._lessons_of,
            choose_files=self._choose_files, choose_image=self._choose_image, downloads=downloads_folder,
            keep=self._keep, run_page=self._run_page,
            save_page=self._save_site,
        ), QApplication.clipboard(), self)
        self.flow_bridge.set_reduce_motion(self.home_bridge.reduceMotion)
        self.ai.changed.connect(self.flow_bridge.refresh)
        self._apply_claude_delivery()
        # The home shows the demand in progress and each IA's role in it.
        self.flow_bridge.stateChanged.connect(lambda: self.home_bridge.set_demand(self.flow_bridge.summary()))
        self.home_bridge.set_demand(self.flow_bridge.summary())
        flow_widget, self.flow_load_errors = create_flow_widget(self.flow_bridge)
        self.flow_page = flow_widget or self._build_flow_fallback()
        self.pages.addWidget(self.flow_page)
        self.flow_page.hide()
        # 0.8: "Integrar IAs", the canvas (notes, the demand map; terminals in 0.8d).
        self.team_talk = TeamTalk(self.ai, parent=self)
        self.team_talk.brain = self._brain_for
        self.team_talk.library = SimpleNamespace(look=self._look_in_brain, read=self._read_brain, keep=self._terminal_keep)
        self.canvas_bridge = CanvasBridge(self.workspace_store, self.flow_bridge.canvas_graph, self,
                                          terminals=terminals, terminals_available=terminals_available,
                                          keep=self._keep, terminal_talk=self.team_talk,
                                          demand_talk=SimpleNamespace(messages=self.flow_bridge.team_messages,
                                                                      live=self.flow_bridge.team_live))
        self.canvas_bridge.conversations.brain = self._brain_for
        # The end of the day: what the IAs said to each other is kept, summarized, and taught.
        self.day_log = DayLog((data_folder or Path(self._temporary.name)) / "conversas-do-time")
        self.team_talk.keep_talk = lambda *said: self.day_log.add(*said, datetime.now())
        self.canvas_bridge.conversations.talked.connect(
            lambda who, task, said: self.day_log.add("Você", who, task, said, datetime.now()))
        self.team_talk.changed.connect(self.canvas_bridge.teamChanged)
        self.team_talk.liveChanged.connect(self.canvas_bridge.teamLiveChanged)
        self.team_talk.asked.connect(lambda: self.canvas_bridge.follow("terminais"))
        self.flow_bridge.stateChanged.connect(self.canvas_bridge.teamChanged)
        self.flow_bridge.progressChanged.connect(self.canvas_bridge.teamLiveChanged)
        self.flow_bridge.demandStarted.connect(lambda: self.canvas_bridge.follow("demanda"))
        self.talk_server = None
        self.terminal_folder: Path | None = None
        if terminals_available and data_folder is not None:
            self._let_terminals_talk(data_folder / "terminais")
        self.canvas_bridge.openDemandsRequested.connect(lambda: self.show_page("flow"))
        self.flow_bridge.stateChanged.connect(self.canvas_bridge.refreshDemand)
        self._called_for = ""
        self.site_preview = None
        self.flow_bridge.stateChanged.connect(self._call_the_user)
        canvas_widget, self.canvas_load_errors = create_canvas_widget(
            self.canvas_bridge, image_providers={"pluribus": FlowImageProvider(self.flow_bridge)})
        self.canvas_page = canvas_widget or self._build_canvas_fallback()
        self.pages.addWidget(self.canvas_page)
        self.canvas_page.hide()
        # 1.0: the assistant of the home screen.
        self.assistant = AssistantBridge(AssistantContext(
            memory=lambda: self.memory, area_levels=self._area_levels, names=self._names, ai=self.ai,
            demand=self.flow_bridge.summary, start_demand=self._start_demand, open_app=self.app_launcher.open,
            open_page=self.show_page, keep=self._keep,
            store=ChatStore(data_folder / "conversas") if data_folder else None, choose_files=self._choose_files,
            saved_ia=lambda: self.settings.assistant_ia, save_ia=self._save_assistant_ia,
            demand_do=self._demand_do, delivery=self._delivery_text, save_image=self._keep_assistant_image,
            image_path=self._assistant_image, copy_image=self._copy_assistant_image,
            export_image=self._export_assistant_image, call_user=self._assistant_calls,
            name=lambda: self.settings.assistant_name, inbox=lambda: [item.title for item in pending_items(self.memory, self.reviewed)],
            day=lambda teach: self.day.from_assistant(teach)), voice, self)
        if voice is not None:
            voice.ear.name = self.settings.assistant_name
        self.flow_bridge.stateChanged.connect(self.assistant.follow_demand)
        self.flow_bridge.adviceReady.connect(self.assistant.on_advice)
        self.home_bridge.set_assistant(self.assistant)
        self.day = DayBridge(DayContext(
            ai=self.ai, memory=lambda: self.memory, area_levels=self._area_levels, keeper=self.keeper, names=self._names,
            log=self.day_log, demands=DemandStore(data_folder / "demandas") if data_folder else None,
            chats=ChatStore(data_folder / "conversas") if data_folder else None, copy=QApplication.clipboard().setText), self)
        self.day.saved.connect(self._announce_saved)
        self.day.ready.connect(self._day_ready)
        self.home_bridge.set_day(self.day)
        self.memory_page = self._build_memory_page()
        self.pages.addWidget(self.memory_page)
        self.memory_page.hide()
        self.intelligence_page = self._build_intelligence_page()
        self.pages.addWidget(self.intelligence_page)
        self.intelligence_page.hide()
        self.settings_page = self._build_settings_page()
        self.pages.addWidget(self.settings_page)
        self.settings_page.hide()
        row.addLayout(self.pages, 5)
        shell.addLayout(row)
        self.setCentralWidget(root)
        self.page_widgets = {"home": self.home, "flow": self.flow_page, "integrate": self.canvas_page,
                             "memory": self.memory_page,
                             "intelligences": self.intelligence_page, "settings": self.settings_page}
        self.current_page = "home"
        self.nav_buttons["home"].clicked.connect(self.show_home)
        self.nav_buttons["flow"].clicked.connect(lambda: self.show_page("flow"))
        self.nav_buttons["integrate"].clicked.connect(lambda: self.show_page("integrate"))
        self.nav_buttons["memory"].clicked.connect(self.show_memory)
        self.nav_buttons["intelligences"].clicked.connect(self.show_intelligences)
        self.nav_buttons["settings"].clicked.connect(self.show_settings)
        self.nav_buttons["home"].setChecked(True)
        self.nav_panel.setVisible(not self.home_is_qml)
        self.toast = Toast(root)
        if voice is not None:
            voice.setParent(self)
            voice.voiceChanged.connect(self._show_voice_status)
            self._apply_voice()
        for keys, action in (("Ctrl+Space", self._voice_shortcut), ("Escape", self.assistant.stop)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(action)
        self._refresh_memory()
        QTimer.singleShot(0, self.refresh_intelligences)
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #100d18; color: #eee9f5; font-family: 'Segoe UI'; font-size: 14px; }
            QLabel, QCheckBox { background: transparent; }
            #navPanel { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1a0f33, stop:1 #130d23);
                        border-right: 1px solid #34225a; }
            #brandSymbol { color: #a855f7; font-size: 38px; font-weight: 700; }
            #brand { color: #f3edfc; font-size: 21px; font-weight: 700; letter-spacing: 2px; }
            #brandTagline { color: #b6aacd; font-size: 10px; }
            QPushButton { background: rgba(139, 92, 246, 0.10); color: #f3edfc; border: 1px solid #34225a;
                          border-radius: 10px; padding: 8px 16px; }
            QPushButton:hover { background: rgba(139, 92, 246, 0.24); }
            QPushButton:disabled { color: #8b80a3; background: rgba(139, 92, 246, 0.04); }
            QComboBox, QLineEdit { background: #140e22; border: 1px solid #34225a; border-radius: 9px; padding: 7px 12px; }
            QComboBox::drop-down { border: none; width: 24px; }
            QComboBox::down-arrow { image: url("ARROW"); width: 12px; height: 12px; }
            QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
            QScrollBar::handle:vertical { background: #4c1d95; border-radius: 5px; min-height: 40px; }
            QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; border: none; height: 0; }
            QComboBox QAbstractItemView { background: #1d1531; selection-background-color: #5b21b6; }
            QCheckBox { spacing: 9px; padding: 4px; }
            QCheckBox::indicator { width: 18px; height: 18px; border: 2px solid #6d3fd0; border-radius: 5px; background: #140e22; }
            QCheckBox::indicator:checked { background: #8b5cf6; border-color: #c084fc; }
            QTreeWidget, QTextBrowser { background: #140e22; border: 1px solid #34225a; border-radius: 10px; padding: 8px; }
            QHeaderView::section { background: #1d1531; border: none; padding: 6px; }
            #navItem { color: #c7bad8; padding: 12px 14px; border-radius: 12px; text-align: left; font-size: 16px;
                       border: 1px solid transparent; background: transparent; }
            #navItem:hover { background: rgba(139, 92, 246, 0.12); }
            #navItem:checked { color: #f3edfc; border: 1px solid #6d3fd0;
                               background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7c3aed, stop:1 #4c1d95); }
            QPushButton:focus, QCheckBox:focus, QLineEdit:focus { outline: none; border: 1px solid #c084fc; }
            #sectionTitle { color: #f3edfc; font-size: 17px; font-weight: 600; padding-top: 14px; }
            #hint { color: #b6aacd; }
            #title { color: #f5eaff; font-size: 30px; font-weight: 600; }
            #platformCard { border: 1px solid #593477; border-radius: 10px; background: #181222; }
            #platformTitle { color: #f5eaff; font-size: 18px; font-weight: 600; }
            #platformStatus { padding: 4px 8px; border: 1px solid #593477; border-radius: 8px; }
            #profile { color: #e8d5ff; font-size: 22px; border: 1px solid #963ee0; border-radius: 180px;
                       background: qradialgradient(cx:0.5, cy:0.45, radius:0.65, stop:0 #322049, stop:1 #15101d);
                       min-width: 340px; min-height: 340px; }
        """.replace("ARROW", (APP_ICON.parent / "seta.svg").as_posix()))

    def _build_classic_home(self) -> QWidget:
        """Pre-0.5 home, kept only as a fallback if the QML screen fails to load."""
        home = QWidget()
        content = QVBoxLayout(home)
        title = QLabel("Perfil Central")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle = QLabel("Central de Inteligência Pessoal")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        profile = QLabel("◉\n\nPerfil Central\n\nCentro de inteligência pessoal")
        profile.setObjectName("profile")
        profile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        content.addWidget(title)
        content.addWidget(subtitle)
        content.addStretch()
        content.addWidget(profile, 4, Qt.AlignmentFlag.AlignCenter)
        content.addStretch()
        return home

    def _build_canvas_fallback(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        title = QLabel("Integrar IAs")
        title.setObjectName("title")
        message = QLabel("Não foi possível abrir o canvas nesta instalação. As outras telas continuam funcionando.")
        message.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(message)
        layout.addStretch(1)
        return page

    def _build_flow_fallback(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        title = QLabel("Demandas")
        title.setObjectName("title")
        message = QLabel("A tela de demandas não pôde ser carregada neste computador.")
        message.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(message)
        layout.addStretch()
        return page

    # ----- shared by the assistant, the demands and the canvas (1.0) ---------------------------
    def keeper(self) -> BrainKeeper:
        return BrainKeeper(self.memory, self.backups_folder)

    def _names(self) -> dict[str, str]:
        return {record.platform_id: record.display_name for record in self.intelligence_service.catalog.all()}

    def _choose_files(self) -> list[str]:
        paths, _ = QFileDialog.getOpenFileNames(self, "Escolher arquivos", "", FILTER)
        return paths

    def _choose_image(self) -> str:
        path, _ = QFileDialog.getOpenFileName(self, "Escolher arquivo de imagem", str(downloads_folder() or ""), FILE_FILTER)
        return path

    # ----- a page made by a demand (1.0) ----------------------------------------------------------
    def _open_site(self, title: str, read_of, keep_label: str, keep, home: str = "index.html") -> str:
        """`read_of(module)`: where the files come from. Returns "" or a problem."""
        try:
            from pluribus.desktop import site_preview
        except ImportError:
            return "A prévia não está disponível neste PC. Salve a página e abra o arquivo no navegador."
        if self.site_preview is not None:
            self.site_preview.close()
        window = self.site_preview = site_preview.SitePreview(title, read_of(site_preview), keep_label, keep, home)
        window.closed.connect(lambda: self._site_closed(window))
        window.show()
        return ""

    def _run_page(self, title: str, files: dict, images: dict) -> str:
        return self._open_site(title, lambda module: module.memory_site(files, images),
                               "Salvar página (.html)" if len(files) == 1 else "Salvar site",
                               lambda: self._save_site(title, files, images))

    def _save_site(self, title: str, files: dict, images: dict) -> str:
        if len(files) == 1:
            return self._save_page(title, with_images(files["index.html"], images))
        parent = QFileDialog.getExistingDirectory(self, "Escolher onde salvar a pasta do site")
        if not parent:
            return ""
        try:
            folder = new_folder(Path(parent), slug(title))
            write_files(folder, files, images)
        except OSError:
            log.exception("Site não salvo")
            return "Não foi possível salvar o site nesse lugar."
        return f"Site salvo em {folder}. Abra o index.html com dois cliques para ver no navegador."

    # ----- the terminals and the demands working together (1.0) ------------------------------------
    def _run_folder(self, found: tuple[Path, str] | None) -> str:
        if found is None:
            return "Não achei uma página (.html) na pasta dos terminais."
        folder, home = found
        return self._open_site(folder.name, lambda module: module.folder_site(folder), "Abrir pasta",
                               lambda: "" if QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
                               else f"A pasta é {folder}", home)

    def _run_from_terminal(self, path: str) -> str:
        """Asked by an IA of a terminal: only pages inside the terminals' folder."""
        found = page_at(self.terminal_folder, Path(path))
        return self._run_folder(found) if found is not None else \
            "Só abro páginas dentro da pasta dos terminais, com um index.html ou apontando o arquivo .html."

    def _run_latest(self) -> None:
        problem = self._run_folder(latest_page(self.terminal_folder))
        if problem:
            self.toast.show_message(problem)

    def _tell_the_ia(self, done: str, phrase: str) -> None:
        """Pluribus never types in a terminal: the user pastes the sentence there."""
        self.toast.show_message(f"{done} Diga à IA do terminal: “{phrase}”", "Copiar frase",
                                lambda: QApplication.clipboard().setText(phrase), seconds=45)

    def _continue_in_terminal(self, title: str, demand: str, artifact: str, files: dict | None, images: dict) -> str:
        try:
            folder = save_project(self.terminal_folder, title, demand, artifact, files, images)
        except OSError:
            log.exception("Projeto não gravado")
            return "Não foi possível gravar a entrega na pasta dos terminais."
        place = folder.relative_to(self.terminal_folder).as_posix()
        self.show_page("integrate")
        self.canvas_bridge.ensure_terminal()
        self._tell_the_ia(f"Entrega gravada em {place}.", f"Continue o projeto da pasta {place}. Comece lendo o PROJETO.md.")
        return f"Entrega gravada na pasta dos terminais, em {place}."

    def _deliver_to_terminal(self) -> str:
        """The answer the IA that proposed the demand receives."""
        project = self.flow_bridge.delivery_project()
        try:
            folder = save_project(self.terminal_folder, *project)
        except OSError:
            log.exception("Projeto não gravado")
            return f"O time terminou, mas os arquivos não puderam ser gravados. Texto da entrega:\n\n{project[2][:20_000]}"
        names = ", ".join(sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()))
        return f"O time terminou. A entrega está em {folder.relative_to(self.terminal_folder).as_posix()} ({names})."

    def _demand_proposed(self) -> None:
        QApplication.alert(self)
        asked = self.team_talk.pending()
        words = " ".join(asked["text"].split())
        self.toast.show_message(f"{asked['from']} quer abrir esta demanda para o time: “{words[:220]}{'…' if len(words) > 220 else ''}”",
                                "Começar", self._accept_demand, seconds=300)

    def _accept_demand(self) -> None:
        self.toast.hide()
        problem = self.team_talk.accept()
        if problem:
            self.toast.show_message(problem)

    def _refuse_demand(self) -> None:
        self.toast.hide()
        self.team_talk.refuse()

    def _terminal_image(self, path: str) -> tuple[bytes, str] | None:
        """(PNG to look at, its address for the screen) of an image inside the terminals' folder."""
        found = inside(self.terminal_folder, Path(path))
        png = copied_image.from_file(str(found)) if found is not None else None
        return None if png is None else (copied_image.for_eyes(png), QUrl.fromLocalFile(str(found)).toString())

    def _save_terminal_image(self, png: bytes) -> tuple[str, str] | None:
        try:
            path = save_image(self.terminal_folder, png)
        except OSError:
            log.exception("Imagem não gravada")
            return None
        return path.relative_to(self.terminal_folder).as_posix(), QUrl.fromLocalFile(str(path)).toString()

    def _image_menu(self) -> None:
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        newest = latest(downloads_folder())
        if newest is not None:
            menu.addAction(f"Usar a última que baixei ({newest.name[:40]})",
                           lambda: self._image_to_terminal(copied_image.from_file(str(newest))))
        menu.addAction("Usar a imagem que copiei", lambda: self._image_to_terminal(self._copied_picture()))
        menu.addAction("Escolher arquivo de imagem…", self._image_file_to_terminal)
        menu.popup(QCursor.pos())

    def _copied_picture(self) -> bytes | None:
        mime = QApplication.clipboard().mimeData()
        if mime is None or mime.hasFormat(OWN_FORMAT):
            return None
        return copied_image.read(mime) or copied_image.fetch(copied_image.address(mime))

    def _image_file_to_terminal(self) -> None:
        path = self._choose_image()
        if path:
            self._image_to_terminal(copied_image.from_file(path))

    def _image_to_terminal(self, png: bytes | None) -> None:
        if png is None:
            self.toast.show_message("Não achei uma imagem ali. Baixe a imagem no app da IA e escolha aqui \"Usar a última que baixei\".")
            return
        try:
            path = save_image(self.terminal_folder, png)
        except OSError:
            log.exception("Imagem não gravada")
            self.toast.show_message("Não foi possível gravar a imagem na pasta dos terminais.")
            return
        place = path.relative_to(self.terminal_folder).as_posix()
        self._tell_the_ia(f"Imagem gravada em {place}.", f"Use a imagem {place}")

    def _site_closed(self, window) -> None:
        if self.site_preview is window:
            self.site_preview = None

    def _save_page(self, title: str, page: str) -> str:
        from pluribus.desktop.page_file import save_page
        name = "".join(c if c.isalnum() or c in " -_" else " " for c in title).strip() or "pagina"
        path, _ = QFileDialog.getSaveFileName(self, "Salvar página", f"{name}.html", "Página (*.html)")
        return save_page(path, page) if path else ""

    def _rename_assistant(self) -> None:
        name = " ".join(self.name_edit.text().split()) or DEFAULT_NAME
        if not valid_assistant_name(name):
            self.name_status.setText("Use de 2 a 24 letras, em até três palavras, e que não seja o nome de uma IA.")
            return
        self.name_edit.setText(name)
        self.name_status.setText(NAME_HINT)
        if name == self.settings.assistant_name:
            return
        self.settings = replace(self.settings, assistant_name=name)
        self._save_settings()
        if self.voice is not None:
            self.voice.ear.name = name
        self.assistant.rename()
        self.toast.show_message(f"Pronto. Agora ele responde por {name}.")

    def _save_assistant_ia(self, platform_id: str) -> None:
        self.settings = replace(self.settings, assistant_ia=platform_id)
        self._save_settings()

    def _start_demand(self, text: str) -> tuple[bool, str]:
        """From the assistant. A demand in progress is never replaced."""
        now = self.flow_bridge.summary()
        if now["active"] and not now["finished"]:
            return False, ("Já existe uma demanda em andamento. Termine ou pause a atual em Demandas "
                           "antes de começar outra.")
        self.flow_bridge.reset()
        if not self.flow_bridge.state["canAutomate"]:
            self.flow_bridge.startDemand(text)
            state = self.flow_bridge.state
            self.show_page("flow")
            return state["stage"] != "start", state["error"] or ("Demanda criada. Nenhuma IA trabalha sozinha neste PC, "
                                                               "então você leva cada pedido ao app.")
        self.flow_bridge.startAutomatic(text)
        state = self.flow_bridge.state
        if state["error"]:
            return False, state["error"]
        return True, "Demanda iniciada. O time já está trabalhando; acompanhe em Agora ou em Demandas."

    def _demand_do(self, action: Action) -> str:
        """What the assistant does with the demand on the screen, by the same doors as its buttons."""
        flow, state = self.flow_bridge, self.flow_bridge.state
        if action is Action.OPTIMIZE:
            return flow.optimize()
        if action is Action.RUN_SITE:
            if not self.flow_bridge.has_page:
                return "Esta demanda ainda não tem um site para rodar."
            flow.runPage()
            return flow.state["error"] or "Abri o site rodando."
        if action is Action.KEEP_DELIVERY:
            if not flow.finished:
                return "A entrega ainda não está pronta."
            flow.keepFinal()
            return "Salvando a entrega no cérebro."
        if action is Action.PAUSE_DEMAND:
            if flow.finished or state["paused"] or not state["auto"]:
                return "Não há trabalho em andamento para pausar."
            flow.pauseAutomatic()
            return "Pausei. Diga “continue a demanda” quando quiser."
        if action is Action.RESUME_DEMAND:
            if flow.finished or state["busy"]:
                return "A demanda já terminou." if flow.finished else "O time já está trabalhando."
            flow.resumeAutomatic()
            state = flow.state
            return state["error"] or ("O time voltou a trabalhar." if state["busy"] or flow.finished else
                                      state["paused"] or state["notice"] or "A demanda espera por você em Demandas.")
        if action is Action.SKIP_IMAGE:
            if not state.get("canSkipImage"):
                return "Nenhuma imagem está sendo esperada agora."
            flow.skipImage()
            return "Seguimos sem a imagem."
        return ""

    def _delivery_text(self) -> str:
        project = self.flow_bridge.delivery_project()
        return project[2] if project is not None else ""

    # ----- the images made in the assistant -----
    def _keep_assistant_image(self, png: bytes) -> str:
        if self.data_folder is None:
            return ""
        try:
            return save_image(self.data_folder, png).name
        except OSError:
            log.exception("Imagem não gravada")
            return ""

    def _assistant_image(self, name: str) -> str:
        if self.data_folder is None or Path(name).name != name:
            return ""
        path = self.data_folder / IMAGES / name
        return str(path) if path.is_file() else ""

    def _copy_assistant_image(self, name: str) -> str:
        image = QImage(self._assistant_image(name))
        if image.isNull():
            return "A imagem não está mais neste PC."
        QApplication.clipboard().setImage(image)
        return "Imagem copiada."

    def _export_assistant_image(self, name: str) -> str:
        source = self._assistant_image(name)
        if not source:
            return "A imagem não está mais neste PC."
        target, _ = QFileDialog.getSaveFileName(self, "Salvar imagem", name, "Imagem PNG (*.png)")
        if not target:
            return ""
        try:
            Path(target).write_bytes(Path(source).read_bytes())
        except OSError:
            log.exception("Imagem não salva")
            return "Não foi possível salvar a imagem nesse lugar."
        return f"Imagem salva em {target}."

    def _assistant_calls(self, text: str) -> None:
        QApplication.alert(self)
        if self.current_page not in ("home", "flow"):
            self.toast.show_message(text, "Abrir", lambda: self.show_page("home"), seconds=30)

    def _let_terminals_talk(self, folder: Path) -> None:
        """The terminals open in a folder of Pluribus, whose instructions teach the IAs the visible way."""
        python = Path(sys.executable)
        python = python.with_name("python.exe") if python.name.lower() == "pythonw.exe" else python
        try:
            prepare_folder(folder, str(python))
        except (OSError, UnicodeError):
            log.exception("Não foi possível preparar a pasta dos terminais")
            return
        name = f"{pipe_name()}-{os.urandom(8).hex()}"
        key = os.urandom(24).hex()      # only the terminals opened here have it: any program can list the names of the pipes
        self.terminal_folder = folder.resolve()
        flow = self.flow_bridge
        self.team_talk.desk = SimpleNamespace(start=self._start_demand, demand_id=lambda: flow.demand_id,
                                              finished=lambda: flow.finished, deliver=self._deliver_to_terminal,
                                              run=self._run_from_terminal, read_image=self._terminal_image,
                                              save_image=self._save_terminal_image)
        self.team_talk.demandAsked.connect(self._demand_proposed)
        flow.stateChanged.connect(self.team_talk.follow_demand)
        self.canvas_bridge.set_tools(SimpleNamespace(run=self._run_latest, image=self._image_menu, accept=self._accept_demand,
                                                     refuse=self._refuse_demand, pending=self.team_talk.pending))
        flow.let_continue(self._continue_in_terminal)
        self.talk_server = BridgeServer(McpOutbox(), name=name, parent=self, talk=self.team_talk, key=key)
        if self.talk_server.start():
            EXTRA_ENVIRONMENT[PIPE_VARIABLE] = f"{name}#{key}"
            self.canvas_bridge.terminals.home = str(folder)

    def _call_the_user(self) -> None:
        """The team stopped at a request that goes by hand: say it wherever the user is, once."""
        state = self.flow_bridge.state
        mine = state["stage"] == "package" and state["byHand"]
        turn = f"{self.flow_bridge._demand_id}/{state['package']['id']}" if mine else ""
        if turn and turn != self._called_for:
            QApplication.alert(self)
            if self.current_page != "flow":
                self.toast.show_message(f"Sua vez na demanda: o pedido do {state['package']['ia']} vai pelo app.",
                                        "Abrir", lambda: self.show_page("flow"), seconds=60)
        self._called_for = turn or self._called_for

    def _voice_shortcut(self) -> None:
        self.show_page("home")
        self.assistant.toggleVoice()

    # ----- voice (1.0) ----------------------------------------------------------------------------
    def _apply_voice(self, download: bool = False) -> None:
        if self.voice is None:
            return
        chosen = self._chosen_voice()
        now, state = self.voice.neural, self.voice.neural_state
        if chosen is not None and state in ("preparing", "ready") and now.voice == chosen:
            now.set_speed(self.settings.voice_speed)     # the same voice: never prepare it twice
            self._show_voice_status(state, "")
            return
        folder = lambda: models_folder() / "vozes"       # noqa: E731
        if isinstance(chosen, CloudVoice):
            mouth = CloudMouth(chosen, self.settings.voice_speed, lambda: self.cloud_account.key, folder)
        else:
            mouth = None if chosen is None else NeuralMouth(chosen, self.settings.voice_speed, folder)
        self.voice.use_neural(mouth, download)
        if not self.voice.neural_state:                  # otherwise voiceChanged has already told it
            self._show_voice_status("", "")

    def _chosen_voice(self):
        """A voice of this PC, the user's ElevenLabs voice, or None = Windows."""
        now = self.settings
        if now.voice == CLOUD_KEY:
            return CloudVoice(now.cloud_voice_id, now.cloud_voice_name, now.cloud_model) if now.cloud_voice_id else None
        return voice_by_key(now.voice)

    def _use_cloud_voice(self, voice_id: str, name: str, model: str) -> None:
        self.settings = replace(self.settings, voice=CLOUD_KEY, cloud_voice_id=voice_id, cloud_voice_name=name, cloud_model=model)
        self._save_settings()
        self._apply_voice(download=True)

    def _leave_cloud_voice(self) -> None:
        """The account was disconnected: nothing else goes there."""
        self.settings = replace(self.settings, voice="windows" if self.settings.voice == CLOUD_KEY else self.settings.voice,
                                cloud_voice_id="", cloud_voice_name="")
        self._save_settings()
        self.voice_combo.setCurrentIndex(max(0, self.voice_combo.findData(self.settings.voice)))
        self._apply_voice()

    def _choose_voice(self) -> None:
        self.cloud_box.setVisible(self.voice_combo.currentData() == CLOUD_KEY)
        if self.voice_combo.currentData() == CLOUD_KEY and not (self.settings.cloud_voice_id and self.cloud_account.key):
            self.cloud_box.start()           # the voice in use stays until the account is connected
            return
        self.settings = replace(self.settings, voice=self.voice_combo.currentData(),
                                voice_speed=self.speed_combo.currentData())
        self._save_settings()
        self._hear_when_ready = self.settings.voice != "windows"
        self._apply_voice(download=True)

    def _hear_voice(self) -> None:
        if self.voice is None or self.assistant.phase not in ("idle", "speaking"):
            return
        if self.settings.voice != "windows" and not self.voice.neural_ready:
            self._hear_when_ready = True
            self._apply_voice(download=True)
            return
        if isinstance(self.voice.neural, CloudMouth):
            self.voice.neural.try_again()
        self.voice.say(VOICE_SAMPLE.format(name=self.settings.assistant_name))

    def _show_voice_status(self, state: str, detail: str) -> None:
        chosen = self._chosen_voice()
        if isinstance(chosen, CloudVoice):
            text = (f"{detail} Por enquanto, uso a voz do Windows. Clique em Ouvir para tentar de novo." if state == "failed" else
                    f"Usando {chosen.label}, do ElevenLabs." if self.voice.neural_ready else "Conferindo a sua voz no ElevenLabs…")
        elif self.voice is None or chosen is None:
            text = "A voz do Windows só começa quando a resposta inteira está pronta. As outras começam na primeira frase."
        elif state == "preparing" and not (engine_installed() and voice_ready(chosen, models_folder() / "vozes")):
            text = f"Baixando a voz ({chosen.size}) e o que ela precisa, uma única vez. Até lá, uso a do Windows."
        elif state == "preparing":
            text = "Carregando a voz…"
        elif state == "failed":
            text = f"{detail} Por enquanto, uso a voz do Windows."
        elif self.voice.neural_ready:
            text = "Pronta. Roda neste PC; o que ela lê não sai daqui."
        else:
            text = "Clique em Ouvir para baixar esta voz."
        timing = self.assistant.timing if self.voice is not None else ""
        self.voice_status.setText(text + (f"\nÚltima resposta falada: {timing}." if timing else ""))
        if state == "ready" and self._hear_when_ready:
            self._hear_when_ready = False
            if self.assistant.phase == "idle":
                self.voice.say(VOICE_SAMPLE.format(name=self.settings.assistant_name))

    # ----- "Salvar no cérebro" ------------------------------------------------------------------
    def _keep(self, content: str, origin: str, local: bool = False) -> None:
        if self.brain_writer.busy:
            self.toast.show_message("Ainda estou salvando o texto anterior. Tente de novo em instantes.")
            return
        self._last_kept = (content, origin, local)
        self.brain_writer.keep(content, origin, local)

    def _consult(self, question: str) -> tuple[str, bool]:
        """For Claude Desktop: free areas only."""
        context = context_for(self.memory, self._area_levels(), question, ia="claude")
        return context.to_prompt(), bool(context.needs_confirmation)

    def _lessons_of(self, platform_id: str) -> str:
        """What this IA learned with the user, when its file is in an area that the IAs may read."""
        try:
            document = ia_contexts(self.memory.documents()).get(platform_id)
            if document is None or level_for(document.category, self._area_levels()) is not AreaLevel.FREE:
                return ""
            return lesson_note(learned(self.memory.read(document.relative_path)))
        except (OSError, UnicodeError, ValueError):
            log.exception("Falha ao ler o contexto de uma IA")
            return ""

    def _day_ready(self, text: str) -> None:
        QApplication.alert(self)
        if self.current_page != "home" or not self.day.state["open"]:
            self.toast.show_message(text, "Abrir", self._open_day, seconds=30)
        else:
            self.toast.hide()       # an older message would cover the buttons

    def _open_day(self) -> None:
        self.show_page("home")
        self.day.digest()       # shows whatever is waiting

    def _brain_for(self, question: str, ia: str = "") -> str:
        """What goes along when an IA answers another one: little, because it goes at every message."""
        try:
            return brain_note(context_for(self.memory, self._area_levels(), question, limit_chars=4_000, ia=ia))
        except OSError:
            log.exception("Falha ao consultar o cérebro")
            return ""

    def _look_in_brain(self, question: str) -> tuple[str, tuple[str, ...]]:
        try:
            return self._search_brain(question)
        except OSError:
            log.exception("Falha ao consultar o cérebro")
            return "Não foi possível consultar o cérebro agora.", ()

    def _search_brain(self, question: str) -> tuple[str, tuple[str, ...]]:
        if not question:
            index = build_brain_index(self.memory, self._area_levels()) if self.memory.configured else BrainIndex(())
            return index.to_prompt_text(), ("a lista de documentos",) if index.shareable() else ()
        context = context_for(self.memory, self._area_levels(), question)
        note = "\n\nHá mais sobre isso em áreas que pedem a confirmação do usuário." if context.needs_confirmation else ""
        return (context.to_prompt() or "Nada sobre isso no que o usuário deixou livre.") + note, context.files

    def _read_brain(self, path: str) -> tuple[str, tuple[str, ...]]:
        path = path.replace("\\", "/")
        try:
            document = next((d for d in self.memory.documents() if d.relative_path == path), None) if self.memory.configured else None
            if document is None or level_for(document.category, self._area_levels()) is not AreaLevel.FREE:
                return "Este documento não existe ou não está livre. Use --cerebro sem assunto para ver a lista.", ()
            text = self.memory.read(path)
            if len(text) > MAX_READ_CHARS:
                text = text[:MAX_READ_CHARS] + "\n\n(O documento continua; procure o assunto com --cerebro.)"
            return text, (path,)
        except (OSError, UnicodeError, ValueError):
            return "Não foi possível ler este documento.", ()

    def _terminal_keep(self, text: str, source: str, settled) -> tuple[bool, str]:
        return self.write_requests.submit(text, source, settled=settled)

    def _ask_write(self, source: str, plan, warning: str, answer) -> None:
        QApplication.alert(self)
        self.write_box = write_dialog(self, source, plan, warning, answer)

    def _keep_for_claude(self, text: str, title: str, area: str) -> tuple[bool, str]:
        asked, said = self.write_requests.submit(text, "Claude Desktop", title, area)
        return (True, f"Ainda não foi salvo. O usuário precisa confirmar no Pluribus, que propõe guardar em {said}. "
                      "Avise-o.") if asked else (False, said)

    def _on_brain_busy(self, busy: bool) -> None:
        if busy:
            self.toast.show_message("Escolhendo o lugar certo no cérebro…", seconds=120)

    def _on_brain_saved(self, path: str, reason: str, save_id: str) -> None:
        self.assistant.on_kept(path, reason)
        self.canvas_bridge.on_kept(self._last_kept[0], save_id)
        self._announce_saved(path, reason, save_id)

    def _announce_saved(self, path: str, reason: str, save_id: str) -> None:
        if save_id:
            self.toast.show_message(f"Salvo em {path}. {reason}", "Desfazer", lambda: self._undo_brain(save_id))
        else:
            self.toast.show_message(f"{path}: {reason}")
        self._refresh_memory()
        self._reload_home()

    def _on_brain_refused(self, message: str, again: bool) -> None:
        self.assistant.on_keep_refused(message)
        if again:
            self.toast.show_message(message.replace("Clique de novo para salvar assim mesmo.", "").strip(),
                                    "Salvar assim mesmo", lambda: self._keep(*self._last_kept), seconds=30)
        else:
            self.toast.show_message(message)

    def _undo_brain(self, save_id: str) -> None:
        done, message = self.brain_writer.undo(save_id)
        if done:
            self.assistant.on_undone()
            self.day.on_undone(save_id)
            self.canvas_bridge.on_undone(save_id)
        self.toast.show_message(message)
        self._refresh_memory()
        self._reload_home()
        self._refresh_settings_page()

    # ----- team, CEO and area levels (0.6) ------------------------------------------------
    def _team(self) -> dict[str, str]:
        return build_team((record.platform_id, record.display_name)
                          for record in self.intelligence_service.catalog.all())

    def _area_levels(self) -> dict[str, AreaLevel]:
        if self.settings.brain_open and self.memory.configured:
            try:
                return {document.category: AreaLevel.FREE for document in self.memory.documents()}
            except OSError:
                log.exception("Falha ao listar o cérebro")
        return {area: AreaLevel(level) for area, level in self.settings.area_levels}

    def _memory_area_folders(self) -> list[str]:
        """Areas a level can be set for: top-level folders, plus the root when it holds files."""
        if not self.memory.configured or not self.memory.status().root_exists:
            return []
        folders = [area.folder for area in self.memory.areas()]
        inbox = [d.category for d in self.memory.inbox_documents()][:1]
        documents = self.memory.documents()
        if any(document.category == ROOT_AREA for document in documents):
            folders.append(ROOT_AREA)
        return folders + [folder for folder in inbox if folder not in folders]

    def _save_settings(self) -> None:
        try:
            self.settings_store.save(self.settings)
        except OSError:
            self.settings_problems = (*self.settings_problems, "save_failed")

    def _save_ceo(self, platform_id: str) -> None:
        self.settings = replace(self.settings, ceo_platform=platform_id)
        self._save_settings()
        self._refresh_settings_page()

    def _apply_claude_delivery(self) -> None:
        """Open the bridge only when the user chose the extension; close it otherwise."""
        if self.settings.claude_delivery == "extension":
            self.bridge_server.start()
        else:
            self.bridge_server.stop()

    def _set_claude_delivery(self, mode: str) -> None:
        if mode == self.settings.claude_delivery:
            return
        self.settings = replace(self.settings, claude_delivery=mode)
        self._save_settings()
        self._apply_claude_delivery()
        self._refresh_settings_page()
        self.flow_bridge.refresh()

    def _choose_extension_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Onde salvar a extensão para o Claude Desktop")
        if folder:
            self._make_extension(folder)

    def _make_extension(self, folder: str) -> None:
        """Writes a new .mcpb file in the chosen folder; the user installs it in Claude Desktop."""
        from pluribus.mcp_extension.package import PackageError, build_mcpb
        try:
            path = build_mcpb(folder)
        except PackageError as error:
            self.extension_file_label.setStyleSheet("color: #ffca78; font-weight: 600")
            self.extension_file_label.setText(str(error))
        else:
            self.extension_file_label.setStyleSheet("")
            self.extension_file_label.setText(
                f"Extensão gerada: {path.name}, na pasta que você escolheu. Para instalar, dê dois cliques "
                "no arquivo, ou no Claude Desktop vá em Configurações > Extensões > Configurações avançadas > "
                "Instalar extensão. Ela funciona só neste PC. Depois escolha \"Extensão do Claude Desktop\" acima.")
        self.extension_file_label.show()

    def confirm_close_terminals(self, count: int, talking: int = 0, working: bool = False) -> bool:
        """Ask before closing the app ends running terminals (a CLI may be in the middle of a task)
        or a conversation between IAs."""
        from PySide6.QtWidgets import QMessageBox
        text = ("Há 1 terminal aberto no Integrar IAs." if count == 1
                else f"Há {count} terminais abertos no Integrar IAs.") if count else ""
        if talking:
            text = (text + " Há uma conversa entre IAs em andamento.").strip()
        if working:
            text = (text + " Uma IA está trabalhando agora; a demanda e os documentos ficam guardados para continuar "
                    "depois.").strip()
        box = QMessageBox(QMessageBox.Icon.Question, "Fechar o Pluribus?",
                          text + " Fechar o Pluribus encerra o que estiver rodando.", parent=self)
        close = box.addButton("Fechar e encerrar", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Continuar aqui", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(close)
        box.exec()
        return box.clickedButton() is close

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        running = self.canvas_bridge.terminals.running_count
        talking = self.canvas_bridge.conversations.running_count
        working = self.flow_bridge.working or self.assistant.working or self.team_talk.working or self.day.working
        if (running or talking or working) and not self.confirm_close_terminals(running, talking, working):
            event.ignore()
            return
        self.flow_bridge.close()
        self.team_talk.close()
        if self.site_preview is not None:
            self.site_preview.close()
        if self.talk_server is not None:
            self.talk_server.stop()
        self.assistant.close()
        self.brain_writer.close()
        self.day.close()
        self.first_steps.close()
        self.ai.stop_all()
        self.canvas_bridge.conversations.stop_all()
        self.canvas_bridge.terminals.stop_all()
        self.canvas_bridge.flush()
        self.bridge_server.stop()
        if self._temporary is not None:
            self._temporary.cleanup()
        super().closeEvent(event)

    def _set_area_level(self, area: str, level: str) -> None:
        levels = dict(self.settings.area_levels)
        levels[area] = level
        self.settings = replace(self.settings, area_levels=levels)
        self._save_settings()
        self.flow_bridge.refresh()

    def _build_memory_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        heading = QLabel("Cérebro")
        heading.setObjectName("title")
        self.integrity = QLabel()
        self.integrity.setObjectName("status")
        self.source = QLabel(f"Hierarquia reconhecida: {' → '.join(HIERARCHY)}")
        self.source.setWordWrap(True)
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(str(self.memory.root) if self.memory.root is not None else "")
        self.path_edit.setPlaceholderText("Caminho da pasta da sua memória (Markdown)")
        self.path_edit.setAccessibleName("Pasta da memória")
        browse = QPushButton("Procurar…")
        # "Usar esta pasta", not "Conectar": nothing is connected, the folder is only read.
        use_folder = QPushButton("Usar esta pasta")
        browse.clicked.connect(self._choose_memory_path)
        use_folder.clicked.connect(self._connect_memory_path)
        self.path_edit.returnPressed.connect(self._connect_memory_path)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse)
        path_row.addWidget(use_folder)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Pesquisar no conteúdo Markdown…")
        self.search_edit.textChanged.connect(self._refresh_tree)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabel("Pastas e documentos")
        self.tree.itemSelectionChanged.connect(self._open_selected_document)
        self.viewer = DocumentViewer()
        self.viewer.setPlaceholderText("Selecione um documento para visualizar.")
        split.addWidget(self.tree)
        split.addWidget(self.viewer)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        layout.addWidget(heading)
        layout.addWidget(self.integrity)
        layout.addWidget(self.source)
        layout.addLayout(path_row)
        layout.addWidget(self.search_edit)
        layout.addWidget(split, 1)
        return page

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        heading = QLabel("Configurações")
        heading.setObjectName("title")
        layout.addWidget(heading)

        memory_title = QLabel("Memória")
        memory_title.setObjectName("sectionTitle")
        self.settings_memory_label = QLabel()
        self.settings_memory_label.setWordWrap(True)
        connections_title = QLabel("Conexões")
        connections_title.setObjectName("sectionTitle")
        self.connections_box = ConnectionsBox(ConnectionCheck(
            self.ai, self._names, lambda: self.memory, self._area_levels, self.cloud_account, self.voice,
            lambda: self.talk_server is not None and self.talk_server.listening, parent=self))
        self.connections_box.manual_button.clicked.connect(self._open_manual)
        self.connections_box.connect_button.clicked.connect(lambda: (self.show_page("home"), self.first_steps.show()))
        change_folder = QPushButton("Trocar pasta…")
        change_folder.clicked.connect(self._choose_memory_from_home)
        memory_row = QHBoxLayout()
        memory_row.addWidget(self.settings_memory_label, 1)
        memory_row.addWidget(change_folder)
        memory_hint = QLabel("O Pluribus só grava aqui quando você clica em Salvar no cérebro. O texto novo entra no fim "
                             "do documento certo ou num documento novo; nada do que existe é apagado, e dá para desfazer.")
        memory_hint.setObjectName("hint")
        memory_hint.setWordWrap(True)

        team_title = QLabel("Time de IAs")
        team_title.setObjectName("sectionTitle")
        self.ceo_combo = QComboBox()
        self.ceo_combo.setAccessibleName("CEO do time")
        self.ceo_combo.activated.connect(self._on_ceo_combo)
        ceo_row = QHBoxLayout()
        ceo_label = QLabel("CEO (quem planeja cada demanda):")
        ceo_row.addWidget(ceo_label)
        ceo_row.addWidget(self.ceo_combo, 1)
        ceo_hint = QLabel("O Pluribus sugere ChatGPT ou Claude, mas quem escolhe é você. Dá para trocar a qualquer momento.")
        ceo_hint.setObjectName("hint")
        ceo_hint.setWordWrap(True)
        self.claude_delivery_combo = QComboBox()
        self.claude_delivery_combo.setAccessibleName("Entrega para o Claude")
        self.claude_delivery_combo.addItem("Assistida (copiar e colar)", "assisted")
        self.claude_delivery_combo.addItem("Extensão do Claude Desktop", "extension")
        self.claude_delivery_combo.activated.connect(
            lambda index: self._set_claude_delivery(self.claude_delivery_combo.itemData(index)))
        claude_row = QHBoxLayout()
        claude_row.addWidget(QLabel("Entrega para o Claude:"))
        claude_row.addWidget(self.claude_delivery_combo, 1)
        self.claude_delivery_hint = QLabel()
        self.claude_delivery_hint.setObjectName("hint")
        self.claude_delivery_hint.setWordWrap(True)
        self.make_extension_button = QPushButton("Gerar extensão para o Claude Desktop…")
        self.make_extension_button.clicked.connect(self._choose_extension_folder)
        claude_row.addWidget(self.make_extension_button)
        self.extension_file_label = QLabel()
        self.extension_file_label.setObjectName("hint")
        self.extension_file_label.setWordWrap(True)
        self.extension_file_label.hide()

        areas_title = QLabel("O que as IAs podem ler do seu cérebro")
        areas_title.setObjectName("sectionTitle")
        self.brain_open_check = QCheckBox("As IAs podem ler todo o meu cérebro, sem perguntar")
        self.brain_open_check.clicked.connect(self._set_brain_open)
        self.brain_open_hint = QLabel()
        self.brain_open_hint.setObjectName("hint")
        self.brain_open_hint.setWordWrap(True)
        self.areas_hint = areas_hint = QLabel(
            "Livre: as IAs recebem os trechos que ajudam, sem perguntar a cada vez. "
            "Com confirmação: só entra o que você marcar arquivo por arquivo. "
            "Nunca sai do PC: nem os nomes dos arquivos saem. Áreas sem escolha ficam como \"Nunca sai do PC\".")
        areas_hint.setObjectName("hint")
        areas_hint.setWordWrap(True)
        self.area_levels_box = QWidget()
        self.area_levels_grid = QGridLayout(self.area_levels_box)
        self.area_levels_grid.setContentsMargins(0, 0, 0, 0)
        self.area_level_combos: dict[str, QComboBox] = {}

        self.name_title = QLabel("Nome do assistente")
        self.name_title.setObjectName("sectionTitle")
        self.name_edit = QLineEdit(self.settings.assistant_name)
        self.name_edit.setAccessibleName("Nome do assistente")
        self.name_edit.setMaxLength(40)
        self.name_edit.editingFinished.connect(self._rename_assistant)
        self.name_button = QPushButton("Usar este nome")
        self.name_button.clicked.connect(self._rename_assistant)
        self.name_status = QLabel(NAME_HINT)
        self.name_status.setObjectName("hint")
        self.name_status.setWordWrap(True)
        name_row = QHBoxLayout()
        name_row.addWidget(self.name_edit, 1)
        name_row.addWidget(self.name_button)

        voice_title = QLabel("Voz do assistente")
        voice_title.setObjectName("sectionTitle")
        self.voice_combo = QComboBox()
        self.voice_combo.setAccessibleName("Voz do assistente")
        self.voice_combo.addItem("Voz do Windows", "windows")
        for item in NEURAL_VOICES:
            self.voice_combo.addItem(item.label, item.key)
        self.voice_combo.addItem("Minha voz do ElevenLabs (na internet)", CLOUD_KEY)
        self.cloud_box = CloudVoiceBox(self.cloud_account, self.settings.cloud_voice_id, self.settings.cloud_model)
        self.cloud_box.chosen.connect(self._use_cloud_voice)
        self.cloud_box.disconnected.connect(self._leave_cloud_voice)
        self.voice_combo.setCurrentIndex(max(0, self.voice_combo.findData(self.settings.voice)))
        self.speed_combo = QComboBox()
        self.speed_combo.setAccessibleName("Velocidade da fala")
        for speed, label in zip(VOICE_SPEEDS, ("Devagar", "Normal", "Rápida", "Bem rápida")):
            self.speed_combo.addItem(label, speed)
        self.speed_combo.setCurrentIndex(self.speed_combo.findData(self.settings.voice_speed))
        self.hear_button = QPushButton("Ouvir")
        self.voice_status = QLabel()
        self.voice_status.setObjectName("hint")
        self.voice_status.setWordWrap(True)
        self.voice_combo.activated.connect(lambda _index: self._choose_voice())
        self.speed_combo.activated.connect(lambda _index: self._choose_voice())
        self.hear_button.clicked.connect(self._hear_voice)
        voice_row = QHBoxLayout()
        voice_row.addWidget(self.voice_combo, 1)
        voice_row.addWidget(self.speed_combo)
        voice_row.addWidget(self.hear_button)

        motion_title = QLabel("Aparência")
        motion_title.setObjectName("sectionTitle")
        self.reduce_motion_check = QCheckBox("Reduzir animações (o avatar fica parado)")
        self.reduce_motion_check.setChecked(self.settings.reduce_motion)
        self.reduce_motion_check.toggled.connect(self._set_reduce_motion)
        self.system_motion_note = QLabel(
            "As animações do Windows estão desligadas, então o avatar fica parado de qualquer forma.")
        self.system_motion_note.setObjectName("hint")
        self.system_motion_note.setWordWrap(True)
        self.system_motion_note.setVisible(self.system_animations_disabled is True)

        storage_title = QLabel("Onde ficam as configurações")
        storage_title.setObjectName("sectionTitle")
        if isinstance(self.settings_store, SettingsStore):
            storage = ("Neste PC, na pasta de dados do Pluribus. Guardam só a pasta da memória, o CEO, "
                       "a entrega do Claude, os níveis das áreas, a voz e a aparência. Conversas, demandas, documentos e "
                       "backups ficam na mesma pasta de dados; nada é enviado para guardar.")
        else:
            storage = "Nesta sessão nada é salvo."
        storage_label = QLabel(storage)
        storage_label.setObjectName("hint")
        storage_label.setWordWrap(True)
        self.settings_problem_label = QLabel()
        self.settings_problem_label.setWordWrap(True)
        self.settings_problem_label.setStyleSheet("color: #ffca78; font-weight: 600")

        backup_row = QHBoxLayout()
        self.backup_label = QLabel()
        self.backup_label.setObjectName("hint")
        self.backup_label.setWordWrap(True)
        backup_now = QPushButton("Fazer backup agora")
        backup_now.clicked.connect(self._backup_now)
        recover = QPushButton("Recuperar um backup…")
        recover.clicked.connect(self._recover_backup)
        backup_row.addWidget(self.backup_label, 1)
        backup_row.addWidget(backup_now)
        backup_row.addWidget(recover)
        undo_row = QHBoxLayout()
        self.changes_combo = QComboBox()
        self.changes_combo.setAccessibleName("Alterações do Pluribus no cérebro")
        self.undo_button = QPushButton("Desfazer esta alteração")
        self.undo_button.clicked.connect(self._undo_selected)
        undo_row.addWidget(self.changes_combo, 1)
        undo_row.addWidget(self.undo_button)

        for widget in (connections_title, self.connections_box, memory_title):
            layout.addWidget(widget)
        layout.addLayout(memory_row)
        layout.addWidget(memory_hint)
        layout.addLayout(backup_row)
        layout.addLayout(undo_row)
        layout.addWidget(team_title)
        layout.addLayout(ceo_row)
        layout.addWidget(ceo_hint)
        layout.addLayout(claude_row)
        for widget in (self.claude_delivery_hint, self.extension_file_label, self.name_title):
            layout.addWidget(widget)
        layout.addLayout(name_row)
        layout.addWidget(self.name_status)
        layout.addWidget(voice_title)
        layout.addLayout(voice_row)
        layout.addWidget(self.voice_status)
        layout.addWidget(self.cloud_box)
        self.cloud_box.setVisible(self.voice is not None and self.settings.voice == CLOUD_KEY)
        voice_title.setVisible(self.voice is not None)
        for widget in (self.voice_combo, self.speed_combo, self.hear_button, self.voice_status):
            widget.setVisible(self.voice is not None)
        for widget in (areas_title, self.brain_open_check, self.brain_open_hint, areas_hint,
                       self.area_levels_box, motion_title,
                       self.reduce_motion_check, self.system_motion_note,
                       storage_title, storage_label, self.settings_problem_label):
            layout.addWidget(widget)
        layout.addStretch()
        self._refresh_settings_page()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(page)
        return scroll

    # ----- backups of the memory (1.0) ------------------------------------------------------------
    def _refresh_backups(self) -> None:
        keeper = self.keeper()
        found = keeper.full_backups()
        self.backup_label.setText(
            f"{len(found)} backup(s) completos guardados neste PC. O mais recente: {found[0].stem.removeprefix('cerebro-')}."
            if found else "O Pluribus faz um backup completo antes da primeira gravação de cada dia.")
        self.changes_combo.clear()
        for change in keeper.changes():
            if not change.get("undone"):
                when = change["when"].replace("T", " ")[:16]
                self.changes_combo.addItem(f"{when} · {change['title']} → {change['files'][0]['path']}", change["id"])
        self.undo_button.setEnabled(self.changes_combo.count() > 0)
        if not self.changes_combo.count():
            self.changes_combo.addItem("Nenhuma alteração do Pluribus para desfazer", None)

    def _backup_now(self) -> None:
        try:
            path = self.keeper().backup_now(datetime.now())
            self.toast.show_message(f"Backup feito: {path.name}.")
        except KeeperError as error:
            self.toast.show_message(str(error))
        self._refresh_backups()

    def _undo_selected(self) -> None:
        save_id = self.changes_combo.currentData()
        if save_id:
            self._undo_brain(save_id)

    def _recover_backup(self) -> None:
        """Into an empty folder the user picks; the memory in use is not touched."""
        folder = self.backups_folder / "completos"
        backup, _ = QFileDialog.getOpenFileName(self, "Qual backup recuperar?", str(folder), "Backup (cerebro-*.zip)")
        target = QFileDialog.getExistingDirectory(self, "Escolha uma pasta vazia para recuperar") if backup else ""
        if not target:
            return
        try:
            count = BrainKeeper.restore_to(Path(backup), Path(target))
            self.toast.show_message(f"{count} arquivos recuperados em {Path(target).name}. A memória em uso não mudou; "
                                    "para usar a recuperada, troque a pasta acima.", seconds=20)
        except (KeeperError, OSError, ValueError) as error:
            self.toast.show_message(str(error) if isinstance(error, KeeperError) else "Não foi possível abrir este backup.")

    def _refresh_settings_page(self) -> None:
        if not hasattr(self, "settings_memory_label"):
            return
        if self.memory.root is None:
            self.settings_memory_label.setText("Pasta: nenhuma escolhida")
        else:
            self.settings_memory_label.setText(f"Pasta: {self.memory.root.name or self.memory.root}")
        problems = []
        if any(p in ("invalid_json", "unreadable", "unsupported_version") or p.startswith("invalid_")
               for p in self.settings_problems):
            problems.append("O arquivo de configurações estava com problema; foram usados os valores padrão.")
        elif "recovered" in self.settings_problems:
            problems.append("O arquivo de configurações estava com problema; foram usadas as configurações anteriores.")
        if "save_failed" in self.settings_problems:
            problems.append("Não foi possível salvar a última alteração neste PC.")
        self.settings_problem_label.setText(" ".join(problems))
        self.settings_problem_label.setVisible(bool(problems))
        self._refresh_backups()
        if self.voice_combo.currentData() != self.settings.voice:      # looked at another voice and did not connect it
            self.voice_combo.setCurrentIndex(max(0, self.voice_combo.findData(self.settings.voice)))
            self.cloud_box.setVisible(self.voice is not None and self.settings.voice == CLOUD_KEY)
        self._show_voice_status("ready" if self.voice is not None and self.voice.neural_ready else "", "")
        self._refresh_ceo_combo()
        self._refresh_claude_delivery()
        self._refresh_area_levels()

    def _refresh_claude_delivery(self) -> None:
        mode = self.settings.claude_delivery
        self.claude_delivery_combo.setCurrentIndex(max(self.claude_delivery_combo.findData(mode), 0))
        if mode == "assisted":
            text = "O pedido aprovado é copiado e você cola na conversa com o Claude."
        elif self.bridge_server.listening:
            text = ("No Claude Desktop, com a extensão do Pluribus instalada, peça: pegue o pedido do Pluribus. "
                    "O Claude só recebe o pedido que você aprovar e liberar, e a resposta volta sozinha. "
                    "Ele também pode ler o que você liberou do cérebro e criar demandas, quando você pedir. Para salvar no cérebro, "
                    "ele pede e você confirma aqui. "
                    "Se não funcionar, use a entrega assistida na própria tela da demanda.")
        else:
            text = (self.bridge_server.problem or "A ponte com o Claude Desktop não está aberta.") + \
                " Enquanto isso, os pedidos do Claude vão pela entrega assistida."
        self.claude_delivery_hint.setText(text)

    def _refresh_ceo_combo(self) -> None:
        team = self._team()
        self.ceo_combo.blockSignals(True)
        self.ceo_combo.clear()
        self.ceo_combo.addItem("Escolha o CEO", None)
        for option in ceo_options(team):
            self.ceo_combo.addItem(option.name + (" (sugerido)" if option.recommended else ""), option.platform_id)
        index = self.ceo_combo.findData(self.settings.ceo_platform) if self.settings.ceo_platform in team else 0
        self.ceo_combo.setCurrentIndex(max(index, 0))
        self.ceo_combo.blockSignals(False)

    def _on_ceo_combo(self, index: int) -> None:
        platform_id = self.ceo_combo.itemData(index)
        if platform_id:
            self._save_ceo(platform_id)
            self.flow_bridge.chooseCeo(platform_id)

    def _set_brain_open(self, opened: bool) -> None:
        self.settings = replace(self.settings, brain_open=bool(opened))
        self._save_settings()
        self.flow_bridge.refresh()
        self._refresh_area_levels()

    def _offer_open_reading(self, first: bool = False) -> None:
        """A brain was just chosen and nothing is allowed yet: without an answer, the IAs keep seeing nothing.
        `first`: the first opening, which goes on to the IAs."""
        if self.settings.brain_open or self.settings.area_levels or not self.memory.status().root_exists:
            if first and self.memory.status().root_exists:
                self.first_steps.show()
            return
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(QMessageBox.Icon.Question, "As IAs podem ler o seu cérebro?",
                          "Com a leitura liberada, os trechos que ajudam em cada pergunta vão para a IA que responde, sem "
                          "perguntar. Para gravar, elas sempre precisam do seu aceite.", parent=self)
        yes = box.addButton("Liberar a leitura", QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton("Escolher por área depois", QMessageBox.ButtonRole.RejectRole)
        box.setEscapeButton(later)
        box.setWindowModality(Qt.WindowModality.NonModal)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.finished.connect(lambda _code: self._set_brain_open(True) if box.clickedButton() is yes else None)
        if first:
            box.finished.connect(lambda _code: self.first_steps.show())
        self.reading_box = box
        box.show()

    def _refresh_area_levels(self) -> None:
        opened = self.settings.brain_open
        self.brain_open_check.setChecked(opened)
        self.brain_open_hint.setText(
            "Ligado: o que ajudar em cada pergunta vai para a IA que responde, de qualquer área, inclusive telefones e valores "
            "que estejam nos documentos. Para gravar, elas sempre precisam do seu aceite." if opened else
            "Desligado: vale o nível de cada área, abaixo. Para gravar, elas sempre precisam do seu aceite.")
        self.areas_hint.setVisible(not opened)
        self.area_levels_box.setVisible(not opened)
        while self.area_levels_grid.count():
            item = self.area_levels_grid.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        self.area_level_combos = {}
        folders = self._memory_area_folders()
        if not folders:
            note = QLabel("Escolha a pasta da memória para classificar as áreas.")
            note.setObjectName("hint")
            self.area_levels_grid.addWidget(note, 0, 0)
            return
        levels = dict(self.settings.area_levels)
        for row, folder in enumerate(folders):
            name = QLabel(folder)
            combo = QComboBox()
            combo.setAccessibleName(f"Nível da área {folder}")
            for level in AreaLevel:
                combo.addItem(AREA_LEVEL_LABELS[level], level.value)
            combo.setCurrentIndex(combo.findData(levels.get(folder, AreaLevel.LOCAL_ONLY.value)))
            combo.activated.connect(
                lambda index, area=folder, box=combo: self._set_area_level(area, box.itemData(index)))
            self.area_levels_grid.addWidget(name, row, 0)
            self.area_levels_grid.addWidget(combo, row, 1)
            self.area_level_combos[folder] = combo
        self.area_levels_grid.setColumnStretch(1, 1)

    def _build_intelligence_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        heading = QLabel("Central de Inteligências")
        heading.setObjectName("title")
        intro = QLabel(
            "Quem pode trabalhar com você neste PC. As IAs de linha de comando respondem dentro do Pluribus, com a sua "
            "conta. Os apps abrem fora dele. Use Testar para confirmar que uma IA está respondendo."
        )
        intro.setWordWrap(True)
        self.intelligence_status = QLabel("Estados ainda não verificados.")
        refresh = QPushButton("Verificar disponibilidade")
        refresh.clicked.connect(self.refresh_intelligences)
        cards = QGridLayout()
        self.adapters = tuple(record.adapter for record in self.intelligence_service.catalog.all())
        self.adapter_status: dict[str, Availability] = {
            adapter.config.platform_id: Availability(AvailabilityState.REGISTERED, "Adaptador cadastrado; ainda não verificado.")
            for adapter in self.adapters
        }
        self.cli_labels: dict[str, QLabel] = {}
        self.test_buttons: dict[str, QPushButton] = {}
        self.key_buttons: dict[str, QPushButton] = {}
        self.technical_widgets: list[QWidget] = []
        self.app_labels: dict[str, QLabel] = {}
        self.card_labels: dict[str, QLabel] = {}
        self.environment_labels: dict[str, QLabel] = {}
        self.capability_labels: dict[str, QLabel] = {}
        for index, adapter in enumerate(self.adapters):
            config = adapter.config
            card = QFrame()
            card.setObjectName("platformCard")
            card_layout = QVBoxLayout(card)
            header = QHBoxLayout()
            title = QLabel(config.display_name)
            title.setObjectName("platformTitle")
            status_label = QLabel()
            status_label.setObjectName("platformStatus")
            self.card_labels[config.platform_id] = status_label
            app_label = QLabel()
            app_label.setObjectName("platformStatus")
            self.app_labels[config.platform_id] = app_label
            header.addWidget(title)
            header.addStretch()
            header.addWidget(app_label)
            desktop_names = config.desktop_process_names or ("não configurado",)
            desktop_markers = config.desktop_title_markers or ("não configurado",)
            details = QLabel(
                f"Executáveis Desktop esperados: {', '.join(desktop_names)} · "
                f"marcadores locais: {', '.join(desktop_markers)}"
            )
            details.setWordWrap(True)
            environment_label = QLabel()
            environment_label.setObjectName("environmentStatus")
            environment_label.setWordWrap(True)
            self.environment_labels[config.platform_id] = environment_label
            capability_label = QLabel()
            capability_label.setObjectName("capabilityStatus")
            capability_label.setWordWrap(True)
            self.capability_labels[config.platform_id] = capability_label
            actions = QHBoxLayout()
            open_button = QPushButton(f"Abrir {config.display_name}")
            open_button.clicked.connect(lambda _checked=False, current=adapter: self.open_platform(current))
            check_button = QPushButton("Verificar")
            check_button.clicked.connect(lambda _checked=False, current=adapter: self.check_adapter(current))
            actions.addWidget(open_button)
            actions.addWidget(check_button)
            card_layout.addLayout(header)
            cli_label = QLabel()
            cli_label.setWordWrap(True)
            self.cli_labels[config.platform_id] = cli_label
            card_layout.addWidget(cli_label)
            test_button = QPushButton("Testar")
            test_button.clicked.connect(lambda _checked=False, pid=config.platform_id: self.ai.verify(pid))
            self.test_buttons[config.platform_id] = test_button
            actions.insertWidget(0, test_button)
            if PLATFORM_COMMANDS.get(config.platform_id) in KEY_VARIABLES:
                key_button = QPushButton()
                key_button.clicked.connect(lambda _checked=False, pid=config.platform_id: self._change_key(pid))
                self.key_buttons[config.platform_id] = key_button
                actions.insertWidget(1, key_button)
            self.technical_widgets += [status_label, details, environment_label, capability_label]
            card_layout.addWidget(status_label)
            card_layout.addWidget(details)
            card_layout.addWidget(environment_label)
            card_layout.addWidget(capability_label)
            integration_note = QLabel(config.integration_note)
            integration_note.setWordWrap(True)
            card_layout.addWidget(integration_note)
            self.technical_widgets.append(integration_note)
            card_layout.addLayout(actions)
            cards.addWidget(card, index // 2, index % 2)
        cards.setColumnStretch(0, 1)
        cards.setColumnStretch(1, 1)
        layout.addWidget(heading)
        layout.addWidget(intro)
        technical = QCheckBox("Mostrar detalhes técnicos")
        technical.toggled.connect(self._show_technical)
        self.technical_widgets.append(self.intelligence_status)
        top = QHBoxLayout()
        top.addWidget(refresh)
        top.addWidget(technical)
        top.addStretch()
        layout.addLayout(top)
        layout.addWidget(self.intelligence_status)
        layout.addLayout(cards)
        layout.addStretch()
        self._render_intelligence_states()
        self._render_clis()
        self.ai.changed.connect(self._render_clis)
        self._show_technical(False)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(page)
        return scroll

    def _show_technical(self, shown: bool) -> None:
        for widget in self.technical_widgets:
            widget.setVisible(shown)

    _INSTALL = {"claude": "Claude Code (code.claude.com)", "chatgpt": "Codex CLI (developers.openai.com/codex)",
                "gemini": "Antigravity CLI (antigravity.google)"}

    def _render_clis(self) -> None:
        """In plain words: does it answer here, is the app open, and what to do when it does not."""
        texts = {"installed": ("Instalada neste PC. Clique em Testar para confirmar o login.", "#ffca78"),
                 "checking": ("Perguntando…", "#c09cff"),
                 "verified": ("Respondendo dentro do Pluribus.", "#7de6ba")}
        for record in self.intelligence_service.catalog.all():
            pid = record.platform_id
            state, detail = self.ai.state(pid)
            if state == "assisted":
                text, color = "Participa das demandas copiando e colando, pelo app.", "#c7bad8"
            elif state == "missing":
                text, color = (f"Não trabalha sozinha ainda: instale o {self._INSTALL[pid]} e entre com a sua conta.",
                               "#c7bad8")
            elif state == "failed":
                text, color = f"Não respondeu: {detail}", "#ff8194"
            else:
                text, color = texts[state]
            note = self.ai.note(pid)
            if pid == "muse" and any(cli["name"] == "muse" for cli in self.canvas_bridge.terminals.clis):
                note = "O Muse Code está neste PC: dá para usar num terminal do Integrar IAs."
            self.cli_labels[pid].setText(text + (f"\n{note}" if note and state != "missing" else ""))
            app, color_of_app = self._app_state(record)
            self.app_labels[pid].setText(app)
            self.app_labels[pid].setStyleSheet(f"color: {color_of_app}; font-weight: 600")
            self.cli_labels[pid].setStyleSheet(f"color: {color};")
            self.test_buttons[pid].setVisible(state not in ("assisted", "missing"))
            self.test_buttons[pid].setEnabled(state != "checking")
            if pid in self.key_buttons:
                keyed = bool(self.secrets.get(f"{PLATFORM_COMMANDS[pid]}-api"))
                self.key_buttons[pid].setText("Voltar ao login" if keyed else "Usar chave de API…")
                self.key_buttons[pid].setVisible(state != "missing")
                self.key_buttons[pid].setEnabled(state != "checking")
                if keyed:
                    self.cli_labels[pid].setText(self.cli_labels[pid].text() + "\nUsando a sua chave de API, cobrada por uso."
                                                 + (" As imagens continuam pelo login do ChatGPT." if pid == "chatgpt" else ""))

    def _app_state(self, record) -> tuple[str, str]:
        """The app of this IA in the user's words. "Closed" and "not installed" are different things."""
        desktop = record.environments.get(Surface.DESKTOP)
        state = desktop.discovery_state if desktop else None
        if state is DiscoveryState.FOUND:
            return "App aberto", "#7de6ba"
        if state is DiscoveryState.NOT_FOUND and desktop.process_state is DiscoveryState.FOUND:
            return "App aberto em segundo plano", "#7de6ba"
        installed = self.app_launcher.installed(record.platform_id)
        if state is DiscoveryState.NOT_FOUND and installed is not None:
            return ("App instalado, fechado agora", "#c09cff") if installed else ("App não encontrado neste PC", "#ffca78")
        return f"App: {platform_card(record).state_label.lower()}", "#c7bad8"

    def _rescan_apps(self) -> None:
        """Look again at which apps are open; cheap, reads only processes and windows."""
        if self.current_page != "intelligences":
            return
        self.intelligence_service.refresh()
        self._render_intelligence_states()
        self._render_clis()
        if self.app_launcher.searching:              # installed or not: known in a few seconds
            QTimer.singleShot(1500, self, self._rescan_apps)

    def _render_intelligence_states(self) -> None:
        catalog = self.intelligence_service.catalog
        try:
            with catalog.authorization_guard() as snapshot:
                records = snapshot.records()
                decisions_by_platform = {
                    record.platform_id: {
                        (cap.capability_id, cap.surface):
                            self.intelligence_service.policy_gate.classify_in_snapshot(snapshot, (cap,))
                        for cap in record.capabilities
                    }
                    for record in records
                }
        except ClockIntegrityError:
            # The catalog cannot provide a trustworthy temporal view; render
            # observed states with every policy decision visibly blocked.
            records = catalog.all()
            decisions_by_platform = {
                record.platform_id: {
                    (cap.capability_id, cap.surface): PolicyClass.CLARIFICATION_REQUIRED
                    for cap in record.capabilities
                }
                for record in records
            }
        self._render_intelligence_records(records, decisions_by_platform)

    def _render_intelligence_records(self, records, decisions_by_platform) -> None:
        colors = {
            DiscoveryState.FOUND: "#7de6ba",
            DiscoveryState.NOT_FOUND: "#ffca78",
            DiscoveryState.INDETERMINATE: "#c09cff",
            DiscoveryState.ERROR: "#ff8194",
        }
        for record in records:
            pid = record.platform_id
            desktop = record.environments.get(Surface.DESKTOP)
            web = record.environments.get(Surface.WEB)
            state = desktop.discovery_state if desktop else None
            status_label = self.card_labels[pid]
            status_label.setText(self._discovery_state_text(state))
            status_label.setStyleSheet(f"color: {colors.get(state, '#c09cff')}; font-weight: 600")
            status_label.setToolTip(desktop.evidence if desktop else "Ainda não verificado.")

            checked = desktop.checked_at.astimezone().strftime("%d/%m/%Y %H:%M:%S %Z") if desktop and desktop.checked_at else "não verificada"
            browser = web.browser if web and web.browser else "não identificado"
            context = self._evidence_text(web.controlled_context) if web else "desconhecido"
            self.environment_labels[pid].setText(
                f"Desktop — descoberta: {self._discovery_state_text(state)}; "
                f"processo: {self._component_state_text(desktop.process_state if desktop else None, 'processo')}; "
                f"janela: {self._component_state_text(desktop.window_state if desktop else None, 'janela')}; "
                f"executável: {desktop.executable_name or 'não associado' if desktop else 'não verificado'}; "
                f"classe: {desktop.window_class or 'não disponível' if desktop else 'não verificada'}; "
                f"versão/build: {self._version_build_text(desktop)}; autenticação: não verificada\n"
                f"Web — não verificada; navegador: {browser}; contexto controlado: {context}\n"
                f"Última verificação local: {checked}"
            )
            caps = record.capabilities
            counts: dict[PolicyClass, int] = {}
            decisions = decisions_by_platform.get(pid, {})
            for cap in caps:
                decision = decisions.get((cap.capability_id, cap.surface), PolicyClass.CLARIFICATION_REQUIRED)
                counts[decision] = counts.get(decision, 0) + 1
            cap_text = ", ".join(f"{state.value}: {count}" for state, count in counts.items())
            self.capability_labels[pid].setText(
                f"Capacidades catalogadas: {len(caps)} (Desktop/Web)\n"
                f"Decisões atuais da política: {cap_text or 'nenhuma'}"
            )
            names = "\n".join(
                f"{item.surface.value}: {item.capability_id} — {item.description}; "
                f"disponibilidade={item.user_availability.value}; acesso técnico={item.technical_access.value}; "
                f"autorização={item.authorization.value}; "
                f"decisão={decisions[(item.capability_id, item.surface)].value}"
                for item in caps
            )
            self.capability_labels[pid].setToolTip(names)
        self.intelligence_status.setText(
            "Descoberta somente leitura de processo e janela Desktop. Títulos completos, PID e HWND não são mantidos; "
            "a descoberta não altera capacidades. Web e autenticação permanecem não verificadas."
        )

    @staticmethod
    def _discovery_state_text(state: DiscoveryState | None) -> str:
        if state is None:
            return "não consultado"
        return {
            DiscoveryState.FOUND: "FOUND — processo e janela correspondentes",
            DiscoveryState.NOT_FOUND: "NOT_FOUND — consulta concluída sem correspondência",
            DiscoveryState.INDETERMINATE: "INDETERMINATE — consulta inconclusiva",
            DiscoveryState.ERROR: "ERROR — falha técnica",
        }[state]

    @staticmethod
    def _component_state_text(state: DiscoveryState | None, component: str) -> str:
        """Text for one component (process or window) on its own.

        Unlike the general result, a component FOUND says nothing about the
        other component, so it must never read as a matching pair.
        """
        if state is None:
            return "não consultado"
        feminine = component == "janela"
        return {
            DiscoveryState.FOUND: f"FOUND — {component} {'encontrada' if feminine else 'encontrado'}",
            DiscoveryState.NOT_FOUND: f"NOT_FOUND — {component} {'não encontrada' if feminine else 'não encontrado'}",
            DiscoveryState.INDETERMINATE: "INDETERMINATE — consulta inconclusiva",
            DiscoveryState.ERROR: "ERROR — falha técnica",
        }[state]

    @staticmethod
    def _version_build_text(observation) -> str:
        if observation is None:
            return "não verificados"
        return "/".join(value for value in (observation.version, observation.application_build) if value) or "não disponíveis"

    @staticmethod
    def _availability_from_discovery(observation: EnvironmentObservation) -> Availability:
        state = {
            DiscoveryState.FOUND: AvailabilityState.AVAILABLE,
            DiscoveryState.NOT_FOUND: AvailabilityState.NOT_FOUND,
            DiscoveryState.INDETERMINATE: AvailabilityState.INDETERMINATE,
            DiscoveryState.ERROR: AvailabilityState.COMMUNICATION_ERROR,
        }.get(observation.discovery_state, AvailabilityState.REGISTERED)
        return Availability(state, observation.evidence)

    @staticmethod
    def _environment_state_text(state: EnvironmentState) -> str:
        return {
            EnvironmentState.UNKNOWN: "Desconhecido / não verificado",
            EnvironmentState.NOT_INSTALLED: "Não instalado (verificado)",
            EnvironmentState.NOT_RUNNING: "Instalado, não em execução",
            EnvironmentState.RUNNING: "Processo em execução",
            EnvironmentState.WINDOW_DETECTED: "Janela detectada",
            EnvironmentState.AUTHENTICATED: "Autenticação verificada",
            EnvironmentState.UNAUTHENTICATED: "Não autenticado (verificado)",
            EnvironmentState.UNAVAILABLE: "Indisponível",
            EnvironmentState.ERROR: "Erro de identificação",
        }[state]

    @staticmethod
    def _evidence_text(value: EvidenceState) -> str:
        return {EvidenceState.UNKNOWN: "desconhecido", EvidenceState.YES: "sim", EvidenceState.NO: "não"}[value]

    @staticmethod
    def _runtime_text(observation) -> str:
        if observation is None:
            return "desconhecido"
        return {
            EnvironmentState.UNKNOWN: "desconhecido",
            EnvironmentState.NOT_INSTALLED: "não instalado",
            EnvironmentState.NOT_RUNNING: "não em execução",
            EnvironmentState.RUNNING: "em execução",
            EnvironmentState.WINDOW_DETECTED: "janela detectada",
            EnvironmentState.AUTHENTICATED: "autenticado",
            EnvironmentState.UNAUTHENTICATED: "não autenticado",
            EnvironmentState.UNAVAILABLE: "indisponível",
            EnvironmentState.ERROR: "erro de identificação",
        }[observation.runtime]

    @staticmethod
    def _auth_text(observation) -> str:
        if observation is None or observation.authentication is EnvironmentState.UNKNOWN:
            return "não verificada"
        return {
            EnvironmentState.AUTHENTICATED: "verificada",
            EnvironmentState.UNAUTHENTICATED: "não autenticado (verificado)",
        }.get(observation.authentication, "não verificada")

    def check_adapter(self, adapter) -> None:
        desktop, _web = self.intelligence_service.refresh_platform(adapter.config.platform_id)
        self.adapter_status[adapter.config.platform_id] = self._availability_from_discovery(desktop)
        self._render_intelligence_states()
        self._render_clis()
        self._reload_home()

    def refresh_intelligences(self) -> None:
        self.ai.refresh()
        self.intelligence_service.refresh()
        for adapter in self.adapters:
            desktop = self.intelligence_service.catalog.get(adapter.config.platform_id).environments[Surface.DESKTOP]
            self.adapter_status[adapter.config.platform_id] = self._availability_from_discovery(desktop)
        self._render_intelligence_states()
        self._render_clis()
        self._reload_home()

    def open_platform(self, adapter) -> None:
        """The official app when it is on this PC and confirmed; otherwise the web version."""
        opened, message = self.app_launcher.open(adapter.config.platform_id)
        self.toast.show_message(message)
        if not opened:
            self.adapter_status[adapter.config.platform_id] = Availability(
                AvailabilityState.COMMUNICATION_ERROR,
                message,
            )
            self._render_intelligence_states()
            return
        self.adapter_status[adapter.config.platform_id] = Availability(
            AvailabilityState.REGISTERED,
            "Abertura pedida ao Windows; sessão não verificada.",
        )
        self._render_intelligence_states()
        for wait in (2500, 8000):                    # some apps take a while to show their window
            QTimer.singleShot(wait, self, lambda current=adapter: self.check_adapter(current))

    def _refresh_memory(self) -> None:
        status = self.memory.status()
        if not status.configured:
            self.integrity.setText("Nenhuma memória escolhida · escolha a pasta com seus arquivos Markdown")
            self.integrity.setStyleSheet("color: #ffca78; font-weight: 600")
            self.source.setText(
                "A memória é uma pasta sua, com arquivos Markdown (.md). O Pluribus lê os arquivos e só grava "
                "quando você clica em Salvar no cérebro, sem apagar nada do que existe."
            )
            self._refresh_tree()
            return
        if status.recognized:
            state = "Estrutura reconhecida"
            color = "#7de6ba"
        elif status.root_exists:
            state = "Estrutura incompleta"
            color = "#ffca78"
        else:
            state = "Pasta não encontrada"
            color = "#ff8194"
        missing = f" · Ausentes: {', '.join(status.missing_folders)}" if status.missing_folders else ""
        self.integrity.setText(
            f"{state} · {status.document_count} Markdown · Inbox: {len(pending_items(self.memory, self.reviewed))} pendente(s){missing}"
        )
        self.integrity.setStyleSheet(f"color: {color}; font-weight: 600")
        layout = self.memory.layout
        if layout.primary_context is not None:
            origins = [Path(path).name for path in layout.origin_sources if (self.memory.root / path).is_file()]
            self.source.setText(
                f"Fonte principal: {'presente' if status.primary_context_exists else 'ausente'} — {self.memory.root / layout.primary_context}\n"
                + (f"Fontes de origem: {' e '.join(origins)} (precedência inferior). " if origins else "")
                + "Conflitos são apresentados sem resolução automática."
            )
        else:
            self.source.setText(
                "Memória livre: cada pasta de primeiro nível é uma área; uma pasta chamada Inbox guarda as pendências."
            )
        self._refresh_tree()

    def _refresh_tree(self, _query: str = "") -> None:
        if not hasattr(self, "tree"):
            return
        self.tree.clear()
        query = self.search_edit.text().strip() if hasattr(self, "search_edit") else ""
        documents = self.memory.search(query) if query else self.memory.documents()
        folders: dict[str, QTreeWidgetItem] = {}
        waiting = {item.path for item in pending_items(self.memory, self.reviewed)}
        for document in documents:
            folder = folders.get(document.category)
            if folder is None:
                folder = QTreeWidgetItem([document.category])
                folders[document.category] = folder
                self.tree.addTopLevelItem(folder)
            name = Path(document.relative_path).name
            tags = []
            if document.is_primary_context:
                tags.append("Fonte principal")
            elif document.is_origin_source:
                tags.append("Origem")
            if document.relative_path in waiting:
                tags.append("Pendente")
            item = QTreeWidgetItem([f"{name}{'  ·  ' + ', '.join(tags) if tags else ''}"])
            item.setData(0, Qt.ItemDataRole.UserRole, document.relative_path)
            folder.addChild(item)
            folder.setExpanded(True)

    def _open_selected_document(self) -> None:
        items = self.tree.selectedItems()
        if not items:
            return
        relative_path = items[0].data(0, Qt.ItemDataRole.UserRole)
        if not relative_path:
            return
        try:
            content = self.memory.read(relative_path)
            if "<!doctype" in content[:600].lower() and "```" not in content[:600]:     # a page saved whole: its code, as text
                self.viewer.setPlainText(content)
            else:
                self.viewer.setMarkdown(f"# {relative_path}\n\n{content}")
        except (OSError, UnicodeError, ValueError) as error:
            self.viewer.setPlainText(f"Não foi possível abrir o documento.\n\n{error}")

    def _open_memory_document(self, path: str) -> None:
        """From a list of the home to the document itself."""
        self.show_page("memory")
        self.search_edit.clear()
        self._refresh_tree()
        for number in range(self.tree.topLevelItemCount()):
            folder = self.tree.topLevelItem(number)
            for index in range(folder.childCount()):
                if folder.child(index).data(0, Qt.ItemDataRole.UserRole) == path:
                    self.tree.setCurrentItem(folder.child(index))
                    self._open_selected_document()
                    return

    def _mark_reviewed(self, path: str) -> None:
        item = next((item for item in pending_items(self.memory, self.reviewed) if item.path == path), None)
        if item is None:
            return

        def mark(done: bool) -> None:
            self.reviewed.mark(item, done)
            self._refresh_memory()
            self._reload_home()
        mark(True)
        self.toast.show_message(f"“{item.title}” saiu das pendências. O documento continua no cérebro.", "Desfazer", lambda: mark(False))

    def _choose_memory_path(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "Selecionar a pasta da memória", self.path_edit.text())
        if selected:
            self.path_edit.setText(selected)

    def _connect_memory_path(self) -> None:
        path = self.path_edit.text().strip()
        if not path:
            return
        self.memory = MemoryService(path, self.settings.memory_layout)
        if self.memory.status().root_exists:
            # Only an existing folder is remembered; a typo must not become the saved choice.
            self.settings = replace(self.settings, memory_path=path)
            try:
                self.settings_store.save(self.settings)
            except OSError:
                self.settings_problems = (*self.settings_problems, "save_failed")
        self._refresh_memory()
        self._reload_home()
        self._refresh_settings_page()

    def _reload_home(self) -> None:
        if hasattr(self, "home_bridge"):
            self.home_bridge.reload()

    def _set_reduce_motion(self, checked: bool) -> None:
        self.settings = replace(self.settings, reduce_motion=bool(checked))
        try:
            self.settings_store.save(self.settings)
        except OSError:
            self.settings_problems = (*self.settings_problems, "save_failed")
        self._refresh_settings_page()
        self.home_bridge.set_reduce_motion(
            effective_reduce_motion(self.settings.reduce_motion, self.system_animations_disabled))
        self.flow_bridge.set_reduce_motion(self.home_bridge.reduceMotion)

    def _update_home_activity(self) -> None:
        """Animate only while the home is actually on screen (not hidden, not minimized)."""
        if hasattr(self, "home_bridge") and hasattr(self, "home"):
            self.home_bridge.set_active(self.isVisible() and not self.isMinimized() and self.home.isVisible())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._update_home_activity()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._update_home_activity()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == event.Type.WindowStateChange:
            self._update_home_activity()
        elif event.type() == event.Type.ActivationChange and self.isActiveWindow() and hasattr(self, "current_page"):
            QTimer.singleShot(0, self, self._rescan_apps)    # back from opening or closing an app

    def _on_home_navigation(self, key: str) -> None:
        if key == "refresh":
            self.refresh_intelligences()
        elif key in self.page_widgets:
            self.show_page(key)

    def _choose_memory_from_home(self) -> None:
        first = not self.memory.configured
        selected = QFileDialog.getExistingDirectory(self, "Selecionar a pasta da memória", self.path_edit.text())
        if selected:
            self.path_edit.setText(selected)
            self._connect_memory_path()
            self._offer_open_reading(first)

    def _use_brain(self, root: Path) -> None:
        first = not self.memory.configured
        self.path_edit.setText(str(root))
        self._connect_memory_path()
        self._offer_open_reading(first)

    def _create_brain(self) -> None:
        """For whoever does not have a brain yet: a new folder with the areas and what each one is for."""
        parent = documents_folder()
        try:
            root = create_brain(parent, date.today())
        except FileExistsError:
            existing = parent / BRAIN_NAME
            self.toast.show_message(f"Já existe uma pasta {BRAIN_NAME} em Documentos. Nada foi mudado nela.",
                                    *(("Usar esta", lambda: self._use_brain(existing)) if is_brain(existing) else ()), seconds=30)
            return
        except OSError:
            log.exception("Cérebro não criado")
            self.toast.show_message("Não foi possível criar a pasta nesse lugar.")
            return
        self._use_brain(root)
        self.toast.show_message("Cérebro criado em Documentos. Comece preenchendo o contexto-definitivo.md, em 01-Perfil.", "Abrir pasta",
                                lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(root))), seconds=60)

    def _count_use(self) -> None:
        """A minute with Pluribus in front of the user."""
        if not self.isActiveWindow():
            return
        self.usage.add_minute()
        busy = (self.flow_bridge.working or self.assistant.working or self.team_talk.working or self.day.working
                or self.assistant.phase != "idle" or self.day.state["open"] or self.first_steps.state["open"])
        if self.usage.due() and support.available() and not busy:
            self.usage.asked()
            self._offer_coffee()

    def _coffee_sent(self) -> None:
        self.usage.thank()
        self._usage_timer.stop()

    def _offer_coffee(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(QMessageBox.Icon.NoIcon, "Um cafezinho?", f"☕  {support.TITLE}", parent=self)
        box.setInformativeText(support.TEXT)
        if support.pix_key():
            box.addButton("Copiar chave Pix", QMessageBox.ButtonRole.AcceptRole).clicked.connect(self._copy_pix)
        if support.paypal():
            box.addButton("Abrir o PayPal", QMessageBox.ButtonRole.AcceptRole).clicked.connect(
                lambda: (QDesktopServices.openUrl(QUrl(support.paypal())), self._coffee_sent()))
        box.setEscapeButton(box.addButton("Agora não", QMessageBox.ButtonRole.RejectRole))
        box.setWindowModality(Qt.WindowModality.NonModal)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)      # who is typing goes on typing
        self.coffee_box = box
        box.show()

    def _copy_pix(self) -> None:
        QApplication.clipboard().setText(support.pix_key())
        self._coffee_sent()
        self.toast.show_message("Chave Pix copiada. No app do seu banco, escolha Pix e cole. Obrigado!", seconds=30)

    def _open_manual(self) -> None:
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(MANUAL))):
            self.toast.show_message(f"O manual está em {MANUAL}")

    # ----- an API key instead of the login (1.0) --------------------------------------------------
    def _change_key(self, platform_id: str) -> None:
        command, name = PLATFORM_COMMANDS[platform_id], self._names()[platform_id]
        secret = f"{command}-api"
        if self.secrets.get(secret):
            gone = self.secrets.forget(secret)
            self.toast.show_message(f"{name} volta a usar o login do programa. A chave foi apagada deste PC." if gone else
                                    f"Não foi possível apagar a chave. Apague em Gerenciador de Credenciais, item Pluribus/{secret}.")
        else:
            key, accepted = QInputDialog.getText(
                self, f"Chave de API para {name}", "Cole a chave. Ela fica no cofre do Windows, e cada resposta passa a ser "
                "cobrada por uso na conta dela.", QLineEdit.EchoMode.Password)
            key = key.strip()
            if not accepted or not key:
                return
            if not re.fullmatch(r"[A-Za-z0-9_-]{20,300}", key):
                self.toast.show_message("Isto não parece uma chave de API. Copie a chave inteira, sem espaços.")
                return
            if not self.secrets.set(secret, key):
                self.toast.show_message("O Windows não deixou guardar a chave no cofre dele.")
                return
            self.toast.show_message(f"{name} vai usar a chave de API. Testando…")
        self.ai.refresh()
        self._render_clis()
        self.ai.verify(platform_id)

    def show_page(self, key: str) -> None:
        if key not in self.page_widgets:
            return
        for name, widget in self.page_widgets.items():
            if name != key:
                widget.hide()
        # The QML home has its own sidebar; every other page uses the classic one.
        self.nav_panel.setVisible(not (key == "home" and self.home_is_qml))
        self.nav_buttons[key].setChecked(True)
        if key == "home":
            self._reload_home()
        elif key == "settings":
            self._refresh_settings_page()
        self.page_widgets[key].show()
        self.current_page = key
        self._update_home_activity()
        if key == "intelligences":
            QTimer.singleShot(0, self, self._rescan_apps)

    def show_memory(self) -> None:
        self.show_page("memory")

    def show_intelligences(self) -> None:
        self.show_page("intelligences")

    def show_settings(self) -> None:
        self.show_page("settings")

    def show_home(self) -> None:
        self.show_page("home")


def prepare_terminals() -> bool:
    """Set up the web engine used by the terminal blocks. Must run before the QApplication exists.
    False (terminals shown as unavailable) when the engine or the pseudo-console is missing."""
    import sys
    if sys.platform != "win32":
        return False
    try:
        import winpty  # noqa: F401 - the pseudo-console the terminals run in
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtWebEngineQuick import QtWebEngineQuick
        from pluribus.desktop.site_preview import register
        register()
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        QtWebEngineQuick.initialize()
    except Exception:  # noqa: BLE001 - any failure only turns the terminals off
        return False
    return True


class DocumentViewer(QTextBrowser):
    """A document of the memory, as text. It may have come from anywhere, so the images and links inside it open nothing:
    on Windows, only looking for an image in "\\\\server\\folder" would hand the user's sign-in to that server."""

    def __init__(self) -> None:
        super().__init__()
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)

    def loadResource(self, _kind, _url):  # noqa: N802 (Qt API)
        return QByteArray()


def set_app_icon(app: QApplication) -> None:
    """The Pluribus icon on the window and on the taskbar (where Windows would show Python's)."""
    import sys
    from PySide6.QtGui import QIcon
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Pluribus.Desktop")
    app.setWindowIcon(QIcon(str(APP_ICON)))


def another_is_open(folder: Path):
    """The lock this app holds while open, or None when another Pluribus already has it.
    Two apps writing the same demands and documents would overwrite each other."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return QLockFile("")
    lock = QLockFile(str(folder / "aberto.lock"))
    lock.setStaleLockTime(0)       # a lock left by a crash is recognised by its process, not by its age
    if lock.tryLock(200) or lock.error() != QLockFile.LockError.LockFailedError:
        return lock
    return None


def main() -> None:
    os.environ.setdefault("PYTHONNOUSERSITE", "1")      # the programs started here do not mix with another Python of the PC
    # A program is looked for in PATH only, never first in the current folder: a "claude.exe" left in a folder is not run.
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")
    start_logging()
    terminals_available = prepare_terminals()
    app = QApplication([])
    set_app_icon(app)
    store = SettingsStore()
    lock = another_is_open(store.path.parent)
    if lock is None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(None, "Pluribus", "O Pluribus já está aberto neste PC.")
        return
    window = MainWindow(settings_store=store, cloud_account=CloudAccount(default_secrets()), workspace_store=WorkspaceStore(),
                        terminals_available=terminals_available, ai=AiService(), voice=Voice(),
                        data_folder=store.path.parent)
    window.app_launcher.prefetch()  # find the official apps in the background; the first click is then quick
    if not window.memory.configured and not window.home_is_qml:
        # First use without the new home: open the memory screen directly.
        # (The QML home shows its own "Escolher pasta" prompt.)
        window.show_memory()
    window.show()
    QTimer.singleShot(3000, window.voice.warm)     # the transcription, if the user already activated it
    app.exec()
