"""High-contrast Dark and Light Qt Stylesheets for Photography Wrapped 2026."""

from __future__ import annotations

FONT_STACK = '"PingFang TC", "Noto Sans TC", "Helvetica Neue", ".AppleSystemUIFont", sans-serif'

DARK_QSS = f"""
QWidget {{
    background-color: #14171c;
    color: #edf1f7;
    font-family: {FONT_STACK};
    font-size: 13px;
}}
QMainWindow {{
    background-color: #14171c;
}}
QFrame#Sidebar {{
    background-color: #0e1116;
    border-right: 1px solid #262c36;
}}
QLabel#BrandTitle {{
    font-size: 15px;
    font-weight: 700;
    color: #ffffff;
    background: transparent;
}}
QLabel#BrandSubtitle {{
    font-size: 11px;
    color: #8fa3bf;
    background: transparent;
}}
QLabel#ReadOnlyBanner {{
    background-color: #162a22;
    color: #7ae2b2;
    border: 1px solid #24523f;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#WarningBanner {{
    background-color: #2d2212;
    color: #ffd080;
    border: 1px solid #6b4e1d;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 12px;
}}
QLabel#PageTitle {{
    font-size: 20px;
    font-weight: 700;
    color: #ffffff;
    background: transparent;
}}
QLabel#PageSubtitle {{
    font-size: 12px;
    color: #9ba8ba;
    background: transparent;
}}
QLabel#SectionTitle {{
    font-size: 14px;
    font-weight: 600;
    color: #e4ebf5;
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
    color: #9ba8ba;
    background: transparent;
}}
QFrame#Card {{
    background-color: #1b2028;
    border: 1px solid #2b323e;
    border-radius: 10px;
}}
QFrame#GlobalStatusBar {{
    background-color: #0e1116;
    border-top: 1px solid #262c36;
}}
QPushButton#NavButton {{
    text-align: left;
    padding: 9px 12px;
    border-radius: 7px;
    border: 1px solid transparent;
    background-color: transparent;
    color: #c2ccd9;
    font-size: 13px;
}}
QPushButton#NavButton:hover {{
    background-color: #1c222b;
    color: #ffffff;
}}
QPushButton#NavButton[active="true"] {{
    background-color: #213754;
    border: 1px solid #3c699e;
    color: #ffffff;
    font-weight: 600;
}}
QPushButton {{
    background-color: #232a35;
    color: #edf1f7;
    border: 1px solid #394252;
    border-radius: 6px;
    padding: 6px 12px;
    min-height: 24px;
}}
QPushButton:hover {{
    background-color: #2e3746;
    border-color: #4f5d73;
}}
QPushButton:focus {{
    border: 2px solid #5aa2ff;
}}
QPushButton:disabled {{
    background-color: #191d24;
    color: #657082;
    border-color: #262c36;
}}
QPushButton#PrimaryButton {{
    background-color: #2a6df4;
    color: #ffffff;
    border: 1px solid #4d88ff;
    font-weight: 600;
}}
QPushButton#PrimaryButton:hover {{
    background-color: #3a7bff;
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
    background-color: #101318;
    color: #edf1f7;
    border: 1px solid #343d4c;
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: #2a6df4;
}}
QLineEdit:focus, QComboBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 2px solid #5aa2ff;
}}
QTableWidget, QListWidget, QTreeWidget {{
    background-color: #141820;
    alternate-background-color: #191f29;
    color: #edf1f7;
    border: 1px solid #2b323e;
    border-radius: 6px;
    gridline-color: #262d38;
}}
QHeaderView::section {{
    background-color: #1d232d;
    color: #c7d1df;
    padding: 6px 8px;
    border: none;
    border-right: 1px solid #2b323e;
    border-bottom: 1px solid #2b323e;
    font-weight: 600;
}}
QProgressBar {{
    background-color: #101318;
    border: 1px solid #343d4c;
    border-radius: 5px;
    text-align: center;
    color: #edf1f7;
    min-height: 16px;
}}
QProgressBar::chunk {{
    background-color: #2a6df4;
    border-radius: 4px;
}}
QTabWidget::pane {{
    border: 1px solid #2b323e;
    border-radius: 8px;
    background-color: #161a21;
}}
QTabBar::tab {{
    background-color: #1b2028;
    color: #aeb8c7;
    padding: 7px 14px;
    border: 1px solid #2b323e;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 3px;
}}
QTabBar::tab:selected {{
    background-color: #213754;
    color: #ffffff;
    font-weight: 600;
}}
QCheckBox {{
    spacing: 6px;
    background: transparent;
}}
QScrollArea {{
    border: none;
    background: transparent;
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
    background-color: #eaeff5;
    border-right: 1px solid #cfd8e3;
}}
QLabel#BrandTitle {{
    font-size: 15px;
    font-weight: 700;
    color: #101824;
    background: transparent;
}}
QLabel#BrandSubtitle {{
    font-size: 11px;
    color: #4f6076;
    background: transparent;
}}
QLabel#ReadOnlyBanner {{
    background-color: #e6f6ee;
    color: #0e5c39;
    border: 1px solid #96d6b6;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#WarningBanner {{
    background-color: #fff4df;
    color: #7c4d00;
    border: 1px solid #e6bf70;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 12px;
}}
QLabel#PageTitle {{
    font-size: 20px;
    font-weight: 700;
    color: #101824;
    background: transparent;
}}
QLabel#PageSubtitle {{
    font-size: 12px;
    color: #526275;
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
    color: #101824;
    background: transparent;
}}
QLabel#KpiLabel {{
    font-size: 11px;
    color: #526275;
    background: transparent;
}}
QFrame#Card {{
    background-color: #ffffff;
    border: 1px solid #d5dde7;
    border-radius: 10px;
}}
QFrame#GlobalStatusBar {{
    background-color: #eaeff5;
    border-top: 1px solid #cfd8e3;
}}
QPushButton#NavButton {{
    text-align: left;
    padding: 9px 12px;
    border-radius: 7px;
    border: 1px solid transparent;
    background-color: transparent;
    color: #2f3e52;
    font-size: 13px;
}}
QPushButton#NavButton:hover {{
    background-color: #dce4ee;
    color: #101824;
}}
QPushButton#NavButton[active="true"] {{
    background-color: #d4e4fb;
    border: 1px solid #6b9ee8;
    color: #0e3875;
    font-weight: 600;
}}
QPushButton {{
    background-color: #ffffff;
    color: #161c26;
    border: 1px solid #bfc9d6;
    border-radius: 6px;
    padding: 6px 12px;
    min-height: 24px;
}}
QPushButton:hover {{
    background-color: #edf2f8;
    border-color: #8ea0b5;
}}
QPushButton:focus {{
    border: 2px solid #1d63eb;
}}
QPushButton:disabled {{
    background-color: #eef1f5;
    color: #8f9cad;
    border-color: #d6dde6;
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
    border: 1px solid #bfc9d6;
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: #1d63eb;
    selection-color: #ffffff;
}}
QLineEdit:focus, QComboBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 2px solid #1d63eb;
}}
QTableWidget, QListWidget, QTreeWidget {{
    background-color: #ffffff;
    alternate-background-color: #f6f8fb;
    color: #161c26;
    border: 1px solid #d5dde7;
    border-radius: 6px;
    gridline-color: #e3e8ef;
}}
QHeaderView::section {{
    background-color: #eef2f7;
    color: #253447;
    padding: 6px 8px;
    border: none;
    border-right: 1px solid #d5dde7;
    border-bottom: 1px solid #d5dde7;
    font-weight: 600;
}}
QProgressBar {{
    background-color: #e6ebf1;
    border: 1px solid #c3cdd9;
    border-radius: 5px;
    text-align: center;
    color: #161c26;
    min-height: 16px;
}}
QProgressBar::chunk {{
    background-color: #1d63eb;
    border-radius: 4px;
}}
QTabWidget::pane {{
    border: 1px solid #d5dde7;
    border-radius: 8px;
    background-color: #ffffff;
}}
QTabBar::tab {{
    background-color: #eaeff5;
    color: #46576c;
    padding: 7px 14px;
    border: 1px solid #d5dde7;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 3px;
}}
QTabBar::tab:selected {{
    background-color: #ffffff;
    color: #0e3875;
    font-weight: 600;
}}
QCheckBox {{
    spacing: 6px;
    background: transparent;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
"""


def get_stylesheet(theme: str) -> str:
    return LIGHT_QSS if theme == "light" else DARK_QSS
