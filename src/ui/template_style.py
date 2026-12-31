"""The look the template surfaces share: the gallery, the editor's panel, the
strip on a new page and the card after saving one."""

from __future__ import annotations

from ..core.emoji_font import font_stack_css
from ..core.glass_popup import css_color, css_radius
from ..core.theme import SANS, Theme


def card_css(t: Theme) -> str:
    r = css_radius
    return f"""
            QWidget#tpContent {{ background: transparent; }}
            QLabel, QPushButton, #tpCard {{ font-family: {font_stack_css(SANS)}; }}
            QLabel {{
                color: {t.text};
                font-size: 13px;
                background: transparent;
            }}
            QLabel#tpTitle {{ font-size: 17px; font-weight: bold; }}
            QLabel#tpName {{ font-size: 15px; font-weight: 600; }}
            QLabel#tpCaption {{ font-weight: 600; font-size: 12px; }}
            QLabel#tpMuted {{ color: {t.muted}; }}
            QWidget#tpDetail {{
                background: {css_color(t.row_fill)};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(12)}px;
            }}
            QPushButton {{
                background: {css_color(t.chip_fill)};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(8)}px;
                color: {t.text};
                padding: 6px 12px;
                font-size: 13px;
            }}
            QPushButton:hover, QPushButton:focus {{
                background: {css_color(t.hover_fill)};
                border-color: {t.accent};
            }}
            QPushButton#tpPrimary {{
                background: {t.accent_fill};
                border-color: {t.accent};
                color: {t.accent_text};
                font-weight: 600;
            }}
            QToolButton#tpClose {{
                background: transparent; border: none; color: {t.muted};
                font-size: 13px; border-radius: {r(12)}px;
            }}
            QToolButton#tpClose:hover {{
                color: {t.text}; background: {css_color(t.hover_fill)};
            }}
            QPushButton:disabled {{ color: {t.faint}; }}
            QPushButton#tpTab {{ background: transparent; border-color: transparent; color: {t.muted}; }}
            QPushButton#tpTab:checked {{
                background: {t.accent_fill}; border-color: {t.accent}; color: {t.accent_text};
                font-weight: 600;
            }}
            QPushButton#tpLink {{
                background: transparent; border: none; color: {t.accent_text};
                font-weight: 600; padding: 4px 2px; text-align: left;
            }}
            QPushButton#tpLink:hover {{ color: {t.accent}; }}
            QPushButton#tpPart {{ padding: 5px 9px; font-size: 12px; }}
            QPushButton#tpRowButton {{
                text-align: left; padding: 7px 10px; font-size: 12px;
            }}
            QWidget#tpRow {{
                background: {css_color(t.row_fill)};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(12)}px;
            }}
            QLineEdit {{
                background: {css_color(t.row_fill)};
                border: 1px solid {css_color(t.chip_edge)};
                border-radius: {r(8)}px;
                color: {t.text};
                padding: 6px 9px;
                font-family: {font_stack_css(SANS)};
                font-size: 13px;
                selection-background-color: {t.accent_fill};
                selection-color: {t.accent_text};
            }}
            QLineEdit:focus {{ border-color: {t.accent}; }}
            QCheckBox::indicator {{
                width: 14px; height: 14px; border-radius: {r(4)}px;
                border: 1px solid {css_color(t.chip_edge)}; background: transparent;
            }}
            QCheckBox::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; }}
            QCheckBox {{ color: {t.text}; font-size: 13px; background: transparent; }}
            QScrollArea {{ border: none; background: transparent; }}
        """
