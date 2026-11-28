"""Visual theme: standard and high-contrast, with adjustable text size (Decision 18B)."""
from __future__ import annotations

STANDARD = {
    "bg": "#f4f5f7", "panel": "#ffffff", "text": "#1d2433", "muted": "#5b6475", "border": "#dde1e8",
    "side_bg": "#16213a", "side_text": "#c9d1e3", "side_head": "#7f8bab", "side_active": "#24345a",
    "side_active_text": "#ffffff", "accent": "#1f5fbf", "accent_text": "#ffffff", "accent_soft": "#e7eefb",
    "warn_bg": "#fff6e0", "warn_text": "#6b4b00", "warn_border": "#f0d38a",
    "err_bg": "#fdecec", "err_text": "#8a1c1c", "err_border": "#f1b5b5",
    "ok_bg": "#e8f5ee", "ok_text": "#14532d", "ok_border": "#a8d8b9",
    "info_bg": "#eef3fb", "info_text": "#1e3a6b", "info_border": "#c3d3ee",
    "demo_bg": "#5b2a86", "demo_text": "#ffffff", "input_bg": "#ffffff", "sel": "#d6e4fb",
}
HIGH_CONTRAST = {
    "bg": "#000000", "panel": "#0a0a0a", "text": "#ffffff", "muted": "#e6e6e6", "border": "#ffffff",
    "side_bg": "#000000", "side_text": "#ffffff", "side_head": "#ffff00", "side_active": "#ffff00",
    "side_active_text": "#000000", "accent": "#ffff00", "accent_text": "#000000", "accent_soft": "#1a1a00",
    "warn_bg": "#000000", "warn_text": "#ffff00", "warn_border": "#ffff00",
    "err_bg": "#000000", "err_text": "#ff8080", "err_border": "#ff8080",
    "ok_bg": "#000000", "ok_text": "#7CFC00", "ok_border": "#7CFC00",
    "info_bg": "#000000", "info_text": "#00ffff", "info_border": "#00ffff",
    "demo_bg": "#ff00ff", "demo_text": "#000000", "input_bg": "#000000", "sel": "#333300",
}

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


def palette(high_contrast: bool) -> dict:
    return HIGH_CONTRAST if high_contrast else STANDARD


def status_colors(high_contrast: bool) -> dict:
    return STATUS_HC if high_contrast else STATUS_STD


