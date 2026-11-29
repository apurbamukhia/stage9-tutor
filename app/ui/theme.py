"""Visual theme: standard and high-contrast, with adjustable text size (Decision 18B)."""
from __future__ import annotations

# v0.7.0 design tokens. Ink on paper, a fountain-pen blue for actions, one highlighter yellow for "today" and
# "suggested", and one colour per subject used everywhere (dots, rings, stripes).
STANDARD = {
    "bg": "#f6f7f9", "panel": "#ffffff", "text": "#1b2236", "muted": "#5d6678", "faint": "#8a93a5",
    "border": "#e3e6ec", "border_strong": "#cfd4dd", "hover": "#f1f3f7",
    "side_bg": "#141b2d", "side_text": "#b9c2d6", "side_head": "#6f7a93", "side_active": "#222c45",
    "side_active_text": "#ffffff", "side_line": "#26304a",
    "accent": "#2350b8", "accent_hover": "#1c4296", "accent_text": "#ffffff", "accent_soft": "#eaf0fc",
    "highlight": "#ffe27a", "highlight_text": "#3d3000",
    "warn_bg": "#fff7e3", "warn_text": "#6b4b00", "warn_border": "#f1d995",
    "err_bg": "#fdeeee", "err_text": "#8a1c1c", "err_border": "#f1bcbc",
    "ok_bg": "#eaf6ef", "ok_text": "#14532d", "ok_border": "#b3dcc3",
    "info_bg": "#f0f4fc", "info_text": "#1e3a6b", "info_border": "#cbd8f0",
    "demo_bg": "#f3ecfb", "demo_text": "#4a2380", "demo_border": "#ddcdf3", "input_bg": "#ffffff", "sel": "#e3ebfb",
}
HIGH_CONTRAST = {
    "bg": "#000000", "panel": "#0a0a0a", "text": "#ffffff", "muted": "#e6e6e6", "faint": "#e6e6e6",
    "border": "#ffffff", "border_strong": "#ffffff", "hover": "#1a1a1a",
    "side_bg": "#000000", "side_text": "#ffffff", "side_head": "#ffff00", "side_active": "#ffff00",
    "side_active_text": "#000000", "side_line": "#ffffff",
    "accent": "#ffff00", "accent_hover": "#ffff66", "accent_text": "#000000", "accent_soft": "#1a1a00",
    "highlight": "#ffff00", "highlight_text": "#000000",
    "warn_bg": "#000000", "warn_text": "#ffff00", "warn_border": "#ffff00",
    "err_bg": "#000000", "err_text": "#ff8080", "err_border": "#ff8080",
    "ok_bg": "#000000", "ok_text": "#7CFC00", "ok_border": "#7CFC00",
    "info_bg": "#000000", "info_text": "#00ffff", "info_border": "#00ffff",
    "demo_bg": "#000000", "demo_text": "#ff66ff", "demo_border": "#ff66ff", "input_bg": "#000000", "sel": "#333300",
}
# v0.8.0: classic pages shown beside the new dark screens use the same "Night study" colours.
DARK = {
    "bg": "#0b1020", "panel": "#11182a", "text": "#e9edf5", "muted": "#b7c0d4", "faint": "#95a0b8",
    "border": "#1f2840", "border_strong": "#2a3452", "hover": "#161f35",
    "side_bg": "#0a0e1c", "side_text": "#b7c0d4", "side_head": "#95a0b8", "side_active": "#161f35",
    "side_active_text": "#ffffff", "side_line": "#1f2840",
    "accent": "#ffd95a", "accent_hover": "#ffe27f", "accent_text": "#1a1500", "accent_soft": "#2a2410",
    "highlight": "#ffd95a", "highlight_text": "#1a1500",
    "warn_bg": "#2a2410", "warn_text": "#ffd95a", "warn_border": "#5a4c14",
    "err_bg": "#2b1418", "err_text": "#f5a3a3", "err_border": "#5a2a2a",
    "ok_bg": "#0e3024", "ok_text": "#43d399", "ok_border": "#1d5a44",
    "info_bg": "#18224a", "info_text": "#aec0ff", "info_border": "#2a3a72",
    "demo_bg": "#1c1630", "demo_text": "#cdb8ff", "demo_border": "#3a2c66", "input_bg": "#0e1424", "sel": "#22305a",
}
SUBJECT_COLOURS = {"MATH": "#2350b8", "ENG": "#a23b72", "SCI": "#1f8a70"}
SUBJECT_COLOURS_HC = {"MATH": "#00ffff", "ENG": "#ff66ff", "SCI": "#7cfc00"}


