"""The main window's style sheet, one function per surface.

The sheet sits on the window, so it cascades into everything parented there,
the settings dropdown and the context menus included.

Nothing here may match QGraphicsView. Even ``border: none`` alone puts the
widget under QStyleSheetStyle, which repaints the full viewport on every scroll
instead of blitting the old pixels and drawing only the newly exposed strip:
measured at 1152x824, 20.6 ms -> 0.39 ms of CPU per pan frame. The view is
styled directly instead, in ``MainWindow._apply_canvas_settings``. No background
brush either: QGraphicsView only defers to the scene's drawBackground while its
own brush is NoBrush, and CanvasScene paints every pixel itself (sheets,
surround, grid).
"""

from __future__ import annotations

from ..core.glass_popup import css_radius as r
from ..core.theme import Theme


def window_sheet(t: Theme) -> str:
    return (
        f"QMainWindow {{ background: {t.window}; }}"
        + toolbar(t)
        + tool_header(t)
        + sidebar(t)
        + controls(t)
        + settings_popup(t)
        + menus(t)
    )


def toolbar(t: Theme) -> str:
    """The top toolbar: its groups, tool segments, combos and swatches."""
    return f"""
        #topToolbar {{
            background: transparent;
            border: none;
        }}
        #toolbarGroup {{
            background: {t.group};
            border: 1px solid {t.border};
            border-radius: {r(18)}px;
            padding: 0px 2px;
        }}
        #topToolbar QToolButton {{
            font-size: 16px;
            border: 1px solid transparent;
            border-radius: {r(15)}px;
            background: {t.control};
            min-width: 32px;
            min-height: 32px;
            padding: 2px 8px;
            color: {t.text};
            outline: none;
        }}
        #topToolbar QToolButton:hover {{
            background: {t.hover};
        }}
        #topToolbar QToolButton:checked {{
            background: {t.accent_fill};
            border-color: {t.accent};
            color: {t.accent_text};
        }}
        /* The tool group is a segmented control: the sliding pill *is* the
           selected segment's background, so the segments themselves must
           never paint an opaque fill — one would occlude the pill mid-flight
           (it is lowered behind them) and flash on the button being left. */
        #topToolbar QToolButton[isToolButton="true"][toolActive="false"] {{
            background: transparent;
            border-color: transparent;
            color: {t.text};
        }}
        #topToolbar QToolButton[isToolButton="true"][toolActive="false"]:hover {{
            background: {t.tool_hover};
            border-color: transparent;
        }}
        #topToolbar QToolButton[isToolButton="true"][toolActive="true"] {{
            background: transparent;
            border-color: transparent;
            color: {t.accent_text};
        }}
        #topToolbar QToolButton[hasDropMenu="true"] {{
            padding-right: 20px;
        }}
        /* The Paste pill only shows while there is something to paste; the
           accent rim is what makes it read as an offer, not another tool. */
        #topToolbar QToolButton#widthStep {{
            min-width: 22px;
            max-width: 22px;
            min-height: 22px;
            max-height: 22px;
            padding: 0px;
            border-radius: {r(12)}px;
            background: transparent;
        }}
        #topToolbar QToolButton#widthStep:hover {{
            background: {t.hover};
        }}
        #topToolbar QToolButton#pastePill {{
            font-size: 14px;
            border-color: {t.accent};
            padding: 2px 12px 2px 8px;
        }}
        /* The ⋯ glyph already reads as "more"; a menu arrow beside it is
           noise, and the drop-menu padding would shove it off-centre. */
        #topToolbar QToolButton#overflowBtn::menu-indicator,
        #topToolbar QToolButton#overflowBtn::menu-arrow,
        #topToolbar QToolButton#undoBtn::menu-indicator,
        #topToolbar QToolButton#redoBtn::menu-indicator {{
            image: none;
            width: 0px;
            height: 0px;
        }}
        #topToolbar QToolButton[hasDropMenu="true"]:hover {{
            background: {t.hover};
        }}
        #topToolbar QToolButton[hasDropMenu="true"][isToolButton="true"][toolActive="false"]:hover {{
            background: {t.tool_hover};
        }}
        #topToolbar QToolButton[hasDropMenu="true"][isToolButton="true"][toolActive="true"] {{
            background: transparent;
            border-color: transparent;
            color: {t.accent_text};
        }}
        #topToolbar QToolButton[hasDropMenu="true"]::menu-button {{
            width: 18px;
            border: none;
            background: none;
            margin-right: 1px;
        }}
        #topToolbar QToolButton[hasDropMenu="true"]::menu-indicator {{
            image: none;
            width: 0px;
            height: 0px;
        }}
        #topToolbar QToolButton[hasDropMenu="true"]::menu-arrow {{
            image: none;
            width: 0px;
            height: 0px;
            border: none;
        }}
        #topToolbar QToolButton#colorSwatchBtn,
        #topToolbar QToolButton#textColorBtn,
        #topToolbar QToolButton#selectionSizeBtn {{
            border: 1px solid {t.control_border};
            border-radius: {r(15)}px;
            padding: 0px 18px 0px 0px;
        }}
        #topToolbar QToolButton#colorSwatchBtn::menu-button,
        #topToolbar QToolButton#textColorBtn::menu-button,
        #topToolbar QToolButton#selectionSizeBtn::menu-button {{
            width: 0px;
            margin: 0px;
        }}
        #topToolbar QToolButton#colorSwatchBtn:hover,
        #topToolbar QToolButton#textColorBtn:hover,
        #topToolbar QToolButton#selectionSizeBtn:hover {{
            border-color: {t.accent};
        }}
        #topToolbar QLabel {{ color: {t.text}; }}
        #zoomLabel {{
            color: {t.muted};
            font-size: 12px;
            font-weight: 500;
            letter-spacing: 0.5px;
        }}
        #settingsBtn {{
            font-size: 18px;
            border: 1px solid transparent;
            border-radius: {r(12)}px;
            background: transparent;
            color: {t.muted};
        }}
        #settingsBtn:hover {{
            background: {t.hover};
            color: {t.text};
        }}
        #studioBtn {{
            font-size: 16px;
            border: 1px solid transparent;
            border-radius: {r(12)}px;
            background: transparent;
            color: {t.muted};
        }}
        #studioBtn:hover {{
            background: {t.hover};
            color: {t.text};
        }}
        #studioBtn:checked {{
            color: {t.accent};
        }}
        #fullscreenBtn {{
            border: 1px solid transparent;
            border-radius: {r(12)}px;
            background: transparent;
        }}
        #fullscreenBtn:hover {{
            background: {t.hover};
        }}
        #topToolbar QComboBox, #topToolbar QLineEdit {{
            border: 1px solid {t.border};
            border-radius: {r(14)}px;
            background: {t.control};
            color: {t.text};
            padding: 5px 28px 5px 12px;
            min-height: 20px;
            outline: none;
        }}
        #topToolbar QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: top right;
            width: 22px;
            border-left: 1px solid {t.border};
            border-top-right-radius: 13px;
            border-bottom-right-radius: 13px;
            background: transparent;
        }}
        #topToolbar QComboBox::down-arrow {{
            image: none;
            width: 0px;
            height: 0px;
            border-left: 5px solid transparent;
            border-right: 5px solid transparent;
            border-top: 7px solid {t.muted};
        }}
        /* Every _ChevronComboBox paints its own chevron — leaving the CSS
           triangle on too stacks the two into a grey box. */
        #topToolbar QComboBox#spellLanguageCombo::down-arrow {{
            image: none;
            width: 0px;
            height: 0px;
            border: none;
        }}
        #topToolbar QComboBox#spellLanguageCombo {{
            padding: 6px 12px 6px 10px;
            font-size: 14px;
            min-width: 36px;
        }}
        #topToolbar QComboBox#spellLanguageCombo::drop-down {{
            border-left: none;
            background: transparent;
        }}
        #topToolbar QPushButton {{
            border: 1px solid {t.control_border};
            border-radius: {r(15)}px;
            background: {t.control};
            color: {t.text};
            padding: 4px 8px;
            outline: none;
        }}
        #topToolbar QPushButton:hover {{ background: {t.hover}; }}
"""


