# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Shared dark theme, fonts and widgets for the preview and settings panel."""

from __future__ import annotations

import ctypes
from typing import Optional

from imgui_bundle import hello_imgui, imgui
from imgui_bundle import icons_fontawesome_6 as fa

ImVec2 = imgui.ImVec2
ImVec4 = imgui.ImVec4


def hex4(rgb: int, a: float = 1.0) -> ImVec4:
    return ImVec4(((rgb >> 16) & 0xFF) / 255, ((rgb >> 8) & 0xFF) / 255, (rgb & 0xFF) / 255, a)


def u32(rgb: int, a: float = 1.0) -> int:
    """Convert 0xRRGGBB and alpha to ImU32 in ABGR order."""
    r, g, b = (rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF
    return (int(a * 255) << 24) | (b << 16) | (g << 8) | r


# Palette
BG_VIDEO = 0x151618      # Preview background
BG_APP = 0x1E1F22        # Window and divider
BG_PANEL = 0x141414      # Sidebar
BG_STATUS = 0x1B1C1F     # Status bar
INPUT = 0x0B0B0B         # Input field
BORDER = 0x2E2E2E
BUTTON = 0x2A2A2A
BUTTON_HOVER = 0x353535
BUTTON_ACTIVE = 0x404040
SELECTED = 0x1F3A5F      # Selected row
TEXT = 0xD0D0D0
LABEL = 0x9A9A9A         # Field labels
TEXT_FAINT = 0x62666E    # Hints
ACCENT = 0x3574F0
ACCENT_ACTIVE = 0x2B63D6
DANGER = 0xE5534B
WARNING = 0xD9A343
SUCCESS = 0x5FB865

# Fonts
FONT_SIZE = 16.0          # Preview and status bar
PANEL_FONT_SIZE = 14.5    # Sidebar
FONT_SIZE_LARGE = 22.0
# Roboto ships with imgui_bundle.
FONT_REGULAR = "fonts/Roboto/Roboto-Regular.ttf"
FONT_BOLD = "fonts/Roboto/Roboto-Bold.ttf"
FONT_ICONS = "fonts/Font_Awesome_6_Free-Solid-900.otf"


class Fonts:
    regular: Optional[imgui.ImFont] = None
    bold: Optional[imgui.ImFont] = None


def _load_with_icons(path: str) -> Optional[imgui.ImFont]:
    """Merge Font Awesome icons into a bundled font."""
    try:
        base = hello_imgui.FontLoadingParams()
        base.inside_assets = True
        font = hello_imgui.load_font(path, FONT_SIZE, base)
        icons = hello_imgui.FontLoadingParams()
        icons.merge_to_last_font = True
        icons.inside_assets = True
        hello_imgui.load_font(FONT_ICONS, FONT_SIZE * 0.9, icons)
        return font
    except Exception as ex:
        print(f"WARNING: cannot load font {path}: {ex}")
        return None


def load_fonts() -> None:
    Fonts.regular = _load_with_icons(FONT_REGULAR)
    if Fonts.regular is None:
        hello_imgui.imgui_default_settings.load_default_font_with_font_awesome_icons()
    Fonts.bold = _load_with_icons(FONT_BOLD)


def push_font(bold: bool = False, size: float = 0.0) -> None:
    imgui.push_font(Fonts.bold if bold else Fonts.regular, size)


# Style

def apply_style() -> None:
    s = imgui.get_style()
    s.window_padding = ImVec2(12, 10)
    s.frame_padding = ImVec2(7, 4)
    s.item_spacing = ImVec2(6, 6)
    s.cell_padding = ImVec2(6, 2)
    s.scrollbar_size = 10
    s.window_border_size = 0
    s.frame_border_size = 1
    s.popup_border_size = 1
    s.window_rounding = 0
    s.frame_rounding = 2
    s.popup_rounding = 3
    s.grab_rounding = 2
    s.window_menu_button_position = imgui.Dir.none

    c = imgui.Col_
    for idx, col in {
        c.text: hex4(TEXT),
        c.text_disabled: hex4(TEXT_FAINT),
        c.window_bg: hex4(BG_APP),
        c.child_bg: hex4(0, 0),
        c.popup_bg: hex4(0x1B1B1B),
        c.border: hex4(BORDER),
        c.border_shadow: hex4(0, 0),
        c.frame_bg: hex4(INPUT),
        c.frame_bg_hovered: hex4(0x111111),
        c.frame_bg_active: hex4(INPUT),
        c.button: hex4(BUTTON),
        c.button_hovered: hex4(BUTTON_HOVER),
        c.button_active: hex4(BUTTON_ACTIVE),
        c.header: hex4(SELECTED),
        c.header_hovered: hex4(0x202020),
        c.header_active: hex4(SELECTED),
        c.check_mark: hex4(ACCENT),
        c.separator: hex4(BORDER),
        c.scrollbar_bg: hex4(0, 0),
        c.scrollbar_grab: hex4(0x3A3A3A),
        c.scrollbar_grab_hovered: hex4(0x4A4A4A),
        c.scrollbar_grab_active: hex4(0x5A5A5A),
        c.text_selected_bg: hex4(ACCENT, 0.35),
        c.nav_cursor: hex4(ACCENT),
    }.items():
        s.set_color_(idx, col)


def set_app_id(app_id: str) -> None:
    """Assign CakeCam its own Windows taskbar group before creating the window."""
    try:
        ctypes.oledll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except OSError as ex:
        print(f"Cannot set Windows app ID: {ex}")


def setup_window(icon_path: str) -> list[ctypes.c_void_p]:
    """Set title bar and taskbar icons and enable the dark window frame."""
    icons = []
    try:
        user32 = ctypes.windll.user32
        # Resolve this instance's HWND even when multiple windows are open.
        get_pointer = ctypes.pythonapi.PyCapsule_GetPointer
        get_pointer.restype = ctypes.c_void_p
        raw = imgui.get_main_viewport().platform_handle_raw
        hwnd = ctypes.c_void_p(get_pointer(ctypes.py_object(raw), b"nb_handle"))
        if not hwnd:
            return icons

        # Set both WM_SETICON sizes. Windows picks the appropriate ICO entry.
        user32.LoadImageW.restype = ctypes.c_void_p
        for kind, metric in ((0, 49), (1, 11)):  # SM_CXSMICON, SM_CXICON
            size = user32.GetSystemMetrics(metric)
            handle = user32.LoadImageW(None, icon_path, 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
            if not handle:
                print(f"Cannot load {size}px icon: {icon_path}")
                continue
            icon = ctypes.c_void_p(handle)
            icons.append(icon)
            user32.SendMessageW(hwnd, 0x0080, kind, icon)

        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20.
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
        # Refresh the frame to repaint the title bar.
        SWP = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|FRAMECHANGED
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP)
    except Exception as ex:
        print(f"Cannot apply window style: {ex}")
    return icons


def release_window_icons(icons: list[ctypes.c_void_p]) -> None:
    """Release only HICON handles loaded by this window."""
    for icon in icons:
        ctypes.windll.user32.DestroyIcon(icon)


# Widgets

# Indent section rows and subsection headings one level, and subsection rows two levels.
LEVEL1 = 10.0
LEVEL2 = 20.0


def section(label: str, sub: bool = False, indent: float = 0.0) -> None:
    """Draw a section heading with a rule or a nested subsection heading."""
    top = imgui.get_cursor_pos_y() <= imgui.get_style().window_padding.y + 4
    if not top:
        imgui.dummy(ImVec2(0, 4 if sub else 14))
    if indent:
        imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + indent)
    push_font(True, PANEL_FONT_SIZE if sub else PANEL_FONT_SIZE + 1)
    imgui.text_colored(hex4(TEXT), f"{label}:")
    imgui.pop_font()
    if not sub:
        p = imgui.get_cursor_screen_pos()
        w = imgui.get_content_region_avail().x
        imgui.get_window_draw_list().add_line(ImVec2(p.x, p.y - 1), ImVec2(p.x + w, p.y - 1), u32(BORDER))
        imgui.dummy(ImVec2(0, 4))