def subject_colour(code: str | None, high_contrast: bool = False) -> str:
    return (SUBJECT_COLOURS_HC if high_contrast else SUBJECT_COLOURS).get(code or "", "#8a93a5")


# Status colours: (background, text) - always paired with a text label, never colour alone.
STATUS_STD = {
    "not_started": ("#eceef2", "#4a5263"), "introduced": ("#e4ecf7", "#294a7a"),
    "practising": ("#fff1d6", "#7a4d00"), "demonstrated_understanding": ("#dff3e6", "#17603a"),
    "needs_review": ("#fde4e1", "#8f2618"), "confirmed": ("#c9ebd5", "#0d4a2a"),
    "provisional": ("#e6f4ea", "#2d6a43"), "review": ("#efe5fb", "#5a2a8f"), "due": ("#fdf0d5", "#7a5200"),
}
STATUS_HC = {k: ("#000000", "#ffffff") for k in STATUS_STD}

STATUS_LABELS = {
    "not_started": "Not started", "introduced": "Introduced", "practising": "Practising",
    "demonstrated_understanding": "Demonstrated", "needs_review": "Needs review",
}
MASTERY_LABELS = {"none": "-", "provisional": "Provisional", "confirmed": "Mastery confirmed"}
RETENTION_LABELS = {"n/a": "-", "scheduled": "Check scheduled", "due": "Retention check due",
                    "retained": "Retained", "declined": "Declined - review"}


def palette(high_contrast: bool, dark: bool = False) -> dict:
    return HIGH_CONTRAST if high_contrast else (DARK if dark else STANDARD)


def status_colors(high_contrast: bool) -> dict:
    return STATUS_HC if high_contrast else STATUS_STD


