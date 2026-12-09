"""색·글꼴·위젯 모양. 상태는 색만으로 구분하지 않고 항상 글자를 같이 쓴다."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QPushButton

FONT = 'Malgun Gothic'

QSS = f"""
* {{ font-family: '{FONT}'; font-size: 10pt; color: #1f2937; }}
QMainWindow, QWidget#page {{ background: #f5f6f8; }}
QFrame#sidebar {{ background: #111827; }}
QFrame#sidebar QLabel {{ color: #d1d5db; }}
QLabel#brand {{ color: white; font-size: 15pt; font-weight: bold; }}
QLabel#h1 {{ font-size: 17pt; font-weight: bold; }}
QLabel#sub {{ color: #6b7280; }}
QLabel#section {{ font-size: 11pt; font-weight: bold; }}
QLabel#status {{ font-weight: bold; color: #173e65; }}
QFrame#card {{ background: white; border: 1px solid #e5e7eb; border-radius: 10px; }}
QFrame#nextcard {{ background: #eef4ff; border: 1px solid #bfd4ff; border-radius: 10px; }}
QFrame#nextcard QLabel {{ background: transparent; }}
QFrame#card QLabel {{ background: transparent; }}
QPushButton {{ background: white; border: 1px solid #d1d5db; border-radius: 6px; padding: 6px 14px; }}
QPushButton:hover {{ background: #f3f4f6; }}
QPushButton:disabled {{ color: #9ca3af; background: #f9fafb; }}
QPushButton#primary {{ background: #2563eb; color: white; border: none; font-weight: bold; padding: 8px 18px; }}
QPushButton#primary:hover {{ background: #1d4ed8; }}
QPushButton#primary:disabled {{ background: #93c5fd; }}
QPushButton#nav {{ border: none; background: transparent; color: #9ca3af; text-align: left; padding: 8px 10px; }}
QPushButton#nav:hover {{ background: #1f2937; color: white; }}
QPushButton#nav:checked {{ background: #1f2937; color: white; font-weight: bold; }}
QPushButton#nav::menu-indicator {{ subcontrol-position: right center; right: 8px; }}
QPushButton#link {{ border: none; background: transparent; color: #2563eb; padding: 2px 4px; }}
QLineEdit, QComboBox, QPlainTextEdit {{ background: white; border: 1px solid #d1d5db; border-radius: 6px; padding: 5px 8px; }}
QLineEdit:disabled {{ background: #f3f4f6; color: #6b7280; }}
QLineEdit[invalid="true"] {{ border: 1px solid #dc2626; }}
QTableWidget {{ background: white; border: 1px solid #e5e7eb; border-radius: 8px; gridline-color: #f0f1f3;
               selection-background-color: #dbe7ff; selection-color: #111827; }}
QHeaderView::section {{ background: #f9fafb; border: none; border-bottom: 1px solid #e5e7eb;
                       padding: 7px 8px; font-weight: bold; color: #4b5563; }}
QTableView {{ background: white; border: 1px solid #e5e7eb; gridline-color: #eef0f3;
              selection-background-color: #dbe7ff; selection-color: #111827; }}
QTableView::item:focus {{ border: 2px solid #2563eb; }}
QTableCornerButton::section {{ background: #f9fafb; border: none; }}
QFrame#detail {{ background: white; border-left: 1px solid #e5e7eb; }}
QFrame#detail QLabel {{ background: transparent; }}
QFrame#footer {{ background: white; border-top: 1px solid #e5e7eb; }}
QFrame#footer QLabel {{ background: transparent; }}
QFrame#segment QPushButton {{ border-radius: 0; padding: 5px 10px; margin-left: -1px; }}
QFrame#segment QPushButton:checked {{ background: #2563eb; color: white; border-color: #2563eb; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 5px 9px; }}
QToolButton:hover {{ background: #eef0f3; border-color: #e5e7eb; }}
QToolButton:disabled {{ color: #9ca3af; }}
QToolButton::menu-indicator {{ image: none; }}
QTabBar::tab {{ background: transparent; padding: 8px 16px; color: #6b7280; border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: #2563eb; border-bottom: 2px solid #2563eb; font-weight: bold; }}
QTabWidget::pane {{ border: none; }}
QDialog {{ background: #f5f6f8; }}
QProgressBar {{ border: none; background: #e5e7eb; border-radius: 3px; max-height: 6px; }}
QProgressBar::chunk {{ background: #2563eb; border-radius: 3px; }}
QMenu {{ background: white; border: 1px solid #e5e7eb; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: #eef2ff; }}
"""

# 상태 → (배경, 글자색)
STATUS = {
    '완료': ('#dcfce7', '#166534'),
    '진행 중': ('#dbeafe', '#1e40af'),
    '확인 필요': ('#fee2e2', '#991b1b'),
    '대기': ('#f3f4f6', '#6b7280'),
    '입력 있음': ('#dcfce7', '#166534'),
    '영수증만': ('#fef3c7', '#92400e'),
    '입력 확인': ('#fee2e2', '#991b1b'),
    '당시 검증됨': ('#dcfce7', '#166534'),
    # 차량 마일리지의 Concur 상태
    '생성 확인': ('#dcfce7', '#166534'),
    '생성 대상': ('#dbeafe', '#1e40af'),
}
DOT = {'완료': '#16a34a', '진행 중': '#2563eb', '확인 필요': '#dc2626', '대기': '#374151'}


def label(text: str = '', name: str | None = None, wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def card(name: str = 'card') -> QFrame:
    frame = QFrame()
    frame.setObjectName(name)
    return frame


def button(text: str, name: str | None = None, slot=None) -> QPushButton:
    widget = QPushButton(text)
    if name:
        widget.setObjectName(name)
    if slot is not None:
        widget.clicked.connect(slot)
    widget.setCursor(Qt.PointingHandCursor)
    return widget


def chip(text: str) -> QLabel:
    widget = QLabel()
    set_chip(widget, text)
    widget.setAlignment(Qt.AlignCenter)
    return widget


def set_chip(widget: QLabel, text: str) -> None:
    bg, fg = STATUS.get(text, STATUS['대기'])
    widget.setText(text)
    widget.setStyleSheet(f'background:{bg}; color:{fg}; border-radius:9px; padding:2px 10px;'
                         ' font-size:9pt; font-weight:bold;')
