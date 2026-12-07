# Rasd v0.46 - Strata-Style Miller Columns UI Widget
"""Three-slot Strata-Style Miller Columns browser widget for Tkinter.

Architecture:
- Slot 1: Optional Sidebar slot (default width 0 in v0.46).
- Slot 2: Columns Viewport (horizontal scroll container holding MillerColumn panes;
          ONLY this slot absorbs window width changes; preview preserves its width).
- Slot 3: Right Pane / Preview Drawer slot (hosts Rasd's PreviewPane via
          `self.preview_content_host`, OR lends its exact width to a trailing child
          column with zero horizontal jitter, OR displays reserved empty/narrow hint).
"""

from __future__ import annotations

import os
import time
import tkinter as tk
from tkinter import font as tkfont
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from miller_layout import (
    COLUMN_ANIM_MS,
    DIVIDER_WIDTH,
    HIT_ZONE_HALF,
    MAX_VISIBLE_COLUMNS,
    PREVIEW_MIN_WIDTH,
    STANDARD_COLUMN_WIDTH,
    LayoutSnapshot,
    clamp_column_width,
    compute_layout,
    compute_scroll_to_reveal_column,
    ease_out_cubic,
)

# Pull theme defaults gracefully (works both inside Rasd and standalone in unit tests)
try:
    import theme as _rasd_theme
except Exception:  # pragma: no cover
    _rasd_theme = None


def _current_palette() -> Dict[str, str]:
    if _rasd_theme is not None:
        return {
            'BG_VOID': getattr(_rasd_theme, 'BG_VOID', '#070A0E'),
            'BG_PANEL': getattr(_rasd_theme, 'BG_PANEL', '#0D1219'),
            'BG_ALT_ROW': getattr(_rasd_theme, 'BG_ALT_ROW', '#0A0E14'),
            'BG_HEADER': getattr(_rasd_theme, 'BG_HEADER', '#131B24'),
            'BG_SELECTED': getattr(_rasd_theme, 'BG_SELECTED', '#0F291E'),
            'BG_HOVER': getattr(_rasd_theme, 'BG_HOVER', '#162430'),
            'BORDER_DIM': getattr(_rasd_theme, 'BORDER_DIM', '#1C2A38'),
            'BORDER_GLOW': getattr(_rasd_theme, 'BORDER_GLOW', '#00FF66'),
            'FG_PRIMARY': getattr(_rasd_theme, 'FG_PRIMARY', '#E2F1E8'),
            'FG_MUTED': getattr(_rasd_theme, 'FG_MUTED', '#5E766A'),
            'ACCENT_MATRIX': getattr(_rasd_theme, 'ACCENT_MATRIX', '#00FF66'),
            'ACCENT_CYAN': getattr(_rasd_theme, 'ACCENT_CYAN', '#00E5FF'),
            'ACCENT_AMBER': getattr(_rasd_theme, 'ACCENT_AMBER', '#FFB800'),
            'ACCENT_DANGER': getattr(_rasd_theme, 'ACCENT_DANGER', '#FF3355'),
        }
    return {
        'BG_VOID': '#070A0E',
        'BG_PANEL': '#0D1219',
        'BG_ALT_ROW': '#0A0E14',
        'BG_HEADER': '#131B24',
        'BG_SELECTED': '#0F291E',
        'BG_HOVER': '#162430',
        'BORDER_DIM': '#1C2A38',
        'BORDER_GLOW': '#00FF66',
        'FG_PRIMARY': '#E2F1E8',
        'FG_MUTED': '#5E766A',
        'ACCENT_MATRIX': '#00FF66',
        'ACCENT_CYAN': '#00E5FF',
        'ACCENT_AMBER': '#FFB800',
        'ACCENT_DANGER': '#FF3355',
    }


def _mix_color(color_a: str, color_b: str, ratio: float) -> str:
    if _rasd_theme is not None and hasattr(_rasd_theme, 'mix'):
        return _rasd_theme.mix(color_a, color_b, ratio)
    ratio = max(0.0, min(1.0, float(ratio)))
    a = color_a.lstrip('#')
    b = color_b.lstrip('#')
    ra, ga, ba = int(a[0:2], 16), int(a[2:4], 16), int(a[4:6], 16)
    rb, gb, bb = int(b[0:2], 16), int(b[2:4], 16), int(b[4:6], 16)
    return '#%02X%02X%02X' % (
        int(round(ra + (rb - ra) * ratio)),
        int(round(ga + (gb - ga) * ratio)),
        int(round(ba + (bb - ba) * ratio)),
    )


def _term_font() -> str:
    if _rasd_theme is not None:
        return getattr(_rasd_theme, 'TERM_FONT', 'Segoe UI')
    return 'Segoe UI'


def _mono_font() -> str:
    if _rasd_theme is not None:
        return getattr(_rasd_theme, 'MONO_FONT', 'Consolas')
    return 'Consolas'


# ---------------------------------------------------------------------------
# Entry Data Model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MillerEntry:
    path: Path
    name: str
    is_dir: bool
    size: int = 0
    mtime: float = 0.0
    ext: str = ''
    is_favorite: bool = False
    tags: Tuple[str, ...] = ()
    badge: str = ''
    icon: str = ''

    @property
    def display_icon(self) -> str:
        if self.icon:
            return self.icon
        if self.is_dir:
            return '📁'
        ext = (self.ext or self.path.suffix).lower()
        if ext in ('.pdf',):
            return '📕'
        if ext in ('.dwg', '.dxf'):
            return '📐'
        if ext in ('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.tif', '.tiff'):
            return '🖼'
        if ext in ('.mp4', '.mkv', '.avi', '.mov', '.webm', '.wmv'):
            return '🎬'
        if ext in ('.xlsx', '.xls', '.csv', '.xlsm'):
            return '📊'
        if ext in ('.doc', '.docx', '.rtf', '.txt', '.md'):
            return '📄'
        if ext in ('.zip', '.rar', '.7z', '.tar', '.gz'):
            return '📦'
        return '▪'


def _normalize_entry(item: Any) -> MillerEntry:
    if isinstance(item, MillerEntry):
        return item
    if isinstance(item, dict):
        p = Path(item['path'])
        is_dir = bool(item.get('is_dir', p.is_dir() if p.exists() else False))
        return MillerEntry(
            path=p,
            name=str(item.get('name') or p.name or str(p)),
            is_dir=is_dir,
            size=int(item.get('size', 0) or 0),
            mtime=float(item.get('mtime', 0.0) or 0.0),
            ext=str(item.get('ext') or ('' if is_dir else p.suffix.lower())),
            is_favorite=bool(item.get('is_favorite', False)),
            tags=tuple(item.get('tags') or ()),
            badge=str(item.get('badge') or ''),
            icon=str(item.get('icon') or ''),
        )
    p = Path(item)
    is_dir = False
    size = 0
    mtime = 0.0
    try:
        st = p.stat()
        is_dir = p.is_dir()
        size = 0 if is_dir else int(st.st_size)
        mtime = float(st.st_mtime)
    except OSError:
        is_dir = p.is_dir()
    return MillerEntry(
        path=p,
        name=p.name or str(p),
        is_dir=is_dir,
        size=size,
        mtime=mtime,
        ext='' if is_dir else p.suffix.lower(),
    )


def default_list_dir(dir_path: Path) -> List[MillerEntry]:
    """Fast default directory listing using os.scandir."""
    entries: List[MillerEntry] = []
    try:
        with os.scandir(dir_path) as it:
            for de in it:
                try:
                    is_dir = de.is_dir(follow_symlinks=False)
                    st = de.stat(follow_symlinks=False)
                    size = 0 if is_dir else int(st.st_size)
                    mtime = float(st.st_mtime)
                except OSError:
                    is_dir = False
                    size = 0
                    mtime = 0.0
                p = Path(de.path)
                entries.append(
                    MillerEntry(
                        path=p,
                        name=de.name,
                        is_dir=is_dir,
                        size=size,
                        mtime=mtime,
                        ext='' if is_dir else p.suffix.lower(),
                    )
                )
    except OSError:
        pass
    return entries


# ---------------------------------------------------------------------------
# Lightweight Hover Tooltip Helper
# ---------------------------------------------------------------------------
class _HoverTooltip:
    def __init__(self, widget: tk.Widget, text: str, palette_fn: Callable[[], Dict[str, str]]):
        self.widget = widget
        self.text = text
        self._palette_fn = palette_fn
        self._tip: Optional[tk.Toplevel] = None
        self._after_id: Optional[str] = None
        widget.bind('<Enter>', self._schedule, add='+')
        widget.bind('<Leave>', self._hide, add='+')
        widget.bind('<ButtonPress-1>', self._hide, add='+')

    def set_text(self, text: str) -> None:
        self.text = text

    def _schedule(self, _event=None) -> None:
        self._cancel()
        if not self.text:
            return
        try:
            self._after_id = self.widget.after(320, self._show)
        except tk.TclError:
            pass

    def _cancel(self) -> None:
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self) -> None:
        self._after_id = None
        if not self.text or not self.widget.winfo_exists():
            return
        pal = self._palette_fn()
        try:
            x = self.widget.winfo_pointerx() + 12
            y = self.widget.winfo_pointery() + 16
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f'+{x}+{y}')
            try:
                tip.attributes('-topmost', True)
            except tk.TclError:
                pass
            lbl = tk.Label(
                tip,
                text=self.text,
                bg=pal['BG_HEADER'],
                fg=pal['FG_PRIMARY'],
                relief='solid',
                borderwidth=1,
                highlightbackground=pal['BORDER_DIM'],
                font=(_term_font(), 8),
                padx=7,
                pady=3,
            )
            lbl.pack()
            self._tip = tip
        except tk.TclError:
            self._tip = None

    def _hide(self, _event=None) -> None:
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None


# ---------------------------------------------------------------------------
# Sleek Slim Themed Vertical Scrollbar (No Arrow Buttons, Auto-Hiding Pill)
# ---------------------------------------------------------------------------
class SlimScrollbar(tk.Canvas):
    """Custom 7px flat/pill themed vertical scrollbar with no clunky arrow buttons.

    - Track blends seamlessly with BG_PANEL.
    - Pill thumb uses BORDER_DIM and brightens to ACCENT_MATRIX on hover/drag.
    - Auto-hides (blends invisibly with track) when all items fit without scrolling.
    - Supports smooth mousewheel, thumb drag, and click-on-track jump.
    """

    def __init__(
        self,
        parent: tk.Widget,
        command: Callable[..., Any],
        palette_fn: Callable[[], Dict[str, str]],
        width: int = 7,
    ):
        self._palette_fn = palette_fn
        self._command = command
        pal = self._palette_fn()
        super().__init__(
            parent,
            width=width,
            bg=pal['BG_PANEL'],
            highlightthickness=0,
            bd=0,
        )
        self._no_global_scroll = True
        self._first: float = 0.0
        self._last: float = 1.0
        self._hovered: bool = False
        self._dragging: bool = False
        self._drag_start_y: int = 0
        self._drag_start_first: float = 0.0
        self._thumb_y0: float = 0.0
        self._thumb_y1: float = 0.0
        self._thumb_visible: bool = False

        self.bind('<Configure>', lambda _e: self._redraw())
        self.bind('<Enter>', self._on_enter)
        self.bind('<Leave>', self._on_leave)
        self.bind('<ButtonPress-1>', self._on_press)
        self.bind('<B1-Motion>', self._on_motion)
        self.bind('<ButtonRelease-1>', self._on_release)
        self.bind('<MouseWheel>', self._on_mousewheel)

    @property
    def is_thumb_visible(self) -> bool:
        return self._thumb_visible

    def set(self, first: Any, last: Any) -> None:
        try:
            f = max(0.0, min(1.0, float(first)))
            l = max(f, min(1.0, float(last)))
        except (TypeError, ValueError):
            return
        if f == self._first and l == self._last:
            return
        self._first = f
        self._last = l
        self._redraw()

    def apply_theme(self) -> None:
        pal = self._palette_fn()
        try:
            self.configure(bg=pal['BG_PANEL'])
        except tk.TclError:
            pass
        self._redraw()

    def _thumb_geometry(self, h: int) -> Tuple[float, float]:
        pad_y = 2.0
        usable_h = max(1.0, float(h) - 2.0 * pad_y)
        span = max(0.0, self._last - self._first)
        min_thumb_h = min(24.0, usable_h)
        thumb_h = max(min_thumb_h, span * usable_h)
        travel = max(0.0, usable_h - thumb_h)
        max_first = max(1e-6, 1.0 - span)
        frac = max(0.0, min(1.0, self._first / max_first))
        y0 = pad_y + frac * travel
        y1 = y0 + thumb_h
        return y0, y1

    def _redraw(self) -> None:
        try:
            self.delete('all')
            h = self.winfo_height()
            w = self.winfo_width()
            if w <= 1:
                w = int(self.cget('width'))
            span = self._last - self._first
            if h <= 2 or span >= 0.999:
                self._thumb_visible = False
                self._thumb_y0 = 0.0
                self._thumb_y1 = 0.0
                self.configure(cursor='')
                return

            self._thumb_visible = True
            self.configure(cursor='hand2')
            y0, y1 = self._thumb_geometry(h)
            self._thumb_y0 = y0
            self._thumb_y1 = y1

            pal = self._palette_fn()
            thumb_color = pal['ACCENT_MATRIX'] if (self._hovered or self._dragging) else pal['BORDER_DIM']

            pill_w = max(3, w - 2)
            cx = w / 2.0
            r = pill_w / 2.0
            if (y1 - y0) >= pill_w:
                self.create_line(
                    cx, y0 + r, cx, y1 - r,
                    fill=thumb_color,
                    width=pill_w,
                    capstyle=tk.ROUND,
                    tags='thumb',
                )
            else:
                self.create_oval(
                    cx - r, y0, cx + r, y1,
                    fill=thumb_color,
                    outline='',
                    tags='thumb',
                )
        except tk.TclError:
            pass

    def _on_enter(self, _event=None) -> None:
        self._hovered = True
        self._redraw()

    def _on_leave(self, _event=None) -> None:
        self._hovered = False
        self._redraw()

    def _on_press(self, event) -> str:
        if not self._thumb_visible:
            return 'break'
        if self._thumb_y0 <= event.y <= self._thumb_y1:
            self._dragging = True
            self._drag_start_y = event.y
            self._drag_start_first = self._first
            self._redraw()
        else:
            # Click on track -> jump thumb center to click position and allow immediate drag
            h = max(1.0, float(self.winfo_height()))
            span = max(0.0, self._last - self._first)
            max_first = max(0.0, 1.0 - span)
            target_first = max(0.0, min(max_first, (event.y / h) - (span / 2.0)))
            self._command('moveto', target_first)
            self._dragging = True
            self._drag_start_y = event.y
            self._drag_start_first = target_first
            self._redraw()
        return 'break'

    def _on_motion(self, event) -> str:
        if not self._dragging or not self._thumb_visible:
            return 'break'
        h = max(1, self.winfo_height())
        pad_y = 2.0
        usable_h = max(1.0, float(h) - 2.0 * pad_y)
        span = max(0.0, self._last - self._first)
        min_thumb_h = min(24.0, usable_h)
        thumb_h = max(min_thumb_h, span * usable_h)
        travel = max(1.0, usable_h - thumb_h)
        max_first = max(0.0, 1.0 - span)
        dy = float(event.y - self._drag_start_y)
        new_first = max(0.0, min(max_first, self._drag_start_first + (dy / travel) * max_first))
        self._command('moveto', new_first)
        return 'break'

    def _on_release(self, _event=None) -> str:
        if self._dragging:
            self._dragging = False
            self._redraw()
        return 'break'

    def _on_mousewheel(self, event) -> str:
        if not self._thumb_visible:
            return 'break'
        try:
            self._command('scroll', int(-event.delta / 120), 'units')
        except tk.TclError:
            pass
        return 'break'


