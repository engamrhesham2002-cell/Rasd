# Rasd - معاينة ملفات Excel و CSV التفاعلية (شبكة خلايا حقيقية + دمج الخلايا + بحث وشريط صيغة)
from common import *
from update_utils import *
from storage import *


def _col_letter(index):
    label = ''
    n = max(1, int(index))
    while n > 0:
        n, rem = divmod(n - 1, 26)
        label = chr(65 + rem) + label
    return label or 'A'


def _is_rtl_or_num(text):
    if not text:
        return False
    s = str(text).strip()
    if not s:
        return False
    # Numbers / currency / percentages right-aligned
    stripped = s.replace(',', '').replace('.', '').replace('%', '').replace('-', '').replace('+', '').replace(' ', '')
    if stripped.isdigit():
        return True
    for ch in s:
        if '\u0600' <= ch <= '\u06FF' or '\u0750' <= ch <= '\u077F' or '\u08A0' <= ch <= '\u08FF':
            return True
    return False


class ExcelGridWidget(tk.Frame):
    """شبكة Excel تفاعلية افتراضية الرسم تحافظ على أرقام الصفوف والأعمدة والدمج."""

    def __init__(self, master, font_size=9, on_select=None, on_zoom=None):
        super().__init__(master, bg=BG_PANEL, highlightthickness=0, borderwidth=0)
        self._rasd_natural_layout = True
        self.font_size = font_size
        self.on_select = on_select
        self.on_zoom = on_zoom

        self.rows = []
        self.start_row = 1
        self.max_col = 1
        self.merges = []  # list of (r1, c1, r2, c2) 1-based
        self._merge_lookup = {}  # (r, c) -> (r1, c1, r2, c2)
        self.col_widths = []
        self.col_x = [0]
        self.row_h = 24
        self.row_hdr_w = 48
        self.col_hdr_h = 24
        self.selected = (1, 1)  # 1-based (row, col)
        self.find_query = ''
        self._matches = []
        self._match_idx = -1
        self._match_set = set()
        self._resize_col = None
        self._resize_start_x = 0
        self._resize_start_w = 0
        self._redraw_pending = False

        self._update_fonts()

        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(1, weight=1)

        self.corner = tk.Canvas(self, width=self.row_hdr_w, height=self.col_hdr_h, bg=BG_HEADER, highlightthickness=0, borderwidth=0)
        self.corner._no_global_scroll = True
        self.corner.grid(row=0, column=0, sticky='nsew')

        self.col_canvas = tk.Canvas(self, height=self.col_hdr_h, bg=BG_HEADER, highlightthickness=0, borderwidth=0)
        self.col_canvas._no_global_scroll = True
        self.col_canvas.grid(row=0, column=1, sticky='ew')

        self.row_canvas = tk.Canvas(self, width=self.row_hdr_w, bg=BG_HEADER, highlightthickness=0, borderwidth=0)
        self.row_canvas._no_global_scroll = True
        self.row_canvas.grid(row=1, column=0, sticky='ns')

        self.cell_canvas = tk.Canvas(self, bg=BG_PANEL, highlightthickness=0, borderwidth=0, takefocus=True)
        self.cell_canvas._no_global_scroll = True
        self.cell_canvas.grid(row=1, column=1, sticky='nsew')

        self.ybar = ttk.Scrollbar(self, orient='vertical', command=self._yview)
        self.ybar.grid(row=1, column=2, sticky='ns')
        self.xbar = ttk.Scrollbar(self, orient='horizontal', command=self._xview)
        self.xbar.grid(row=2, column=1, sticky='ew')

        self.cell_canvas.configure(yscrollcommand=self._on_yscroll, xscrollcommand=self._on_xscroll)

        self.cell_canvas.bind('<Configure>', lambda _e: self._schedule_redraw())
        self.cell_canvas.bind('<Button-1>', self._on_cell_click)
        self.cell_canvas.bind('<MouseWheel>', self._on_wheel)
        self.cell_canvas.bind('<Shift-MouseWheel>', self._on_shift_wheel)
        self.cell_canvas.bind('<Control-MouseWheel>', self._on_ctrl_wheel)
        self.row_canvas.bind('<MouseWheel>', self._on_wheel)
        self.col_canvas.bind('<MouseWheel>', self._on_shift_wheel)
        self.col_canvas.bind('<Motion>', self._on_col_hdr_motion)
        self.col_canvas.bind('<Button-1>', self._on_col_hdr_press)
        self.col_canvas.bind('<B1-Motion>', self._on_col_hdr_drag)
        self.col_canvas.bind('<ButtonRelease-1>', self._on_col_hdr_release)
        self.row_canvas.bind('<Button-1>', self._on_row_hdr_click)

        for seq, dr, dc in (
            ('<Up>', -1, 0), ('<Down>', 1, 0),
            ('<Left>', 0, -1), ('<Right>', 0, 1),
            ('<Return>', 1, 0), ('<Tab>', 0, 1), ('<Shift-Tab>', 0, -1),
            ('<Prior>', -12, 0), ('<Next>', 12, 0),
        ):
            self.cell_canvas.bind(seq, lambda _e, r=dr, c=dc: (self._move_selection(r, c), 'break')[1])
        self.cell_canvas.bind('<Home>', lambda _e: (self.select_cell(self.selected[0], 1), 'break')[1])
        self.cell_canvas.bind('<Control-c>', lambda _e: (self.copy_active_cell(), 'break')[1])
        self.cell_canvas.bind('<Control-C>', lambda _e: (self.copy_active_cell(), 'break')[1])

        self._draw_corner()

    def _update_fonts(self):
        self.cell_font = tkfont.Font(family=TERM_FONT, size=self.font_size)
        self.hdr_font = tkfont.Font(family=MONO_FONT, size=max(8, self.font_size), weight='bold')
        self.row_h = max(22, self.font_size * 2 + 6)

    def _draw_corner(self):
        self.corner.delete('all')
        w, h = self.row_hdr_w, self.col_hdr_h
        self.corner.create_rectangle(0, 0, w, h, fill=BG_HEADER, outline=BORDER_DIM)
        self.corner.create_polygon(w - 11, h - 3, w - 3, h - 3, w - 3, h - 11, fill=ACCENT_CYAN, outline='')

    def set_font_size(self, size):
        self.font_size = max(7, min(15, int(size)))
        self._update_fonts()
        self._schedule_redraw()

    def set_data(self, rows, start_row=1, max_col=1, merges=None, col_widths_px=None):
        self.rows = rows or []
        self.start_row = max(1, int(start_row or 1))
        self.max_col = max(1, min(int(max_col or 1), 50))
        self.merges = list(merges or [])
        self._merge_lookup = {}
        for r1, c1, r2, c2 in self.merges:
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    self._merge_lookup[(r, c)] = (r1, c1, r2, c2)

        widths = []
        custom = col_widths_px or {}
        for c in range(1, self.max_col + 1):
            if c in custom and custom[c] > 0:
                widths.append(max(52, min(280, int(custom[c]))))
            else:
                sample = [_col_letter(c)]
                for r in self.rows[:80]:
                    if c - 1 < len(r) and str(r[c - 1]).strip():
                        sample.append(str(r[c - 1])[:36])
                w = max((self.cell_font.measure(s) for s in sample), default=60) + 20
                widths.append(max(64, min(250, w)))
        self.col_widths = widths
        self._recompute_offsets()

        last_row = self.start_row + max(0, len(self.rows) - 1)
        self.row_hdr_w = max(44, self.hdr_font.measure(str(last_row)) + 18)
        self.corner.configure(width=self.row_hdr_w)
        self.row_canvas.configure(width=self.row_hdr_w)
        self._draw_corner()

        self.selected = (self.start_row, 1)
        self._matches = []
        self._match_idx = -1
        self._match_set = set()
        if self.find_query:
            self.find_text(self.find_query, step=0)

        self.cell_canvas.xview_moveto(0)
        self.cell_canvas.yview_moveto(0)
        self._redraw()
        self._notify_select()

    def _recompute_offsets(self):
        xs = [0]
        acc = 0
        for w in self.col_widths:
            acc += w
            xs.append(acc)
        self.col_x = xs
        total_w = max(1, xs[-1])
        total_h = max(self.row_h, len(self.rows) * self.row_h)
        self.cell_canvas.configure(scrollregion=(0, 0, total_w, total_h))
        self.col_canvas.configure(scrollregion=(0, 0, total_w, self.col_hdr_h))
        self.row_canvas.configure(scrollregion=(0, 0, self.row_hdr_w, total_h))

    def _xview(self, *args):
        self.cell_canvas.xview(*args)
        self.col_canvas.xview(*args)
        self._schedule_redraw()

    def _yview(self, *args):
        self.cell_canvas.yview(*args)
        self.row_canvas.yview(*args)
        self._schedule_redraw()

    def _on_xscroll(self, first, last):
        self.xbar.set(first, last)
        self.col_canvas.xview_moveto(first)
        self._schedule_redraw()

    def _on_yscroll(self, first, last):
        self.ybar.set(first, last)
        self.row_canvas.yview_moveto(first)
        self._schedule_redraw()

    def _on_wheel(self, event):
        if not self.rows:
            return 'break'
        delta = -1 if event.delta > 0 else 1
        self._yview('scroll', delta * 3, 'units')
        return 'break'

    def _on_shift_wheel(self, event):
        if not self.rows:
            return 'break'
        delta = -1 if event.delta > 0 else 1
        self._xview('scroll', delta * 2, 'units')
        return 'break'

    def _on_ctrl_wheel(self, event):
        if self.on_zoom:
            self.on_zoom(1 if event.delta > 0 else -1)
        else:
            self.set_font_size(self.font_size + (1 if event.delta > 0 else -1))
        return 'break'

    def _schedule_redraw(self):
        if self._redraw_pending:
            return
        self._redraw_pending = True
        self.after_idle(self._redraw)

    def _col_at_x(self, cx):
        for i in range(self.max_col):
            if self.col_x[i] <= cx < self.col_x[i + 1]:
                return i + 1
        return max(1, min(self.max_col, self.max_col))

    def _on_col_hdr_motion(self, event):
        if self._resize_col is not None:
            return
        cx = self.col_canvas.canvasx(event.x)
        near = any(abs(cx - self.col_x[i + 1]) <= 4 for i in range(self.max_col))
        self.col_canvas.configure(cursor='sb_h_double_arrow' if near else 'hand2')

    def _on_col_hdr_press(self, event):
        cx = self.col_canvas.canvasx(event.x)
        for i in range(self.max_col):
            if abs(cx - self.col_x[i + 1]) <= 4:
                self._resize_col = i
                self._resize_start_x = event.x
                self._resize_start_w = self.col_widths[i]
                return
        c = self._col_at_x(cx)
        self.select_cell(self.selected[0], c)

    def _on_col_hdr_drag(self, event):
        if self._resize_col is None:
            return
        dx = event.x - self._resize_start_x
        self.col_widths[self._resize_col] = max(38, min(420, self._resize_start_w + dx))
        self._recompute_offsets()
        self._redraw()

    def _on_col_hdr_release(self, _event):
        self._resize_col = None

    def _on_row_hdr_click(self, event):
        if not self.rows:
            return
        cy = self.row_canvas.canvasy(event.y)
        r_idx = self.start_row + max(0, min(len(self.rows) - 1, int(cy // self.row_h)))
        self.select_cell(r_idx, self.selected[1])

    def _on_cell_click(self, event):
        self.cell_canvas.focus_set()
        if not self.rows:
            return
        cx = self.cell_canvas.canvasx(event.x)
        cy = self.cell_canvas.canvasy(event.y)
        r_idx = self.start_row + max(0, min(len(self.rows) - 1, int(cy // self.row_h)))
        c_idx = self._col_at_x(cx)
        self.select_cell(r_idx, c_idx)

    def _move_selection(self, dr, dc):
        if not self.rows:
            return
        r, c = self.selected
        m = self._merge_lookup.get((r, c))
        if m:
            r1, c1, r2, c2 = m
            if dr > 0:
                r = r2 + dr
            elif dr < 0:
                r = r1 + dr
            if dc > 0:
                c = c2 + dc
            elif dc < 0:
                c = c1 + dc
        else:
            r += dr
            c += dc
        max_r = self.start_row + len(self.rows) - 1
        r = max(self.start_row, min(max_r, r))
        c = max(1, min(self.max_col, c))
        self.select_cell(r, c)

    def select_cell(self, r_idx, c_idx):
        if not self.rows:
            self.selected = (1, 1)
            self._notify_select()
            return
        max_r = self.start_row + len(self.rows) - 1
        r_idx = max(self.start_row, min(max_r, int(r_idx)))
        c_idx = max(1, min(self.max_col, int(c_idx)))
        m = self._merge_lookup.get((r_idx, c_idx))
        if m:
            r_idx, c_idx = m[0], m[1]
        self.selected = (r_idx, c_idx)
        self.see_cell(r_idx, c_idx)
        self._redraw()
        self._notify_select()

    def see_cell(self, r_idx, c_idx):
        if not self.rows:
            return
        vw = max(1, self.cell_canvas.winfo_width())
        vh = max(1, self.cell_canvas.winfo_height())
        if vw <= 2 or vh <= 2:
            return
        total_w = max(1, self.col_x[-1])
        total_h = max(1, len(self.rows) * self.row_h)

        x0 = self.col_x[c_idx - 1]
        x1 = self.col_x[c_idx]
        vx0 = self.cell_canvas.canvasx(0)
        vx1 = vx0 + vw
        if x0 < vx0:
            self.cell_canvas.xview_moveto(max(0.0, x0 / total_w))
            self.col_canvas.xview_moveto(max(0.0, x0 / total_w))
        elif x1 > vx1:
            self.cell_canvas.xview_moveto(max(0.0, (x1 - vw) / total_w))
            self.col_canvas.xview_moveto(max(0.0, (x1 - vw) / total_w))

        row_offset = r_idx - self.start_row
        y0 = row_offset * self.row_h
        y1 = y0 + self.row_h
        vy0 = self.cell_canvas.canvasy(0)
        vy1 = vy0 + vh
        if y0 < vy0:
            self.cell_canvas.yview_moveto(max(0.0, y0 / total_h))
            self.row_canvas.yview_moveto(max(0.0, y0 / total_h))
        elif y1 > vy1:
            self.cell_canvas.yview_moveto(max(0.0, (y1 - vh) / total_h))
            self.row_canvas.yview_moveto(max(0.0, (y1 - vh) / total_h))

    def active_cell_value(self):
        r_idx, c_idx = self.selected
        row_offset = r_idx - self.start_row
        if 0 <= row_offset < len(self.rows):
            row = self.rows[row_offset]
            if 0 <= c_idx - 1 < len(row):
                return str(row[c_idx - 1])
        return ''

    def active_cell_address(self):
        r_idx, c_idx = self.selected
        return f'{_col_letter(c_idx)}{r_idx}'

    def _notify_select(self):
        if callable(self.on_select):
            self.on_select(self.active_cell_address(), self.active_cell_value())

    def copy_active_cell(self):
        val = self.active_cell_value()
        try:
            self.clipboard_clear()
            self.clipboard_append(val)
        except tk.TclError:
            pass

    def find_text(self, query, step=1):
        q = str(query or '').strip()
        self.find_query = q
        if not q:
            self._matches = []
            self._match_idx = -1
            self._match_set = set()
            self._redraw()
            return (0, 0)
        q_cf = q.casefold()
        matches = []
        for off, row in enumerate(self.rows):
            r_idx = self.start_row + off
            for c_idx in range(1, min(self.max_col, len(row)) + 1):
                val = str(row[c_idx - 1] or '')
                if val and q_cf in val.casefold():
                    m = self._merge_lookup.get((r_idx, c_idx))
                    coord = (m[0], m[1]) if m else (r_idx, c_idx)
                    if not matches or matches[-1] != coord:
                        if coord not in matches:
                            matches.append(coord)
        self._matches = matches
        self._match_set = set(matches)
        if not matches:
            self._match_idx = -1
            self._redraw()
            return (0, 0)
        if step == 0:
            self._match_idx = 0
        else:
            self._match_idx = (self._match_idx + step) % len(matches)
        r_t, c_t = matches[self._match_idx]
        self.select_cell(r_t, c_t)
        return (self._match_idx + 1, len(matches))

    def _clip_text(self, text, max_px):
        if not text:
            return ''
        if max_px <= 12:
            return ''
        if self.cell_font.measure(text) <= max_px:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.cell_font.measure(text[:mid] + '…') <= max_px:
                lo = mid
            else:
                hi = mid - 1
        return (text[:lo] + '…') if lo > 0 else ''

    def _redraw(self):
        self._redraw_pending = False
        if not self.winfo_exists():
            return
        self.cell_canvas.delete('vp')
        self.col_canvas.delete('vp')
        self.row_canvas.delete('vp')

        if not self.rows:
            self.cell_canvas.create_text(
                140, 40, text='هذا الشيت لا يحتوي على بيانات ظاهرة',
                fill=FG_MUTED, font=self.cell_font, tags='vp',
            )
            return

        vw = max(200, self.cell_canvas.winfo_width())
        vh = max(120, self.cell_canvas.winfo_height())
        vx0 = self.cell_canvas.canvasx(0)
        vy0 = self.cell_canvas.canvasy(0)
        vx1 = vx0 + vw
        vy1 = vy0 + vh

        r_off_start = max(0, int(vy0 // self.row_h))
        r_off_end = min(len(self.rows) - 1, int(vy1 // self.row_h) + 1)

        c_start = 1
        while c_start < self.max_col and self.col_x[c_start] < vx0:
            c_start += 1
        c_end = c_start
        while c_end < self.max_col and self.col_x[c_end] < vx1:
            c_end += 1

        sel_r, sel_c = self.selected
        sel_m = self._merge_lookup.get((sel_r, sel_c))
        sel_c_range = range(sel_m[1], sel_m[3] + 1) if sel_m else (sel_c,)
        sel_r_range = range(sel_m[0], sel_m[2] + 1) if sel_m else (sel_r,)

        # 1. Column Headers
        for c_idx in range(c_start, c_end + 1):
            x0, x1 = self.col_x[c_idx - 1], self.col_x[c_idx]
            active = c_idx in sel_c_range
            bg = BG_SELECTED if active else BG_HEADER
            fg = ACCENT_MATRIX if active else ACCENT_CYAN
            self.col_canvas.create_rectangle(x0, 0, x1, self.col_hdr_h, fill=bg, outline=BORDER_DIM, tags='vp')
            if active:
                self.col_canvas.create_line(x0, self.col_hdr_h - 2, x1, self.col_hdr_h - 2, fill=ACCENT_MATRIX, width=2, tags='vp')
            self.col_canvas.create_text((x0 + x1) / 2, self.col_hdr_h / 2, text=_col_letter(c_idx), fill=fg, font=self.hdr_font, tags='vp')

        # 2. Row Headers
        for off in range(r_off_start, r_off_end + 1):
            r_idx = self.start_row + off
            y0, y1 = off * self.row_h, (off + 1) * self.row_h
            active = r_idx in sel_r_range
            bg = BG_SELECTED if active else BG_HEADER
            fg = ACCENT_MATRIX if active else FG_MUTED
            self.row_canvas.create_rectangle(0, y0, self.row_hdr_w, y1, fill=bg, outline=BORDER_DIM, tags='vp')
            if active:
                self.row_canvas.create_line(self.row_hdr_w - 2, y0, self.row_hdr_w - 2, y1, fill=ACCENT_MATRIX, width=2, tags='vp')
            self.row_canvas.create_text(self.row_hdr_w / 2, (y0 + y1) / 2, text=str(r_idx), fill=fg, font=self.hdr_font, tags='vp')

        # 3. Cells (skip covered cells inside merges; draw merges explicitly)
        drawn_merges = set()
        for off in range(r_off_start, r_off_end + 1):
            r_idx = self.start_row + off
            row = self.rows[off]
            row_bg = BG_ALT_ROW if off % 2 else BG_PANEL
            for c_idx in range(c_start, c_end + 1):
                m = self._merge_lookup.get((r_idx, c_idx))
                if m:
                    if m in drawn_merges:
                        continue
                    drawn_merges.add(m)
                    r1, c1, r2, c2 = m
                    m_off1 = max(0, r1 - self.start_row)
                    m_off2 = min(len(self.rows) - 1, r2 - self.start_row)
                    mc1 = max(1, min(self.max_col, c1))
                    mc2 = max(1, min(self.max_col, c2))
                    x0, x1 = self.col_x[mc1 - 1], self.col_x[mc2]
                    y0, y1 = m_off1 * self.row_h, (m_off2 + 1) * self.row_h
                    val = ''
                    if 0 <= r1 - self.start_row < len(self.rows):
                        src_row = self.rows[r1 - self.start_row]
                        if 0 <= c1 - 1 < len(src_row):
                            val = str(src_row[c1 - 1])
                    is_match = (r1, c1) in self._match_set
                    fill = '#2A220D' if is_match else '#11222B'
                    outline = ACCENT_AMBER if is_match else BORDER_DIM
                    self.cell_canvas.create_rectangle(x0, y0, x1, y1, fill=fill, outline=outline, tags='vp')
                    txt = self._clip_text(val, (x1 - x0) - 12)
                    if txt:
                        if _is_rtl_or_num(txt):
                            self.cell_canvas.create_text(x1 - 6, (y0 + y1) / 2, text=txt, fill=FG_PRIMARY, font=self.cell_font, anchor='e', tags='vp')
                        else:
                            self.cell_canvas.create_text(x0 + 6, (y0 + y1) / 2, text=txt, fill=FG_PRIMARY, font=self.cell_font, anchor='w', tags='vp')
                    continue

                x0, x1 = self.col_x[c_idx - 1], self.col_x[c_idx]
                y0, y1 = off * self.row_h, (off + 1) * self.row_h
                val = str(row[c_idx - 1]) if c_idx - 1 < len(row) else ''
                is_match = (r_idx, c_idx) in self._match_set
                fill = '#2A220D' if is_match else row_bg
                outline = ACCENT_AMBER if is_match else BORDER_DIM
                self.cell_canvas.create_rectangle(x0, y0, x1, y1, fill=fill, outline=outline, tags='vp')
                if val:
                    txt = self._clip_text(val, (x1 - x0) - 10)
                    if txt:
                        if _is_rtl_or_num(txt):
                            self.cell_canvas.create_text(x1 - 5, (y0 + y1) / 2, text=txt, fill=FG_PRIMARY, font=self.cell_font, anchor='e', tags='vp')
                        else:
                            self.cell_canvas.create_text(x0 + 5, (y0 + y1) / 2, text=txt, fill=FG_PRIMARY, font=self.cell_font, anchor='w', tags='vp')

        # 4. Active Cell Selection Box
        if self.start_row <= sel_r <= self.start_row + len(self.rows) - 1 and 1 <= sel_c <= self.max_col:
            if sel_m:
                r1, c1, r2, c2 = sel_m
                sx0, sx1 = self.col_x[max(1, c1) - 1], self.col_x[min(self.max_col, c2)]
                sy0 = max(0, r1 - self.start_row) * self.row_h
                sy1 = (min(len(self.rows) - 1, r2 - self.start_row) + 1) * self.row_h
            else:
                sx0, sx1 = self.col_x[sel_c - 1], self.col_x[sel_c]
                sy0 = (sel_r - self.start_row) * self.row_h
                sy1 = sy0 + self.row_h
            self.cell_canvas.create_rectangle(sx0 + 1, sy0 + 1, sx1 - 1, sy1 - 1, fill='', outline=ACCENT_MATRIX, width=2, tags='vp')


class ExcelPreviewMixin:
    def hide_excel_preview(self):
        self.excel_preview_active = False
        self.excel_visual_active = False
        frame = getattr(self, 'excel_preview_frame', None)
        if frame and frame.winfo_exists():
            frame.grid_remove()
        if (
            not getattr(self, 'word_visual_active', False)
            and not getattr(self, 'video_preview_active', False)
            and hasattr(self, 'preview_image')
            and self.preview_image.winfo_exists()
        ):
            self.preview_image.grid()

    def hide_word_preview(self):
        self.word_visual_active = False
        frame = getattr(self, 'word_preview_frame', None)
        if frame and frame.winfo_exists():
            frame.grid_remove()
        if (
            not getattr(self, 'excel_preview_active', False)
            and not getattr(self, 'video_preview_active', False)
            and hasattr(self, 'preview_image')
            and self.preview_image.winfo_exists()
        ):
            self.preview_image.grid()

    def toggle_word_preview_mode(self):
        cur = getattr(self, 'word_preview_mode', 'native')
        self.word_preview_mode = 'text' if cur == 'native' else 'native'
        self.preview_page = 0
        self.preview_zoom = 1.0
        p = self.selected_path()
        if p:
            self.request_preview(p)

    def ensure_word_preview_widgets(self):
        frame = getattr(self, 'word_preview_frame', None)
        if frame and frame.winfo_exists() and frame.master is self.preview_image.master:
            return frame
        host = self.preview_image.master
        frame = tk.Frame(host, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        frame.grid(row=1, column=0, sticky='nsew', padx=7, pady=7)
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        top = tk.Frame(frame, bg=BG_HEADER)
        top.grid(row=0, column=0, sticky='ew')
        tk.Label(top, text=RLM + 'مستند Word:', bg=BG_HEADER, fg=ACCENT_MATRIX, font=(TERM_FONT, 8, 'bold')).pack(side='right', padx=(6, 4), pady=5)
        self.word_info_label = tk.Label(top, text='', bg=BG_HEADER, fg=ACCENT_CYAN, font=(TERM_FONT, 8, 'bold'))
        self.word_info_label.pack(side='right', padx=4)
        self.word_mode_button = ttk.Button(top, text='[نص سريع]', command=self.toggle_word_preview_mode)
        self.word_mode_button.pack(side='left', padx=4, pady=4)
        vcanvas = tk.Canvas(frame, bg=BG_VOID, highlightthickness=0)
        vcanvas._no_global_scroll = True
        vcanvas.grid(row=1, column=0, sticky='nsew')
        vcanvas.bind('<ButtonPress-1>', self.preview_pan_start)
        vcanvas.bind('<B1-Motion>', self.preview_pan_move)
        vcanvas.bind('<MouseWheel>', self.preview_wheel)
        self.word_preview_frame = frame
        self.word_visual_canvas = vcanvas
        return frame

    def render_word_visual_preview(self, path, meta, image, page, total, mode='native', key=None):
        self.hide_excel_preview()
        self.preview_image.grid_remove()
        frame = self.ensure_word_preview_widgets()
        frame.grid()
        self.word_visual_active = True
        self.word_mode_button.configure(text='[نص سريع]' if mode == 'native' else '[عرض Word]')
        self.word_info_label.configure(text=f'{page + 1}/{total}')
        self.preview_base = image
        self.preview_pan = [0, 0]
        self.paint_preview()
        self.preview_meta.configure(text=meta)

    def toggle_excel_preview_mode(self):
        cur = getattr(self, 'excel_preview_mode', 'native')
        self.excel_preview_mode = 'table' if cur == 'native' else 'native'
        self.preview_page = 0
        self.preview_zoom = 1.0
        p = self.selected_path()
        if p:
            self.request_preview(p)

    def ensure_excel_preview_widgets(self):
        frame = getattr(self, 'excel_preview_frame', None)
        if frame and frame.winfo_exists() and frame.master is self.preview_image.master:
            return frame
        host = self.preview_image.master
        frame = tk.Frame(host, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        frame._rasd_natural_layout = True
        frame.grid(row=1, column=0, sticky='nsew', padx=7, pady=7)
        frame.grid_rowconfigure(2, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        # Row 0: Sheet selector, mode switch, popout, load-more
        top = tk.Frame(frame, bg=BG_HEADER)
        top._rasd_natural_order = True
        top.grid(row=0, column=0, sticky='ew')
        tk.Label(top, text='Sheet:', bg=BG_HEADER, fg=ACCENT_MATRIX, font=(MONO_FONT, 8, 'bold')).pack(side='left', padx=(6, 3), pady=4)
        self.excel_sheet_var = tk.StringVar(value='')
        self.excel_sheet_var._rasd_no_translate = True
        self.excel_sheet_box = ttk.Combobox(top, textvariable=self.excel_sheet_var, state='readonly', width=14, justify='left', style='Office.TCombobox')
        self.excel_sheet_box._rasd_no_translate = True
        self.excel_sheet_box.pack(side='left', padx=2, pady=4)
        self.excel_sheet_box.bind('<<ComboboxSelected>>', self.change_excel_sheet)

        self.excel_popout_btn = tk.Button(
            top, text='⛶', command=self.open_excel_popout,
            bg=BG_PANEL, fg=ACCENT_CYAN, activebackground=BG_SELECTED,
            relief='solid', borderwidth=1, font=(MONO_FONT, 9, 'bold'), padx=6, pady=1, cursor='hand2',
        )
        self.excel_popout_btn.pack(side='right', padx=(2, 5), pady=4)
        self.excel_mode_button = ttk.Button(top, text='[جدول سريع]', command=self.toggle_excel_preview_mode)
        self.excel_mode_button.pack(side='right', padx=2, pady=4)
        self.excel_more_button = ttk.Button(top, text='[＋ المزيد]', command=self.load_more_excel_rows)

        # Row 1: Formula / Active Cell Bar + Quick Find
        fbar = tk.Frame(frame, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        fbar._rasd_natural_order = True
        fbar.grid(row=1, column=0, sticky='ew')
        self._xl_addr_lbl = tk.Label(fbar, text='A1', width=5, bg=BG_HEADER, fg=ACCENT_MATRIX, font=(MONO_FONT, 8, 'bold'), padx=4, pady=3)
        self._xl_addr_lbl._rasd_no_translate = True
        self._xl_addr_lbl.pack(side='left')
        self._xl_formula_var = tk.StringVar(value='')
        self._xl_formula_var._rasd_no_translate = True
        self._xl_formula_entry = tk.Entry(
            fbar, textvariable=self._xl_formula_var, state='readonly',
            readonlybackground=BG_VOID, fg=FG_PRIMARY, relief='flat', borderwidth=0,
            font=(TERM_FONT, 9),
        )
        self._xl_formula_entry.pack(side='left', fill='x', expand=True, padx=(6, 2), pady=2)
        tk.Button(
            fbar, text='⧉', command=lambda: self.excel_grid.copy_active_cell() if hasattr(self, 'excel_grid') else None,
            bg=BG_VOID, fg=FG_MUTED, activebackground=BG_SELECTED, activeforeground=ACCENT_MATRIX,
            relief='flat', borderwidth=0, font=(MONO_FONT, 9), padx=4, cursor='hand2',
        ).pack(side='left', padx=(0, 4))

        tk.Frame(fbar, bg=BORDER_DIM, width=1).pack(side='left', fill='y', pady=2)
        self._xl_find_var = tk.StringVar(value='')
        self._xl_find_var._rasd_no_translate = True
        self._xl_find_entry = tk.Entry(
            fbar, textvariable=self._xl_find_var, width=11,
            bg=BG_PANEL, fg=FG_PRIMARY, insertbackground=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8),
        )
        self._xl_find_entry.pack(side='left', padx=(4, 2), pady=2)
        self._xl_find_count = tk.Label(fbar, text='', bg=BG_VOID, fg=ACCENT_AMBER, font=(MONO_FONT, 8), padx=3)
        self._xl_find_count._rasd_no_translate = True
        self._xl_find_count.pack(side='left')

        def _do_find(step=1):
            if not hasattr(self, 'excel_grid'):
                return
            idx, total = self.excel_grid.find_text(self._xl_find_var.get(), step=step)
            self._xl_find_count.configure(text=f'{idx}/{total}' if total else ('0' if self._xl_find_var.get().strip() else ''))

        self._xl_find_entry.bind('<Return>', lambda _e: (_do_find(1), 'break')[1])
        self._xl_find_var.trace_add('write', lambda *_: _do_find(0))

        self._xl_formula_bar = fbar

        # Row 2: Interactive Excel Grid OR Visual Canvas
        self.excel_font_size = getattr(self, 'excel_font_size', 9)
        self.excel_grid = ExcelGridWidget(
            frame,
            font_size=self.excel_font_size,
            on_select=lambda addr, val: self._on_excel_cell_selected(addr, val),
            on_zoom=lambda s: self.zoom_excel_preview(s),
        )
        self.excel_grid.grid(row=2, column=0, sticky='nsew')

        vcanvas = tk.Canvas(frame, bg=BG_VOID, highlightthickness=0)
        vcanvas._no_global_scroll = True
        vcanvas.bind('<ButtonPress-1>', self.preview_pan_start)
        vcanvas.bind('<B1-Motion>', self.preview_pan_move)
        vcanvas.bind('<MouseWheel>', self.preview_wheel)

        # Row 3: Bottom Real-Excel Sheet Tabs + Status Info
        bot = tk.Frame(frame, bg=BG_HEADER, height=26)
        bot._rasd_natural_order = True
        bot.grid(row=3, column=0, sticky='ew')
        bot.pack_propagate(False)
        self.excel_info_label = tk.Label(bot, text='', bg=BG_HEADER, fg=ACCENT_CYAN, font=(MONO_FONT, 8, 'bold'), padx=6)
        self.excel_info_label._rasd_no_translate = True
        self.excel_info_label.pack(side='right', pady=3)
        tabs_cv = tk.Canvas(bot, bg=BG_HEADER, height=24, highlightthickness=0, borderwidth=0)
        tabs_cv._no_global_scroll = True
        tabs_cv.pack(side='left', fill='both', expand=True, padx=(2, 4))
        tabs_inner = tk.Frame(tabs_cv, bg=BG_HEADER)
        tabs_inner._rasd_natural_order = True
        tabs_cv.create_window((0, 0), window=tabs_inner, anchor='nw')
        tabs_inner.bind('<Configure>', lambda _e: tabs_cv.configure(scrollregion=(0, 0, max(tabs_inner.winfo_reqwidth(), tabs_cv.winfo_width()), 24)) if tabs_cv.winfo_exists() else None)
        tabs_cv.bind('<MouseWheel>', lambda e: (tabs_cv.xview_scroll(-1 if e.delta > 0 else 1, 'units'), 'break')[1])

        self._xl_tabs_canvas = tabs_cv
        self._xl_tabs_inner = tabs_inner
        self.excel_preview_frame = frame
        self.excel_visual_canvas = vcanvas
        return frame

    def _on_excel_cell_selected(self, addr, val):
        if hasattr(self, '_xl_addr_lbl') and self._xl_addr_lbl.winfo_exists():
            self._xl_addr_lbl.configure(text=addr)
        if hasattr(self, '_xl_formula_var'):
            self._xl_formula_var.set(val)

    def _render_sheet_tabs(self, names, active_sheet):
        inner = getattr(self, '_xl_tabs_inner', None)
        if not inner or not inner.winfo_exists():
            return
        for w in list(inner.winfo_children()):
            w.destroy()
        for name in names:
            is_act = (name == active_sheet)
            tab = tk.Button(
                inner,
                text=name,
                command=lambda s=name: self._select_excel_sheet_tab(s),
                bg=BG_PANEL if is_act else BG_HEADER,
                fg=ACCENT_MATRIX if is_act else FG_MUTED,
                activebackground=BG_SELECTED,
                activeforeground=ACCENT_MATRIX,
                relief='solid' if is_act else 'flat',
                borderwidth=1 if is_act else 0,
                font=(TERM_FONT, 8, 'bold' if is_act else 'normal'),
                padx=9,
                pady=2,
                cursor='hand2',
            )
            tab._rasd_no_translate = True
            tab.pack(side='left', padx=(2, 0), pady=1)

    def _select_excel_sheet_tab(self, sheet_name):
        if getattr(self, 'excel_sheet_name', None) == sheet_name:
            return
        if hasattr(self, 'excel_sheet_var'):
            self.excel_sheet_var.set(sheet_name)
        self.change_excel_sheet()

    def render_excel_visual_preview(self, path, meta, names, sheet_name, image, page, total, key=None):
        self.preview_image.grid_remove()
        frame = self.ensure_excel_preview_widgets()
        frame.grid()
        self.excel_preview_active = True
        self.excel_visual_active = True
        self.excel_sheet_box.configure(values=names)
        self.excel_sheet_var.set(sheet_name)
        self.excel_sheet_name = sheet_name
        self._render_sheet_tabs(names, sheet_name)
        self.excel_more_button.pack_forget()
        self._xl_formula_bar.grid_remove()
        self.excel_mode_button.configure(text='[جدول سريع]')
        self.excel_info_label.configure(text=f'{page + 1}/{total}')
        self.excel_grid.grid_remove()
        self.excel_visual_canvas.grid(row=2, column=0, sticky='nsew')
        self.preview_base = image
        self.preview_pan = [0, 0]
        self.paint_preview()
        self.preview_meta.configure(text=meta)

    def zoom_excel_preview(self, step):
        self.excel_font_size = min(15, max(7, getattr(self, 'excel_font_size', 9) + step))
        if hasattr(self, 'excel_grid') and self.excel_grid.winfo_exists():
            self.excel_grid.set_font_size(self.excel_font_size)

    def change_excel_sheet(self, e=None):
        p = self.selected_path()
        if not p:
            return
        self.excel_sheet_name = self.excel_sheet_var.get()
        self.preview_page = 0
        self.excel_row_limit = 200
        self.request_preview(p)

    def load_more_excel_rows(self):
        p = self.selected_path()
        if not p:
            return
        self.excel_row_limit = min(2000, getattr(self, 'excel_row_limit', 200) + 300)
        self.request_preview(p)

    def excel_column_name(self, index):
        return _col_letter(index)

    def format_excel_cell(self, value):
        if value is None:
            return ''
        if isinstance(value, datetime):
            return value.strftime('%Y-%m-%d %H:%M') if (value.hour or value.minute) else value.strftime('%Y-%m-%d')
        if isinstance(value, float):
            return f'{value:,.2f}'.rstrip('0').rstrip('.') if abs(value) >= 1000 or not value.is_integer() else str(int(value))
        return str(value).strip().replace('\n', ' ')

    def read_spreadsheet_preview(self, p, requested_sheet=None, row_limit=200):
        p = Path(p)
        ext = p.suffix.lower()
        rows = []
        names = ['بيانات']
        sheet_name = 'بيانات'
        start_row = 1
        total_rows = 0
        has_more = False
        merges = []
        col_widths_px = {}

        if not hasattr(self, '_last_excel_grid_meta'):
            self._last_excel_grid_meta = {}

        if ext == '.csv':
            raw = None
            for enc in ('utf-8-sig', 'cp1256', 'utf-8', 'latin-1'):
                try:
                    with p.open('r', encoding=enc, errors='strict', newline='') as f:
                        raw = list(csv.reader(f))
                    break
                except Exception:
                    continue
            if raw is None:
                with p.open('r', encoding='utf-8', errors='replace', newline='') as f:
                    raw = list(csv.reader(f))
            # احتفظ بأرقام الصفوف الحقيقية من الصف الأول حتى آخر صف غير فارغ
            last_non_empty = -1
            for idx, r in enumerate(raw):
                if any(str(x or '').strip() for x in r):
                    last_non_empty = idx
            if last_non_empty >= 0:
                usable = raw[:last_non_empty + 1]
                total_rows = len(usable)
                has_more = total_rows > row_limit
                rows = [[self.format_excel_cell(x) for x in r[:50]] for r in usable[:row_limit]]
            self._last_excel_grid_meta[(os.path.normcase(str(p)), sheet_name)] = {'merges': [], 'col_widths': {}}
            note = f'ملف CSV · {len(rows):,} صف'
            return names, sheet_name, rows, start_row, total_rows, has_more, note

        if ext == '.xls':
            try:
                import xlrd
            except ImportError:
                raise RuntimeError('مكتبة xlrd غير متاحة لمعاينة ملفات XLS القديمة')
            book = xlrd.open_workbook(str(p), on_demand=True, formatting_info=False)
            try:
                names = list(book.sheet_names()) or ['Sheet1']
                sheet_name = requested_sheet if requested_sheet in names else names[0]
                sh = book.sheet_by_name(sheet_name)
                try:
                    for rlo, rhi, clo, chi in getattr(sh, 'merged_cells', []) or []:
                        if rlo < row_limit and clo < 50:
                            merges.append((rlo + 1, clo + 1, min(rhi, row_limit), min(chi, 50)))
                except Exception:
                    pass
                max_scan = min(sh.nrows, 5000)
                last_non_empty = -1
                cached_rows = []
                for r_idx in range(max_scan):
                    vals = [sh.cell_value(r_idx, c_idx) for c_idx in range(min(sh.ncols, 50))]
                    if any(str(x or '').strip() for x in vals):
                        last_non_empty = r_idx
                    if r_idx < row_limit:
                        cached_rows.append([self.format_excel_cell(x) for x in vals])
                if last_non_empty >= 0:
                    total_rows = last_non_empty + 1
                    has_more = total_rows > row_limit
                    rows = cached_rows[:min(total_rows, row_limit)]
            finally:
                try:
                    book.release_resources()
                except Exception:
                    pass
            self._last_excel_grid_meta[(os.path.normcase(str(p)), sheet_name)] = {'merges': merges, 'col_widths': col_widths_px}
            return names, sheet_name, rows, start_row, total_rows, has_more, f'الشيت: {sheet_name} · {len(names)} شيت'

        if ext == '.xlsb':
            try:
                from pyxlsb import open_workbook as open_xlsb_workbook
            except ImportError:
                raise RuntimeError('مكتبة pyxlsb غير متاحة لمعاينة ملفات XLSB')
            with open_xlsb_workbook(str(p)) as wb:
                names = list(wb.sheets) or ['Sheet1']
                sheet_name = requested_sheet if requested_sheet in names else names[0]
                with wb.get_sheet(sheet_name) as sh:
                    last_non_empty = -1
                    cached_rows = []
                    for r_idx, row in enumerate(sh.rows()):
                        vals = [cell.v for cell in row[:50]]
                        if any(str(x or '').strip() for x in vals):
                            last_non_empty = r_idx
                        if r_idx < row_limit:
                            cached_rows.append([self.format_excel_cell(x) for x in vals])
                        if r_idx >= 5000:
                            break
                    if last_non_empty >= 0:
                        total_rows = last_non_empty + 1
                        has_more = total_rows > row_limit
                        rows = cached_rows[:min(total_rows, row_limit)]
            self._last_excel_grid_meta[(os.path.normcase(str(p)), sheet_name)] = {'merges': [], 'col_widths': {}}
            return names, sheet_name, rows, start_row, total_rows, has_more, f'الشيت: {sheet_name} · {len(names)} شيت'

        try:
            import openpyxl
        except ImportError:
            raise RuntimeError('مكتبة openpyxl غير متاحة لمعاينة ملفات Excel')

        use_rich = True
        try:
            if p.stat().st_size > 8 * 1024 * 1024:
                use_rich = False
        except OSError:
            use_rich = False

        wb = openpyxl.load_workbook(str(p), read_only=not use_rich, data_only=True)
        try:
            names = list(wb.sheetnames) or ['Sheet1']
            if requested_sheet in names:
                sheet_name = requested_sheet
            else:
                sheet_name = names[0]
                for candidate in names:
                    ws_try = wb[candidate]
                    if any(
                        any(x is not None and str(x).strip() != '' for x in r[:25])
                        for r in ws_try.iter_rows(min_row=1, max_row=40, max_col=25, values_only=True)
                    ):
                        sheet_name = candidate
                        break
            ws = wb[sheet_name]
            if use_rich:
                try:
                    for rng in ws.merged_cells.ranges:
                        if rng.min_row <= row_limit and rng.min_col <= 50:
                            merges.append((rng.min_row, rng.min_col, min(rng.max_row, row_limit), min(rng.max_col, 50)))
                except Exception:
                    pass
                try:
                    for col_key, dim in ws.column_dimensions.items():
                        if dim.width:
                            col_idx = openpyxl.utils.column_index_from_string(col_key)
                            if 1 <= col_idx <= 50:
                                col_widths_px[col_idx] = int(dim.width * 7.5 + 12)
                except Exception:
                    pass

            last_non_empty = 0
            cached_rows = []
            for r_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=5000, max_col=50, values_only=True), start=1):
                if any(x is not None and str(x).strip() != '' for x in row):
                    last_non_empty = r_idx
                if r_idx <= row_limit:
                    cached_rows.append([self.format_excel_cell(x) for x in row])
            if last_non_empty > 0:
                total_rows = last_non_empty
                has_more = total_rows > row_limit
                rows = cached_rows[:min(total_rows, row_limit)]
        finally:
            wb.close()

        self._last_excel_grid_meta[(os.path.normcase(str(p)), sheet_name)] = {
            'merges': merges,
            'col_widths': col_widths_px,
        }
        return names, sheet_name, rows, start_row, total_rows, has_more, f'الشيت: {sheet_name} · {len(names)} شيت'

    def _compute_max_col(self, rows, merges):
        max_col = 0
        for r in rows:
            last = 0
            for idx, val in enumerate(r):
                if str(val).strip() != '':
                    last = idx + 1
            max_col = max(max_col, last)
        for _r1, _c1, _r2, c2 in merges:
            max_col = max(max_col, c2)
        return max(1, min(max_col or 1, 50))

    def render_excel_preview(self, path, meta, names, sheet_name, rows, start_row, total_rows, has_more, key=None):
        self.preview_image.grid_remove()
        frame = self.ensure_excel_preview_widgets()
        frame.grid()
        self.excel_preview_active = True
        self.excel_visual_active = False
        if hasattr(self, 'excel_visual_canvas'):
            self.excel_visual_canvas.grid_remove()
        self._xl_formula_bar.grid(row=1, column=0, sticky='ew')
        self.excel_grid.grid(row=2, column=0, sticky='nsew')
        self.excel_mode_button.configure(text='[عرض Excel]')
        self.excel_sheet_box.configure(values=names)
        self.excel_sheet_var.set(sheet_name)
        self.excel_sheet_name = sheet_name
        self._render_sheet_tabs(names, sheet_name)
        if has_more:
            self.excel_more_button.pack(side='right', padx=2, pady=4)
        else:
            self.excel_more_button.pack_forget()

        gmeta = getattr(self, '_last_excel_grid_meta', {}).get((os.path.normcase(str(path)), sheet_name), {})
        merges = gmeta.get('merges', [])
        col_widths = gmeta.get('col_widths', {})
        max_col = self._compute_max_col(rows, merges)

        self._last_excel_render_data = (str(path), names, sheet_name, rows, start_row, total_rows, has_more, max_col, merges, col_widths)
        self.excel_grid.set_data(rows, start_row=start_row, max_col=max_col, merges=merges, col_widths_px=col_widths)
        shown = len(rows)
        self.excel_info_label.configure(
            text=f'{shown:,} × {max_col}' + (f' / {total_rows:,}' if total_rows > shown else '')
        )
        self.preview_meta.configure(text=meta)

    def open_excel_popout(self):
        """فتح نافذة مكبرة تفاعلية لمعاينة شيت Excel بالكامل دون مغادرة البرنامج."""
        p = self.selected_path()
        if not p:
            return
        data = getattr(self, '_last_excel_render_data', None)
        if not data:
            names, sheet_name, rows, start_row, total_rows, has_more, _note = self.read_spreadsheet_preview(
                p, getattr(self, 'excel_sheet_name', None), max(300, getattr(self, 'excel_row_limit', 200))
            )
            gmeta = getattr(self, '_last_excel_grid_meta', {}).get((os.path.normcase(str(p)), sheet_name), {})
            merges = gmeta.get('merges', [])
            col_widths = gmeta.get('col_widths', {})
            max_col = self._compute_max_col(rows, merges)
        else:
            _path_s, names, sheet_name, rows, start_row, total_rows, has_more, max_col, merges, col_widths = data

        win = tk.Toplevel(self)
        win._rasd_natural_layout = True
        win.title(f'Excel Fast View // {p.name}')
        win.configure(bg=BG_VOID)
        win.transient(self)
        w, h = 1140, 720
        sx = max(0, self.winfo_rootx() + (self.winfo_width() - w) // 2)
        sy = max(0, self.winfo_rooty() + (self.winfo_height() - h) // 2)
        win.geometry(f'{w}x{h}+{sx}+{sy}')

        top = tk.Frame(win, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        top._rasd_natural_order = True
        top.pack(fill='x', padx=8, pady=(8, 0))
        tk.Label(top, text=f' {p.name}', bg=BG_HEADER, fg=ACCENT_MATRIX, font=(TERM_FONT, 10, 'bold')).pack(side='left', padx=8, pady=6)
        pop_info = tk.Label(top, text='', bg=BG_HEADER, fg=ACCENT_CYAN, font=(MONO_FONT, 9, 'bold'))
        pop_info.pack(side='right', padx=10)

        fbar = tk.Frame(win, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        fbar._rasd_natural_order = True
        fbar.pack(fill='x', padx=8, pady=(4, 0))
        addr_lbl = tk.Label(fbar, text='A1', width=6, bg=BG_HEADER, fg=ACCENT_MATRIX, font=(MONO_FONT, 9, 'bold'), padx=6, pady=4)
        addr_lbl.pack(side='left')
        f_var = tk.StringVar(value='')
        tk.Entry(fbar, textvariable=f_var, state='readonly', readonlybackground=BG_VOID, fg=FG_PRIMARY, relief='flat', borderwidth=0, font=(TERM_FONT, 10)).pack(side='left', fill='x', expand=True, padx=8)
        find_var = tk.StringVar(value='')
        find_entry = tk.Entry(fbar, textvariable=find_var, width=20, bg=BG_PANEL, fg=FG_PRIMARY, insertbackground=ACCENT_MATRIX, relief='solid', borderwidth=1, font=(TERM_FONT, 9))
        find_entry.pack(side='right', padx=6, pady=4)
        find_cnt = tk.Label(fbar, text='', bg=BG_VOID, fg=ACCENT_AMBER, font=(MONO_FONT, 9), padx=4)
        find_cnt.pack(side='right')
        tk.Label(fbar, text='🔍', bg=BG_VOID, fg=FG_MUTED, font=(TERM_FONT, 9)).pack(side='right')

        grid = ExcelGridWidget(
            win,
            font_size=max(10, getattr(self, 'excel_font_size', 9)),
            on_select=lambda a, v: (addr_lbl.configure(text=a), f_var.set(v)),
        )
        grid.pack(fill='both', expand=True, padx=8, pady=4)

        def _pop_find(step=1):
            idx, tot = grid.find_text(find_var.get(), step=step)
            find_cnt.configure(text=f'{idx}/{tot}' if tot else ('0' if find_var.get().strip() else ''))

        find_entry.bind('<Return>', lambda _e: (_pop_find(1), 'break')[1])
        find_var.trace_add('write', lambda *_: _pop_find(0))

        bot = tk.Frame(win, bg=BG_HEADER, height=30)
        bot._rasd_natural_order = True
        bot.pack(fill='x', padx=8, pady=(0, 8))
        bot.pack_propagate(False)

        def _load_sheet(sname, limit=500):
            _ns, sn, rws, sr, tr_cnt, hm, _nt = self.read_spreadsheet_preview(p, sname, limit)
            gm = getattr(self, '_last_excel_grid_meta', {}).get((os.path.normcase(str(p)), sn), {})
            mgs = gm.get('merges', [])
            cws = gm.get('col_widths', {})
            mc = self._compute_max_col(rws, mgs)
            grid.set_data(rws, start_row=sr, max_col=mc, merges=mgs, col_widths_px=cws)
            pop_info.configure(text=f'{sn} · {len(rws):,} × {mc}' + (f' / {tr_cnt:,}' if tr_cnt > len(rws) else ''))
            for w in list(bot.winfo_children()):
                w.destroy()
            for n in _ns:
                act = (n == sn)
                tk.Button(
                    bot, text=n, command=lambda s=n: _load_sheet(s, limit),
                    bg=BG_PANEL if act else BG_HEADER, fg=ACCENT_MATRIX if act else FG_MUTED,
                    relief='solid' if act else 'flat', borderwidth=1 if act else 0,
                    font=(TERM_FONT, 9, 'bold' if act else 'normal'), padx=10, pady=2, cursor='hand2',
                ).pack(side='left', padx=2, pady=2)
            if hm:
                tk.Button(
                    bot, text='[＋ تحميل المزيد]', command=lambda: _load_sheet(sn, min(2000, limit + 500)),
                    bg=BG_PANEL, fg=ACCENT_CYAN, relief='solid', borderwidth=1, font=(TERM_FONT, 8, 'bold'), padx=8, pady=2, cursor='hand2',
                ).pack(side='right', padx=6, pady=2)

        _load_sheet(sheet_name, max(400, getattr(self, 'excel_row_limit', 200)))
        win.bind('<Escape>', lambda _e: win.destroy())
