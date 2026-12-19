"""Dark theme with Super Famicom accents (the four face-button colours)."""

BG = "#16151c"
PANEL = "#1f1d27"
PANEL_2 = "#2a2734"
BORDER = "#3a3647"
TEXT = "#e9e6f2"
TEXT_DIM = "#9893a8"
ACCENT = "#8b7fd1"          # SNES console lavender
SNES_RED = "#e0475b"        # A
SNES_YELLOW = "#f2c14e"     # B
SNES_BLUE = "#4f8fe8"       # X
SNES_GREEN = "#47b881"      # Y
WAVE_BG = "#121117"
WAVE = "#b9b0f5"
WAVE_FILL = "#5b5199"
GRID = "#2c2a36"
RESERVED = "#34303f"
SEGMENTS = [SNES_RED, SNES_YELLOW, SNES_BLUE, SNES_GREEN, ACCENT, "#e98ad1", "#5fd0d6", "#c7a26b"]

_ICONS = {
    "check.svg": "<svg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 16 16'>"
                 "<path d='M3.5 8.5l3 3 6-7' stroke='#ffffff' stroke-width='2.2' fill='none' "
                 "stroke-linecap='round' stroke-linejoin='round'/></svg>",
    "up.svg": "<svg xmlns='http://www.w3.org/2000/svg' width='8' height='5' viewBox='0 0 8 5'>"
              f"<path d='M0 5L4 0L8 5Z' fill='{TEXT_DIM}'/></svg>",
    "down.svg": "<svg xmlns='http://www.w3.org/2000/svg' width='8' height='5' viewBox='0 0 8 5'>"
                f"<path d='M0 0L4 5L8 0Z' fill='{TEXT_DIM}'/></svg>",
}


def _icon_dir() -> str:
    """Qt stylesheets can't use data: URLs, so write the tiny icons to a cache folder."""
    import os
    import tempfile
    d = os.path.join(tempfile.gettempdir(), "smpak-theme-v1")
    os.makedirs(d, exist_ok=True)
    for name, svg in _ICONS.items():
        path = os.path.join(d, name)
        if not os.path.exists(path):
            with open(path, "w") as f:
                f.write(svg)
    return d.replace("\\", "/")


def qss() -> str:
    icons = _icon_dir()
    return _QSS.replace("@ICONS@", icons)


_QSS = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-size: 13px; }}
QMainWindow::separator {{ background: {BORDER}; width: 1px; height: 1px; }}
QFrame#panel, QGroupBox {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QGroupBox {{ margin-top: 14px; padding: 10px 8px 8px 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {TEXT_DIM}; }}
QLabel {{ background: transparent; }}
QLabel#title {{ font-size: 18px; font-weight: 700; color: {TEXT}; }}
QLabel#dim {{ color: {TEXT_DIM}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px 6px; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {PANEL_2}; selection-background-color: {ACCENT}; }}
QPushButton {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 12px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed {{ background: {ACCENT}; }}
QPushButton:disabled {{ color: {TEXT_DIM}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: #fff; font-weight: 600; }}
QPushButton#primary:disabled {{ background: {PANEL_2}; border-color: {BORDER}; color: {TEXT_DIM}; }}
QPushButton#danger:hover {{ border-color: {SNES_RED}; color: {SNES_RED}; }}
QListWidget, QTableWidget {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px;
    alternate-background-color: #222029; outline: none; }}
QListWidget::item {{ padding: 3px 6px; }}
QListWidget::item:selected, QTableWidget::item:selected {{ background: {ACCENT}; color: #fff; }}
QHeaderView::section {{ background: {PANEL_2}; color: {TEXT_DIM}; border: none; padding: 4px; }}
QProgressBar {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {SNES_GREEN}; border-radius: 5px; }}
QSlider::groove:horizontal {{ height: 4px; background: {PANEL_2}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 14px; margin: -6px 0; border-radius: 7px; }}
QToolBar {{ background: {PANEL}; border: none; border-bottom: 1px solid {BORDER}; spacing: 6px; padding: 4px; }}
QToolButton {{ padding: 6px 10px; border-radius: 6px; }}
QToolButton:hover {{ background: {PANEL_2}; }}
QCheckBox {{ background: transparent; spacing: 8px; }}
QTableView::indicator, QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {BORDER}; background: {PANEL_2}; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QTableView::indicator:checked, QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT};
    image: url(@ICONS@/check.svg); }}
QCheckBox::indicator:disabled {{ background: {BG}; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    background: {PANEL}; border: none; width: 16px; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover,
QDoubleSpinBox::down-button:hover {{ background: {BORDER}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url(@ICONS@/up.svg); width: 8px; height: 5px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url(@ICONS@/down.svg); width: 8px; height: 5px; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox::down-arrow {{ image: url(@ICONS@/down.svg); width: 8px; height: 5px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {BORDER}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QStatusBar {{ background: {PANEL}; color: {TEXT_DIM}; }}
QToolTip {{ background: {PANEL_2}; color: {TEXT}; border: 1px solid {BORDER}; }}
"""