def tool_header(t: Theme) -> str:
    """The floating back-to-notes island over an embedded tool."""
    return f"""
        /* The header paints its own island; a background here would be a
           bar behind it, which is exactly what it stopped being. */
        #embeddedToolHeader, #embeddedToolChrome {{
            background: transparent;
            border: none;
        }}
        #embeddedToolBack {{
            border: 1px solid transparent;
            border-radius: {r(11)}px;
            background: transparent;
            color: {t.text};
            padding: 5px 12px;
            font-size: 13px;
            outline: none;
        }}
        #embeddedToolBack:hover {{
            background: {t.tool_hover};
            border-color: {t.accent};
        }}
        #embeddedToolSep {{
            background: {t.border};
            border: none;
        }}
        #embeddedToolTitle {{
            color: {t.muted};
            font-size: 13px;
            font-weight: 600;
            letter-spacing: 0.3px;
        }}
"""


def sidebar(t: Theme) -> str:
    """The sidebar: title, tabs, open pages, the section tree and its buttons."""
    return f"""
        #sidebarRoot, #sidebarHeader, #sidebarButtons {{
            background: transparent;
            border: none;
        }}
        /* The notebook's name, which is also the switcher. Sits flush
           with the header until the pointer is on it — a heading that
           happens to be a button, not a button dressed as a heading. */
        #sidebarTitle {{
            color: {t.muted};
            font-size: 13px;
            font-weight: 600;
            letter-spacing: 0.3px;
            background: transparent;
            border: 1px solid transparent;
            /* Half the row's height: a pill, like the segment under it
               and the buttons on every glass card.

               No negative margin to pull the label back flush with the
               panel edge — Qt lays the background box out *outside* the
               widget rect and then clips it, which takes the rounded ends
               off with it and leaves a square band. The label is inset by
               the padding instead, and the pill spans the full row. */
            border-radius: {r(15)}px;
            padding: 4px 10px;
            text-align: left;
            outline: none;
        }}
        #sidebarTitle:hover {{
            color: {t.text};
            background: {t.tool_hover};
            border-color: {t.border};
        }}
        #sidebarSegment {{
            background: {t.window};
            border: 1px solid {t.border};
            border-radius: {r(13)}px;
        }}
        #sidebarTab {{
            border: none;
            background: transparent;
            color: {t.muted};
            padding: 5px 8px;
            font-size: 12px;
            font-weight: 600;
            outline: none;
        }}
        #sidebarTab:checked {{
            color: {t.accent_text};
        }}
        QListWidget#openPagesList {{
            border: none;
            background: transparent;
            padding: 0px;
            outline: none;
        }}
        QListWidget#openPagesList::item {{
            border-radius: {r(10)}px;
            margin: 2px 0;
            padding: 0px;
        }}
        QListWidget#openPagesList::item:selected {{
            background: transparent;
        }}
        #openTabLabel {{
            color: {t.text};
            font-size: 13px;
            background: transparent;
        }}
        #openTabClose {{
            border: none;
            border-radius: {r(9)}px;
            background: transparent;
            color: {t.muted};
            font-size: 11px;
            padding: 0px;
        }}
        #openTabClose:hover {{
            background: {t.hover};
            color: {t.text};
        }}
        QTreeWidget {{
            border: none;
            background: transparent;
            color: {t.text};
            font-size: 13px;
            padding: 0px;
            outline: none;
            selection-background-color: transparent;
            selection-color: {t.accent_text};
        }}
        /* The row backgrounds are painted by the tree itself (a pill that
           slides between rows), so the stylesheet only sets text colour —
           any background here would come out as two lozenges, one over the
           indent strip and one over the label. */
        QTreeWidget::item {{
            padding: 7px 8px;
            background: transparent;
            color: {t.text};
        }}
        QTreeWidget::item:selected {{
            background: transparent;
            color: {t.accent_text};
        }}
        QTreeWidget QMenu {{
            background: {t.group};
            border: 1px solid {t.border};
            border-radius: {r(10)}px;
            padding: 6px;
            color: {t.text};
        }}
        QTreeWidget QMenu::item {{
            padding: 6px 10px;
            border-radius: {r(7)}px;
        }}
        QTreeWidget QMenu::item:selected {{
            background: {t.hover};
            color: {t.text};
        }}
        QTreeWidget QMenu::separator {{
            height: 1px;
            background: {t.border};
            margin: 4px 8px;
        }}
        #sidebarRoot QScrollBar:vertical {{
            background: transparent;
            width: 8px;
            margin: 2px 0;
        }}
        #sidebarRoot QScrollBar::handle:vertical {{
            background: {t.slider};
            border-radius: {r(4)}px;
            min-height: 28px;
        }}
        #sidebarRoot QScrollBar::handle:vertical:hover {{
            background: {t.accent};
        }}
        #sidebarRoot QScrollBar::add-line:vertical,
        #sidebarRoot QScrollBar::sub-line:vertical {{
            height: 0px;
        }}
        #sidebarRoot QScrollBar::add-page:vertical,
        #sidebarRoot QScrollBar::sub-page:vertical {{
            background: transparent;
        }}
        #sidebarBtn {{
            border: 1px solid {t.control_border};
            border-radius: {r(10)}px;
            background: {t.control};
            color: {t.text};
            padding: 6px 12px;
            font-size: 13px;
            outline: none;
        }}
        #sidebarBtn[half="left"] {{
            border-radius: {r(0)}px;
            border-top-left-radius: {r(10)}px;
            border-bottom-left-radius: {r(10)}px;
            border-right: none;
        }}
        #sidebarBtn[half="right"] {{
            border-radius: {r(0)}px;
            border-top-right-radius: {r(10)}px;
            border-bottom-right-radius: {r(10)}px;
            padding: 6px 0px;
        }}
        #sidebarBtn:hover {{
            background: {t.hover};
            border-color: {t.accent};
        }}
        #sidebarBtn:pressed {{
            background: {t.accent_fill};
        }}
        #sidebarTrashBtn {{
            border: none;
            background: transparent;
            color: {t.muted};
            padding: 4px 6px;
            font-size: 12px;
            text-align: left;
            outline: none;
        }}
        #sidebarTrashBtn:hover {{
            color: {t.text};
            background: {t.hover};
            border-radius: {r(8)}px;
        }}
"""