def stylesheet(font_pt: int, high_contrast: bool) -> str:
    c = palette(high_contrast)
    big = font_pt + 9
    h2 = font_pt + 4
    small = max(8, font_pt - 1)
    bw = "2px" if high_contrast else "1px"
    return f"""
* {{ font-size: {font_pt}pt; color: {c['text']}; }}
QMainWindow, QDialog, QWidget#Page, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {c['bg']}; }}
QWidget#Sidebar {{ background: {c['side_bg']}; }}
QLabel#Brand {{ color: {c['side_active_text'] if not high_contrast else '#ffff00'}; font-size: {font_pt + 3}pt; font-weight: 700; padding: 18px 16px 2px 16px; }}
QLabel#BrandSub {{ color: {c['side_head']}; font-size: {small}pt; padding: 0 16px 14px 16px; }}
QLabel#NavHead {{ color: {c['side_head']}; font-size: {small}pt; font-weight: 700; letter-spacing: 1px; padding: 14px 16px 4px 16px; }}
QPushButton#Nav {{ background: transparent; color: {c['side_text']}; border: none; text-align: left; padding: 12px 16px 12px 22px; border-radius: 0; font-size: {font_pt + 1}pt; }}
QWidget#GroupTabBar {{ background: {c['bg']}; border-bottom: {bw} solid {c['border']}; }}
QTabBar#GroupTabs::tab {{ background: transparent; padding: 9px 18px 10px 18px; margin-right: 4px; border: none; color: {c['muted']}; font-size: {font_pt + 0.5}pt; }}
QTabBar#GroupTabs::tab:hover {{ color: {c['text']}; }}
QTabBar#GroupTabs::tab:selected {{ color: {c['text']}; border-bottom: 3px solid {c['accent']}; font-weight: 600; }}
QPushButton#Nav:hover {{ background: {c['side_active']}; color: {c['side_active_text']}; }}
QPushButton#Nav:checked {{ background: {c['side_active']}; color: {c['side_active_text']}; font-weight: 600; border-left: 3px solid {c['accent'] if not high_contrast else '#000'}; }}
QLabel#PageTitle {{ font-size: {big}pt; font-weight: 700; }}
QLabel#BigNumber {{ font-size: {font_pt + 14}pt; font-weight: 700; padding-right: 8px; }}
QLabel#PageSub {{ color: {c['muted']}; }}
QLabel#H2 {{ font-size: {h2}pt; font-weight: 700; }}
QLabel#Muted {{ color: {c['muted']}; }}
QLabel#Small {{ color: {c['muted']}; font-size: {small}pt; }}
QLabel#BigNum {{ font-size: {font_pt + 12}pt; font-weight: 700; }}
QFrame#Card {{ background: {c['panel']}; border: {bw} solid {c['border']}; border-radius: 8px; }}
QFrame#Banner_warn {{ background: {c['warn_bg']}; border: {bw} solid {c['warn_border']}; border-radius: 6px; }}
QFrame#Banner_warn QLabel {{ color: {c['warn_text']}; }}
QFrame#Banner_err {{ background: {c['err_bg']}; border: {bw} solid {c['err_border']}; border-radius: 6px; }}
QFrame#Banner_err QLabel {{ color: {c['err_text']}; }}
QFrame#Banner_ok {{ background: {c['ok_bg']}; border: {bw} solid {c['ok_border']}; border-radius: 6px; }}
QFrame#Banner_ok QLabel {{ color: {c['ok_text']}; }}
QFrame#Banner_info {{ background: {c['info_bg']}; border: {bw} solid {c['info_border']}; border-radius: 6px; }}
QFrame#Banner_info QLabel {{ color: {c['info_text']}; }}
QLabel#DemoBar {{ background: {c['demo_bg']}; color: {c['demo_text']}; font-weight: 600; padding: 5px 12px; }}
QPushButton {{ background: {c['panel']}; border: {bw} solid {c['border']}; border-radius: 6px; padding: 6px 14px; }}
QPushButton:hover {{ border-color: {c['accent']}; }}
QPushButton:disabled {{ color: {c['muted']}; }}
QPushButton#Primary {{ background: {c['accent']}; color: {c['accent_text']}; border: {bw} solid {c['accent']}; font-weight: 600; }}
QPushButton#Primary:disabled {{ background: {c['border']}; border-color: {c['border']}; color: {c['muted']}; }}
QPushButton#Danger {{ color: {c['err_text']}; border-color: {c['err_border']}; }}
QPushButton#Link {{ background: transparent; border: none; color: {c['accent']}; padding: 2px 4px; text-decoration: underline; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTextBrowser {{
    background: {c['input_bg']}; border: {bw} solid {c['border']}; border-radius: 5px; padding: 4px 6px; selection-background-color: {c['sel']}; selection-color: {c['text']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus {{ border: 2px solid {c['accent']}; }}
QComboBox QAbstractItemView {{ background: {c['panel']}; selection-background-color: {c['sel']}; }}
QTableWidget, QTreeWidget, QListWidget {{ background: {c['panel']}; border: {bw} solid {c['border']}; border-radius: 6px;
    gridline-color: {c['border']}; selection-background-color: {c['sel']}; selection-color: {c['text']}; alternate-background-color: {c['bg']}; }}
QHeaderView::section {{ background: {c['bg']}; border: none; border-bottom: {bw} solid {c['border']}; padding: 8px 8px; font-weight: 600; }}
QTableWidget::item {{ padding: 6px 8px; border-bottom: 1px solid {c['border']}; }}
QPushButton:checked {{ background: {c['sel']}; border: 2px solid {c['accent']}; font-weight: 600; }}
QListWidget#Cards {{ background: {c['bg']}; border: none; }}
QListWidget#Cards::item {{ background: transparent; border: none; }}
QListWidget#Cards::item:selected {{ background: transparent; }}
QFrame#SourceCard {{ background: {c['panel']}; border: {bw} solid {c['border']}; border-radius: 10px; }}
QFrame#SourceCard[selected="true"] {{ border: 2px solid {c['accent']}; background: {c['sel']}; }}
QFrame#Day {{ background: {c['bg']}; border: {bw} solid {c['border']}; border-radius: 6px; }}
QFrame#DayToday {{ background: {c['sel']}; border: 2px solid {c['accent']}; border-radius: 6px; }}
QLabel#CardTitle {{ font-weight: 700; font-size: {font_pt + 1}pt; }}
QLabel#Chip {{ border-radius: 9px; padding: 2px 9px; font-size: {small}pt; font-weight: 600; }}
QTabWidget::pane {{ border: {bw} solid {c['border']}; border-radius: 6px; background: {c['panel']}; top: -1px; }}
QTabBar::tab {{ background: transparent; padding: 7px 14px; border: none; color: {c['muted']}; }}
QTabBar::tab:selected {{ color: {c['text']}; border-bottom: 3px solid {c['accent']}; font-weight: 600; }}
QGroupBox {{ border: {bw} solid {c['border']}; border-radius: 6px; margin-top: 14px; padding-top: 8px; background: {c['panel']}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; font-weight: 600; }}
QProgressBar {{ border: {bw} solid {c['border']}; border-radius: 4px; background: {c['bg']}; height: 10px; text-align: center; font-size: {small}pt; }}
QProgressBar::chunk {{ background: {c['accent']}; border-radius: 3px; }}
QStatusBar {{ background: {c['panel']}; border-top: {bw} solid {c['border']}; }}
QStatusBar QLabel {{ color: {c['muted']}; font-size: {small}pt; }}
QCheckBox::indicator {{ width: 16px; height: 16px; }}
QToolTip {{ background: {c['panel']}; color: {c['text']}; border: 1px solid {c['border']}; }}
"""
