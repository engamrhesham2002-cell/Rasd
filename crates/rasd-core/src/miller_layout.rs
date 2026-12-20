//! Deterministic Strata sliding-window Miller Columns layout math.
//!
//! Pure geometry: shared by the Rust core tests and mirrored by the frontend so
//! the active column never jitters when selection changes vertically. The same
//! engine serves both the compact Docked mode (`max_visible_columns = 3`) and the
//! full-width Floating-Preview mode (`max_visible_columns = 3..=6`, Stitch shows
//! `Cols X-Y / max 6`).
//!
//! Invariants:
//! - Column width is clamped to `[MIN_COLUMN_WIDTH, MAX_COLUMN_WIDTH]` (300..=900).
//! - At most `max_visible_columns` navigated columns fit in the viewport; older
//!   ancestors scroll out to the left as the user descends.
//! - `focused_col` is always 100% visible beside the reserved Right Pane.
//! - When the focused item is a folder, the Right Pane lends its exact width to
//!   the child column so the child appears where the preview pane stood.
//! - Pure Up/Down selection changes (`auto_scroll = false`) never modify `scroll_x`.

use serde::{Deserialize, Serialize};

pub const MIN_COLUMN_WIDTH: i32 = 300;
/// Stitch / spec hard ceiling for a Miller column width.
pub const MAX_COLUMN_WIDTH: i32 = 900;
pub const STANDARD_COLUMN_WIDTH: i32 = 300;
pub const PREVIEW_MIN_WIDTH: i32 = 300;
pub const NARROW_PREVIEW_HIDE_THRESHOLD: i32 = 240;
/// Default compact (Docked) mode.
pub const DEFAULT_MAX_VISIBLE_COLUMNS: usize = 3;
/// Stitch full-width floating-preview maximum.
pub const WIDE_MAX_VISIBLE_COLUMNS: usize = 6;
pub const DIVIDER_WIDTH: i32 = 1;

pub type MillerResult<T> = Result<T, String>;

/// Clamps a requested column width to the spec's `[300, 900]` band.
pub fn clamp_column_width(requested: i32) -> i32 {
    requested.clamp(MIN_COLUMN_WIDTH, MAX_COLUMN_WIDTH)
}

/// Clamps a column width to the visible browser area while preserving the spec band.
/// `requested` is first clamped to `[300, 900]`; `available` can only shrink the
/// column down to `MIN_COLUMN_WIDTH` (the viewport scrolls horizontally instead).
pub fn clamp_column_width_to_viewport(requested: i32, available: i32) -> i32 {
    let spec = clamp_column_width(requested);
    if available <= 0 {
        return spec;
    }
    spec.min(available.max(MIN_COLUMN_WIDTH))
}

pub fn clamp_max_visible_columns(value: usize) -> usize {
    value.clamp(1, WIDE_MAX_VISIBLE_COLUMNS)
}

/// Effective maximum visible columns for a preview mode: Docked defaults to 3,
/// Floating mode allows the configurable 3..=6 (Stitch max 6).
pub fn effective_max_columns(preview_mode: &str, configured: usize) -> usize {
    let clamped = clamp_max_visible_columns(configured);
    if preview_mode.eq_ignore_ascii_case("docked") {
        DEFAULT_MAX_VISIBLE_COLUMNS.min(clamped)
    } else {
        clamped
    }
}

