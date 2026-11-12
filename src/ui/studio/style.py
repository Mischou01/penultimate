"""The Studio's style sheet, from the window's theme.

Set on the panel itself rather than folded into window_style: the panel only
exists once the Studio is switched on, and everything here is scoped to its
object names so nothing leaks onto the canvas or the sidebar.
"""

from __future__ import annotations

from ...core.emoji_font import font_stack_css
from ...core.glass_popup import css_color
from ...core.glass_popup import css_radius as r
from ...core.theme import SANS, Theme


def studio_sheet(t: Theme) -> str:
    chip = css_color(t.chip_fill)
    chip_edge = css_color(t.chip_edge)
    row = css_color(t.row_fill)
    hover = css_color(t.hover_fill)
    font = font_stack_css(SANS)
    right, wrong = ("#6fae7b", "#d0705f") if t.dark else ("#3f8a4f", "#b4513f")
    return f"""
    #studioRoot, #studioBody, #studioScrollBody, #studioFlow, #studioScroll, #studioScroll > QWidget > QWidget {{
        background: transparent; border: none;
    }}
    #studioRoot QWidget {{ font-family: {font}; }}
    #studioRoot QLabel {{ color: {t.text}; background: transparent; }}
    #studioTitle {{ font-size: 15px; font-weight: 700; letter-spacing: 0.2px; }}
    #studioHeading {{ font-size: 17px; font-weight: 700; }}
    #studioHero {{ font-size: 30px; font-weight: 700; }}
    #studioNavTitle {{ font-size: 24px; font-weight: 700; }}
    #studioCaption {{ color: {t.faint}; font-size: 11px; font-weight: 600; letter-spacing: 0.4px; }}
    #studioHint {{ color: {t.muted}; font-size: 13px; }}
    #studioStatus {{ color: {t.faint}; font-size: 11px; padding: 0 4px; }}
    #studioScore {{ font-size: 14px; font-weight: 600; }}
    #studioDeckTitle {{ font-size: 13.5px; font-weight: 700; }}

    #studioModelLink {{
        background: transparent; border: none; color: {t.faint};
        padding: 1px 0; font-size: 11px; font-weight: 600; text-align: left;
    }}
    #studioModelLink:hover {{ color: {t.accent}; }}
    #studioIcon {{
        background: transparent; border: none; border-radius: {r(10)}px;
        color: {t.muted}; font-size: 15px; min-width: 26px; min-height: 26px; padding: 0px;
    }}
    #studioIcon:hover {{ background: {t.tool_hover}; color: {t.text}; }}

    #studioSegment {{
        background: {t.window}; border: 1px solid {t.border}; border-radius: {r(13)}px;
    }}
    #studioTab {{
        border: none; background: transparent; color: {t.muted};
        padding: 6px 12px; font-size: 12.5px; font-weight: 600;
    }}
    #studioTab:checked {{ color: {t.accent_text}; }}

    #studioComposer {{
        background: {t.window}; border: 1px solid {t.border}; border-radius: {r(14)}px;
    }}
    #studioComposer:focus-within {{ border-color: {t.accent}; }}
    #studioChip {{
        background: {t.field}; border: 1px solid {t.control_border}; border-radius: {r(11)}px;
    }}
    #studioChip[auto="true"] {{ border-color: {t.accent}; }}
    #studioChipText {{ font-size: 12px; }}
    #studioChipX {{
        border: none; background: transparent; color: {t.faint};
        font-size: 10px; border-radius: {r(8)}px; min-width: 16px; min-height: 16px;
    }}
    #studioChipX:hover {{ background: {hover}; color: {t.text}; }}
    #studioAdd, #studioMini, #studioProviderChip {{
        background: transparent; border: 1px dashed {t.control_border}; border-radius: {r(11)}px;
        color: {t.muted}; padding: 3px 9px; font-size: 12px;
    }}
    #studioMini, #studioProviderChip {{ border-style: solid; border-color: {chip_edge}; }}
    #studioAdd:hover, #studioMini:hover, #studioProviderChip:hover {{
        color: {t.text}; border-color: {t.accent}; background: {hover};
    }}
    #studioMini:checked, #studioProviderChip:checked {{
        background: {t.accent_fill}; color: {t.accent_text}; border-color: {t.accent};
    }}

    #studioActionRow {{
        background: {t.control}; border: 1px solid {t.control_border}; border-radius: {r(12)}px;
    }}
    #studioActionRow:hover {{ border-color: {t.accent}; }}
    #studioActionMain, #studioActionOpt {{
        background: transparent; border: none; border-radius: {r(11)}px; padding: 8px 12px;
    }}
    #studioActionMain {{ color: {t.text}; font-size: 13px; font-weight: 600; text-align: left; }}
    #studioActionOpt {{ color: {t.muted}; font-size: 12px; }}
    #studioActionMain:hover, #studioActionOpt:hover {{ background: {hover}; }}
    #studioActionMain:pressed {{ background: {t.accent_fill}; color: {t.accent_text}; }}
    #studioAct {{
        background: {t.control}; border: 1px solid {t.control_border}; border-radius: {r(9)}px;
        color: {t.text}; padding: 6px 12px; font-size: 12px; font-weight: 500;
    }}
    #studioAct:hover {{ background: {t.hover}; border-color: {t.accent}; }}

    #studioUser {{
        background: {t.group}; border: 1px solid {t.border}; border-radius: {r(16)}px;
        border-bottom-right-radius: {r(4)}px;
    }}
    #studioUserText {{ color: {t.text}; font-size: 13.5px; }}
    #studioUserMeta {{ color: {t.faint}; font-size: 11px; }}
    #studioAnswer {{ background: transparent; border: none; font-size: 14px; color: {t.text}; }}
    #studioError {{
        background: {row}; border: 1px solid {wrong}; border-radius: {r(12)}px;
    }}
    #studioErrorText {{ font-size: 12.5px; }}

    #studioInput {{
        background: transparent; border: none; color: {t.text}; font-size: 13.5px;
        selection-background-color: {t.selection};
    }}
    #studioSend {{
        background: {t.accent}; color: white; border: none; border-radius: {r(10)}px;
        font-size: 15px; font-weight: 700;
    }}
    #studioSend:hover {{ background: {t.accent_text if not t.dark else t.accent}; }}

    #studioCard, #studioDeck, #studioFlash {{
        background: {t.group}; border: 1px solid {t.border}; border-radius: {r(14)}px;
    }}
    #studioFlash {{ border-color: {chip_edge}; }}
    #studioPast {{ background: {t.group}; border: 1px solid {t.border}; border-radius: {r(12)}px; }}
    #studioPast:hover {{ border-color: {t.accent}; }}
    #studioFlash {{ border-radius: {r(22)}px; }}
    #studioFlash #studioAnswer {{ font-size: 19px; }}
    #studioFaceCaption {{ color: {t.faint}; font-size: 11.5px; font-weight: 600; letter-spacing: 1.2px; }}
    #studioDivider {{ background: {t.border}; }}
    #studioStageRow {{ background: {row}; border-radius: {r(10)}px; }}
    #studioField, #studioSearch, #studioCombo {{
        background: {t.field}; border: 1px solid {t.control_border}; border-radius: {r(9)}px;
        color: {t.text}; padding: 4px 6px; font-size: 12.5px;
        selection-background-color: {t.selection};
    }}
    #studioField:focus, #studioSearch:focus {{ border-color: {t.accent}; }}
    #studioField:disabled {{ color: {t.faint}; }}

    #studioPrimary, #studioBtn, #studioGhost, #studioDanger, #studioChoice, #studioGrade, #studioTile {{
        border-radius: {r(11)}px; padding: 6px 12px; font-size: 12.5px; font-weight: 600;
    }}
    #studioPrimary {{ background: {t.accent}; color: white; border: 1px solid {t.accent}; }}
    #studioPrimary:disabled {{ background: {t.control}; color: {t.faint}; border-color: {t.border}; }}
    #studioBtn, #studioChoice, #studioGrade, #studioTile {{
        background: {t.control}; color: {t.text}; border: 1px solid {t.control_border};
    }}
    #studioBtn:hover, #studioChoice:hover, #studioGrade:hover, #studioTile:hover {{
        border-color: {t.accent}; background: {t.hover};
    }}
    #studioGhost {{ background: transparent; color: {t.muted}; border: 1px solid transparent; }}
    #studioGhost:hover {{ color: {t.text}; background: {hover}; }}
    #studioDanger {{ background: transparent; color: {wrong}; border: 1px solid transparent; }}
    #studioDanger:hover {{ border-color: {wrong}; }}
    #studioLink {{
        background: transparent; border: none; color: {t.accent}; padding: 0; font-size: 12px;
        font-weight: 600; text-align: left;
    }}
    #studioChoice {{ padding: 8px 12px; }}
    #studioChoiceText {{ font-size: 12.5px; }}
    #studioChoiceText:disabled {{ color: {t.muted}; }}
    #studioChoice[mark="right"] {{ border: 2px solid {right}; color: {t.text}; }}
    #studioChoice[mark="wrong"] {{ border: 2px solid {wrong}; color: {t.text}; }}
    #studioChoice:disabled {{ color: {t.muted}; }}
    #studioGrade {{ padding: 8px 14px; font-size: 13px; }}
    #studioGrade[grade="again"] {{ border-color: {wrong}; }}
    #studioGrade[grade="good"] {{ border-color: {right}; }}
    #studioTile {{ text-align: left; }}
    #studioTile[connected="true"], #studioTile[found="true"] {{ border-color: {right}; }}

    #studioNav {{ background: transparent; border: none; border-right: 1px solid {t.border}; }}
    #studioAside {{ background: transparent; border: none; border-left: 1px solid {t.border}; }}
    #studioNavCaption {{ color: {t.faint}; font-size: 12px; font-weight: 600; padding: 4px 10px; }}
    #studioAside #studioNavCaption {{ padding: 4px 0; }}
    #studioNavRow {{ background: transparent; border: none; border-radius: {r(10)}px; }}
    #studioNavRow:hover {{ background: {hover}; }}
    #studioNavRowTitle {{ font-size: 13.5px; font-weight: 500; }}
    #studioRoot QLabel#studioBadge {{
        background: {t.accent_fill}; color: {t.accent_text}; border-radius: {r(8)}px;
        padding: 2px 8px; font-size: 11.5px; font-weight: 600;
    }}
    #studioMaterial {{
        background: {t.group}; border: 1px solid {t.border}; border-radius: {r(12)}px;
    }}
    #studioMaterial[auto="true"] {{ border-color: {t.accent}; }}
    #studioRoot QLabel#studioTileGlyph {{
        background: {t.window}; border-radius: {r(9)}px; color: {t.accent}; font-size: 16px;
    }}

    #studioProgress {{ background: {t.border}; border: none; border-radius: {r(2)}px; }}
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