def controls(t: Theme) -> str:
    """Plain labels, buttons and sliders anywhere in the window."""
    return f"""
        QLabel {{ color: {t.text}; }}
        QPushButton {{
            padding: 4px 10px;
            border: 1px solid {t.control_border};
            border-radius: {r(8)}px;
            background: {t.control};
            color: {t.text};
            outline: none;
        }}
        QPushButton:hover {{ background: {t.hover}; }}
        QPushButton:pressed {{ background: {t.accent_fill}; }}
        QSlider::groove:horizontal {{
            height: 4px;
            background: {t.slider};
            border-radius: {r(2)}px;
        }}
        QSlider::handle:horizontal {{
            background: {t.accent};
            width: 14px;
            margin: -5px 0;
            border-radius: {r(7)}px;
        }}
"""


def settings_popup(t: Theme) -> str:
    """The settings dropdown, which paints its own glass."""
    return f"""
        #settingsPopup {{
            background: transparent;
            border: none;
        }}
        #settingsPopup QLabel[sectionTitle="true"] {{
            font-weight: 600;
            color: {t.muted};
        }}
        #settingsPopup QPushButton[chip="true"] {{
            border: 1px solid {t.control_border};
            border-radius: {r(15)}px;
            background: {t.chip};
            padding: 4px 10px;
            color: {t.text};
            outline: none;
        }}
        #settingsPopup QPushButton[chip="true"]:hover {{
            background: {t.hover};
        }}
        #settingsPopup QPushButton[chip="true"]:checked {{
            background: {t.accent_fill};
            border-color: {t.accent};
            color: {t.accent_text};
        }}
        #settingsPopup #settingsPopupContent {{
            background: transparent;
        }}
"""


def menus(t: Theme) -> str:
    """Context menus that aren't glass menus."""
    return f"""
        QMenu {{
            background: {t.group};
            border: 1px solid {t.border};
            border-radius: {r(10)}px;
            padding: 6px;
            color: {t.text};
        }}
        QMenu::item {{
            padding: 6px 10px 6px 30px;
            border-radius: {r(7)}px;
        }}
        QMenu::indicator {{
            width: 14px;
            height: 14px;
            left: 8px;
        }}
        QMenu::item:selected {{
            background: {t.hover};
            color: {t.text};
        }}
        QMenu::separator {{
            height: 1px;
            background: {t.border};
            margin: 4px 8px;
        }}
"""
