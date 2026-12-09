"""Refined High-Contrast Dark and Light Qt Stylesheets for Photography Wrapped 2026."""

from __future__ import annotations

FONT_STACK = '"PingFang TC", "Noto Sans TC", "SF Pro Text", "Helvetica Neue", ".AppleSystemUIFont", sans-serif'

DARK_QSS = f"""
QWidget {{
    background-color: #11151b;
    color: #edf2f7;
    font-family: {FONT_STACK};
    font-size: 13px;
}}
QMainWindow {{
    background-color: #11151b;
}}
QFrame#Sidebar {{
    background-color: #0b0e13;
    border-right: 1px solid #222834;
}}
QLabel#BrandTitle {{
    font-size: 15px;
    font-weight: 700;
    color: #ffffff;
    background: transparent;
}}
QLabel#BrandSubtitle {{
    font-size: 11px;
    color: #8b9bb4;
    background: transparent;
}}
QLabel#NavGroupHeader {{
    font-size: 10px;
    font-weight: 700;
    color: #6b7b94;
    padding: 6px 6px 2px 6px;
    background: transparent;
    letter-spacing: 0.5px;
}}
QLabel#ReadOnlyBanner {{
    background-color: #102921;
    color: #7ee8bd;
    border: 1px solid #1f5442;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#WarningBanner {{
    background-color: #2c2110;
    color: #ffd382;
    border: 1px solid #6b4e1d;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12px;
}}
QLabel#InfoHint {{
    background-color: #152238;
    color: #9dc5ff;
    border: 1px solid #284673;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12px;
}}
QLabel#PageTitle {{
    font-size: 21px;
    font-weight: 700;
    color: #ffffff;
    background: transparent;
}}
QLabel#PageSubtitle {{
    font-size: 12px;
    color: #93a3ba;
    background: transparent;
}}
QLabel#SectionTitle {{
    font-size: 14px;
    font-weight: 600;
    color: #e6edf7;
    background: transparent;
}}
QLabel#KpiValue {{
    font-size: 22px;
    font-weight: 700;
    color: #ffffff;
    background: transparent;
}}
QLabel#KpiLabel {{
    font-size: 11px;
    color: #93a3ba;
    background: transparent;
}}
QLabel#StatusBadge {{
    border-radius: 6px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 700;
}}
QLabel#StatusBadge[state="idle"] {{
    background-color: #1c2432;
    color: #93c5fd;
    border: 1px solid #2d3b52;
}}
QLabel#StatusBadge[state="running"] {{
    background-color: #1d4ed8;
    color: #ffffff;
    border: 1px solid #3b82f6;
}}
QLabel#StatusBadge[state="success"] {{
    background-color: #134e35;
    color: #a7f3d0;
    border: 1px solid #1f7a54;
}}
QLabel#StatusBadge[state="warning"] {{
    background-color: #5c3d0e;
    color: #fde68a;
    border: 1px solid #926018;
}}
QLabel#StatusBadge[state="error"] {{
    background-color: #7f1d1d;
    color: #fecaca;
    border: 1px solid #b91c1c;
}}
QLabel#ToastPill {{
    border-radius: 12px;
    padding: 3px 12px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#ToastPill[kind="info"] {{
    background-color: #1e3a5f;
    color: #dbeafe;
    border: 1px solid #3b82f6;
}}
QLabel#ToastPill[kind="success"] {{
    background-color: #14532d;
    color: #dcfce7;
    border: 1px solid #22c55e;
}}
QLabel#ToastPill[kind="warning"] {{
    background-color: #451a03;
    color: #fef3c7;
    border: 1px solid #f59e0b;
}}
QLabel#ToastPill[kind="error"] {{
    background-color: #7f1d1d;
    color: #fee2e2;
    border: 1px solid #ef4444;
}}
QFrame#Card {{
    background-color: #181d26;
    border: 1px solid #27303f;
    border-radius: 11px;
}}
QFrame#Card[clickable="true"]:hover {{
    background-color: #1d2430;
    border: 1px solid #4c7dd6;
}}
QFrame#AccentCard {{
    background-color: #142033;
    border: 1px solid #2c4a75;
    border-radius: 12px;
}}
QFrame#GlobalStatusBar {{
    background-color: #0b0e13;
    border-top: 1px solid #222834;
}}
QPushButton#NavButton {{
    text-align: left;
    padding: 8px 11px;
    border-radius: 8px;
    border: 1px solid transparent;
    background-color: transparent;
    color: #b8c4d6;
    font-size: 13px;
}}
QPushButton#NavButton:hover {{
    background-color: #171d27;
    color: #ffffff;
}}
QPushButton#NavButton[active="true"] {{
    background-color: #1d3557;
    border: 1px solid #3b6ba8;
    color: #ffffff;
    font-weight: 600;
}}
QPushButton#StepperBtn {{
    text-align: left;
    padding: 8px 12px;
    border-radius: 9px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#StepperBtn[step_state="done"] {{
    background-color: #122b22;
    color: #7ee8bd;
    border: 1px solid #225c46;
}}
QPushButton#StepperBtn[step_state="active"] {{
    background-color: #1c355c;
    color: #ffffff;
    border: 1px solid #4f86e8;
}}
QPushButton#StepperBtn[step_state="todo"] {{
    background-color: #181d26;
    color: #8e9eb5;
    border: 1px solid #283140;
}}
QPushButton#StepperBtn:hover {{
    border-color: #60a5fa;
}}
QPushButton {{
    background-color: #212834;
    color: #edf2f7;
    border: 1px solid #364152;
    border-radius: 7px;
    padding: 6px 12px;
    min-height: 24px;
}}
QPushButton:hover {{
    background-color: #2c3545;
    border-color: #50607a;
}}
QPushButton:focus {{
    border: 2px solid #60a5fa;
}}
QPushButton:disabled {{
    background-color: #171b22;
    color: #5c6778;
    border-color: #232a35;
}}
QPushButton#PrimaryButton {{
    background-color: #2563eb;
    color: #ffffff;
    border: 1px solid #4f86f7;
    font-weight: 600;
}}
QPushButton#PrimaryButton:hover {{
    background-color: #3b76f6;
}}
QPushButton#PrimaryButton:disabled {{
    background-color: #1a2d52;
    color: #7894c4;
    border-color: #243c6b;
}}
QPushButton#SuccessButton {{
    background-color: #059669;
    color: #ffffff;
    border: 1px solid #10b981;
    font-weight: 600;
}}
QPushButton#SuccessButton:hover {{
    background-color: #10b981;
}}
QPushButton#GhostButton {{
    background-color: transparent;
    color: #9fb0c8;
    border: 1px solid transparent;
    padding: 5px 10px;
}}
QPushButton#GhostButton:hover {{
    background-color: #1c222d;
    color: #ffffff;
    border-color: #2d3646;
}}
QPushButton#PillButton {{
    background-color: #1a202a;
    color: #aebcd0;
    border: 1px solid #2e3747;
    border-radius: 14px;
    padding: 4px 12px;
}}
QPushButton#PillButton[active="true"] {{
    background-color: #2563eb;
    color: #ffffff;
    border-color: #60a5fa;
    font-weight: 600;
}}
QPushButton#DangerButton {{
    background-color: #5c1f24;
    color: #ffd6d9;
    border: 1px solid #9e3740;
}}
QPushButton#DangerButton:hover {{
    background-color: #78272e;
}}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {{
    background-color: #0e1116;
    color: #edf2f7;
    border: 1px solid #313b4b;
    border-radius: 7px;
    padding: 5px 9px;
    selection-background-color: #2563eb;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 2px solid #60a5fa;
}}
QTableWidget, QListWidget, QTreeWidget {{
    background-color: #131720;
    alternate-background-color: #181e29;
    color: #edf2f7;
    border: 1px solid #27303f;
    border-radius: 8px;
    gridline-color: #222a36;
}}
QTableWidget::item, QListWidget::item {{
    padding: 4px 6px;
}}
QTableWidget::item:selected, QListWidget::item:selected {{
    background-color: #1f3c68;
    color: #ffffff;
}}
QHeaderView::section {{
    background-color: #1b212c;
    color: #c7d2e2;
    padding: 7px 9px;
    border: none;
    border-right: 1px solid #27303f;
    border-bottom: 1px solid #27303f;
    font-weight: 600;
}}
QProgressBar {{
    background-color: #0e1116;
    border: 1px solid #313b4b;
    border-radius: 6px;
    text-align: center;
    color: #edf2f7;
    min-height: 16px;
}}
QProgressBar::chunk {{
    background-color: #3b82f6;
    border-radius: 5px;
}}
QTabWidget::pane {{
    border: 1px solid #27303f;
    border-radius: 10px;
    background-color: #151a22;
}}
QTabBar::tab {{
    background-color: #181d26;
    color: #a6b4c8;
    padding: 8px 16px;
    border: 1px solid #27303f;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    margin-right: 4px;
}}
QTabBar::tab:hover {{
    color: #ffffff;
    background-color: #1f2633;
}}
QTabBar::tab:selected {{
    background-color: #1d3557;
    color: #ffffff;
    border-color: #3b6ba8;
    font-weight: 600;
}}
QCheckBox {{
    spacing: 7px;
    background: transparent;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QSplitter::handle {{
    background-color: #222834;
    width: 3px;
    height: 3px;
}}
QSplitter::handle:hover {{
    background-color: #3b82f6;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #334054;
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: #4d607d;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: #334054;
    border-radius: 4px;
    min-width: 28px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}
QToolTip {{
    background-color: #1e2633;
    color: #f1f5f9;
    border: 1px solid #3c4b63;
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12px;
}}
"""