pub fn ease_out_cubic(t: f64) -> f64 {
    let t = t.clamp(0.0, 1.0);
    let inv = 1.0 - t;
    1.0 - inv * inv * inv
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ColumnRect {
    pub index: usize,
    pub strip_x: i32,
    pub width: i32,
    pub screen_x: i32,
    pub visible_left: i32,
    pub visible_right: i32,
    pub clipped_left: bool,
    pub clipped_right: bool,
}

impl ColumnRect {
    pub fn strip_right(&self) -> i32 {
        self.strip_x + self.width
    }
    pub fn visible_width(&self) -> i32 {
        (self.visible_right - self.visible_left).max(0)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct LayoutSnapshot {
    pub container_width: i32,
    pub sidebar_width: i32,
    pub browser_width: i32,
    pub viewport_x: i32,
    pub viewport_width: i32,
    pub scroll_x: i32,
    pub strip_total_width: i32,
    pub right_pane_x: i32,
    pub right_pane_width: i32,
    pub reserved_right_width: i32,
    pub divider_x: i32,
    pub right_pane_lent_to_child: bool,
    pub preview_content_visible: bool,
    pub narrow_preview_hidden: bool,
    pub columns: Vec<ColumnRect>,
    pub focused_col: usize,
    pub max_visible_columns: usize,
}

/// Returns `(strip_x, width)` for every column separated by `divider_width`.
pub fn compute_column_strip_positions(column_widths: &[i32], divider_width: i32) -> Vec<(i32, i32)> {
    let mut out = Vec::with_capacity(column_widths.len());
    let mut x = 0;
    for (idx, raw) in column_widths.iter().enumerate() {
        let w = (*raw).max(0);
        if idx > 0 {
            x += divider_width;
        }
        out.push((x, w));
        x += w;
    }
    out
}

#[derive(Debug, Clone, Copy)]
pub struct LayoutOptions {
    pub focused_is_folder: bool,
    pub has_selected_file: bool,
    pub preview_reserved: bool,
    pub preview_dismissed: bool,
    pub session_preview_min_width: i32,
    pub divider_width: i32,
    pub auto_scroll: bool,
    pub max_visible_columns: usize,
}

impl Default for LayoutOptions {
    fn default() -> Self {
        Self {
            focused_is_folder: false,
            has_selected_file: false,
            preview_reserved: true,
            preview_dismissed: false,
            session_preview_min_width: PREVIEW_MIN_WIDTH,
            divider_width: DIVIDER_WIDTH,
            auto_scroll: false,
            max_visible_columns: DEFAULT_MAX_VISIBLE_COLUMNS,
        }
    }
}

/// Computes the Right Pane slot width before lending it to a child column.
#[allow(clippy::too_many_arguments)]
pub fn compute_reserved_right_width(
    browser_width: i32,
    column_widths: &[i32],
    focused_col: usize,
    session_preview_min_width: i32,
    preview_reserved: bool,
    preview_dismissed: bool,
    focused_is_folder: bool,
    has_selected_file: bool,
    divider_width: i32,
    scroll_x: i32,
    max_visible_columns: usize,
) -> i32 {
    if browser_width <= 0 || column_widths.is_empty() {
        return 0;
    }
    if !preview_reserved && (preview_dismissed || focused_is_folder || !has_selected_file) {
        return 0;
    }
    let f_idx = focused_col.min(column_widths.len() - 1);
    let positions = compute_column_strip_positions(column_widths, divider_width);
    let (focused_strip_x, focused_w) = positions[f_idx];
    let focused_strip_right = focused_strip_x + focused_w;

    let visible_cols_end = focused_w.max(focused_strip_right - scroll_x.max(0));
    let cols_end = if max_visible_columns > 0 {
        let first_idx = f_idx.saturating_sub(max_visible_columns - 1);
        let window_width = focused_strip_right - positions[first_idx].0;
        visible_cols_end.min(window_width)
    } else {
        visible_cols_end
    };

    let manual_min = PREVIEW_MIN_WIDTH.max(session_preview_min_width);
    let max_for_focused = (browser_width - focused_w - divider_width).max(0);
    if cols_end + divider_width + manual_min <= browser_width {
        (browser_width - cols_end - divider_width).max(0)
    } else {
        manual_min.min(max_for_focused)
    }
}

/// Sliding-window horizontal scroll capped to `max_visible_columns`.
#[allow(clippy::too_many_arguments)]
pub fn compute_sliding_window_scroll(
    current_scroll_x: i32,
    browser_width: i32,
    column_widths: &[i32],
    focused_col: usize,
    reserved_right_width: i32,
    max_visible_columns: usize,
    divider_width: i32,
) -> i32 {
    if column_widths.is_empty() || browser_width <= 0 {
        return 0;
    }
    let f_idx = focused_col.min(column_widths.len() - 1);
    let positions = compute_column_strip_positions(column_widths, divider_width);
    let (f_left, f_w) = positions[f_idx];
    let f_right = f_left + f_w;

    let mut scroll_x = if max_visible_columns > 0 {
        let first_visible_idx = f_idx.saturating_sub(max_visible_columns - 1);
        positions[first_visible_idx].0
    } else {
        current_scroll_x.max(0)
    };

    let focus_band = if reserved_right_width > 0 {
        f_w.max(browser_width - reserved_right_width - divider_width)
    } else {
        f_w.max(browser_width)
    };

    if f_left < scroll_x {
        scroll_x = f_left;
    } else if f_right > scroll_x + focus_band {
        scroll_x = f_right - focus_band;
    }
    scroll_x.max(0)
}

/// Minimal horizontal scroll so `focused_col` is fully visible beside the Right Pane.
pub fn compute_minimal_scroll_for_focus(
    current_scroll_x: i32,
    browser_width: i32,
    column_widths: &[i32],
    focused_col: usize,
    reserved_right_width: i32,
    divider_width: i32,
) -> i32 {
    if column_widths.is_empty() || browser_width <= 0 {
        return 0;
    }
    let f_idx = focused_col.min(column_widths.len() - 1);
    let positions = compute_column_strip_positions(column_widths, divider_width);
    let (f_left, f_w) = positions[f_idx];
    let f_right = f_left + f_w;
    let focus_band = if reserved_right_width > 0 {
        f_w.max(browser_width - reserved_right_width - divider_width)
    } else {
        f_w.max(browser_width)
    };
    let mut scroll_x = current_scroll_x.max(0);
    if f_left < scroll_x {
        scroll_x = f_left;
    } else if f_right > scroll_x + focus_band {
        scroll_x = f_right - focus_band;
    }
    scroll_x.max(0)
}

/// Computes the complete Three-Slot Strata layout snapshot.
pub fn compute_layout(
    container_width: i32,
    sidebar_width: i32,
    column_widths: &[i32],
    focused_col: usize,
    scroll_x: i32,
    opts: LayoutOptions,
) -> LayoutSnapshot {
    let container_w = container_width.max(0);
    let side_w = sidebar_width.max(0).min(container_w);
    let browser_w = (container_w - side_w).max(0);
    let max_cols = clamp_max_visible_columns(opts.max_visible_columns);
    let div = opts.divider_width.max(0);
    let preview_min = PREVIEW_MIN_WIDTH.max(opts.session_preview_min_width);

    if column_widths.is_empty() {
        let reserved_w = if opts.preview_reserved {
            preview_min.min(browser_w).max(0)
        } else {
            0
        };
        let vp_w = (browser_w - reserved_w - if reserved_w > 0 { div } else { 0 }).max(0);
        return LayoutSnapshot {
            container_width: container_w,
            sidebar_width: side_w,
            browser_width: browser_w,
            viewport_x: side_w,
            viewport_width: vp_w,
            scroll_x: 0,
            strip_total_width: 0,
            right_pane_x: side_w + vp_w + if reserved_w > 0 { div } else { 0 },
            right_pane_width: reserved_w,
            reserved_right_width: reserved_w,
            divider_x: side_w + vp_w,
            right_pane_lent_to_child: false,
            preview_content_visible: false,
            narrow_preview_hidden: opts.preview_reserved && reserved_w < NARROW_PREVIEW_HIDE_THRESHOLD,
            columns: Vec::new(),
            focused_col: 0,
            max_visible_columns: max_cols,
        };
    }

    let f_idx = focused_col.min(column_widths.len() - 1);
    let positions = compute_column_strip_positions(column_widths, div);
    let strip_total_w = positions[positions.len() - 1].0 + positions[positions.len() - 1].1;

    let mut new_scroll_x = scroll_x.max(0);
    let mut reserved_w = compute_reserved_right_width(
        browser_w,
        column_widths,
        f_idx,
        opts.session_preview_min_width,
        opts.preview_reserved,
        opts.preview_dismissed,
        opts.focused_is_folder,
        opts.has_selected_file,
        div,
        if opts.auto_scroll { 0 } else { new_scroll_x },
        max_cols,
    );

    if opts.auto_scroll {
        new_scroll_x = compute_sliding_window_scroll(
            new_scroll_x,
            browser_w,
            column_widths,
            f_idx,
            reserved_w,
            max_cols,
            div,
        );
        reserved_w = compute_reserved_right_width(
            browser_w,
            column_widths,
            f_idx,
            opts.session_preview_min_width,
            opts.preview_reserved,
            opts.preview_dismissed,
            opts.focused_is_folder,
            opts.has_selected_file,
            div,
            new_scroll_x,
            max_cols,
        );
    }

    let right_pane_lent = opts.focused_is_folder;
    let (viewport_w, right_pane_w, divider_x, right_pane_x, narrow_hidden, preview_visible) =
        if right_pane_lent {
            let vp = if max_cols > 0 && f_idx + 1 < column_widths.len() {
                let (child_sx, child_w) = positions[f_idx + 1];
                let lent_end = positions[f_idx].1.max((child_sx + child_w) - new_scroll_x);
                browser_w.min(lent_end)
            } else {
                browser_w
            };
            (vp, 0, side_w + vp, side_w + vp, false, false)
        } else {
            let (vp, rp, dx, rpx) = if reserved_w > 0 {
                let vp = (browser_w - reserved_w - div).max(0);
                let dx = side_w + vp;
                (vp, reserved_w, dx, dx + div)
            } else {
                let vp = if max_cols > 0 {
                    let (f_sx, f_w) = positions[f_idx];
                    let max_vp = f_w.max((f_sx + f_w) - new_scroll_x);
                    browser_w.min(max_vp)
                } else {
                    browser_w
                };
                (vp, 0, side_w + vp, side_w + vp)
            };
            const NARROW: i32 = NARROW_PREVIEW_HIDE_THRESHOLD;
            let narrow = (opts.preview_reserved && rp < NARROW)
                || (!opts.preview_reserved
                    && opts.has_selected_file
                    && !opts.preview_dismissed
                    && rp < NARROW);
            let visible = opts.has_selected_file
                && !opts.preview_dismissed
                && !narrow
                && rp >= NARROW;
            (vp, rp, dx, rpx, narrow, visible)
        };

    let vp_left = side_w;
    let vp_right = side_w + viewport_w;
    let columns = positions
        .iter()
        .enumerate()
        .map(|(idx, &(sx, w))| {
            let scr_x = side_w + sx - new_scroll_x;
            let scr_r = scr_x + w;
            let vis_l = vp_left.max(scr_x);
            let vis_r = vp_right.min(scr_r).max(vis_l);
            ColumnRect {
                index: idx,
                strip_x: sx,
                width: w,
                screen_x: scr_x,
                visible_left: vis_l,
                visible_right: vis_r,
                clipped_left: scr_x < vp_left,
                clipped_right: scr_r > vp_right,
            }
        })
        .collect();

    LayoutSnapshot {
        container_width: container_w,
        sidebar_width: side_w,
        browser_width: browser_w,
        viewport_x: vp_left,
        viewport_width: viewport_w,
        scroll_x: new_scroll_x,
        strip_total_width: strip_total_w,
        right_pane_x,
        right_pane_width: right_pane_w,
        reserved_right_width: reserved_w,
        divider_x,
        right_pane_lent_to_child: right_pane_lent,
        preview_content_visible: preview_visible,
        narrow_preview_hidden: narrow_hidden,
        columns,
        focused_col: f_idx,
        max_visible_columns: max_cols,
    }
}

/// Formats the Stitch location badge, e.g. `Cols 1-2 / max 6` (1-based range).
pub fn columns_window_badge(visible_cols: usize, max_visible_columns: usize) -> String {
    let max_cols = clamp_max_visible_columns(max_visible_columns);
    let count = visible_cols.clamp(1, max_cols);
    format!("Cols 1-{count} / max {max_cols}")
}

/// Convenience: returns the index range `[start, end]` of columns that fit fully
/// inside the viewport for the computed snapshot (ignoring dividers).
pub fn visible_column_range(snapshot: &LayoutSnapshot) -> (usize, usize) {
    let mut first = snapshot.focused_col;
    let mut last = snapshot.focused_col;
    let mut found = false;
    for col in &snapshot.columns {
        if col.clipped_left || col.clipped_right {
            continue;
        }
        if !found {
            first = col.index;
            found = true;
        }
        last = col.index;
    }
    (first, last)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clamps_column_width_between_300_and_900() {
        assert_eq!(clamp_column_width(120), 300);
        assert_eq!(clamp_column_width(600), 600);
        assert_eq!(clamp_column_width(2400), 900);
        assert_eq!(clamp_column_width_to_viewport(800, 520), 520);
        assert_eq!(clamp_column_width_to_viewport(200, 520), 300);
        assert_eq!(clamp_column_width_to_viewport(2500, 5000), 900);
    }

    #[test]
    fn max_visible_columns_docked_defaults_to_3_and_floating_can_reach_6() {
        assert_eq!(effective_max_columns("docked", 6), 3);
        assert_eq!(effective_max_columns("floating", 3), 3);
        assert_eq!(effective_max_columns("floating", 6), 6);
        assert_eq!(effective_max_columns("floating", 99), 6);
        assert_eq!(clamp_max_visible_columns(0), 1);
    }

    #[test]
    fn layout_for_three_visible_columns_slides_older_columns_out() {
        // Deep navigation: 5 columns, max 3 visible, wide container with preview reserved.
        let widths = vec![360, 360, 360, 360, 360];
        let opts = LayoutOptions {
            focused_is_folder: false,
            has_selected_file: true,
            preview_reserved: true,
            preview_dismissed: false,
            session_preview_min_width: 320,
            divider_width: 1,
            auto_scroll: true,
            max_visible_columns: 3,
        };
        let snap = compute_layout(1440, 0, &widths, 4, 0, opts);
        // Sliding window starts at column 2 (three columns: 2, 3, 4).
        assert_eq!(snap.scroll_x, 360 * 2 + 2);
        assert_eq!(snap.focused_col, 4);
        let focused = &snap.columns[4];
        // Focused column (index 4) is 100% visible inside the viewport.
        assert!(!focused.clipped_left || focused.visible_left >= snap.viewport_x);
        assert!(focused.screen_x + focused.width <= snap.viewport_x + snap.viewport_width + 1);
        assert!(focused.visible_width() >= 300);
        // Right pane keeps at least preview min width.
        assert!(snap.right_pane_width >= 300);
        // Columns 0 and 1 are completely scrolled out to the left.
        assert!(snap.columns[0].clipped_left);
        assert_eq!(snap.columns[0].visible_width(), 0);
        assert!(snap.columns[1].clipped_left);
    }

    #[test]
    fn layout_for_six_visible_columns_full_width_floating_mode() {
        // Stitch full-width floating preview: max 6 visible, 8 levels deep.
        let widths = vec![300, 300, 300, 300, 300, 300, 300, 300];
        let opts = LayoutOptions {
            focused_is_folder: false,
            has_selected_file: true,
            preview_reserved: false,
            preview_dismissed: false,
            session_preview_min_width: 300,
            divider_width: 1,
            auto_scroll: true,
            max_visible_columns: 6,
        };
        let snap = compute_layout(2400, 0, &widths, 8 - 1, 0, opts);
        // Six visible columns: indices 2..=7.
        assert_eq!(snap.scroll_x, 300 * 2 + 2);
        let visible: Vec<usize> = snap
            .columns
            .iter()
            .filter(|c| !c.clipped_left && c.visible_width() >= 300)
            .map(|c| c.index)
            .collect();
        assert_eq!(visible, vec![2, 3, 4, 5, 6, 7]);
        assert!(visible.len() <= 6);
        assert_eq!(columns_window_badge(visible.len(), 6), "Cols 1-6 / max 6");
    }

    #[test]
    fn zero_jitter_when_selection_changes_without_auto_scroll() {
        let widths = vec![340, 340, 340, 340];
        let base = LayoutOptions {
            auto_scroll: true,
            max_visible_columns: 3,
            has_selected_file: true,
            ..LayoutOptions::default()
        };
        let first = compute_layout(1400, 0, &widths, 2, 0, base);
        let opts = LayoutOptions {
            auto_scroll: false,
            ..base
        };
        let second = compute_layout(1400, 0, &widths, 2, first.scroll_x, opts);
        assert_eq!(second.scroll_x, first.scroll_x);
        assert_eq!(second.columns[2].screen_x, first.columns[2].screen_x);
        assert_eq!(second.right_pane_x, first.right_pane_x);
        assert_eq!(second.viewport_width, first.viewport_width);
    }

    #[test]
    fn right_pane_lends_width_to_child_column_when_focused_is_folder() {
        let widths = vec![360, 360, 360];
        let base = LayoutOptions {
            has_selected_file: false,
            focused_is_folder: false,
            preview_reserved: true,
            preview_dismissed: true,
            max_visible_columns: 3,
            ..LayoutOptions::default()
        };
        let file_snap = compute_layout(1440, 0, &widths, 1, 0, base);
        assert!(file_snap.right_pane_width >= 300);
        let lend = LayoutOptions {
            focused_is_folder: true,
            ..base
        };
        let folder_snap = compute_layout(1440, 0, &widths, 1, 0, lend);
        assert!(folder_snap.right_pane_lent_to_child);
        assert_eq!(folder_snap.right_pane_width, 0);
        assert!(!folder_snap.preview_content_visible);
        // The focused column's screen X stays identical: zero jitter.
        assert_eq!(folder_snap.columns[1].screen_x, file_snap.columns[1].screen_x);
        // Child column starts exactly where the Right Pane stood.
        assert_eq!(folder_snap.columns[2].screen_x, file_snap.right_pane_x);
    }

    #[test]
    fn docked_mode_reserves_room_for_preview_while_floating_mode_uses_six() {
        let widths = vec![320, 320, 320, 320, 320, 320];
        let docked = compute_layout(
            1800,
            0,
            &widths,
            5,
            0,
            LayoutOptions {
                auto_scroll: true,
                max_visible_columns: effective_max_columns("docked", 6),
                has_selected_file: true,
                preview_reserved: true,
                ..LayoutOptions::default()
            },
        );
        assert_eq!(docked.max_visible_columns, 3);
        assert!(docked.right_pane_width >= 300);
        let floating = compute_layout(
            2400,
            0,
            &widths,
            5,
            0,
            LayoutOptions {
                auto_scroll: true,
                max_visible_columns: effective_max_columns("floating", 6),
                has_selected_file: true,
                preview_reserved: false,
                ..LayoutOptions::default()
            },
        );
        assert_eq!(floating.max_visible_columns, 6);
        let full = floating
            .columns
            .iter()
            .filter(|c| !c.clipped_left && !c.clipped_right && c.visible_width() == 320)
            .count();
        assert_eq!(full, 6);
    }
}