# ---------------------------------------------------------------------------
# Individual Miller Column Pane
# ---------------------------------------------------------------------------
class MillerColumn(tk.Frame):
    """A single vertical directory column inside the Miller Columns Viewport."""

    ROW_HEIGHT = 28
    FOLDER_PEEK_DELAY_MS = 280

    def __init__(
        self,
        parent: tk.Widget,
        owner: 'MillerColumnsView',
        col_index: int,
        dir_path: Path,
        width: int = STANDARD_COLUMN_WIDTH,
    ):
        pal = owner._palette
        super().__init__(parent, bg=pal['BG_PANEL'], highlightthickness=0, bd=0)
        self.owner = owner
        self.col_index = col_index
        self.dir_path = Path(dir_path)
        self.current_width = int(width)
        self.is_focused_col = False
        self.is_closing = False
        self.is_clipped_left = False
        self.is_peek = False

        # Entries & per-column filter/sort state
        self._all_entries: List[MillerEntry] = []
        self._visible_entries: List[MillerEntry] = []
        self.selected_index: Optional[int] = None
        self.selected_indices: set[int] = set()
        self._selection_anchor: Optional[int] = None
        self.selected_path: Optional[Path] = None
        self._hovered_index: Optional[int] = None

        self.filter_text: str = ''
        self.filter_open: bool = False
        self.sort_by: str = 'name'  # 'name' | 'type' | 'date' | 'size'
        self.sort_desc: bool = False
        self.folders_first: bool = True

        # Row widget pool (reused in-place via .configure() for zero-flicker folder swaps)
        self._row_widgets: List[Tuple[tk.Frame, tk.Label, tk.Label, tk.Label]] = []
        self._active_row_count: int = 0
        self._row_pool_created: int = 0
        self._empty_frame: Optional[tk.Frame] = None
        self._empty_label: Optional[tk.Label] = None
        self._empty_visible: bool = False
        self._peek_after_id: Optional[str] = None
        self._reveal_btn: Optional[tk.Button] = None

        self._build_ui()

    def _build_ui(self) -> None:
        pal = self.owner._palette
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # Header bar
        self.header_frame = tk.Frame(self, bg=pal['BG_HEADER'], height=30)
        self.header_frame.grid(row=0, column=0, sticky='ew')
        self.header_frame.grid_propagate(False)

        self.title_label = tk.Label(
            self.header_frame,
            text=self.dir_path.name or str(self.dir_path),
            bg=pal['BG_HEADER'],
            fg=pal['FG_PRIMARY'],
            font=(_term_font(), 9, 'bold'),
            anchor='w',
            padx=8,
            cursor='hand2',
        )
        self.title_label.pack(side='left', fill='x', expand=True)
        self.header_frame.bind('<Button-1>', lambda _e: self.owner.focus_column(self.col_index, auto_scroll=True))
        self.title_label.bind('<Button-1>', lambda _e: self.owner.focus_column(self.col_index, auto_scroll=True))

        self.count_label = tk.Label(
            self.header_frame,
            text='0',
            bg=pal['BG_HEADER'],
            fg=pal['FG_MUTED'],
            font=(_mono_font(), 8),
            padx=4,
        )
        self.count_label.pack(side='left')

        self.sort_btn = tk.Button(
            self.header_frame,
            text='⇅',
            command=self._open_sort_menu,
            bg=pal['BG_HEADER'],
            fg=pal['FG_MUTED'],
            activebackground=pal['BG_HOVER'],
            activeforeground=pal['ACCENT_CYAN'],
            relief='flat',
            bd=0,
            font=(_term_font(), 9),
            padx=5,
            cursor='hand2',
        )
        self.sort_btn.pack(side='right', padx=(0, 2))
        _HoverTooltip(self.sort_btn, 'Sort / Group column', lambda: self.owner._palette)

        self.filter_btn = tk.Button(
            self.header_frame,
            text='⌕',
            command=self.toggle_filter_bar,
            bg=pal['BG_HEADER'],
            fg=pal['FG_MUTED'],
            activebackground=pal['BG_HOVER'],
            activeforeground=pal['ACCENT_MATRIX'],
            relief='flat',
            bd=0,
            font=(_term_font(), 10),
            padx=5,
            cursor='hand2',
        )
        self.filter_btn.pack(side='right')
        _HoverTooltip(self.filter_btn, 'Quick filter column (/)', lambda: self.owner._palette)

        # Compact per-column filter bar (hidden by default)
        self.filter_bar = tk.Frame(self, bg=pal['BG_VOID'], height=28)
        self.filter_var = tk.StringVar(value='')
        self.filter_entry = tk.Entry(
            self.filter_bar,
            textvariable=self.filter_var,
            bg=pal['BG_PANEL'],
            fg=pal['FG_PRIMARY'],
            insertbackground=pal['ACCENT_MATRIX'],
            relief='flat',
            bd=0,
            font=(_term_font(), 9),
        )
        self.filter_entry.pack(side='left', fill='x', expand=True, padx=(8, 4), pady=4)
        self.filter_clear_btn = tk.Button(
            self.filter_bar,
            text='×',
            command=self.close_filter_bar,
            bg=pal['BG_VOID'],
            fg=pal['FG_MUTED'],
            activebackground=pal['BG_HOVER'],
            activeforeground=pal['FG_PRIMARY'],
            relief='flat',
            bd=0,
            font=(_term_font(), 9, 'bold'),
            padx=6,
            cursor='hand2',
        )
        self.filter_clear_btn.pack(side='right')
        self.filter_var.trace_add('write', self._on_filter_changed)
        self.filter_entry.bind('<Escape>', lambda _e: (self.close_filter_bar(), 'break')[1])
        self.filter_entry.bind('<Down>', self._on_filter_nav_down)
        self.filter_entry.bind('<Return>', self._on_filter_nav_enter)

        # Scrollable list area
        self.list_container = tk.Frame(self, bg=pal['BG_PANEL'])
        self.list_container.grid(row=2, column=0, sticky='nsew')
        self.list_container.grid_rowconfigure(0, weight=1)
        self.list_container.grid_columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(
            self.list_container,
            bg=pal['BG_PANEL'],
            highlightthickness=0,
            bd=0,
        )
        self.canvas.grid(row=0, column=0, sticky='nsew')
        self.canvas._no_global_scroll = True

        self.vbar = SlimScrollbar(
            self.list_container,
            command=self.canvas.yview,
            palette_fn=lambda: self.owner._palette,
            width=7,
        )
        self.vbar.grid(row=0, column=1, sticky='ns', padx=(0, HIT_ZONE_HALF))
        self.canvas.configure(yscrollcommand=self.vbar.set)

        self.rows_frame = tk.Frame(self.canvas, bg=pal['BG_PANEL'])
        self._canvas_win = self.canvas.create_window((0, 0), window=self.rows_frame, anchor='nw')

        self.rows_frame.bind('<Configure>', self._on_rows_configure)
        self.canvas.bind('<Configure>', self._on_canvas_configure)

        # Blank-area clicks & wheel
        for w in (self.canvas, self.rows_frame):
            w.bind('<Button-1>', self._on_blank_click)
            w.bind('<Button-3>', self._on_blank_right_click)
            w.bind('<MouseWheel>', self._on_mousewheel)
        self.header_frame.bind('<Button-1>', self._on_header_click)
        self.title_label.bind('<Button-1>', self._on_header_click)

        # Clipped parent sliver hover reveal button (placed dynamically when clipped_left)
        self._reveal_btn = tk.Button(
            self,
            text='Reveal ›',
            command=lambda: self.owner.reveal_column(self.col_index),
            bg=pal['BG_SELECTED'],
            fg=pal['ACCENT_MATRIX'],
            activebackground=pal['ACCENT_MATRIX'],
            activeforeground=pal['BG_VOID'],
            relief='solid',
            bd=1,
            font=(_term_font(), 8, 'bold'),
            padx=6,
            pady=2,
            cursor='hand2',
        )
        self.bind('<Enter>', self._on_col_enter)
        self.bind('<Leave>', self._on_col_leave)

    # ------------------------------------------------------------------
    # Data Loading, Filtering & Sorting
    # ------------------------------------------------------------------
    def load_entries(
        self,
        entries: Sequence[MillerEntry],
        preserve_selection: Optional[Path] = None,
        is_peek: bool = False,
    ) -> None:
        self.is_peek = is_peek
        self._all_entries = [_normalize_entry(e) for e in entries]
        self._apply_filter_and_sort(preserve_selection=preserve_selection)
        self._update_header_text()

    def set_directory(
        self,
        dir_path: Path,
        entries: Sequence[MillerEntry],
        preserve_selection: Optional[Path] = None,
        is_peek: bool = False,
    ) -> None:
        self.dir_path = Path(dir_path)
        self.filter_text = ''
        self._hovered_index = None
        if self.filter_open:
            self.close_filter_bar(refocus=False)
        self.selected_index = None
        self.selected_path = None
        self.load_entries(entries, preserve_selection=preserve_selection, is_peek=is_peek)
        try:
            self.canvas.yview_moveto(0.0)
            self.vbar.set(*self.canvas.yview())
        except tk.TclError:
            pass

    def _apply_filter_and_sort(self, preserve_selection: Optional[Path] = None) -> None:
        q = self.filter_text.strip().lower()
        items = list(self._all_entries)
        if q:
            items = [e for e in items if q in e.name.lower() or any(q in t.lower() for t in e.tags)]

        def _sort_key(e: MillerEntry):
            if self.sort_by == 'size':
                primary = e.size
            elif self.sort_by == 'date':
                primary = e.mtime
            elif self.sort_by == 'type':
                primary = (e.ext.lower(), e.name.lower())
            else:
                primary = e.name.lower()
            return primary

        if self.folders_first:
            dirs = sorted([e for e in items if e.is_dir], key=_sort_key, reverse=self.sort_desc)
            files = sorted([e for e in items if not e.is_dir], key=_sort_key, reverse=self.sort_desc)
            self._visible_entries = dirs + files
        else:
            self._visible_entries = sorted(items, key=_sort_key, reverse=self.sort_desc)

        target_path = preserve_selection if preserve_selection is not None else self.selected_path
        self.selected_index = None
        self.selected_indices.clear()
        self._selection_anchor = None
        self.selected_path = None
        if target_path is not None:
            target_norm = str(target_path).lower()
            for idx, e in enumerate(self._visible_entries):
                if str(e.path).lower() == target_norm:
                    self.selected_index = idx
                    self.selected_indices = {idx}
                    self._selection_anchor = idx
                    self.selected_path = e.path
                    break

        self._rebuild_rows()

    def _update_header_text(self) -> None:
        name = self.dir_path.name or str(self.dir_path)
        if self.is_peek:
            name = f'👁 {name}'
        self.title_label.configure(text=name)
        total = len(self._all_entries)
        shown = len(self._visible_entries)
        self.count_label.configure(text=f'{shown}/{total}' if self.filter_text.strip() else str(total))

    def _ensure_empty_widget(self) -> Tuple[tk.Frame, tk.Label]:
        if self._empty_frame is None or self._empty_label is None:
            pal = self.owner._palette
            empty_frame = tk.Frame(self.rows_frame, bg=pal['BG_PANEL'], height=36)
            empty_lbl = tk.Label(
                empty_frame,
                text='Empty folder',
                bg=pal['BG_PANEL'],
                fg=pal['FG_MUTED'],
                font=(_term_font(), 9, 'italic'),
                anchor='center',
                pady=12,
            )
            empty_lbl.pack(fill='x')
            empty_frame.bind('<Button-1>', self._on_blank_click)
            empty_lbl.bind('<Button-1>', self._on_blank_click)
            self._empty_frame = empty_frame
            self._empty_label = empty_lbl
        return self._empty_frame, self._empty_label

    def _create_pooled_row(self, idx: int) -> Tuple[tk.Frame, tk.Label, tk.Label, tk.Label]:
        pal = self.owner._palette
        row = tk.Frame(self.rows_frame, bg=pal['BG_PANEL'], height=self.ROW_HEIGHT, cursor='hand2')
        row.pack_propagate(False)

        icon_lbl = tk.Label(
            row,
            text='',
            bg=pal['BG_PANEL'],
            fg=pal['ACCENT_CYAN'],
            font=(_term_font(), 9),
            width=2,
            anchor='center',
        )
        icon_lbl.pack(side='left', padx=(6, 2))

        name_lbl = tk.Label(
            row,
            text='',
            bg=pal['BG_PANEL'],
            fg=pal['FG_PRIMARY'],
            font=(_term_font(), 9),
            anchor='w',
        )
        name_lbl.pack(side='left', fill='x', expand=True, padx=(0, 4))

        chev_lbl = tk.Label(
            row,
            text='',
            bg=pal['BG_PANEL'],
            fg=pal['FG_MUTED'],
            font=(_term_font(), 10, 'bold'),
            padx=6,
        )
        chev_lbl.pack(side='right')

        badge_lbl = tk.Label(
            row,
            text='',
            bg=pal['BG_PANEL'],
            fg=pal['ACCENT_CYAN'],
            font=(_mono_font(), 8),
            padx=2,
        )
        tag_lbl = tk.Label(
            row,
            text='',
            bg=pal['BG_PANEL'],
            fg=pal['FG_MUTED'],
            font=(_mono_font(), 7),
            padx=3,
        )
        row._badge_lbl = badge_lbl  # type: ignore[attr-defined]
        row._tag_lbl = tag_lbl  # type: ignore[attr-defined]
        row._badge_packed = False  # type: ignore[attr-defined]
        row._tag_packed = False  # type: ignore[attr-defined]
        row._extra_lbls = (badge_lbl, tag_lbl)  # type: ignore[attr-defined]

        for w in (row, icon_lbl, name_lbl, chev_lbl, badge_lbl, tag_lbl):
            w.bind('<Button-1>', lambda e, i=idx: self._on_row_click(i, e))
            w.bind('<Double-Button-1>', lambda e, i=idx: self._on_row_double_click(i, e))
            w.bind('<Button-3>', lambda e, i=idx: self._on_row_right_click(i, e))
            w.bind('<Enter>', lambda e, i=idx: self._on_row_enter(i))
            w.bind('<Leave>', lambda e, i=idx: self._on_row_leave(i))
            w.bind('<MouseWheel>', self._on_mousewheel)

        self._row_pool_created += 1
        return (row, icon_lbl, name_lbl, chev_lbl)

    def _rebuild_rows(self) -> None:
        pal = self.owner._palette
        prev_active = self._active_row_count

        if not self._visible_entries:
            # Hide any previously packed rows without destroying them
            for idx in range(prev_active):
                try:
                    self._row_widgets[idx][0].pack_forget()
                except tk.TclError:
                    pass
            self._active_row_count = 0
            self._hovered_index = None

            empty_frame, empty_lbl = self._ensure_empty_widget()
            try:
                empty_frame.configure(bg=pal['BG_PANEL'])
                empty_lbl.configure(
                    text='No matches' if self.filter_text.strip() else 'Empty folder',
                    bg=pal['BG_PANEL'],
                    fg=pal['FG_MUTED'],
                )
                if not self._empty_visible:
                    empty_frame.pack(fill='x', expand=True)
                    self._empty_visible = True
            except tk.TclError:
                pass
            self._sync_scrollregion()
            return

        # Hide empty-folder placeholder if currently visible
        if self._empty_visible and self._empty_frame is not None:
            try:
                self._empty_frame.pack_forget()
            except tk.TclError:
                pass
            self._empty_visible = False

        needed = len(self._visible_entries)
        if self._hovered_index is not None and self._hovered_index >= needed:
            self._hovered_index = None

        # Grow pool only if more rows are needed than ever allocated
        while len(self._row_widgets) < needed:
            self._row_widgets.append(self._create_pooled_row(len(self._row_widgets)))

        dir_chev_font = (_term_font(), 10, 'bold')
        file_chev_font = (_mono_font(), 8)

        # Configure active pooled rows in-place (zero widget destroy/create flash!)
        for idx, entry in enumerate(self._visible_entries):
            row, icon_lbl, name_lbl, chev_lbl = self._row_widgets[idx]
            name_text = entry.name + (' ★' if entry.is_favorite else '')
            chev_text = '›' if entry.is_dir else (entry.badge or '')
            chev_font = dir_chev_font if entry.is_dir else file_chev_font

            try:
                icon_lbl.configure(text=entry.display_icon)
                name_lbl.configure(text=name_text)
                chev_lbl.configure(text=chev_text, font=chev_font)

                badge_lbl = getattr(row, '_badge_lbl', None)
                if badge_lbl is not None:
                    if entry.is_dir and entry.badge:
                        badge_lbl.configure(text=entry.badge)
                        if not getattr(row, '_badge_packed', False):
                            badge_lbl.pack(side='right')
                            row._badge_packed = True  # type: ignore[attr-defined]
                    elif getattr(row, '_badge_packed', False):
                        badge_lbl.pack_forget()
                        row._badge_packed = False  # type: ignore[attr-defined]

                tag_lbl = getattr(row, '_tag_lbl', None)
                if tag_lbl is not None:
                    if entry.tags:
                        tag_txt = (
                            f'#{entry.tags[0]}'
                            if len(entry.tags) == 1
                            else f'#{entry.tags[0]} +{len(entry.tags) - 1}'
                        )
                        tag_lbl.configure(text=tag_txt)
                        if not getattr(row, '_tag_packed', False):
                            tag_lbl.pack(side='right')
                            row._tag_packed = True  # type: ignore[attr-defined]
                    elif getattr(row, '_tag_packed', False):
                        tag_lbl.pack_forget()
                        row._tag_packed = False  # type: ignore[attr-defined]

                if idx >= prev_active:
                    row.pack(fill='x')
            except tk.TclError:
                pass

        # Pack-forget excess pooled rows beyond needed count
        for idx in range(needed, prev_active):
            try:
                self._row_widgets[idx][0].pack_forget()
            except tk.TclError:
                pass

        self._active_row_count = needed
        self.refresh_row_styles()
        self._sync_scrollregion()

    def _style_single_row(self, idx: int, fade_ratio: float = 1.0) -> None:
        if not (0 <= idx < self._active_row_count and idx < len(self._visible_entries)):
            return
        pal = self.owner._palette
        row, icon_lbl, name_lbl, chev_lbl = self._row_widgets[idx]
        entry = self._visible_entries[idx]
        is_sel = (idx == self.selected_index) or (idx in self.selected_indices)
        is_hov = (idx == self._hovered_index)

        if is_sel:
            bg = pal['BG_SELECTED'] if self.is_focused_col else _mix_color(pal['BG_PANEL'], pal['BG_SELECTED'], 0.6)
            fg = pal['ACCENT_MATRIX'] if self.is_focused_col else pal['FG_PRIMARY']
            chev_fg = pal['ACCENT_MATRIX'] if self.is_focused_col else (pal['ACCENT_CYAN'] if (not entry.is_dir and entry.badge) else pal['FG_MUTED'])
        elif is_hov:
            bg = pal['BG_HOVER']
            fg = pal['FG_PRIMARY']
            chev_fg = pal['ACCENT_CYAN'] if (not entry.is_dir and entry.badge) else pal['FG_PRIMARY']
        else:
            bg = pal['BG_PANEL'] if idx % 2 == 0 else pal['BG_ALT_ROW']
            fg = pal['FG_PRIMARY']
            chev_fg = pal['ACCENT_CYAN'] if (not entry.is_dir and entry.badge) else pal['FG_MUTED']

        if fade_ratio < 0.99:
            fg = _mix_color(bg, fg, fade_ratio)
            chev_fg = _mix_color(bg, chev_fg, fade_ratio)

        icon_fg = pal['ACCENT_AMBER'] if entry.is_dir else pal['ACCENT_CYAN']
        if fade_ratio < 0.99:
            icon_fg = _mix_color(bg, icon_fg, fade_ratio)

        try:
            row.configure(bg=bg)
            icon_lbl.configure(bg=bg, fg=icon_fg)
            name_lbl.configure(bg=bg, fg=fg)
            chev_lbl.configure(bg=bg, fg=chev_fg)
            if getattr(row, '_badge_packed', False):
                row._badge_lbl.configure(bg=bg, fg=pal['ACCENT_CYAN'])  # type: ignore[attr-defined]
            if getattr(row, '_tag_packed', False):
                row._tag_lbl.configure(bg=bg, fg=pal['FG_MUTED'])  # type: ignore[attr-defined]
        except tk.TclError:
            pass

    def refresh_row_styles(self, fade_ratio: float = 1.0) -> None:
        pal = self.owner._palette
        for idx in range(self._active_row_count):
            self._style_single_row(idx, fade_ratio=fade_ratio)

        # Header accent reflects focused state
        try:
            hdr_bg = _mix_color(pal['BG_HEADER'], pal['BG_SELECTED'], 0.35) if self.is_focused_col else pal['BG_HEADER']
            hdr_fg = pal['ACCENT_MATRIX'] if self.is_focused_col else pal['FG_PRIMARY']
            self.header_frame.configure(bg=hdr_bg)
            self.title_label.configure(bg=hdr_bg, fg=hdr_fg)
            self.count_label.configure(bg=hdr_bg)
            self.sort_btn.configure(bg=hdr_bg)
            self.filter_btn.configure(bg=hdr_bg)
        except tk.TclError:
            pass

    def apply_theme(self) -> None:
        pal = self.owner._palette
        try:
            self.configure(bg=pal['BG_PANEL'])
            self.list_container.configure(bg=pal['BG_PANEL'])
            self.canvas.configure(bg=pal['BG_PANEL'])
            self.rows_frame.configure(bg=pal['BG_PANEL'])
            if self._empty_frame is not None and self._empty_label is not None:
                self._empty_frame.configure(bg=pal['BG_PANEL'])
                self._empty_label.configure(bg=pal['BG_PANEL'], fg=pal['FG_MUTED'])
            self.filter_bar.configure(bg=pal['BG_VOID'])
            self.filter_entry.configure(bg=pal['BG_PANEL'], fg=pal['FG_PRIMARY'], insertbackground=pal['ACCENT_MATRIX'])
            self.filter_clear_btn.configure(bg=pal['BG_VOID'], fg=pal['FG_MUTED'])
            if self._reveal_btn is not None:
                self._reveal_btn.configure(bg=pal['BG_SELECTED'], fg=pal['ACCENT_MATRIX'])
            self.vbar.apply_theme()
        except tk.TclError:
            pass
        self.refresh_row_styles()

    # ------------------------------------------------------------------
    # Filter & Sort UI
    # ------------------------------------------------------------------
    def toggle_filter_bar(self) -> None:
        if self.filter_open:
            self.close_filter_bar()
        else:
            self.open_filter_bar()

    def open_filter_bar(self) -> None:
        self.filter_open = True
        self.filter_bar.grid(row=1, column=0, sticky='ew')
        try:
            self.filter_entry.focus_set()
        except tk.TclError:
            pass

    def close_filter_bar(self, refocus: bool = True) -> None:
        self.filter_open = False
        self.filter_var.set('')
        self.filter_text = ''
        self.filter_bar.grid_forget()
        self._apply_filter_and_sort()
        self._update_header_text()
        if refocus:
            self.owner.focus_set()

    def _on_filter_changed(self, *_args) -> None:
        self.filter_text = self.filter_var.get()
        self._apply_filter_and_sort()
        self._update_header_text()

    def _on_filter_nav_down(self, _event=None):
        self.owner.focus_set()
        self.owner._move_selection(1)
        return 'break'

    def _on_filter_nav_enter(self, _event=None):
        self.owner.focus_set()
        if self._visible_entries and self.selected_index is None:
            self.owner._select_row(self.col_index, 0, from_user=True)
        return 'break'

    def _open_sort_menu(self) -> None:
        pal = self.owner._palette
        menu = tk.Menu(
            self,
            tearoff=0,
            bg=pal['BG_PANEL'],
            fg=pal['FG_PRIMARY'],
            activebackground=pal['BG_SELECTED'],
            activeforeground=pal['ACCENT_MATRIX'],
            font=(_term_font(), 9),
        )
        for key, label in (('name', 'Sort by Name'), ('type', 'Sort by Type'), ('date', 'Sort by Date'), ('size', 'Sort by Size')):
            mark = '● ' if self.sort_by == key else '  '
            menu.add_command(label=f'{mark}{label}', command=lambda k=key: self.set_sort(k))
        menu.add_separator()
        dir_label = '✓ Descending' if self.sort_desc else '  Descending'
        menu.add_command(label=dir_label, command=lambda: self.set_sort(self.sort_by, desc=not self.sort_desc))
        ff_label = '✓ Folders First' if self.folders_first else '  Folders First'
        menu.add_command(label=ff_label, command=self._toggle_folders_first)
        try:
            x = self.sort_btn.winfo_rootx()
            y = self.sort_btn.winfo_rooty() + self.sort_btn.winfo_height()
            menu.tk_popup(x, y)
        except tk.TclError:
            pass

    def set_sort(self, sort_by: str, desc: Optional[bool] = None) -> None:
        if sort_by in ('name', 'type', 'date', 'size'):
            if desc is None and sort_by == self.sort_by:
                self.sort_desc = not self.sort_desc
            else:
                self.sort_by = sort_by
                if desc is not None:
                    self.sort_desc = bool(desc)
            self._apply_filter_and_sort()

    def _toggle_folders_first(self) -> None:
        self.folders_first = not self.folders_first
        self._apply_filter_and_sort()

    # ------------------------------------------------------------------
    # Selection, Scrolling & Autofit Measurement
    # ------------------------------------------------------------------
    def get_visible_entries(self) -> List[MillerEntry]:
        return list(self._visible_entries)

    def get_selected_entry(self) -> Optional[MillerEntry]:
        if self.selected_index is not None and 0 <= self.selected_index < len(self._visible_entries):
            return self._visible_entries[self.selected_index]
        return None

    def set_selection_index(
        self,
        idx: Optional[int],
        *,
        ctrl: bool = False,
        shift: bool = False,
    ) -> Optional[MillerEntry]:
        if idx is None or not self._visible_entries:
            self.selected_index = None
            self.selected_indices.clear()
            self._selection_anchor = None
            self.selected_path = None
            self.refresh_row_styles()
            return None
        idx = max(0, min(int(idx), len(self._visible_entries) - 1))
        if shift and self._selection_anchor is not None and 0 <= self._selection_anchor < len(self._visible_entries):
            lo, hi = min(self._selection_anchor, idx), max(self._selection_anchor, idx)
            self.selected_indices = set(range(lo, hi + 1))
        elif ctrl:
            if idx in self.selected_indices and len(self.selected_indices) > 1:
                self.selected_indices.remove(idx)
            elif idx in self.selected_indices:
                self.selected_indices.remove(idx)
            else:
                self.selected_indices.add(idx)
            self._selection_anchor = idx
        else:
            self.selected_indices = {idx}
            self._selection_anchor = idx
        self.selected_index = idx
        self.selected_path = self._visible_entries[idx].path
        self.refresh_row_styles()
        self.ensure_row_visible(idx)
        return self._visible_entries[idx]

    def get_selected_paths(self) -> List[Path]:
        if self.selected_indices:
            return [
                self._visible_entries[i].path
                for i in sorted(self.selected_indices)
                if 0 <= i < len(self._visible_entries)
            ]
        if self.selected_path is not None:
            return [self.selected_path]
        return []

    def ensure_row_visible(self, idx: int) -> None:
        if not self._visible_entries:
            return
        try:
            total_h = max(1, len(self._visible_entries) * self.ROW_HEIGHT)
            view_h = max(1, self.canvas.winfo_height())
            if total_h <= view_h:
                return
            top_px = idx * self.ROW_HEIGHT
            bot_px = top_px + self.ROW_HEIGHT
            y0, y1 = self.canvas.yview()
            vis_top = y0 * total_h
            vis_bot = y1 * total_h
            if top_px < vis_top:
                self.canvas.yview_moveto(top_px / total_h)
            elif bot_px > vis_bot:
                self.canvas.yview_moveto(max(0.0, (bot_px - view_h) / total_h))
        except tk.TclError:
            pass

    def measure_autofit_width(self) -> int:
        """Compute ideal width to fit widest entry name + icon + chevron + scrollbar."""
        try:
            f = tkfont.Font(family=_term_font(), size=9)
            hdr_f = tkfont.Font(family=_term_font(), size=9, weight='bold')
            widest = hdr_f.measure(self.dir_path.name or str(self.dir_path)) + 96
            for e in self._visible_entries:
                w = f.measure(e.name + (' ★' if e.is_favorite else '')) + 68
                if w > widest:
                    widest = w
            return int(widest)
        except tk.TclError:
            longest = max((len(e.name) for e in self._visible_entries), default=12)
            return max(STANDARD_COLUMN_WIDTH, longest * 8 + 72)

    # ------------------------------------------------------------------
    # Clipped Sliver Reveal Button
    # ------------------------------------------------------------------
    def set_clipped_left(self, clipped: bool, visible_right_offset: int = 0) -> None:
        self.is_clipped_left = clipped
        if not clipped and self._reveal_btn is not None:
            try:
                self._reveal_btn.place_forget()
            except tk.TclError:
                pass

    def _on_col_enter(self, _event=None) -> None:
        if self.is_clipped_left and not self.is_closing and self._reveal_btn is not None:
            try:
                # Place Reveal button on the right edge of the column (which is the visible sliver!)
                self._reveal_btn.place(relx=1.0, rely=0.5, anchor='e', x=-4)
                self._reveal_btn.lift()
            except tk.TclError:
                pass

    def _on_col_leave(self, _event=None) -> None:
        if self._reveal_btn is not None:
            try:
                # Only hide if pointer truly left the column
                px, py = self.winfo_pointerx(), self.winfo_pointery()
                rx, ry = self.winfo_rootx(), self.winfo_rooty()
                if not (rx <= px <= rx + self.winfo_width() and ry <= py <= ry + self.winfo_height()):
                    self._reveal_btn.place_forget()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------
    def _sync_scrollregion(self) -> None:
        try:
            cw = max(1, self.canvas.winfo_width())
            ch = max(1, self.canvas.winfo_height())
            bbox = self.canvas.bbox('all')
            content_w = max(bbox[2] if bbox else cw, cw)
            content_h = max(bbox[3] if bbox else 0, self.rows_frame.winfo_reqheight(), 0)
            self.canvas.configure(scrollregion=(0, 0, content_w, max(content_h, ch)))
            if content_h <= ch:
                self.canvas.yview_moveto(0.0)
            self.vbar.set(*self.canvas.yview())
        except tk.TclError:
            pass

    def _on_rows_configure(self, _event=None) -> None:
        self._sync_scrollregion()

    def _on_canvas_configure(self, event) -> None:
        try:
            self.canvas.itemconfigure(self._canvas_win, width=max(1, event.width))
        except tk.TclError:
            pass
        self._sync_scrollregion()

    def _on_mousewheel(self, event):
        if self.is_closing:
            return 'break'
        try:
            ch = max(1, self.canvas.winfo_height())
            bbox = self.canvas.bbox('all')
            content_h = max(bbox[3] if bbox else 0, self.rows_frame.winfo_reqheight(), 0)
            if content_h <= ch:
                self.canvas.yview_moveto(0.0)
                self.vbar.set(0.0, 1.0)
                return 'break'
            y0, y1 = self.canvas.yview()
            if y0 <= 0.0 and y1 >= 1.0:
                self.canvas.yview_moveto(0.0)
                self.vbar.set(0.0, 1.0)
                return 'break'
            step = int(-event.delta / 120) if getattr(event, 'delta', 0) else 0
            if step < 0 and y0 <= 0.0:
                return 'break'
            if step > 0 and y1 >= 1.0:
                return 'break'
            if step != 0:
                self.canvas.yview_scroll(step, 'units')
                self.vbar.set(*self.canvas.yview())
        except tk.TclError:
            pass
        return 'break'

    def _on_header_click(self, _event=None) -> None:
        if self.is_closing:
            return
        if self.is_clipped_left:
            self.owner.reveal_column(self.col_index)
        else:
            self.owner.focus_column(self.col_index)

    def _on_row_click(self, idx: int, event=None) -> None:
        if self.is_closing:
            return
        self._cancel_peek_timer()
        if self.is_clipped_left:
            self.owner.reveal_column(self.col_index)
        self.owner._on_column_row_click(self.col_index, idx, event=event)

    def _on_row_double_click(self, idx: int, _event=None) -> None:
        if self.is_closing:
            return
        self.owner._on_column_row_double_click(self.col_index, idx)

    def _on_row_right_click(self, idx: int, event) -> None:
        if self.is_closing:
            return
        self.owner._on_column_row_right_click(self.col_index, idx, event)

    def _on_blank_click(self, _event=None) -> None:
        if self.is_closing:
            return
        if self.is_clipped_left:
            self.owner.reveal_column(self.col_index)
            return
        self.owner._on_column_blank_click(self.col_index)

    def _on_blank_right_click(self, event) -> None:
        if self.is_closing:
            return
        self.owner._on_column_blank_right_click(self.col_index, event)

    def _on_row_enter(self, idx: int) -> None:
        if self.is_closing:
            return
        prev_hovered = self._hovered_index
        if prev_hovered == idx:
            # Pointer moved between child widgets inside the same row: keep peek alive
            if self.owner.folder_peeking and self.owner._peek_active:
                self.owner._cancel_peek_end_timer()
            return
        self._hovered_index = idx
        if prev_hovered is not None:
            self._style_single_row(prev_hovered)
        self._style_single_row(idx)

        if self.owner.folder_peeking and self.col_index == self.owner.focused_col:
            self._cancel_peek_timer()
            if 0 <= idx < len(self._visible_entries) and self._visible_entries[idx].is_dir:
                entry = self._visible_entries[idx]
                if entry.path != self.selected_path:
                    self.owner._cancel_peek_end_timer()
                    try:
                        self._peek_after_id = self.after(
                            self.FOLDER_PEEK_DELAY_MS,
                            lambda p=entry.path: self.owner._start_folder_peek(self.col_index, p),
                        )
                    except tk.TclError:
                        pass
                elif self.owner._peek_active:
                    self.owner._schedule_end_folder_peek()
            elif self.owner._peek_active:
                self.owner._schedule_end_folder_peek()

    def _on_row_leave(self, idx: int) -> None:
        if self.is_closing:
            return
        # Ignore synthetic child-widget <Leave> when pointer is still inside this row frame
        if 0 <= idx < self._active_row_count:
            row = self._row_widgets[idx][0]
            try:
                rw, rh = row.winfo_width(), row.winfo_height()
                if rw > 1 and rh > 1:
                    px, py = row.winfo_pointerx(), row.winfo_pointery()
                    rx, ry = row.winfo_rootx(), row.winfo_rooty()
                    if rx <= px < rx + rw and ry <= py < ry + rh:
                        return
            except tk.TclError:
                pass
        self._cancel_peek_timer()
        if self._hovered_index == idx:
            self._hovered_index = None
            self._style_single_row(idx)
        if self.owner.folder_peeking:
            self.owner._schedule_end_folder_peek()

    def _cancel_peek_timer(self) -> None:
        if self._peek_after_id is not None:
            try:
                self.after_cancel(self._peek_after_id)
            except tk.TclError:
                pass
            self._peek_after_id = None


