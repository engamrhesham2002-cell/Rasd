# Rasd v0.46 - Strata-Style Miller Columns Layout & Geometry Engine
"""Pure, deterministic layout math for the Three-Slot Strata Miller Columns architecture.

No Tkinter dependency: every invariant (zero-jitter reserved Right Pane,
visibility priority, minimal horizontal scroll, narrow-window preview hide/restore,
and column width clamping) can be unit-tested directly and shared by the UI widget.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Sequence

# ---------------------------------------------------------------------------
# Spec Constants
# ---------------------------------------------------------------------------
STANDARD_COLUMN_WIDTH: int = 300
PREVIEW_MIN_WIDTH: int = 300
NARROW_PREVIEW_HIDE_THRESHOLD: int = 240
MAX_VISIBLE_COLUMNS: int = 3
DIVIDER_WIDTH: int = 1
HIT_ZONE_HALF: int = 6

COLUMN_ANIM_MS: int = 220
PREVIEW_SLIDE_MS: int = 260


def ease_out_cubic(t: float) -> float:
    """Smooth deceleration curve for column/preview transitions."""
    t = max(0.0, min(1.0, float(t)))
    inv = 1.0 - t
    return 1.0 - (inv * inv * inv)


def compute_max_column_width(
    container_width: int,
    sidebar_width: int = 0,
    preview_min_width: int = PREVIEW_MIN_WIDTH,
    divider_width: int = DIVIDER_WIDTH,
) -> int:
    """Column max width = visible browser area minus sidebar minus preview min and divider (never < 300)."""
    available = int(container_width) - int(sidebar_width) - int(preview_min_width) - int(divider_width)
    return max(STANDARD_COLUMN_WIDTH, available)


def clamp_column_width(
    width: int,
    container_width: int,
    sidebar_width: int = 0,
    preview_min_width: int = PREVIEW_MIN_WIDTH,
    divider_width: int = DIVIDER_WIDTH,
) -> int:
    """Clamp a column width to [STANDARD_COLUMN_WIDTH, max_column_width]."""
    max_w = compute_max_column_width(
        container_width=container_width,
        sidebar_width=sidebar_width,
        preview_min_width=preview_min_width,
        divider_width=divider_width,
    )
    return max(STANDARD_COLUMN_WIDTH, min(int(width), max_w))


@dataclass(frozen=True)
class ColumnRect:
    """Geometry of a single Miller column in strip and viewport coordinates."""
    index: int
    strip_x: int
    width: int
    screen_x: int
    visible_left: int
    visible_right: int
    clipped_left: bool
    clipped_right: bool

    @property
    def strip_right(self) -> int:
        return self.strip_x + self.width

    @property
    def visible_width(self) -> int:
        return max(0, self.visible_right - self.visible_left)


@dataclass(frozen=True)
class LayoutSnapshot:
    """Complete computed geometry for all three Strata slots."""
    container_width: int
    sidebar_width: int
    browser_width: int

    # Slot 2 (Columns Viewport)
    viewport_x: int
    viewport_width: int
    scroll_x: int
    strip_total_width: int

    # Slot 3 (Right Pane / Preview Drawer)
    right_pane_x: int
    right_pane_width: int
    reserved_right_width: int
    divider_x: int
    right_pane_lent_to_child: bool
    preview_content_visible: bool
    narrow_preview_hidden: bool

    # Per-column rects
    columns: List[ColumnRect] = field(default_factory=list)
    focused_col: int = 0


def compute_column_strip_positions(
    column_widths: Sequence[int],
    divider_width: int = DIVIDER_WIDTH,
) -> List[tuple[int, int]]:
    """Return list of (strip_x, width) for each column separated by divider_width."""
    positions: List[tuple[int, int]] = []
    x = 0
    for idx, w in enumerate(column_widths):
        w_int = max(0, int(w))
        if idx > 0:
            x += divider_width
        positions.append((x, w_int))
        x += w_int
    return positions


def compute_reserved_right_width(
    browser_width: int,
    column_widths: Sequence[int],
    focused_col: int,
    session_preview_min_width: int = PREVIEW_MIN_WIDTH,
    preview_reserved: bool = True,
    preview_dismissed: bool = False,
    focused_is_folder: bool = False,
    has_selected_file: bool = True,
    divider_width: int = DIVIDER_WIDTH,
    scroll_x: int = 0,
    max_visible_columns: int = MAX_VISIBLE_COLUMNS,
) -> int:
    """Compute the Right Pane slot width (before lending to a child column).

    Rules:
    - If preview_reserved is False and (preview_dismissed or focused_is_folder or not has_selected_file), slot is 0.
    - Otherwise:
      - Columns Viewport never expands beyond `max_visible_columns` (default 3) columns,
        so Right Pane always keeps generous, stable room as you navigate deeper.
      - If visible columns up to focused_col leave free space beyond manual_min, Right Pane
        expands to fill the free space (no gap).
      - Once columns need space (narrower windows), Right Pane stays at manual_min while
        Columns Viewport absorbs window width changes.
      - If window is too narrow to hold focused_col + divider + manual_min, Right Pane
        shrinks below manual_min so focused_col remains 100% visible.
    """
    if browser_width <= 0 or not column_widths:
        return 0
    if not preview_reserved and (preview_dismissed or focused_is_folder or not has_selected_file):
        return 0

    f_idx = max(0, min(int(focused_col), len(column_widths) - 1))
    positions = compute_column_strip_positions(column_widths, divider_width)
    focused_strip_x, focused_w = positions[f_idx]
    focused_strip_right = focused_strip_x + focused_w

    visible_cols_end = max(focused_w, focused_strip_right - max(0, int(scroll_x)))
    if max_visible_columns > 0:
        first_idx = max(0, f_idx - (int(max_visible_columns) - 1))
        window_width = focused_strip_right - positions[first_idx][0]
        cols_end = min(visible_cols_end, window_width)
    else:
        cols_end = visible_cols_end

    manual_min = max(PREVIEW_MIN_WIDTH, int(session_preview_min_width))
    max_for_focused = max(0, browser_width - focused_w - divider_width)

    if cols_end + divider_width + manual_min <= browser_width:
        return max(0, browser_width - cols_end - divider_width)
    return min(manual_min, max_for_focused)


def compute_sliding_window_scroll(
    current_scroll_x: int,
    browser_width: int,
    column_widths: Sequence[int],
    focused_col: int,
    reserved_right_width: int,
    *,
    focused_is_folder: bool = False,
    max_visible_columns: int = MAX_VISIBLE_COLUMNS,
    divider_width: int = DIVIDER_WIDTH,
) -> int:
    """Compute horizontal scroll enforcing the max-visible-columns sliding window.

    - Caps visible columns to at most `max_visible_columns` (default 3) by scrolling
      older leftmost columns completely out of view as you navigate deeper.
    - When navigating back (Left / clicking earlier column), smoothly scrolls left
      so previously hidden earlier columns reappear.
    - Always guarantees `focused_col` is 100% visible beside the reserved Right Pane.
    """
    if not column_widths or browser_width <= 0:
        return 0

    f_idx = max(0, min(int(focused_col), len(column_widths) - 1))
    positions = compute_column_strip_positions(column_widths, divider_width)
    f_left, f_w = positions[f_idx]
    f_right = f_left + f_w

    # Cap navigated columns in the Columns Viewport to `max_visible_columns` (default 3)
    # so clicking the leftmost visible column makes it the 3rd (last) navigated column
    # and reveals the 2 parent columns behind it, while the child column (if folder)
    # occupies the Right Pane slot with zero horizontal jitter.
    if max_visible_columns > 0:
        first_visible_idx = max(0, f_idx - (int(max_visible_columns) - 1))
        scroll_x = positions[first_visible_idx][0]
    else:
        scroll_x = max(0, int(current_scroll_x))

    if reserved_right_width > 0:
        focus_band = max(f_w, browser_width - reserved_right_width - divider_width)
    else:
        focus_band = max(f_w, browser_width)

    if f_left < scroll_x:
        scroll_x = f_left
    elif f_right > scroll_x + focus_band:
        scroll_x = f_right - focus_band

    return max(0, scroll_x)


def compute_minimal_scroll_for_focus(
    current_scroll_x: int,
    browser_width: int,
    column_widths: Sequence[int],
    focused_col: int,
    reserved_right_width: int,
    divider_width: int = DIVIDER_WIDTH,
) -> int:
    """Compute minimal horizontal scroll so focused_col is 100% visible beside reserved Right Pane.

    If focused_col is already fully visible within [scroll_x, scroll_x + focus_band_width],
    returns current_scroll_x unchanged.
    """
    if not column_widths or browser_width <= 0:
        return 0

    f_idx = max(0, min(int(focused_col), len(column_widths) - 1))
    positions = compute_column_strip_positions(column_widths, divider_width)
    f_left, f_w = positions[f_idx]
    f_right = f_left + f_w

    if reserved_right_width > 0:
        focus_band = max(f_w, browser_width - reserved_right_width - divider_width)
    else:
        focus_band = max(f_w, browser_width)

    scroll_x = max(0, int(current_scroll_x))

    # Minimal scroll left if focused column starts left of viewport
    if f_left < scroll_x:
        scroll_x = f_left
    # Minimal scroll right if focused column extends past focus band
    elif f_right > scroll_x + focus_band:
        scroll_x = f_right - focus_band

    return max(0, scroll_x)


def compute_scroll_to_reveal_column(
    current_scroll_x: int,
    browser_width: int,
    column_widths: Sequence[int],
    target_col: int,
    reserved_right_width: int,
    divider_width: int = DIVIDER_WIDTH,
) -> int:
    """Scroll minimally to fully reveal a clipped parent (or any) column."""
    return compute_minimal_scroll_for_focus(
        current_scroll_x=current_scroll_x,
        browser_width=browser_width,
        column_widths=column_widths,
        focused_col=target_col,
        reserved_right_width=reserved_right_width,
        divider_width=divider_width,
    )


def compute_layout(
    container_width: int,
    sidebar_width: int,
    column_widths: Sequence[int],
    focused_col: int,
    scroll_x: int,
    *,
    focused_is_folder: bool = False,
    has_selected_file: bool = False,
    preview_reserved: bool = True,
    preview_dismissed: bool = False,
    session_preview_min_width: int = PREVIEW_MIN_WIDTH,
    divider_width: int = DIVIDER_WIDTH,
    auto_scroll: bool = False,
    max_visible_columns: int = MAX_VISIBLE_COLUMNS,
) -> LayoutSnapshot:
    """Compute the full Three-Slot Strata Miller Columns layout snapshot.

    Zero-jitter invariant:
    - When `auto_scroll=False` (e.g., Up/Down selection changes inside focused_col),
      `scroll_x` is NEVER modified.
    - When `focused_is_folder=True`, Right Pane lends its exact width (+ divider)
      to the Columns Viewport so the trailing child column appears at the exact
      same X coordinate where the Right Pane stood, and `focused_col`'s screen X
      is 100% invariant.
    """
    container_w = max(0, int(container_width))
    side_w = max(0, min(int(sidebar_width), container_w))
    browser_w = max(0, container_w - side_w)

    if not column_widths:
        reserved_w = max(0, min(max(PREVIEW_MIN_WIDTH, session_preview_min_width), browser_w)) if preview_reserved else 0
        vp_w = max(0, browser_w - reserved_w - (divider_width if reserved_w > 0 else 0))
        return LayoutSnapshot(
            container_width=container_w,
            sidebar_width=side_w,
            browser_width=browser_w,
            viewport_x=side_w,
            viewport_width=vp_w,
            scroll_x=0,
            strip_total_width=0,
            right_pane_x=side_w + vp_w + (divider_width if reserved_w > 0 else 0),
            right_pane_width=reserved_w,
            reserved_right_width=reserved_w,
            divider_x=side_w + vp_w,
            right_pane_lent_to_child=False,
            preview_content_visible=False,
            narrow_preview_hidden=(reserved_w < NARROW_PREVIEW_HIDE_THRESHOLD) if preview_reserved else False,
            columns=[],
            focused_col=0,
        )

    f_idx = max(0, min(int(focused_col), len(column_widths) - 1))
    positions = compute_column_strip_positions(column_widths, divider_width)
    strip_total_w = positions[-1][0] + positions[-1][1]

    new_scroll_x = max(0, int(scroll_x))
    reserved_w = compute_reserved_right_width(
        browser_width=browser_w,
        column_widths=column_widths,
        focused_col=f_idx,
        session_preview_min_width=session_preview_min_width,
        preview_reserved=preview_reserved,
        preview_dismissed=preview_dismissed,
        focused_is_folder=focused_is_folder,
        has_selected_file=has_selected_file,
        divider_width=divider_width,
        # When auto_scroll=True, ignore stale scroll_x so the sliding window can
        # smoothly unscroll left on widen/ascend instead of staying pinned.
        scroll_x=0 if auto_scroll else new_scroll_x,
        max_visible_columns=max_visible_columns,
    )

    if auto_scroll:
        new_scroll_x = compute_sliding_window_scroll(
            current_scroll_x=new_scroll_x,
            browser_width=browser_w,
            column_widths=column_widths,
            focused_col=f_idx,
            reserved_right_width=reserved_w,
            focused_is_folder=focused_is_folder,
            max_visible_columns=max_visible_columns,
            divider_width=divider_width,
        )
        # Recompute reserved_w against the updated sliding-window scroll_x so Right Pane
        # aligns flush with focused_col's right edge (zero gap / zero overlap).
        reserved_w = compute_reserved_right_width(
            browser_width=browser_w,
            column_widths=column_widths,
            focused_col=f_idx,
            session_preview_min_width=session_preview_min_width,
            preview_reserved=preview_reserved,
            preview_dismissed=preview_dismissed,
            focused_is_folder=focused_is_folder,
            has_selected_file=has_selected_file,
            divider_width=divider_width,
            scroll_x=new_scroll_x,
            max_visible_columns=max_visible_columns,
        )
    else:
        # On pure Up/Down selection changes, focused_col and browser_w didn't change so
        # scroll_x remains identical (zero-jitter invariant).
        pass

    # Lending contract:
    # If focused item is a folder, Right Pane lends its exact width to Columns Viewport
    # so the child column renders in that exact X region without moving focused_col.
    right_pane_lent = bool(focused_is_folder)

    if right_pane_lent:
        right_pane_w = 0
        if max_visible_columns > 0 and f_idx + 1 < len(column_widths):
            child_sx, child_w = positions[f_idx + 1]
            lent_end = max(positions[f_idx][1], (child_sx + child_w) - new_scroll_x)
            viewport_w = min(browser_w, lent_end)
        else:
            viewport_w = browser_w
        divider_x = side_w + viewport_w
        right_pane_x = side_w + viewport_w
        narrow_hidden = False
        preview_visible = False
    else:
        if reserved_w > 0:
            right_pane_w = reserved_w
            viewport_w = max(0, browser_w - right_pane_w - divider_width)
            divider_x = side_w + viewport_w
            right_pane_x = divider_x + divider_width
        else:
            right_pane_w = 0
            if max_visible_columns > 0:
                f_sx, f_w = positions[f_idx]
                max_vp = max(f_w, (f_sx + f_w) - new_scroll_x)
                viewport_w = min(browser_w, max_vp)
            else:
                viewport_w = browser_w
            divider_x = side_w + viewport_w
            right_pane_x = side_w + viewport_w

        narrow_hidden = bool(
            preview_reserved and right_pane_w < NARROW_PREVIEW_HIDE_THRESHOLD
        ) or bool(
            (not preview_reserved) and has_selected_file and (not preview_dismissed) and right_pane_w < NARROW_PREVIEW_HIDE_THRESHOLD
        )

        preview_visible = bool(
            has_selected_file
            and (not preview_dismissed)
            and (not narrow_hidden)
            and right_pane_w >= NARROW_PREVIEW_HIDE_THRESHOLD
        )

    # Build per-column rects in container screen coordinates
    col_rects: List[ColumnRect] = []
    vp_left = side_w
    vp_right = side_w + viewport_w
    for idx, (sx, w) in enumerate(positions):
        scr_x = side_w + sx - new_scroll_x
        scr_r = scr_x + w
        vis_l = max(vp_left, scr_x)
        vis_r = min(vp_right, scr_r)
        col_rects.append(
            ColumnRect(
                index=idx,
                strip_x=sx,
                width=w,
                screen_x=scr_x,
                visible_left=vis_l,
                visible_right=max(vis_l, vis_r),
                clipped_left=scr_x < vp_left,
                clipped_right=scr_r > vp_right,
            )
        )

    return LayoutSnapshot(
        container_width=container_w,
        sidebar_width=side_w,
        browser_width=browser_w,
        viewport_x=vp_left,
        viewport_width=viewport_w,
        scroll_x=new_scroll_x,
        strip_total_width=strip_total_w,
        right_pane_x=right_pane_x,
        right_pane_width=right_pane_w,
        reserved_right_width=reserved_w,
        divider_x=divider_x,
        right_pane_lent_to_child=right_pane_lent,
        preview_content_visible=preview_visible,
        narrow_preview_hidden=narrow_hidden,
        columns=col_rects,
        focused_col=f_idx,
    )