LIGHT_QSS = f"""
QWidget {{
    background-color: #f5f7fa;
    color: #161c26;
    font-family: {FONT_STACK};
    font-size: 13px;
}}
QMainWindow {{
    background-color: #f5f7fa;
}}
QFrame#Sidebar {{
    background-color: #ebf0f6;
    border-right: 1px solid #d1dbe6;
}}
QLabel#BrandTitle {{
    font-size: 15px;
    font-weight: 700;
    color: #0f172a;
    background: transparent;
}}
QLabel#BrandSubtitle {{
    font-size: 11px;
    color: #52637a;
    background: transparent;
}}
QLabel#NavGroupHeader {{
    font-size: 10px;
    font-weight: 700;
    color: #6b7d94;
    padding: 6px 6px 2px 6px;
    background: transparent;
    letter-spacing: 0.5px;
}}
QLabel#ReadOnlyBanner {{
    background-color: #e6f7ef;
    color: #0d5c3a;
    border: 1px solid #96d8b9;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#WarningBanner {{
    background-color: #fff6e0;
    color: #7c4d00;
    border: 1px solid #e6c173;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12px;
}}
QLabel#InfoHint {{
    background-color: #e8f1fe;
    color: #144699;
    border: 1px solid #a9c7f5;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12px;
}}
QLabel#PageTitle {{
    font-size: 21px;
    font-weight: 700;
    color: #0f172a;
    background: transparent;
}}
QLabel#PageSubtitle {{
    font-size: 12px;
    color: #52637a;
    background: transparent;
}}
QLabel#SectionTitle {{
    font-size: 14px;
    font-weight: 600;
    color: #182334;
    background: transparent;
}}
QLabel#KpiValue {{
    font-size: 22px;
    font-weight: 700;
    color: #0f172a;
    background: transparent;
}}
QLabel#KpiLabel {{
    font-size: 11px;
    color: #52637a;
    background: transparent;
}}
QLabel#StatusBadge {{
    border-radius: 6px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 700;
}}
QLabel#StatusBadge[state="idle"] {{
    background-color: #dce7f5;
    color: #1d4ed8;
    border: 1px solid #b5cbe8;
}}
QLabel#StatusBadge[state="running"] {{
    background-color: #1d63eb;
    color: #ffffff;
    border: 1px solid #154cc2;
}}
QLabel#StatusBadge[state="success"] {{
    background-color: #dcfce7;
    color: #14532d;
    border: 1px solid #86efac;
}}
QLabel#StatusBadge[state="warning"] {{
    background-color: #fef3c7;
    color: #92400e;
    border: 1px solid #fcd34d;
}}
QLabel#StatusBadge[state="error"] {{
    background-color: #fee2e2;
    color: #991b1b;
    border: 1px solid #fca5a5;
}}
QLabel#ToastPill {{
    border-radius: 12px;
    padding: 3px 12px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#ToastPill[kind="info"] {{
    background-color: #dbeafe;
    color: #1e40af;
    border: 1px solid #93c5fd;
}}
QLabel#ToastPill[kind="success"] {{
    background-color: #dcfce7;
    color: #166534;
    border: 1px solid #86efac;
}}
QLabel#ToastPill[kind="warning"] {{
    background-color: #fef3c7;
    color: #92400e;
    border: 1px solid #fcd34d;
}}
QLabel#ToastPill[kind="error"] {{
    background-color: #fee2e2;
    color: #991b1b;
    border: 1px solid #fca5a5;
}}
QFrame#Card {{
    background-color: #ffffff;
    border: 1px solid #d5dde8;
    border-radius: 11px;
}}
QFrame#Card[clickable="true"]:hover {{
    background-color: #f8fbff;
    border: 1px solid #3b82f6;
}}
QFrame#AccentCard {{
    background-color: #f0f6ff;
    border: 1px solid #b7d2fa;
    border-radius: 12px;
}}
QFrame#GlobalStatusBar {{
    background-color: #ebf0f6;
    border-top: 1px solid #d1dbe6;
}}
QPushButton#NavButton {{
    text-align: left;
    padding: 8px 11px;
    border-radius: 8px;
    border: 1px solid transparent;
    background-color: transparent;
    color: #304156;
    font-size: 13px;
}}
QPushButton#NavButton:hover {{
    background-color: #dce4ee;
    color: #0f172a;
}}
QPushButton#NavButton[active="true"] {{
    background-color: #d4e4fb;
    border: 1px solid #6b9ee8;
    color: #0e3875;
    font-weight: 600;
}}
QPushButton#StepperBtn {{
    text-align: left;
    padding: 8px 12px;
    border-radius: 9px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#StepperBtn[step_state="done"] {{
    background-color: #e6f7ef;
    color: #0d5c3a;
    border: 1px solid #8fd5b5;
}}
QPushButton#StepperBtn[step_state="active"] {{
    background-color: #dbeafe;
    color: #1e3a8a;
    border: 1px solid #3b82f6;
}}
QPushButton#StepperBtn[step_state="todo"] {{
    background-color: #ffffff;
    color: #5b6d84;
    border: 1px solid #d5dde8;
}}
QPushButton#StepperBtn:hover {{
    border-color: #2563eb;
}}
QPushButton {{
    background-color: #ffffff;
    color: #161c26;
    border: 1px solid #c2ccd9;
    border-radius: 7px;
    padding: 6px 12px;
    min-height: 24px;
}}
QPushButton:hover {{
    background-color: #eef3f9;
    border-color: #8fa1b8;
}}
QPushButton:focus {{
    border: 2px solid #1d63eb;
}}
QPushButton:disabled {{
    background-color: #eef1f5;
    color: #93a0b0;
    border-color: #d7dfe8;
}}
QPushButton#PrimaryButton {{
    background-color: #1d63eb;
    color: #ffffff;
    border: 1px solid #164ec2;
    font-weight: 600;
}}
QPushButton#PrimaryButton:hover {{
    background-color: #1553cc;
}}
QPushButton#PrimaryButton:disabled {{
    background-color: #a9c4f5;
    color: #ffffff;
    border-color: #93b5f0;
}}
QPushButton#SuccessButton {{
    background-color: #059669;
    color: #ffffff;
    border: 1px solid #047857;
    font-weight: 600;
}}
QPushButton#SuccessButton:hover {{
    background-color: #047857;
}}
QPushButton#GhostButton {{
    background-color: transparent;
    color: #46576c;
    border: 1px solid transparent;
    padding: 5px 10px;
}}
QPushButton#GhostButton:hover {{
    background-color: #dce4ee;
    color: #0f172a;
}}
QPushButton#PillButton {{
    background-color: #ffffff;
    color: #425368;
    border: 1px solid #c5cfd9;
    border-radius: 14px;
    padding: 4px 12px;
}}
QPushButton#PillButton[active="true"] {{
    background-color: #1d63eb;
    color: #ffffff;
    border-color: #164ec2;
    font-weight: 600;
}}
QPushButton#DangerButton {{
    background-color: #fde8ea;
    color: #8c1d27;
    border: 1px solid #df8c94;
}}
QPushButton#DangerButton:hover {{
    background-color: #fbd0d5;
}}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {{
    background-color: #ffffff;
    color: #161c26;
    border: 1px solid #c2ccd9;
    border-radius: 7px;
    padding: 5px 9px;
    selection-background-color: #1d63eb;
    selection-color: #ffffff;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 2px solid #1d63eb;
}}
QTableWidget, QListWidget, QTreeWidget {{
    background-color: #ffffff;
    alternate-background-color: #f7f9fc;
    color: #161c26;
    border: 1px solid #d5dde8;
    border-radius: 8px;
    gridline-color: #e5eaf1;
}}
QTableWidget::item, QListWidget::item {{
    padding: 4px 6px;
}}
QTableWidget::item:selected, QListWidget::item:selected {{
    background-color: #dbeafe;
    color: #0f172a;
}}
QHeaderView::section {{
    background-color: #eef2f7;
    color: #253447;
    padding: 7px 9px;
    border: none;
    border-right: 1px solid #d5dde8;
    border-bottom: 1px solid #d5dde8;
    font-weight: 600;
}}
QProgressBar {{
    background-color: #e6ebf1;
    border: 1px solid #c3cdd9;
    border-radius: 6px;
    text-align: center;
    color: #161c26;
    min-height: 16px;
}}
QProgressBar::chunk {{
    background-color: #1d63eb;
    border-radius: 5px;
}}
QTabWidget::pane {{
    border: 1px solid #d5dde8;
    border-radius: 10px;
    background-color: #ffffff;
}}
QTabBar::tab {{
    background-color: #eaeff5;
    color: #46576c;
    padding: 8px 16px;
    border: 1px solid #d5dde8;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    margin-right: 4px;
}}
QTabBar::tab:hover {{
    background-color: #dfe7f1;
    color: #0f172a;
}}
QTabBar::tab:selected {{
    background-color: #ffffff;
    color: #0e3875;
    font-weight: 600;
}}
QCheckBox {{
    spacing: 7px;
    background: transparent;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QSplitter::handle {{
    background-color: #d1dbe6;
    width: 3px;
    height: 3px;
}}
QSplitter::handle:hover {{
    background-color: #1d63eb;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #c1ccd9;
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: #94a6bc;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: #c1ccd9;
    border-radius: 4px;
    min-width: 28px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}
QToolTip {{
    background-color: #1e293b;
    color: #f8fafc;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12px;
}}
"""


def get_stylesheet(theme: str) -> str:
    return LIGHT_QSS if theme == "light" else DARK_QSS