def stylesheet(font_pt: int, high_contrast: bool, dark: bool = False) -> str:
    c = palette(high_contrast, dark)
    title = font_pt + 9
    h2 = font_pt + 4
    h3 = font_pt + 1.5
    small = max(8, font_pt - 1)
    bw = "2px" if high_contrast else "1px"
    return f"""
* {{ font-size: {font_pt}pt; color: {c['text']}; }}
QMainWindow, QDialog, QWidget#Page, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {c['bg']}; }}
QWidget#Sidebar {{ background: {c['side_bg']}; }}
QWidget#LegacyArea {{ background: {c['bg']}; }}
QLabel#Brand {{ color: {c['side_active_text'] if not high_contrast else '#ffff00'}; font-size: {font_pt + 2.5}pt; font-weight: 600; }}
QLabel#BrandSub {{ color: {c['side_head']}; font-size: {small}pt; }}
QLabel#NavHead {{ color: {c['side_head']}; font-size: {small}pt; font-weight: 600; padding: 14px 16px 4px 16px; }}
QPushButton#Nav {{ background: transparent; color: {c['side_text']}; border: none; text-align: left;
    padding: 9px 12px 9px 14px; margin: 1px 10px; border-radius: 8px; font-size: {font_pt + 0.5}pt; }}
QPushButton#Nav:hover {{ background: {c['side_active']}; color: {c['side_active_text']}; }}
QPushButton#Nav:checked {{ background: {c['side_active']}; color: {c['side_active_text']}; font-weight: 600; }}
QPushButton#ModeSwitch {{ background: transparent; color: {c['side_text']}; border: {bw} solid {c['side_line']};
    border-radius: 10px; text-align: left; padding: 0; margin: 4px 10px 8px 10px; min-height: 56px; }}
QPushButton#ModeSwitch:hover {{ background: {c['side_active']}; color: {c['side_active_text']}; }}
QPushButton#ModeSwitch::menu-indicator {{ subcontrol-position: right center; right: 10px; }}
QWidget#GroupTabBar {{ background: {c['bg']}; border-bottom: {bw} solid {c['border']}; }}
QTabBar#GroupTabs::tab {{ background: transparent; padding: 10px 2px 11px 2px; margin-right: 26px; border: none;
    color: {c['muted']}; font-size: {font_pt + 0.5}pt; }}
QTabBar#GroupTabs::tab:hover {{ color: {c['text']}; }}
QTabBar#GroupTabs::tab:selected {{ color: {c['text']}; border-bottom: 2px solid {c['accent']}; font-weight: 600; }}
QLabel#PageTitle {{ font-size: {title}pt; font-weight: 600; }}
QLabel#PageSub {{ color: {c['muted']}; }}
QLabel#H2 {{ font-size: {h2}pt; font-weight: 600; }}
QLabel#SectionTitle {{ font-size: {h3}pt; font-weight: 600; }}
QLabel#CardTitle {{ font-weight: 600; font-size: {h3}pt; }}
QLabel#Muted {{ color: {c['muted']}; }}
QLabel#Small {{ color: {c['muted']}; font-size: {small}pt; }}
QLabel#Faint {{ color: {c['faint']}; font-size: {small}pt; }}
QLabel#BigNumber, QLabel#BigNum {{ font-size: {font_pt + 13}pt; font-weight: 600; }}
QLabel#StatValue {{ font-size: {font_pt + 10}pt; font-weight: 600; }}
QLabel#StatLabel {{ color: {c['muted']}; }}
QLabel#Highlight {{ background: {c['highlight']}; color: {c['highlight_text']}; border-radius: 4px; padding: 1px 6px; font-weight: 600; }}
QLabel#EmptyTitle {{ font-size: {h3}pt; font-weight: 600; }}
QFrame#Card, QFrame#Panel {{ background: {c['panel']}; border: {bw} solid {c['border']}; border-radius: 12px; }}
QFrame#Row {{ background: transparent; border: none; border-top: {bw} solid {c['border']}; }}
QFrame#Banner_warn {{ background: {c['warn_bg']}; border: {bw} solid {c['warn_border']}; border-radius: 10px; }}
QFrame#Banner_warn QLabel {{ color: {c['warn_text']}; }}
QFrame#Banner_err {{ background: {c['err_bg']}; border: {bw} solid {c['err_border']}; border-radius: 10px; }}
QFrame#Banner_err QLabel {{ color: {c['err_text']}; }}
QFrame#Banner_ok {{ background: {c['ok_bg']}; border: {bw} solid {c['ok_border']}; border-radius: 10px; }}
QFrame#Banner_ok QLabel {{ color: {c['ok_text']}; }}
QFrame#Banner_info {{ background: {c['info_bg']}; border: {bw} solid {c['info_border']}; border-radius: 10px; }}
QFrame#Banner_info QLabel {{ color: {c['info_text']}; }}
QLabel#DemoBar {{ background: {c['demo_bg']}; color: {c['demo_text']}; border-bottom: {bw} solid {c['demo_border']};
    padding: 6px 28px; font-size: {small}pt; }}
QPushButton {{ background: {c['panel']}; border: {bw} solid {c['border_strong']}; border-radius: 8px; padding: 6px 14px; min-height: 20px; }}
QPushButton:hover {{ background: {c['hover']}; }}
QPushButton:pressed {{ background: {c['border']}; }}
QPushButton:disabled {{ color: {c['faint']}; border-color: {c['border']}; }}
QPushButton:focus {{ border: 2px solid {c['accent']}; }}
QPushButton#Primary {{ background: {c['accent']}; color: {c['accent_text']}; border: {bw} solid {c['accent']}; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {c['accent_hover']}; border-color: {c['accent_hover']}; }}
QPushButton#Primary:disabled {{ background: {c['border']}; border-color: {c['border']}; color: {c['muted']}; }}
QPushButton#Ghost {{ background: transparent; border: {bw} solid transparent; color: {c['accent']}; font-weight: 600; }}
QPushButton#Ghost:hover {{ background: {c['accent_soft']}; }}
QPushButton#Danger {{ color: {c['err_text']}; border-color: {c['err_border']}; }}
QPushButton#Danger:hover {{ background: {c['err_bg']}; }}
QPushButton#Choice {{ text-align: left; padding: 10px 14px; border-radius: 10px; min-height: 40px; }}
QPushButton#Choice:checked {{ border: 2px solid {c['accent']}; background: {c['accent_soft']}; font-weight: 600; }}
QPushButton#Link {{ background: transparent; border: none; color: {c['accent']}; padding: 2px 4px; }}
QPushButton#Link:hover {{ text-decoration: underline; }}
QPushButton#Seg {{ background: transparent; border: none; border-radius: 7px; padding: 5px 14px; color: {c['muted']}; }}
QPushButton#Seg:hover {{ color: {c['text']}; }}
QPushButton#Seg:checked {{ background: {c['panel']}; color: {c['text']}; font-weight: 600; border: {bw} solid {c['border']}; }}
QFrame#SegBar {{ background: {c['hover'] if not high_contrast else '#000'}; border: {bw} solid {c['border']}; border-radius: 9px; }}
QPushButton:checked {{ background: {c['accent_soft']}; border: {bw} solid {c['accent']}; color: {c['accent']}; font-weight: 600; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTextBrowser {{
    background: {c['input_bg']}; border: {bw} solid {c['border_strong']}; border-radius: 8px; padding: 5px 8px;
    selection-background-color: {c['sel']}; selection-color: {c['text']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 2px solid {c['accent']}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {c['panel']}; selection-background-color: {c['sel']}; border: {bw} solid {c['border']}; }}
QTextBrowser {{ background: {c['panel']}; border: {bw} solid {c['border']}; border-radius: 12px; padding: 10px 12px; }}
QTableWidget, QTreeWidget, QListWidget {{ background: {c['panel']}; border: {bw} solid {c['border']}; border-radius: 12px;
    gridline-color: {c['border']}; selection-background-color: {c['sel']}; selection-color: {c['text']};
    alternate-background-color: {c['panel']}; outline: 0; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {c['panel']}; color: {c['muted']}; border: none; border-bottom: {bw} solid {c['border']};
    padding: 9px 10px; font-weight: 600; font-size: {small}pt; }}
QTableWidget::item {{ padding: 7px 10px; border-bottom: 1px solid {c['border']}; }}
QTableWidget::item:hover {{ background: {c['hover']}; }}
QTableWidget::item:selected {{ background: {c['sel']}; color: {c['text']}; }}
QListWidget::item {{ padding: 6px 8px; }}
QListWidget::item:selected {{ background: {c['sel']}; color: {c['text']}; }}
QListWidget#Cards {{ background: {c['bg']}; border: none; }}
QListWidget#Cards::item {{ background: transparent; border: none; }}
QListWidget#Cards::item:selected {{ background: transparent; }}
QFrame#SourceCard {{ background: {c['panel']}; border: {bw} solid {c['border']}; border-radius: 12px; }}
QFrame#SourceCard:hover {{ border-color: {c['border_strong']}; }}
QFrame#SourceCard[selected="true"] {{ border: 2px solid {c['accent']}; background: {c['accent_soft']}; }}
QFrame#Day {{ background: {c['panel']}; border: {bw} solid {c['border']}; border-radius: 10px; }}
QFrame#DayToday {{ background: {c['panel']}; border: 2px solid {c['highlight'] if not high_contrast else '#ffff00'}; border-radius: 10px; }}
QLabel#Chip {{ border-radius: 9px; padding: 2px 9px; font-size: {small}pt; font-weight: 600; }}
QTabWidget::pane {{ border: {bw} solid {c['border']}; border-radius: 12px; background: {c['panel']}; top: -1px; }}
QTabBar::tab {{ background: transparent; padding: 8px 2px; margin-right: 22px; border: none; color: {c['muted']}; }}
QTabBar::tab:selected {{ color: {c['text']}; border-bottom: 2px solid {c['accent']}; font-weight: 600; }}
QGroupBox {{ border: {bw} solid {c['border']}; border-radius: 12px; margin-top: 14px; padding-top: 8px; background: {c['panel']}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; font-weight: 600; }}
QProgressBar {{ border: none; border-radius: 4px; background: {c['border']}; height: 8px; text-align: center; font-size: {small}pt; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 4px; }}
QStatusBar {{ background: {c['bg']}; border-top: {bw} solid {c['border']}; }}
QStatusBar QLabel {{ color: {c['faint']}; font-size: {small}pt; padding: 0 6px; }}
QStatusBar::item {{ border: none; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; }}
QSplitter::handle {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['border_strong']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {c['faint']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QMenu {{ background: {c['panel']}; border: {bw} solid {c['border']}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 7px 26px 7px 14px; border-radius: 6px; }}
QMenu::item:selected {{ background: {c['sel']}; color: {c['text']}; }}
QMenu::section {{ color: {c['muted']}; font-size: {small}pt; font-weight: 600; padding: 8px 14px 4px 14px; }}
QMenu::separator {{ height: 1px; background: {c['border']}; margin: 5px 8px; }}
QToolTip {{ background: {c['panel']}; color: {c['text']}; border: 1px solid {c['border']}; padding: 6px 8px; }}
"""
