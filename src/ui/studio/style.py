"""The Studio's style sheet, from the window's theme.

Set on the panel itself rather than folded into window_style: the panel only
exists once the Studio is switched on, and everything here is scoped to its
object names so nothing leaks onto the canvas or the sidebar.

Surfaces, from the back: the island (the theme's toolbar colour), paper for
what you type into or read on (the field colour), chips. Selected things wear
the accent tint, never a solid accent; the only solid accent is the one button
that does the thing (send, review, keep).
"""

from __future__ import annotations

from PySide6.QtGui import QColor

from ...core.emoji_font import font_stack_css
from ...core.glass_popup import css_color
from ...core.glass_popup import css_radius as r
from ...core.theme import SANS, Theme


def tint_edge(t: Theme) -> str:
    edge = QColor(t.accent)
    edge.setAlpha(115 if t.dark else 105)
    return css_color(edge)


def studio_sheet(t: Theme) -> str:
    row = css_color(t.row_fill)
    hover = css_color(t.hover_fill)
    edge = tint_edge(t)
    paper = t.field
    font = font_stack_css(SANS)
    on_accent = t.window if t.dark else "white"
    right, wrong = ("#6fae7b", "#d0705f") if t.dark else ("#3f8a4f", "#b4513f")
    return f"""
    #studioRoot, #studioBody, #studioScrollBody, #studioFlow, #studioScroll, #studioScroll > QWidget > QWidget,
    #studioHeader, #studioWelcome, #studioTurn, #studioActs {{
        background: transparent; border: none;
    }}
    #studioRoot QWidget {{ font-family: {font}; }}
    #studioRoot QLabel {{ color: {t.text}; background: transparent; }}

    /* Type */
    #studioHeading {{ font-size: 20px; font-weight: 600; }}
    #studioHint {{ color: {t.muted}; font-size: 13px; }}
    #studioPrivacy {{ color: {t.muted}; font-size: 11.5px; }}
    #studioCaption {{ color: {t.muted}; font-size: 11.5px; }}
    #studioRoot QLabel#studioCap {{
        color: {t.muted}; font-size: 10.5px; font-weight: 600; letter-spacing: 0.8px;
    }}
    #studioStatus {{ color: {t.faint}; font-size: 11px; padding: 0 4px; }}
    #studioScore {{ font-size: 14px; font-weight: 600; }}
    #studioDeckTitle {{ font-size: 13.5px; font-weight: 600; }}
    #studioRowTitle {{ font-size: 13.5px; }}
    #studioRowTitle[current="true"] {{ color: {t.accent_text}; font-weight: 600; }}

    /* Header */
    #studioIcon {{
        background: transparent; border: none; border-radius: {r(9)}px; padding: 0px;
        min-width: 30px; min-height: 30px;
    }}
    #studioIcon:hover {{ background: {t.tool_hover}; }}
    #studioIcon:disabled {{ background: transparent; }}
    #studioSegment {{
        background: {t.chip}; border: 1px solid {t.border}; border-radius: {r(11)}px;
    }}
    #studioTab {{
        border: none; background: transparent; color: {t.muted};
        padding: 5px 12px; font-size: 13px; font-weight: 500; border-radius: {r(8)}px;
    }}
    #studioTab:checked {{ color: {t.accent_text}; }}
    #studioTabText {{ color: {t.muted}; font-size: 13px; font-weight: 500; }}
    #studioTabText[on="true"] {{ color: {t.accent_text}; }}
    #studioRoot QLabel#studioCount {{
        background: {t.accent}; color: {on_accent}; border-radius: {r(9)}px;
        padding: 0px 5px; font-size: 10.5px; font-weight: 700;
    }}
    #studioTitleBtn {{
        background: transparent; border: none; border-radius: {r(8)}px; color: {t.text};
        padding: 4px 8px; font-size: 15px; font-weight: 600; text-align: left;
    }}
    #studioTitleBtn:hover {{ background: {t.tool_hover}; }}

    /* The box you type in, and what goes with it */
    #studioComposer {{
        background: {paper}; border: 1px solid {t.border}; border-radius: {r(14)}px;
    }}
    #studioComposer[focus="true"] {{ border-color: {edge}; }}
    #studioChip {{
        background: {t.chip}; border: 1px solid {t.border}; border-radius: {r(8)}px;
    }}
    #studioChipText {{ font-size: 12.5px; }}
    #studioRoot QLabel#studioLive {{ background: {t.accent}; border-radius: {r(3)}px; }}
    #studioChipX {{
        border: none; background: transparent; border-radius: {r(6)}px; padding: 0px;
        min-width: 18px; min-height: 18px;
    }}
    #studioChipX:hover {{ background: {hover}; }}
    #studioAdd {{
        background: transparent; border: 1px solid {t.border}; border-radius: {r(8)}px;
        color: {t.muted}; padding: 3px 8px; font-size: 12.5px; min-height: 18px;
    }}
    #studioAdd:hover {{ color: {t.text}; background: {hover}; }}
    #studioInput {{
        background: transparent; border: none; color: {t.text}; font-size: 14px;
        selection-background-color: {t.selection};
    }}
    #studioModel {{
        background: transparent; border: none; border-radius: {r(8)}px; color: {t.muted};
        padding: 5px 8px; font-size: 12.5px; font-weight: 500; text-align: left;
    }}
    #studioModel:hover {{ background: {t.tool_hover}; color: {t.text}; }}
    #studioSend {{
        background: {t.accent}; border: none; border-radius: {r(10)}px; padding: 0px;
    }}
    #studioSend[idle="true"] {{ background: {t.chip}; border: 1px solid {t.border}; }}
    #studioSend[busy="true"] {{ background: {t.text}; }}

    /* The empty conversation */
    #studioRoot QLabel#studioHeroIcon, #studioRoot QLabel#studioTileIcon {{
        background: {t.accent_fill}; border-radius: {r(9)}px;
    }}
    #studioTile {{
        background: {paper}; border: 1px solid {t.border}; border-radius: {r(12)}px;
    }}
    #studioTile:hover {{ border-color: {t.control_border}; }}
    #studioTileTitle {{ font-size: 13.5px; font-weight: 600; }}
    #studioTileHint {{ color: {t.muted}; font-size: 12px; }}
    #studioTileOpt {{
        background: {t.toolbar}; border: 1px solid {t.border}; border-radius: {r(7)}px;
        color: {t.muted}; padding: 2px 6px 2px 8px; font-size: 11.5px; font-weight: 500;
    }}
    #studioTileOpt:hover {{ color: {t.text}; }}
    #studioPast {{ background: {paper}; border: 1px solid {t.border}; border-radius: {r(12)}px; }}
    #studioPast:hover {{ border-color: {t.control_border}; }}
    #studioRow {{ background: transparent; border: none; border-radius: {r(10)}px; }}
    #studioRow:hover {{ background: {t.tool_hover}; }}
    #studioRow[current="true"] {{ background: {t.accent_fill}; border: 1px solid {edge}; }}
    #studioLinkBtn {{
        background: transparent; border: none; color: {t.muted}; font-size: 12px;
        font-weight: 500; padding: 2px 4px;
    }}
    #studioLinkBtn:hover {{ color: {t.text}; }}

    /* Turns */
    #studioUser {{
        background: {t.chip}; border: 1px solid {t.border}; border-radius: {r(16)}px;
        border-bottom-right-radius: {r(5)}px;
    }}
    #studioUserText {{ color: {t.text}; font-size: 14px; }}
    #studioUserMeta {{ color: {t.muted}; font-size: 11.5px; }}
    #studioMarker {{ border: 1px solid {t.border}; border-radius: {r(13)}px; }}
    #studioMarkerText {{ color: {t.muted}; font-size: 12px; }}
    #studioAnswer {{ background: transparent; border: none; font-size: 14px; color: {t.text}; }}
    #studioAct {{
        background: transparent; border: none; border-radius: {r(9)}px; color: {t.muted};
        padding: 6px 10px; font-size: 12.5px; font-weight: 500;
    }}
    #studioAct:hover {{ background: {t.tool_hover}; color: {t.text}; }}
    #studioError {{
        background: {row}; border: 1px solid {wrong}; border-radius: {r(12)}px;
    }}
    #studioErrorText {{ font-size: 12.5px; }}

    /* Cards */
    #studioCard, #studioHeroCard {{
        background: {paper}; border: 1px solid {t.border}; border-radius: {r(14)}px;
    }}
    #studioHeroCard {{ border-radius: {r(16)}px; }}
    #studioHeroTitle {{ font-size: 20px; font-weight: 600; }}
    #studioDeck {{ background: transparent; border: none; border-radius: {r(12)}px; }}
    #studioDeck:hover {{ background: {t.tool_hover}; }}
    #studioRoot QLabel#studioDue {{
        background: {t.accent_fill}; color: {t.accent_text}; border-radius: {r(7)}px;
        padding: 2px 8px; font-size: 12px; font-weight: 600;
    }}
    #studioMiniBtn {{
        background: {paper}; border: 1px solid {t.control_border}; border-radius: {r(8)}px;
        color: {t.text}; padding: 4px 10px; font-size: 12.5px; font-weight: 500;
    }}
    #studioMiniBtn:hover {{ border-color: {t.accent}; }}
    #studioFlash {{
        background: {paper}; border: 1px solid {t.border}; border-radius: {r(22)}px;
    }}
    #studioFlash #studioAnswer {{ font-size: 19px; }}
    #studioFaceCaption {{ color: {t.muted}; font-size: 11px; font-weight: 600; letter-spacing: 1px; }}
    #studioGrade {{
        background: {paper}; border: 1px solid {t.border}; border-radius: {r(14)}px;
    }}
    #studioGrade:hover {{ border-color: {t.control_border}; }}
    #studioGrade[grade="good"] {{ background: {t.accent_fill}; border-color: {edge}; }}
    #studioGradeName {{ font-size: 14.5px; font-weight: 600; }}
    #studioGradeName[grade="good"] {{ color: {t.accent_text}; }}
    #studioGradeWhen {{ color: {t.muted}; font-size: 12px; }}
    #studioRoot QLabel#studioKey {{
        color: {t.muted}; font-size: 11px; font-weight: 500; border: 1px solid {t.border};
        border-radius: {r(5)}px; padding: 0px 6px;
    }}
    #studioDivider {{ background: {t.border}; }}
    #studioStageRow {{ background: {row}; border-radius: {r(10)}px; }}
    #studioField, #studioSearch, #studioCombo {{
        background: {paper}; border: 1px solid {t.control_border}; border-radius: {r(9)}px;
        color: {t.text}; padding: 4px 6px; font-size: 12.5px;
        selection-background-color: {t.selection};
    }}
    #studioField:focus, #studioSearch:focus {{ border-color: {t.accent}; }}
    #studioField:disabled {{ color: {t.faint}; }}

    /* Buttons */
    #studioPrimary, #studioBtn, #studioGhost, #studioDanger, #studioChoice, #studioMini {{
        border-radius: {r(10)}px; padding: 7px 14px; font-size: 13px; font-weight: 600;
    }}
    #studioPrimary {{ background: {t.accent}; color: {on_accent}; border: 1px solid {t.accent}; }}
    #studioPrimary:disabled {{ background: {t.control}; color: {t.faint}; border-color: {t.border}; }}
    #studioBtn, #studioChoice, #studioMini {{
        background: {paper}; color: {t.text}; border: 1px solid {t.border};
    }}
    #studioMini {{ padding: 4px 10px; font-size: 12px; font-weight: 500; }}
    #studioBtn:hover, #studioChoice:hover, #studioMini:hover {{ border-color: {t.control_border}; background: {t.hover}; }}
    #studioGhost {{ background: transparent; color: {t.muted}; border: 1px solid transparent; }}
    #studioGhost:hover {{ color: {t.text}; background: {hover}; }}
    #studioDanger {{ background: transparent; color: {wrong}; border: 1px solid transparent; }}
    #studioDanger:hover {{ border-color: {wrong}; }}
    #studioLink {{
        background: transparent; border: none; color: {t.muted}; padding: 0; font-size: 12.5px;
        font-weight: 500; text-align: left;
    }}
    #studioLink:hover {{ color: {t.text}; }}
    #studioChoice {{ padding: 8px 12px; font-weight: 500; }}
    #studioChoiceText {{ font-size: 12.5px; }}
    #studioChoiceText:disabled {{ color: {t.muted}; }}
    #studioChoice[mark="right"] {{ border: 2px solid {right}; color: {t.text}; }}
    #studioChoice[mark="wrong"] {{ border: 2px solid {wrong}; color: {t.text}; }}
    #studioChoice:disabled {{ color: {t.muted}; }}

    /* Setup */
    #studioGroup {{ background: {paper}; border: 1px solid {t.border}; border-radius: {r(14)}px; }}
    #studioProvider {{ background: transparent; border: none; }}
    #studioProvider[first="false"] {{ border-top: 1px solid {t.border}; }}
    #studioProvider:hover {{ background: {t.tool_hover}; }}
    #studioRoot QLabel#studioMono {{
        background: {t.chip}; border: 1px solid {t.border}; border-radius: {r(9)}px;
        color: {t.muted}; font-size: 12.5px; font-weight: 600;
    }}
    #studioRoot QLabel#studioMono[lead="true"] {{
        background: {t.accent_fill}; border-color: {edge}; color: {t.accent_text};
    }}
    #studioRoot QLabel#studioRec {{
        background: {t.accent_fill}; color: {t.accent_text}; border-radius: {r(6)}px;
        padding: 1px 7px; font-size: 11px; font-weight: 600;
    }}
    #studioRoot QLabel#studioOk {{ color: {right}; font-size: 12px; font-weight: 500; }}
    #studioProviderChip {{
        background: transparent; border: 1px solid {t.border}; border-radius: {r(9)}px;
        color: {t.muted}; padding: 4px 10px; font-size: 12.5px;
    }}
    #studioProviderChip:hover {{ color: {t.text}; background: {hover}; }}
    #studioProviderChip:checked {{ background: {t.accent_fill}; color: {t.accent_text}; border-color: {edge}; }}

    /* The full window's left column */
    #studioNav {{ background: transparent; border: none; border-right: 1px solid {t.border}; }}
    #studioNavTitle {{ font-size: 15px; font-weight: 600; }}
    #studioNewBtn {{
        background: {paper}; border: 1px solid {t.border}; border-radius: {r(11)}px;
        color: {t.text}; padding: 8px 12px; font-size: 13.5px; font-weight: 500; text-align: left;
    }}
    #studioNewBtn:hover {{ border-color: {t.control_border}; }}
    #studioNewBtn:disabled {{ color: {t.faint}; }}

    #studioProgress {{ background: {t.chip}; border: none; border-radius: {r(2)}px; }}
    #studioProgress::chunk {{ background: {t.accent}; border-radius: {r(2)}px; }}

    #studioList {{
        background: transparent; border: none; color: {t.text}; font-size: 12.5px; outline: none;
    }}
    #studioList::item {{ padding: 6px 8px; border-radius: {r(9)}px; margin: 1px 0; }}
    #studioList::item:hover {{ background: {hover}; }}
    #studioList::item:selected {{ background: {t.accent_fill}; color: {t.accent_text}; }}

    #studioRoot QScrollBar:vertical {{ background: transparent; width: 7px; margin: 2px 0; }}
    #studioRoot QScrollBar::handle:vertical {{ background: {t.slider}; border-radius: {r(3)}px; min-height: 28px; }}
    #studioRoot QScrollBar::handle:vertical:hover {{ background: {t.accent}; }}
    #studioRoot QScrollBar::add-line:vertical, #studioRoot QScrollBar::sub-line:vertical {{ height: 0; }}
    #studioRoot QScrollBar::add-page:vertical, #studioRoot QScrollBar::sub-page:vertical {{ background: transparent; }}
    #studioCheck::indicator {{ width: 15px; height: 15px; }}
    """