# Keep labels on the left and fixed-width fields aligned to the right.
FIELD_W = 110.0        # Shared width for numeric inputs and buttons


def form_begin(id_: str) -> bool:
    """Start a label and field table. Close it with imgui.end_table()."""
    if not imgui.begin_table(id_, 2):
        return False
    imgui.table_setup_column("label", imgui.TableColumnFlags_.width_stretch)
    imgui.table_setup_column("field", imgui.TableColumnFlags_.width_fixed, FIELD_W)
    return True


def form_row(label: str, indent: float = 0.0, note: str = "", note_color: int = TEXT_FAINT) -> None:
    """Start a form row with an optional note and leave the field column active."""
    imgui.table_next_row()
    imgui.table_next_column()
    if indent:
        imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + indent)
    imgui.align_text_to_frame_padding()
    imgui.text_colored(hex4(LABEL), label)
    if note:
        imgui.same_line()
        note = fit(note, imgui.get_content_region_avail().x - 8)
        tw = imgui.calc_text_size(note).x
        imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + max(0.0, imgui.get_content_region_avail().x - tw))
        imgui.text_colored(hex4(note_color), note)
    imgui.table_next_column()
    imgui.set_next_item_width(-1)


def fit(text: str, max_w: float) -> str:
    """Ellipsize text to fit max_w."""
    if max_w <= 0 or imgui.calc_text_size(text).x <= max_w:
        return text
    while text and imgui.calc_text_size(text + "…").x > max_w:
        text = text[:-1]
    return text + "…" if text else ""


def float_field(id_: str, value: float, fmt: str = "%.2f", invalid: bool = False,
                hint: str = "") -> tuple[bool, float]:
    if invalid:
        imgui.push_style_color(imgui.Col_.border, hex4(DANGER))
    changed, v = imgui.input_float(f"##{id_}", value, 0, 0, fmt)
    if invalid:
        imgui.pop_style_color()
    if hint and imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
        imgui.set_tooltip(hint)
    return changed, v