# ---------------------------------------------------------------------------
# Main Strata-Style Miller Columns View
# ---------------------------------------------------------------------------
class MillerColumnsView(tk.Frame):
    """Complete Three-Slot Strata-Style Miller Columns Explorer Widget."""

    NARROW_HINT_TEXT = 'Widen window to show preview'

    def __init__(
        self,
        parent: tk.Widget,
        *,
        root_path: Optional[Path | str] = None,
        sidebar_width: int = 0,
        default_column_width: int = STANDARD_COLUMN_WIDTH,
        preview_reserved: bool = True,
        folder_peeking: bool = False,
        reduced_motion: bool = False,
        list_dir_cb: Optional[Callable[[Path], Sequence[Any]]] = None,
        on_preview_file: Optional[Callable[[Path], None]] = None,
        on_hide_preview: Optional[Callable[[], None]] = None,
        on_pause_media: Optional[Callable[[], None]] = None,
        on_open_file: Optional[Callable[[Path], None]] = None,
        on_context_menu: Optional[Callable[[Any, Optional[Path], bool, int], None]] = None,
        on_selection_changed: Optional[Callable[[Optional[Path], bool, int], None]] = None,
        on_root_changed: Optional[Callable[[Path], None]] = None,
        on_column_width_changed: Optional[Callable[[int], None]] = None,
        on_preview_resized: Optional[Callable[[int, int], None]] = None,
        on_space_action: Optional[Callable[[], bool]] = None,
        max_visible_columns: int = MAX_VISIBLE_COLUMNS,
    ):
        self._palette = _current_palette()
        super().__init__(parent, bg=self._palette['BG_VOID'], highlightthickness=0, bd=0)

        # Callbacks
        self.list_dir_cb = list_dir_cb or default_list_dir
        self.on_preview_file = on_preview_file
        self.on_hide_preview = on_hide_preview
        self.on_pause_media = on_pause_media
        self.on_open_file = on_open_file
        self.on_context_menu = on_context_menu
        self.on_selection_changed = on_selection_changed
        self.on_root_changed = on_root_changed
        self.on_column_width_changed = on_column_width_changed
        self.on_preview_resized = on_preview_resized
        self.on_space_action = on_space_action

        # Settings & State
        self.sidebar_width = max(0, int(sidebar_width))
        self.default_column_width = max(STANDARD_COLUMN_WIDTH, int(default_column_width))
        self.preview_reserved = bool(preview_reserved)
        self.folder_peeking = bool(folder_peeking)
        self.reduced_motion = bool(reduced_motion)
        self.max_visible_columns = max(1, int(max_visible_columns))

        self.root_path: Optional[Path] = None
        self.columns: List[MillerColumn] = []
        self.focused_col: int = 0
        self.scroll_x: int = 0
        self.session_preview_min_width: int = PREVIEW_MIN_WIDTH

        self._preview_dismissed: bool = False
        self._last_previewed_file: Optional[Path] = None
        self._last_preview_size: Tuple[int, int] = (0, 0)
        self._last_container_size: Tuple[int, int] = (0, 0)
        self._was_narrow_hidden: bool = False
        self._snapshot: Optional[LayoutSnapshot] = None

        # Active folder peek state
        self._peek_active: bool = False
        self._peek_end_after: Optional[str] = None
        self._peek_saved_state: Optional[Dict[str, Any]] = None

        # Active animations
        self._closing_columns: List[Dict[str, Any]] = []
        self._col_width_anims: Dict[int, Dict[str, Any]] = {}
        self._open_anims: Dict[int, Dict[str, Any]] = {}
        self._scroll_anim: Optional[Dict[str, Any]] = None
        self._anim_after_id: Optional[str] = None

        # Drag state for dividers
        self._drag_mode: Optional[str] = None  # 'column' | 'preview'
        self._drag_col_idx: int = -1
        self._drag_start_x: int = 0
        self._drag_start_width: int = STANDARD_COLUMN_WIDTH

        # Divider widget pools
        self._col_dividers: List[Tuple[tk.Frame, tk.Frame]] = []  # (visual 1px line, 12px hit overlay)

        self._build_slots()
        self._bind_keyboard()
        self.bind('<Configure>', self._on_container_configure)

        if root_path is not None:
            self.set_root(Path(root_path))

    # ------------------------------------------------------------------
    # Three-Slot Construction
    # ------------------------------------------------------------------
    def _build_slots(self) -> None:
        pal = self._palette

        # Slot 1: Optional Sidebar
        self.sidebar_slot = tk.Frame(self, bg=pal['BG_PANEL'], highlightthickness=0, bd=0)

        # Slot 2: Columns Viewport (clips columns horizontally via place())
        self.viewport_frame = tk.Frame(self, bg=pal['BG_VOID'], highlightthickness=0, bd=0)

        # Slot 3: Right Pane / Preview Drawer
        self.right_pane_frame = tk.Frame(self, bg=pal['BG_PANEL'], highlightthickness=0, bd=0)

        # Inside Slot 3:
        # 1) preview_content_host: where Rasd's real PreviewPane is mounted
        self.preview_content_host = tk.Frame(self.right_pane_frame, bg=pal['BG_PANEL'], highlightthickness=0, bd=0)
        # Blank space inside preview chrome keeps selection intact (stop propagation)
        self.preview_content_host.bind('<Button-1>', lambda _e: 'break')
        self.preview_content_host.bind('<Configure>', self._on_preview_host_configure)

        # 2) reserved_empty_frame: shown when preview is dismissed or no file selected
        self.reserved_empty_frame = tk.Frame(self.right_pane_frame, bg=pal['BG_VOID'], highlightthickness=0, bd=0)
        self.reserved_empty_label = tk.Label(
            self.reserved_empty_frame,
            text='',
            bg=pal['BG_VOID'],
            fg=pal['FG_MUTED'],
            font=(_term_font(), 9),
        )
        self.reserved_empty_label.place(relx=0.5, rely=0.5, anchor='center')
        for w in (self.reserved_empty_frame, self.reserved_empty_label):
            w.bind('<Button-1>', self._on_reserved_empty_click)

        # 3) narrow_hint_frame: shown when available Right Pane width < 240px
        self.narrow_hint_frame = tk.Frame(self.right_pane_frame, bg=pal['BG_VOID'], highlightthickness=0, bd=0)
        self.narrow_hint_label = tk.Label(
            self.narrow_hint_frame,
            text=self.NARROW_HINT_TEXT,
            bg=pal['BG_VOID'],
            fg=pal['FG_MUTED'],
            font=(_term_font(), 9),
            wraplength=200,
            justify='center',
        )
        self.narrow_hint_label.place(relx=0.5, rely=0.5, anchor='center')

        # Column-Preview boundary split hit-zone widgets:
        # - 6px LEFT hit-zone -> resizes focused column (blends with BG_PANEL)
        self.preview_left_hit = tk.Frame(self, bg=pal['BG_PANEL'], cursor='sb_h_double_arrow')
        self._preview_left_tip = _HoverTooltip(self.preview_left_hit, 'Column width', lambda: self._palette)
        self.preview_left_hit.bind('<Enter>', lambda _e: self._highlight_boundary_left(True))
        self.preview_left_hit.bind('<Leave>', lambda _e: self._highlight_boundary_left(False))
        self.preview_left_hit.bind('<ButtonPress-1>', self._on_boundary_col_drag_start)
        self.preview_left_hit.bind('<B1-Motion>', self._on_drag_motion)
        self.preview_left_hit.bind('<ButtonRelease-1>', self._on_drag_end)
        self.preview_left_hit.bind('<Double-Button-1>', lambda _e: self.autofit_column(self.focused_col))

        # - 1px divider + 6px RIGHT grip inside preview -> resizes preview session min width
        self.preview_right_grip = tk.Frame(self, bg=pal['BG_PANEL'], cursor='sb_h_double_arrow')
        self._preview_right_tip = _HoverTooltip(
            self.preview_right_grip, 'Preview panel minimum width', lambda: self._palette
        )
        self.preview_right_grip.bind('<Enter>', lambda _e: self._highlight_boundary_right(True))
        self.preview_right_grip.bind('<Leave>', lambda _e: self._highlight_boundary_right(False))
        self.preview_right_grip.bind('<ButtonPress-1>', self._on_preview_grip_drag_start)
        self.preview_right_grip.bind('<B1-Motion>', self._on_drag_motion)
        self.preview_right_grip.bind('<ButtonRelease-1>', self._on_drag_end)

        # - 1px visual divider (sits cleanly on top at divider_x)
        self.preview_divider_line = tk.Frame(self, bg=pal['BORDER_DIM'], width=DIVIDER_WIDTH)

    def mount_preview_widget(self, widget: tk.Widget) -> None:
        """Mount an external PreviewPane widget inside `self.preview_content_host`."""
        widget.pack(in_=self.preview_content_host, fill='both', expand=True)

    # ------------------------------------------------------------------
    # Public Navigation & Settings API
    # ------------------------------------------------------------------
    def set_root(self, root_path: Path | str, select_path: Optional[Path | str] = None) -> None:
        """Jump to a new root directory immediately without exit animations."""
        self._cancel_all_animations()
        self._end_folder_peek(restore=False)
        for col in self.columns:
            try:
                col.destroy()
            except tk.TclError:
                pass
        self.columns.clear()
        self._clear_dividers()

        self.root_path = Path(root_path)
        self.focused_col = 0
        self.scroll_x = 0

        col = self._create_column(0, self.root_path, width=self.default_column_width)
        self.columns.append(col)
        entries = self._safe_list_dir(self.root_path)
        col.load_entries(entries)

        if select_path is not None:
            self._select_path_in_col(0, Path(select_path), animate=False)
        else:
            self._update_focused_flags()
            self._recompute_layout(auto_scroll=True)
            self._sync_right_pane_content()

        if self.on_root_changed is not None:
            self.on_root_changed(self.root_path)

    def navigate_to(self, target_path: Path | str) -> None:
        """Open the column chain from `root_path` down to `target_path`."""
        target = Path(target_path)
        if self.root_path is None:
            self.set_root(target if target.is_dir() else target.parent)
            if target.is_file():
                self._select_path_in_col(0, target, animate=False)
            return

        try:
            rel = target.resolve().relative_to(self.root_path.resolve())
        except Exception:
            self.set_root(target if target.is_dir() else target.parent)
            if target.is_file():
                self._select_path_in_col(0, target, animate=False)
            return

        parts = rel.parts
        if not parts:
            self.set_root(self.root_path)
            return

        self.set_root(self.root_path)
        cur = self.root_path
        for i, part in enumerate(parts):
            cur = cur / part
            is_last = (i == len(parts) - 1)
            self._select_path_in_col(i, cur, animate=False)
            if not is_last and cur.is_dir():
                self.focused_col = min(i + 1, len(self.columns) - 1)
        self._update_focused_flags()
        self._recompute_layout(auto_scroll=True)
        self._sync_right_pane_content()

    def get_current_dir(self) -> Optional[Path]:
        if 0 <= self.focused_col < len(self.columns):
            return self.columns[self.focused_col].dir_path
        return self.root_path

    def get_selected_path(self) -> Optional[Path]:
        if 0 <= self.focused_col < len(self.columns):
            return self.columns[self.focused_col].selected_path
        return None

    def get_selected_paths(self) -> List[Path]:
        if 0 <= self.focused_col < len(self.columns):
            return self.columns[self.focused_col].get_selected_paths()
        return []

    def get_selected_entry(self) -> Optional[MillerEntry]:
        if 0 <= self.focused_col < len(self.columns):
            return self.columns[self.focused_col].get_selected_entry()
        return None

    def get_column_paths(self) -> List[Path]:
        return [c.dir_path for c in self.columns]

    def get_focused_column_index(self) -> int:
        return self.focused_col

    def get_layout_snapshot(self) -> LayoutSnapshot:
        if self._snapshot is None:
            self._recompute_layout(auto_scroll=False)
        assert self._snapshot is not None
        return self._snapshot

    def get_column_screen_x(self, col_idx: int) -> int:
        snap = self.get_layout_snapshot()
        if 0 <= col_idx < len(snap.columns):
            return snap.columns[col_idx].screen_x
        return 0

    def get_visible_column_indices(self) -> List[int]:
        """Return indices of columns currently visible in the viewport (visible_width > 0)."""
        snap = self.get_layout_snapshot()
        return [c.index for c in snap.columns if c.visible_width > 0]

    def get_right_pane_rect(self) -> Tuple[int, int]:
        """Return (screen_x, width) of the Right Pane (or lent trailing child column)."""
        snap = self.get_layout_snapshot()
        if snap.right_pane_lent_to_child:
            child_idx = self.focused_col + 1
            if 0 <= child_idx < len(snap.columns):
                c = snap.columns[child_idx]
                return (c.screen_x, c.width)
        return (snap.right_pane_x, snap.right_pane_width)

    def set_preview_reserved(self, reserved: bool) -> None:
        self.preview_reserved = bool(reserved)
        self._recompute_layout(auto_scroll=False)
        self._sync_right_pane_content()

    def set_folder_peeking(self, enabled: bool) -> None:
        self.folder_peeking = bool(enabled)
        if not self.folder_peeking:
            for col in self.columns:
                col._cancel_peek_timer()
            self._end_folder_peek(restore=True)

    def set_reduced_motion(self, enabled: bool) -> None:
        self.reduced_motion = bool(enabled)
        if self.reduced_motion:
            self.flush_animations()

    def set_default_column_width(self, width: int, animate: bool = False) -> None:
        w = clamp_column_width(
            width,
            self._container_width(),
            self.sidebar_width,
            self.session_preview_min_width,
        )
        self.default_column_width = w
        if animate and not self.reduced_motion:
            self._animate_column_widths({i: w for i in range(len(self.columns))})
        else:
            self._col_width_anims.clear()
            for c in self.columns:
                c.current_width = w
            self._recompute_layout(auto_scroll=True)
            self._sync_right_pane_content()

    def set_sidebar_width(self, width: int) -> None:
        self.sidebar_width = max(0, int(width))
        self._recompute_layout(auto_scroll=False)

    def apply_settings(
        self,
        *,
        preview_reserved: Optional[bool] = None,
        folder_peeking: Optional[bool] = None,
        reduced_motion: Optional[bool] = None,
        column_width: Optional[int] = None,
    ) -> None:
        """Apply persisted Miller settings live (compatible with App.apply_miller_settings)."""
        if preview_reserved is not None:
            self.set_preview_reserved(preview_reserved)
        if folder_peeking is not None:
            self.set_folder_peeking(folder_peeking)
        if reduced_motion is not None:
            self.set_reduced_motion(reduced_motion)
        if column_width is not None:
            self.set_default_column_width(column_width, animate=False)

    def toggle_preview(self) -> None:
        if self._preview_dismissed:
            self.show_preview()
        else:
            self.dismiss_preview()

    def dismiss_preview(self) -> None:
        self._preview_dismissed = True
        self._recompute_layout(auto_scroll=False)
        self._sync_right_pane_content()

    def show_preview(self) -> None:
        self._preview_dismissed = False
        self._recompute_layout(auto_scroll=False)
        self._sync_right_pane_content()

    @property
    def is_preview_dismissed(self) -> bool:
        return self._preview_dismissed

    def refresh_column(self, column_idx: Optional[int] = None) -> None:
        idx = self.focused_col if column_idx is None else int(column_idx)
        if not (0 <= idx < len(self.columns)):
            return
        col = self.columns[idx]
        prev = col.selected_path
        col.load_entries(self._safe_list_dir(col.dir_path), preserve_selection=prev)

    def handle_entry_deleted(self, column_idx: int, deleted_path: Path | str) -> None:
        """Refresh column after deletion and automatically mirror whatever takes its place."""
        if not (0 <= column_idx < len(self.columns)):
            return
        col = self.columns[column_idx]
        old_idx = col.selected_index
        deleted_norm = str(deleted_path).lower()

        # Reload entries
        new_entries = self._safe_list_dir(col.dir_path)
        col.load_entries(new_entries, preserve_selection=None)
        visible = col.get_visible_entries()

        # If we deleted an item in an earlier column whose child was open, trim deeper columns first
        if column_idx < len(self.columns) - 1:
            if str(self.columns[column_idx + 1].dir_path).lower() == deleted_norm:
                self._close_columns_after(column_idx, animate=False)

        self.focused_col = min(self.focused_col, column_idx)
        if not visible:
            col.set_selection_index(None)
            self._close_columns_after(column_idx, animate=not self.reduced_motion)
            self._update_focused_flags()
            self._recompute_layout(auto_scroll=False)
            self._sync_right_pane_content()
            self._emit_selection_changed()
            return

        new_idx = 0 if old_idx is None else min(old_idx, len(visible) - 1)
        self._select_row(column_idx, new_idx, from_user=False, auto_scroll=False)

    def focus_column(self, col_idx: int, auto_scroll: bool = False) -> None:
        if not (0 <= col_idx < len(self.columns)):
            return
        self.focused_col = col_idx
        self._update_focused_flags()
        self._recompute_layout(auto_scroll=auto_scroll)
        self._sync_right_pane_content()
        self._emit_selection_changed()

    def reveal_column(self, col_idx: int) -> None:
        """Scroll horizontally to fully reveal a clipped column."""
        if not (0 <= col_idx < len(self.columns)):
            return
        snap = self.get_layout_snapshot()
        widths = [c.current_width for c in self.columns]
        target_scroll = compute_scroll_to_reveal_column(
            current_scroll_x=self.scroll_x,
            browser_width=snap.browser_width,
            column_widths=widths,
            target_col=col_idx,
            reserved_right_width=snap.reserved_right_width,
        )
        self._set_scroll_x(target_scroll, animate=not self.reduced_motion)

    def autofit_column(self, col_idx: int) -> None:
        """Smoothly ease ONLY `col_idx` to fit its widest entry name (clamped [300, max_width])."""
        if not (0 <= col_idx < len(self.columns)):
            return
        measured = self.columns[col_idx].measure_autofit_width()
        target_w = clamp_column_width(
            measured,
            self._container_width(),
            self.sidebar_width,
            self.session_preview_min_width,
        )
        if self.reduced_motion:
            self.columns[col_idx].current_width = target_w
            self._recompute_layout(auto_scroll=False)
        else:
            self._animate_column_widths({col_idx: target_w})

    def apply_theme(self, palette: Optional[Dict[str, str]] = None) -> None:
        self._palette = dict(palette) if palette else _current_palette()
        pal = self._palette
        try:
            self.configure(bg=pal['BG_VOID'])
            self.sidebar_slot.configure(bg=pal['BG_PANEL'])
            self.viewport_frame.configure(bg=pal['BG_VOID'])
            self.right_pane_frame.configure(bg=pal['BG_PANEL'])
            self.preview_content_host.configure(bg=pal['BG_PANEL'])
            self.reserved_empty_frame.configure(bg=pal['BG_VOID'])
            self.reserved_empty_label.configure(bg=pal['BG_VOID'], fg=pal['FG_MUTED'])
            self.narrow_hint_frame.configure(bg=pal['BG_VOID'])
            self.narrow_hint_label.configure(bg=pal['BG_VOID'], fg=pal['FG_MUTED'])
            self.preview_divider_line.configure(bg=pal['BORDER_DIM'])
            self.preview_left_hit.configure(bg=pal['BG_PANEL'])
            self.preview_right_grip.configure(bg=pal['BG_PANEL'])
            for line_w, hit_w in self._col_dividers:
                line_w.configure(bg=pal['BORDER_DIM'])
                hit_w.configure(bg=pal['BG_PANEL'])
        except tk.TclError:
            pass
        for col in self.columns:
            col.apply_theme()

    def flush_animations(self) -> None:
        """Immediately finish any running animations (deterministic final state)."""
        if self._anim_after_id is not None:
            try:
                self.after_cancel(self._anim_after_id)
            except tk.TclError:
                pass
            self._anim_after_id = None

        for idx, anim in list(self._col_width_anims.items()):
            if 0 <= idx < len(self.columns):
                self.columns[idx].current_width = int(anim['target'])
        self._col_width_anims.clear()

        if self._scroll_anim is not None:
            self.scroll_x = int(self._scroll_anim['target'])
            self._scroll_anim = None

        for idx in list(self._open_anims.keys()):
            if 0 <= idx < len(self.columns):
                self.columns[idx].refresh_row_styles(fade_ratio=1.0)
        self._open_anims.clear()

        for item in self._closing_columns:
            try:
                item['widget'].destroy()
            except tk.TclError:
                pass
        self._closing_columns.clear()

        self._recompute_layout(auto_scroll=False)

    # ------------------------------------------------------------------
    # Internal Column & Selection Mechanics
    # ------------------------------------------------------------------
    def _safe_list_dir(self, path: Path) -> List[MillerEntry]:
        try:
            raw = self.list_dir_cb(path)
            return [_normalize_entry(x) for x in (raw or [])]
        except Exception:
            return []

    def _create_column(self, col_idx: int, dir_path: Path, width: int) -> MillerColumn:
        return MillerColumn(self.viewport_frame, self, col_idx, dir_path, width=width)

    def _select_path_in_col(self, col_idx: int, target_path: Path, animate: bool = False) -> None:
        if not (0 <= col_idx < len(self.columns)):
            return
        col = self.columns[col_idx]
        target_norm = str(target_path).lower()
        for idx, entry in enumerate(col.get_visible_entries()):
            if str(entry.path).lower() == target_norm:
                self._select_row(col_idx, idx, from_user=False, auto_scroll=False, animate=animate)
                return

    def _cleanup_closing_columns(self) -> None:
        """Immediately destroy any lingering closing-column animations so they never flash/overlap."""
        if not self._closing_columns:
            return
        for item in self._closing_columns:
            try:
                item['widget'].destroy()
            except tk.TclError:
                pass
        self._closing_columns.clear()

    def _select_row(
        self,
        col_idx: int,
        row_idx: int,
        *,
        from_user: bool = True,
        auto_scroll: bool = False,
        animate: Optional[bool] = None,
    ) -> None:
        if not (0 <= col_idx < len(self.columns)):
            return
        self._end_folder_peek(restore=False)
        self._cleanup_closing_columns()
        use_anim = (not self.reduced_motion) if animate is None else bool(animate and not self.reduced_motion)

        col = self.columns[col_idx]
        self.focused_col = col_idx
        entry = col.set_selection_index(row_idx)
        if entry is None:
            self._close_columns_after(col_idx, animate=use_anim)
            self._update_focused_flags()
            self._recompute_layout(auto_scroll=auto_scroll)
            self._sync_right_pane_content()
            self._emit_selection_changed()
            return

        if entry.is_dir:
            # Focused Folder -> Child Column handoff (zero-jitter)
            self._open_or_swap_child_column(col_idx, entry.path, animate=use_anim)
        else:
            # Focused File -> immediately close all deeper trailing columns first, then preview
            self._close_columns_after(col_idx, animate=False)

        self._update_focused_flags()
        self._recompute_layout(auto_scroll=auto_scroll)
        self._sync_right_pane_content()
        self._emit_selection_changed()

    def _open_or_swap_child_column(self, parent_idx: int, folder_path: Path, animate: bool = True) -> None:
        self._cleanup_closing_columns()
        child_idx = parent_idx + 1
        entries = self._safe_list_dir(folder_path)

        if child_idx < len(self.columns):
            # Sibling Folder Swap IN PLACE!
            existing = self.columns[child_idx]
            if str(existing.dir_path).lower() == str(folder_path).lower() and not existing.is_peek:
                # Same folder already open; keep deeper columns intact if any
                return
            # Close any deeper columns from the old branch (idx > child_idx)
            self._close_columns_after(child_idx, animate=animate)
            # Swap child column IN PLACE (reuses pooled row widgets -> zero flash)
            existing.set_directory(folder_path, entries, is_peek=False)
        else:
            # Open brand new trailing child column
            new_col = self._create_column(child_idx, folder_path, width=self.default_column_width)
            new_col.load_entries(entries)
            self.columns.append(new_col)

    def _close_columns_after(self, keep_through_idx: int, animate: bool = True) -> None:
        if keep_through_idx >= len(self.columns) - 1:
            return
        self._cleanup_closing_columns()
        to_close = self.columns[keep_through_idx + 1:]
        self.columns = self.columns[:keep_through_idx + 1]

        snap = self._snapshot
        vp_left = snap.viewport_x if snap is not None else 0
        vp_right = (snap.viewport_x + snap.viewport_width) if snap is not None else 0
        for offset, col in enumerate(to_close):
            col.is_closing = True
            col._cancel_peek_timer()
            if animate and not self.reduced_motion and snap is not None:
                orig_idx = keep_through_idx + 1 + offset
                if orig_idx < len(snap.columns):
                    start_x = snap.columns[orig_idx].screen_x
                    is_visible = (start_x < vp_right) and (start_x + col.current_width > vp_left)
                else:
                    start_x = vp_right
                    is_visible = False
                if is_visible:
                    self._closing_columns.append({
                        'widget': col,
                        'start_x': start_x,
                        'start_width': col.current_width,
                        'start_time': time.monotonic(),
                        'duration': COLUMN_ANIM_MS / 1000.0,
                    })
                    self._ensure_anim_loop()
                    continue
            try:
                col.destroy()
            except tk.TclError:
                pass

    def _update_focused_flags(self, force: bool = False) -> None:
        for i, col in enumerate(self.columns):
            col.col_index = i
            new_focused = (i == self.focused_col)
            if force or col.is_focused_col != new_focused:
                col.is_focused_col = new_focused
                col.refresh_row_styles()

    def _emit_selection_changed(self) -> None:
        if self.on_selection_changed is not None:
            entry = self.get_selected_entry()
            self.on_selection_changed(
                entry.path if entry else None,
                bool(entry.is_dir) if entry else False,
                self.focused_col,
            )

    # ------------------------------------------------------------------
    # Mouse Handlers from Columns
    # ------------------------------------------------------------------
    def _on_column_row_click(self, col_idx: int, row_idx: int, event=None) -> None:
        self.focus_set()
        if not (0 <= col_idx < len(self.columns)):
            return
        col = self.columns[col_idx]
        entries = col.get_visible_entries()
        if not (0 <= row_idx < len(entries)):
            return
        state = getattr(event, 'state', 0) if event is not None else 0
        ctrl = bool(state & 0x4)
        shift = bool(state & 0x1)
        if (ctrl or shift) and col_idx == self.focused_col:
            col.set_selection_index(row_idx, ctrl=ctrl, shift=shift)
            self._emit_selection_changed()
            return
        # Clicking a folder in a column focuses & opens child column (scroll minimally only if col_idx != focused_col)
        changed_col = (col_idx != self.focused_col)
        self._select_row(col_idx, row_idx, from_user=True, auto_scroll=changed_col)

    def _on_column_row_double_click(self, col_idx: int, row_idx: int) -> None:
        if not (0 <= col_idx < len(self.columns)):
            return
        entries = self.columns[col_idx].get_visible_entries()
        if not (0 <= row_idx < len(entries)):
            return
        entry = entries[row_idx]
        if entry.is_dir:
            self._select_row(col_idx, row_idx, from_user=True, auto_scroll=False)
            self._descend_into_folder()
        else:
            if self.on_open_file is not None:
                self.on_open_file(entry.path)

    def _on_column_row_right_click(self, col_idx: int, row_idx: int, event) -> None:
        self.focus_set()
        if not (0 <= col_idx < len(self.columns)):
            return
        entries = self.columns[col_idx].get_visible_entries()
        if not (0 <= row_idx < len(entries)):
            return
        entry = entries[row_idx]
        self._select_row(col_idx, row_idx, from_user=True, auto_scroll=False)
        if self.on_context_menu is not None:
            self.on_context_menu(event, entry.path, entry.is_dir, col_idx)

    def _on_column_blank_click(self, col_idx: int) -> None:
        """Clicking blank file-list area clears selection & dismisses/hides preview."""
        self.focus_set()
        if not (0 <= col_idx < len(self.columns)):
            return
        self.focused_col = col_idx
        self.columns[col_idx].set_selection_index(None)
        self._close_columns_after(col_idx, animate=not self.reduced_motion)
        self._update_focused_flags()
        self._recompute_layout(auto_scroll=False)
        self._sync_right_pane_content()
        self._emit_selection_changed()

    def _on_column_blank_right_click(self, col_idx: int, event) -> None:
        self.focus_set()
        if not (0 <= col_idx < len(self.columns)):
            return
        self.focused_col = col_idx
        self._update_focused_flags()
        if self.on_context_menu is not None:
            self.on_context_menu(event, self.columns[col_idx].dir_path, True, col_idx)

    def _on_reserved_empty_click(self, _event=None) -> None:
        """Clicking empty space in unpopulated reserved slot clears selection & dismisses preview."""
        self.focus_set()
        if 0 <= self.focused_col < len(self.columns):
            self.columns[self.focused_col].set_selection_index(None)
            self._close_columns_after(self.focused_col, animate=not self.reduced_motion)
        self._update_focused_flags()
        self._recompute_layout(auto_scroll=False)
        self._sync_right_pane_content()
        self._emit_selection_changed()

    # ------------------------------------------------------------------
    # Optional Hover Folder Peeking
    # ------------------------------------------------------------------
    def _cancel_peek_end_timer(self) -> None:
        if self._peek_end_after is not None:
            try:
                self.after_cancel(self._peek_end_after)
            except tk.TclError:
                pass
            self._peek_end_after = None

    def _start_folder_peek(self, col_idx: int, folder_path: Path) -> None:
        if not self.folder_peeking or col_idx != self.focused_col:
            return
        self._cancel_peek_end_timer()
        self._cleanup_closing_columns()

        if not self._peek_active:
            self._peek_saved_state = {
                'trailing_paths': [c.dir_path for c in self.columns[col_idx + 1:]],
                'trailing_sels': [c.selected_path for c in self.columns[col_idx + 1:]],
            }
            self._peek_active = True

        child_idx = col_idx + 1
        entries = self._safe_list_dir(folder_path)
        if child_idx < len(self.columns):
            self._close_columns_after(child_idx, animate=False)
            self.columns[child_idx].set_directory(folder_path, entries, is_peek=True)
        else:
            col = self._create_column(child_idx, folder_path, width=self.default_column_width)
            col.load_entries(entries, is_peek=True)
            self.columns.append(col)

        self._recompute_layout(auto_scroll=False, force_folder_lend=True)
        self._sync_right_pane_content(force_folder_lend=True)

    def _schedule_end_folder_peek(self) -> None:
        if not self._peek_active:
            return
        self._cancel_peek_end_timer()
        try:
            self._peek_end_after = self.after(180, lambda: self._end_folder_peek(restore=True))
        except tk.TclError:
            pass

    def _end_folder_peek(self, restore: bool = True) -> None:
        self._cancel_peek_end_timer()
        if not self._peek_active:
            return
        self._peek_active = False
        saved = self._peek_saved_state
        self._peek_saved_state = None
        if not restore or saved is None:
            return

        # Restore previous trailing columns cleanly (reuse existing child column in-place when possible)
        self._cleanup_closing_columns()
        trailing_paths = saved['trailing_paths']
        trailing_sels = saved['trailing_sels']
        if not trailing_paths:
            self._close_columns_after(self.focused_col, animate=False)
        else:
            for offset, p in enumerate(trailing_paths):
                idx = self.focused_col + 1 + offset
                entries = self._safe_list_dir(p)
                if idx < len(self.columns):
                    self.columns[idx].set_directory(p, entries, preserve_selection=trailing_sels[offset], is_peek=False)
                else:
                    col = self._create_column(idx, p, width=self.default_column_width)
                    col.load_entries(entries, preserve_selection=trailing_sels[offset])
                    self.columns.append(col)
            self._close_columns_after(self.focused_col + len(trailing_paths), animate=False)
        self._update_focused_flags()
        self._recompute_layout(auto_scroll=False)
        self._sync_right_pane_content()

    # ------------------------------------------------------------------
    # Keyboard Navigation
    # ------------------------------------------------------------------
    def _bind_keyboard(self) -> None:
        self.bind('<Up>', lambda _e: self._handle_key('up'))
        self.bind('<Down>', lambda _e: self._handle_key('down'))
        self.bind('<Left>', lambda _e: self._handle_key('left'))
        self.bind('<Right>', lambda _e: self._handle_key('right'))
        self.bind('<Return>', lambda _e: self._handle_key('enter'))
        self.bind('<space>', lambda _e: self._handle_key('space'))
        self.bind('<Escape>', lambda _e: self._handle_key('escape'))
        self.bind('<Key>', self._on_char_key)

    def _is_typing_in_entry(self) -> bool:
        try:
            w = self.focus_get()
            return isinstance(w, (tk.Entry, tk.Text))
        except tk.TclError:
            return False

    def _on_char_key(self, event) -> Optional[str]:
        if self._is_typing_in_entry():
            return None
        ch = (event.char or '').lower()
        if ch == 'k':
            return self._handle_key('up')
        if ch == 'j':
            return self._handle_key('down')
        if ch == 'h':
            return self._handle_key('left')
        if ch == 'l':
            return self._handle_key('right')
        if ch == 'i':
            return self._handle_key('space')
        if ch == '/':
            if 0 <= self.focused_col < len(self.columns):
                self.columns[self.focused_col].open_filter_bar()
                return 'break'
        return None

    def handle_key_action(self, action: str) -> str:
        """Public entry point for keyboard actions ('up', 'down', 'left', 'right', 'enter', 'space', 'escape')."""
        return self._handle_key(action)

    def _handle_key(self, action: str) -> str:
        if not self.columns:
            return 'break'

        if action == 'up':
            self._move_selection(-1)
        elif action == 'down':
            self._move_selection(1)
        elif action == 'right':
            entry = self.get_selected_entry()
            if entry is not None and entry.is_dir:
                self._descend_into_folder()
            elif entry is not None and (not entry.is_dir) and self._preview_dismissed:
                self.show_preview()
        elif action == 'enter':
            entry = self.get_selected_entry()
            if entry is not None and entry.is_dir:
                self._descend_into_folder()
            elif entry is not None and not entry.is_dir:
                if self.on_open_file is not None:
                    self.on_open_file(entry.path)
        elif action == 'left':
            self._ascend_to_parent()
        elif action == 'space':
            if self.on_space_action is not None:
                try:
                    if self.on_space_action():
                        return 'break'
                except Exception:
                    pass
            self.toggle_preview()
        elif action == 'escape':
            col = self.columns[self.focused_col]
            if col.filter_open:
                col.close_filter_bar()
            elif not self._preview_dismissed:
                self.dismiss_preview()
        return 'break'

    def _move_selection(self, delta: int) -> None:
        """Move Up/Down inside focused column. NEVER scrolls horizontally."""
        if not (0 <= self.focused_col < len(self.columns)):
            return
        col = self.columns[self.focused_col]
        entries = col.get_visible_entries()
        if not entries:
            return
        if col.selected_index is None:
            new_idx = 0 if delta >= 0 else len(entries) - 1
        else:
            new_idx = max(0, min(len(entries) - 1, col.selected_index + delta))
        # CRITICAL: auto_scroll=False -> NEVER scrolls horizontally on Up/Down!
        self._select_row(self.focused_col, new_idx, from_user=True, auto_scroll=False)

    def _descend_into_folder(self) -> None:
        """Descend into the currently selected folder's child column with minimal horizontal scroll."""
        entry = self.get_selected_entry()
        if entry is None or not entry.is_dir:
            return
        child_idx = self.focused_col + 1
        if child_idx >= len(self.columns):
            self._open_or_swap_child_column(self.focused_col, entry.path, animate=not self.reduced_motion)

        self.focused_col = child_idx
        child_col = self.columns[child_idx]
        child_entries = child_col.get_visible_entries()
        if child_entries:
            idx = child_col.selected_index if child_col.selected_index is not None else 0
            self._select_row(child_idx, idx, from_user=True, auto_scroll=True)
        else:
            self._update_focused_flags()
            self._recompute_layout(auto_scroll=True)
            self._sync_right_pane_content()
            self._emit_selection_changed()

    def _ascend_to_parent(self) -> None:
        """Ascend to parent column KEEPING deeper trailing columns open."""
        if self.focused_col <= 0:
            return
        self.focused_col -= 1
        self._update_focused_flags()
        self._recompute_layout(auto_scroll=True)
        self._sync_right_pane_content()
        self._emit_selection_changed()

    # ------------------------------------------------------------------
    # Layout Computation & Placement
    # ------------------------------------------------------------------
    def _container_width(self) -> int:
        try:
            w = self.winfo_width()
            if w > 1:
                return w
        except tk.TclError:
            pass
        try:
            rw = self.winfo_reqwidth()
            if rw > 1:
                return rw
        except tk.TclError:
            pass
        return 1200

    def _focused_is_folder(self, force_folder_lend: bool = False) -> bool:
        if force_folder_lend or self._peek_active:
            return True
        entry = self.get_selected_entry()
        return bool(entry is not None and entry.is_dir)

    def _has_selected_file(self) -> bool:
        entry = self.get_selected_entry()
        return bool(entry is not None and not entry.is_dir)

    def _recompute_layout(self, auto_scroll: bool = False, force_folder_lend: bool = False) -> LayoutSnapshot:
        container_w = self._container_width()
        widths = [c.current_width for c in self.columns]
        is_folder = self._focused_is_folder(force_folder_lend=force_folder_lend)
        has_file = self._has_selected_file()

        # When auto_scroll is True and animations are enabled, compute target scroll and ease smoothly
        if auto_scroll and not self.reduced_motion and self.columns:
            probe = compute_layout(
                container_width=container_w,
                sidebar_width=self.sidebar_width,
                column_widths=widths,
                focused_col=self.focused_col,
                scroll_x=self.scroll_x,
                focused_is_folder=is_folder,
                has_selected_file=has_file,
                preview_reserved=self.preview_reserved,
                preview_dismissed=self._preview_dismissed,
                session_preview_min_width=self.session_preview_min_width,
                auto_scroll=True,
                max_visible_columns=self.max_visible_columns,
            )
            if probe.scroll_x != self.scroll_x:
                self._set_scroll_x(probe.scroll_x, animate=True)
                snap = compute_layout(
                    container_width=container_w,
                    sidebar_width=self.sidebar_width,
                    column_widths=widths,
                    focused_col=self.focused_col,
                    scroll_x=self.scroll_x,
                    focused_is_folder=is_folder,
                    has_selected_file=has_file,
                    preview_reserved=self.preview_reserved,
                    preview_dismissed=self._preview_dismissed,
                    session_preview_min_width=self.session_preview_min_width,
                    auto_scroll=False,
                    max_visible_columns=self.max_visible_columns,
                )
            else:
                snap = probe
        else:
            snap = compute_layout(
                container_width=container_w,
                sidebar_width=self.sidebar_width,
                column_widths=widths,
                focused_col=self.focused_col,
                scroll_x=self.scroll_x,
                focused_is_folder=is_folder,
                has_selected_file=has_file,
                preview_reserved=self.preview_reserved,
                preview_dismissed=self._preview_dismissed,
                session_preview_min_width=self.session_preview_min_width,
                auto_scroll=auto_scroll,
                max_visible_columns=self.max_visible_columns,
            )
            self.scroll_x = snap.scroll_x

        self._snapshot = snap
        self._apply_layout_snapshot(snap)
        return snap

    @staticmethod
    def _place_if_changed(widget: tk.Widget, **kw: Any) -> bool:
        prev = getattr(widget, '_last_place_kw', None)
        if prev == kw:
            return False
        widget._last_place_kw = dict(kw)
        widget.place(**kw)
        return True

    @staticmethod
    def _forget_if_placed(widget: tk.Widget) -> None:
        if getattr(widget, '_last_place_kw', None) is None:
            return
        widget._last_place_kw = None
        widget.place_forget()

    def _apply_layout_snapshot(self, snap: LayoutSnapshot) -> None:
        # Slot 1: Sidebar
        if snap.sidebar_width > 0:
            self._place_if_changed(self.sidebar_slot, x=0, y=0, width=snap.sidebar_width, relheight=1.0)
        else:
            self._forget_if_placed(self.sidebar_slot)

        # Slot 2: Columns Viewport
        self._place_if_changed(self.viewport_frame, x=snap.viewport_x, y=0, width=max(0, snap.viewport_width), relheight=1.0)

        # Place columns inside Slot 2 (coordinates relative to viewport_frame)
        self._sync_col_dividers(len(self.columns))
        for idx, col_rect in enumerate(snap.columns):
            if idx >= len(self.columns):
                break
            col = self.columns[idx]
            rel_x = col_rect.screen_x - snap.viewport_x

            # Apply any open slide-in offset
            anim = self._open_anims.get(idx)
            if anim is not None:
                rel_x += int(anim.get('offset_x', 0))

            self._place_if_changed(col, x=rel_x, y=0, width=col_rect.width, relheight=1.0)
            col.set_clipped_left(col_rect.clipped_left)

            # Divider between col idx and col idx+1 (for visible columns except the last)
            if idx < len(self._col_dividers):
                line_w, hit_w = self._col_dividers[idx]
                div_x = rel_x + col_rect.width
                if (
                    idx < len(self.columns) - 1
                    and col_rect.visible_width > 0
                    and 0 <= div_x <= snap.viewport_width
                ):
                    if self._place_if_changed(hit_w, x=div_x - HIT_ZONE_HALF, y=0, width=HIT_ZONE_HALF * 2 + DIVIDER_WIDTH, relheight=1.0):
                        hit_w.lift()
                else:
                    self._forget_if_placed(hit_w)

        # Place closing columns (shrinking width -> 0)
        for item in self._closing_columns:
            w_cur = max(0, int(item.get('cur_width', item['start_width'])))
            rel_x = int(item['start_x']) - snap.viewport_x
            if w_cur > 0:
                self._place_if_changed(item['widget'], x=rel_x, y=0, width=w_cur, relheight=1.0)
            else:
                self._forget_if_placed(item['widget'])

        # Slot 3: Right Pane / Preview Drawer
        if snap.right_pane_width > 0:
            self._place_if_changed(self.right_pane_frame, x=snap.right_pane_x, y=0, width=snap.right_pane_width, relheight=1.0)

            # Split hit-zone: 6px LEFT of divider -> resizes focused column
            if self._place_if_changed(self.preview_left_hit, x=snap.divider_x - HIT_ZONE_HALF, y=0, width=HIT_ZONE_HALF, relheight=1.0):
                self.preview_left_hit.lift()

            # Split hit-zone: 1px divider + 6px RIGHT grip inside preview -> resizes preview min width
            # Disabled when preview is hidden (dismissed or narrow-hidden)
            if snap.preview_content_visible:
                if self._place_if_changed(
                    self.preview_right_grip,
                    x=snap.divider_x,
                    y=0,
                    width=DIVIDER_WIDTH + HIT_ZONE_HALF,
                    relheight=1.0,
                ):
                    self.preview_right_grip.lift()
            else:
                self._forget_if_placed(self.preview_right_grip)

            if self._place_if_changed(self.preview_divider_line, x=snap.divider_x, y=0, width=DIVIDER_WIDTH, relheight=1.0):
                self.preview_divider_line.lift()

            if snap.preview_content_visible:
                host_h = self._container_height()
                if host_h > 1:
                    self._notify_preview_resized(snap.right_pane_width, host_h)
            else:
                self._last_preview_size = (0, 0)
        else:
            self._forget_if_placed(self.right_pane_frame)
            self._forget_if_placed(self.preview_divider_line)
            self._forget_if_placed(self.preview_left_hit)
            self._forget_if_placed(self.preview_right_grip)
            self._last_preview_size = (0, 0)

    def _container_height(self) -> int:
        try:
            h = self.winfo_height()
            if h > 1:
                return h
        except tk.TclError:
            pass
        try:
            rh = self.winfo_reqheight()
            if rh > 1:
                return rh
        except tk.TclError:
            pass
        return 0

    def _on_preview_host_configure(self, event=None) -> None:
        if event is not None:
            w, h = int(event.width), int(event.height)
        else:
            try:
                w = int(self.preview_content_host.winfo_width())
                h = int(self.preview_content_host.winfo_height())
            except tk.TclError:
                return
        self._notify_preview_resized(w, h)

    def _notify_preview_resized(self, width: int, height: int) -> None:
        if width <= 1 or height <= 1:
            return
        snap = self._snapshot
        if snap is None or not snap.preview_content_visible:
            return
        size = (int(width), int(height))
        if size == self._last_preview_size:
            return
        self._last_preview_size = size
        if self.on_preview_resized is not None:
            try:
                self.on_preview_resized(size[0], size[1])
            except Exception:
                pass

    def _sync_right_pane_content(self, force_folder_lend: bool = False) -> None:
        snap = self._snapshot
        if snap is None:
            return

        # Narrow-window pause media transition
        if snap.narrow_preview_hidden and not self._was_narrow_hidden:
            self._was_narrow_hidden = True
            if self.on_pause_media is not None:
                self.on_pause_media()
            if self.on_hide_preview is not None:
                self.on_hide_preview()
        elif (not snap.narrow_preview_hidden) and self._was_narrow_hidden:
            self._was_narrow_hidden = False

        # Case 1: Right Pane lent to child column -> hide preview cleanly (no placeholder)
        if snap.right_pane_lent_to_child or force_folder_lend:
            self._forget_if_placed(self.preview_content_host)
            self._forget_if_placed(self.reserved_empty_frame)
            self._forget_if_placed(self.narrow_hint_frame)
            if self._last_previewed_file is not None:
                self._last_previewed_file = None
                if self.on_hide_preview is not None:
                    self.on_hide_preview()
            return

        # Case 2: Narrow window (< 240px) -> show hint, pause media, hide preview content
        if snap.narrow_preview_hidden:
            self._forget_if_placed(self.preview_content_host)
            self._forget_if_placed(self.reserved_empty_frame)
            if snap.right_pane_width > 0:
                self.narrow_hint_label.configure(wraplength=max(60, snap.right_pane_width - 20))
                self._place_if_changed(self.narrow_hint_frame, x=0, y=0, relwidth=1.0, relheight=1.0)
            else:
                self._forget_if_placed(self.narrow_hint_frame)
            self._last_previewed_file = None
            return

        # Case 3: Active file preview
        entry = self.get_selected_entry()
        if snap.preview_content_visible and entry is not None and not entry.is_dir:
            self._forget_if_placed(self.reserved_empty_frame)
            self._forget_if_placed(self.narrow_hint_frame)
            self._place_if_changed(self.preview_content_host, x=0, y=0, relwidth=1.0, relheight=1.0)
            if self._last_previewed_file != entry.path:
                self._last_previewed_file = entry.path
                if self.on_preview_file is not None:
                    self.on_preview_file(entry.path)
            return

        # Case 4: Dismissed preview or no file selected -> reserved empty slot
        self._forget_if_placed(self.preview_content_host)
        self._forget_if_placed(self.narrow_hint_frame)
        if snap.right_pane_width > 0:
            self._place_if_changed(self.reserved_empty_frame, x=0, y=0, relwidth=1.0, relheight=1.0)
        else:
            self._forget_if_placed(self.reserved_empty_frame)
        if self._last_previewed_file is not None:
            self._last_previewed_file = None
            if self.on_hide_preview is not None:
                self.on_hide_preview()

    def _on_container_configure(self, event=None) -> None:
        if not self.columns:
            return
        if event is not None:
            w, h = int(event.width), int(event.height)
        else:
            w, h = self._container_width(), self._container_height()
        if w <= 1 or h <= 1:
            return
        prev_w, prev_h = self._last_container_size
        if (w, h) == (prev_w, prev_h):
            return
        self._last_container_size = (w, h)
        # Only auto-scroll horizontally when container width actually changed
        self._recompute_layout(auto_scroll=(w != prev_w))
        self._sync_right_pane_content()

    # ------------------------------------------------------------------
    # Dividers, Hit-Zones & Resizing
    # ------------------------------------------------------------------
    def _clear_dividers(self) -> None:
        for line_w, hit_w in self._col_dividers:
            for w in (line_w, hit_w):
                try:
                    w.destroy()
                except tk.TclError:
                    pass
        self._col_dividers.clear()

    def _sync_col_dividers(self, num_cols: int) -> None:
        pal = self._palette
        needed = max(0, num_cols - 1)
        while len(self._col_dividers) < needed:
            idx = len(self._col_dividers)
            hit_w = tk.Frame(self.viewport_frame, bg=pal['BG_PANEL'], cursor='sb_h_double_arrow')
            line_w = tk.Frame(hit_w, bg=pal['BORDER_DIM'], width=DIVIDER_WIDTH, cursor='sb_h_double_arrow')
            line_w.place(x=HIT_ZONE_HALF, y=0, width=DIVIDER_WIDTH, relheight=1.0)
            _HoverTooltip(hit_w, 'Column width', lambda: self._palette)
            for w in (hit_w, line_w):
                w.bind('<Enter>', lambda _e, i=idx: self._highlight_col_divider(i, True))
                w.bind('<Leave>', lambda _e, i=idx: self._highlight_col_divider(i, False))
                w.bind('<ButtonPress-1>', lambda e, i=idx: self._on_col_divider_drag_start(i, e))
                w.bind('<B1-Motion>', self._on_drag_motion)
                w.bind('<ButtonRelease-1>', self._on_drag_end)
                w.bind('<Double-Button-1>', lambda _e, i=idx: self.autofit_column(i))
            self._col_dividers.append((line_w, hit_w))

        while len(self._col_dividers) > needed:
            line_w, hit_w = self._col_dividers.pop()
            for w in (line_w, hit_w):
                try:
                    w.destroy()
                except tk.TclError:
                    pass

    def _highlight_col_divider(self, idx: int, active: bool) -> None:
        if 0 <= idx < len(self._col_dividers):
            pal = self._palette
            line_w, hit_w = self._col_dividers[idx]
            try:
                line_w.configure(bg=pal['ACCENT_MATRIX'] if active else pal['BORDER_DIM'])
                hit_w.configure(bg=_mix_color(pal['BG_PANEL'], pal['ACCENT_MATRIX'], 0.14) if active else pal['BG_PANEL'])
            except tk.TclError:
                pass

    def _highlight_boundary_left(self, active: bool) -> None:
        pal = self._palette
        try:
            self.preview_divider_line.configure(bg=pal['ACCENT_MATRIX'] if active else pal['BORDER_DIM'])
            self.preview_left_hit.configure(
                bg=_mix_color(pal['BG_PANEL'], pal['ACCENT_MATRIX'], 0.18) if active else pal['BG_PANEL']
            )
        except tk.TclError:
            pass

    def _highlight_boundary_right(self, active: bool) -> None:
        pal = self._palette
        try:
            self.preview_divider_line.configure(bg=pal['ACCENT_CYAN'] if active else pal['BORDER_DIM'])
            self.preview_right_grip.configure(
                bg=_mix_color(pal['BG_PANEL'], pal['ACCENT_CYAN'], 0.18) if active else pal['BG_PANEL']
            )
        except tk.TclError:
            pass

    def _on_col_divider_drag_start(self, col_idx: int, event) -> None:
        if not (0 <= col_idx < len(self.columns)):
            return
        self._drag_mode = 'column'
        self._drag_col_idx = col_idx
        self._drag_start_x = event.x_root
        self._drag_start_width = self.columns[col_idx].current_width

    def _on_boundary_col_drag_start(self, event) -> None:
        if not (0 <= self.focused_col < len(self.columns)):
            return
        self._drag_mode = 'column'
        self._drag_col_idx = self.focused_col
        self._drag_start_x = event.x_root
        self._drag_start_width = self.columns[self.focused_col].current_width

    def _on_preview_grip_drag_start(self, event) -> None:
        snap = self.get_layout_snapshot()
        if not snap.preview_content_visible:
            return
        self._drag_mode = 'preview'
        self._drag_col_idx = -1
        self._drag_start_x = event.x_root
        self._drag_start_width = snap.right_pane_width

    def _on_drag_motion(self, event) -> None:
        if self._drag_mode == 'column':
            delta = event.x_root - self._drag_start_x
            self.resize_column_live(self._drag_col_idx, self._drag_start_width + delta)
        elif self._drag_mode == 'preview':
            # Dragging left increases preview width, dragging right decreases it
            delta = self._drag_start_x - event.x_root
            self.resize_preview_min_live(self._drag_start_width + delta)

    def _on_drag_end(self, _event=None) -> None:
        mode = self._drag_mode
        col_idx = self._drag_col_idx
        self._drag_mode = None
        self._drag_col_idx = -1
        if mode == 'column' and 0 <= col_idx < len(self.columns):
            self.finish_column_resize(col_idx)

    def resize_column_live(self, col_idx: int, new_width: int) -> int:
        """Resize a single column live during drag (clamped [300, max_width])."""
        if not (0 <= col_idx < len(self.columns)):
            return STANDARD_COLUMN_WIDTH
        clamped = clamp_column_width(
            new_width,
            self._container_width(),
            self.sidebar_width,
            self.session_preview_min_width,
        )
        self.columns[col_idx].current_width = clamped
        self._recompute_layout(auto_scroll=False)
        return clamped

    def finish_column_resize(self, col_idx: int) -> int:
        """On drag end, smoothly ease all sibling columns to match new width & persist default."""
        if not (0 <= col_idx < len(self.columns)):
            return self.default_column_width
        new_w = self.columns[col_idx].current_width
        self.default_column_width = new_w
        targets = {i: new_w for i in range(len(self.columns)) if i != col_idx and self.columns[i].current_width != new_w}
        if targets:
            if self.reduced_motion:
                for i, w in targets.items():
                    self.columns[i].current_width = w
                self._recompute_layout(auto_scroll=False)
            else:
                self._animate_column_widths(targets)
        if self.on_column_width_changed is not None:
            self.on_column_width_changed(new_w)
        return new_w

    def resize_preview_min_live(self, new_width: int) -> int:
        """Resize session preview minimum width via right grip."""
        browser_w = max(0, self._container_width() - self.sidebar_width)
        focused_w = self.columns[self.focused_col].current_width if 0 <= self.focused_col < len(self.columns) else STANDARD_COLUMN_WIDTH
        max_preview = max(PREVIEW_MIN_WIDTH, browser_w - focused_w - DIVIDER_WIDTH)
        clamped = max(PREVIEW_MIN_WIDTH, min(int(new_width), max_preview))
        self.session_preview_min_width = clamped
        self._recompute_layout(auto_scroll=True)
        self._sync_right_pane_content()
        return clamped

    # ------------------------------------------------------------------
    # Animation Engine (220ms columns, 260ms preview, ease_out_cubic)
    # ------------------------------------------------------------------
    def _set_scroll_x(self, target_scroll: int, animate: bool = True) -> None:
        target = max(0, int(target_scroll))
        if not animate or self.reduced_motion or target == self.scroll_x:
            self._scroll_anim = None
            self.scroll_x = target
            self._recompute_layout(auto_scroll=False)
            return
        self._scroll_anim = {
            'start': self.scroll_x,
            'target': target,
            'start_time': time.monotonic(),
            'duration': COLUMN_ANIM_MS / 1000.0,
        }
        self._ensure_anim_loop()

    def _animate_column_widths(self, targets: Dict[int, int]) -> None:
        if self.reduced_motion:
            for idx, target_w in targets.items():
                if 0 <= idx < len(self.columns):
                    self.columns[idx].current_width = int(target_w)
            self._col_width_anims.clear()
            self._recompute_layout(auto_scroll=False)
            return
        now = time.monotonic()
        for idx, target_w in targets.items():
            if 0 <= idx < len(self.columns):
                self._col_width_anims[idx] = {
                    'start': self.columns[idx].current_width,
                    'target': int(target_w),
                    'start_time': now,
                    'duration': COLUMN_ANIM_MS / 1000.0,
                }
        self._ensure_anim_loop()

    def _start_open_anim(self, col_idx: int, slide_px: int = -18) -> None:
        if self.reduced_motion:
            return
        self._open_anims[col_idx] = {
            'start_offset': int(slide_px),
            'offset_x': int(slide_px),
            'start_time': time.monotonic(),
            'duration': COLUMN_ANIM_MS / 1000.0,
        }
        self._ensure_anim_loop()

    def _cancel_all_animations(self) -> None:
        if self._anim_after_id is not None:
            try:
                self.after_cancel(self._anim_after_id)
            except tk.TclError:
                pass
            self._anim_after_id = None
        self._col_width_anims.clear()
        self._open_anims.clear()
        self._scroll_anim = None
        for item in self._closing_columns:
            try:
                item['widget'].destroy()
            except tk.TclError:
                pass
        self._closing_columns.clear()

    def _ensure_anim_loop(self) -> None:
        if self._anim_after_id is None:
            try:
                self._anim_after_id = self.after(16, self._tick_animations)
            except tk.TclError:
                self._anim_after_id = None

    def _tick_animations(self) -> None:
        self._anim_after_id = None
        if not self.winfo_exists():
            return
        now = time.monotonic()
        still_running = False

        # 1. Column width easing
        for idx in list(self._col_width_anims.keys()):
            anim = self._col_width_anims[idx]
            t = (now - anim['start_time']) / max(0.001, anim['duration'])
            if t >= 1.0:
                if 0 <= idx < len(self.columns):
                    self.columns[idx].current_width = anim['target']
                del self._col_width_anims[idx]
            else:
                eased = ease_out_cubic(t)
                if 0 <= idx < len(self.columns):
                    self.columns[idx].current_width = int(round(anim['start'] + (anim['target'] - anim['start']) * eased))
                still_running = True

        # 2. Horizontal scroll easing
        if self._scroll_anim is not None:
            anim = self._scroll_anim
            t = (now - anim['start_time']) / max(0.001, anim['duration'])
            if t >= 1.0:
                self.scroll_x = anim['target']
                self._scroll_anim = None
            else:
                eased = ease_out_cubic(t)
                self.scroll_x = int(round(anim['start'] + (anim['target'] - anim['start']) * eased))
                still_running = True

        # 3. Open / swap slide (no per-frame widget text recoloring to avoid Tk flicker)
        for idx in list(self._open_anims.keys()):
            anim = self._open_anims[idx]
            t = (now - anim['start_time']) / max(0.001, anim['duration'])
            if t >= 1.0:
                del self._open_anims[idx]
            else:
                eased = ease_out_cubic(t)
                anim['offset_x'] = int(round(anim['start_offset'] * (1.0 - eased)))
                still_running = True

        # 4. Closing columns (narrow width to 0 cleanly)
        remaining_closing = []
        for item in self._closing_columns:
            t = (now - item['start_time']) / max(0.001, item['duration'])
            if t >= 1.0:
                try:
                    item['widget'].destroy()
                except tk.TclError:
                    pass
            else:
                eased = ease_out_cubic(t)
                item['cur_width'] = int(round(item['start_width'] * (1.0 - eased)))
                remaining_closing.append(item)
                still_running = True
        self._closing_columns = remaining_closing

        self._recompute_layout(auto_scroll=False)
        if still_running:
            self._ensure_anim_loop()