def text_field(id_: str, value: str, password: bool = False, hint: str = "") -> tuple[bool, str]:
    flags = imgui.InputTextFlags_.password if password else 0
    changed, v = imgui.input_text(f"##{id_}", value, flags)
    if hint and imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
        imgui.set_tooltip(hint)
    return changed, v


def form_subheader(label: str, indent: float = LEVEL1) -> None:
    """Keep subsection headings in the same table to preserve alignment and spacing."""
    imgui.table_next_row()
    imgui.table_next_column()
    imgui.dummy(ImVec2(0, 2))
    imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + indent)
    push_font(True, PANEL_FONT_SIZE)
    imgui.text_colored(hex4(TEXT), f"{label}:")
    imgui.pop_font()


def int_field(id_: str, value: int, invalid: bool = False, hint: str = "") -> tuple[bool, int]:
    if invalid:
        imgui.push_style_color(imgui.Col_.border, hex4(DANGER))
    changed, v = imgui.input_int(f"##{id_}", value, 0, 0)
    if invalid:
        imgui.pop_style_color()
    if hint and imgui.is_item_hovered(imgui.HoveredFlags_.delay_normal):
        imgui.set_tooltip(hint)
    return changed, v


def button(label: str, primary: bool = False, width: float = 0.0, enabled: bool = True,
           tooltip: str = "") -> bool:
    """Draw a button with optional blue primary styling."""
    imgui.begin_disabled(not enabled)
    n = 1
    imgui.push_style_color(imgui.Col_.border, hex4(0, 0))
    if primary:
        for idx, col in ((imgui.Col_.button, ACCENT_ACTIVE), (imgui.Col_.button_hovered, ACCENT),
                         (imgui.Col_.button_active, ACCENT_ACTIVE), (imgui.Col_.text, 0xFFFFFF)):
            imgui.push_style_color(idx, hex4(col))
            n += 1
    clicked = imgui.button(label, ImVec2(width, 0))
    imgui.pop_style_color(n)
    if tooltip and imgui.is_item_hovered(imgui.HoveredFlags_.delay_short | imgui.HoveredFlags_.allow_when_disabled):
        imgui.set_tooltip(tooltip)
    imgui.end_disabled()
    return clicked


def ghost_button(label: str, enabled: bool = True, size: ImVec2 = ImVec2(0, 0), tooltip: str = "") -> bool:
    """Show a button background only on hover."""
    imgui.begin_disabled(not enabled)
    imgui.push_style_color(imgui.Col_.button, hex4(0, 0))
    imgui.push_style_color(imgui.Col_.border, hex4(0, 0))
    clicked = imgui.button(label, size)
    imgui.pop_style_color(2)
    if tooltip and imgui.is_item_hovered(imgui.HoveredFlags_.delay_short):
        imgui.set_tooltip(tooltip)
    imgui.end_disabled()
    return clicked


def hint_text(text: str) -> None:
    imgui.push_text_wrap_pos(0)
    imgui.text_colored(hex4(TEXT_FAINT), text)
    imgui.pop_text_wrap_pos()


def pill(dl: imgui.ImDrawList, center: ImVec2, text: str, dot: Optional[int] = None,
         text_color: int = TEXT, bg_alpha: float = 0.75) -> None:
    """Center a translucent label over the video."""
    pad_x, pad_y = 9.0, 4.0
    ts = imgui.calc_text_size(text)
    dot_w = 12.0 if dot is not None else 0.0
    w, h = ts.x + pad_x * 2 + dot_w, ts.y + pad_y * 2
    x, y = center.x - w / 2, center.y - h / 2
    dl.add_rect_filled(ImVec2(x, y), ImVec2(x + w, y + h), u32(0x111214, bg_alpha), 4.0)
    if dot is not None:
        dl.add_circle_filled(ImVec2(x + pad_x + 3, y + h / 2), 3.5, u32(dot))
    dl.add_text(ImVec2(x + pad_x + dot_w, y + pad_y), u32(text_color), text)


ICON_WARN = fa.ICON_FA_TRIANGLE_EXCLAMATION
ICON_NO_VIDEO = getattr(fa, "ICON_FA_VIDEO_SLASH", fa.ICON_FA_VIDEO)
ICON_PREV = fa.ICON_FA_CHEVRON_LEFT
ICON_NEXT = fa.ICON_FA_CHEVRON_RIGHT
ICON_CARET = fa.ICON_FA_CARET_DOWN
ICON_FILM = fa.ICON_FA_FILM
ICON_VIDEO = fa.ICON_FA_VIDEO
ICON_ADD = fa.ICON_FA_PLUS
ICON_REMOVE = fa.ICON_FA_XMARK
ICON_PLAY = fa.ICON_FA_PLAY
ICON_PAUSE = fa.ICON_FA_PAUSE
