# Rasd v0.46 - Comprehensive Strata-Style Miller Columns Tests
import sys
import tkinter as tk
from pathlib import Path

import pytest

# Ensure v0.46 root is importable
V46_ROOT = Path(__file__).resolve().parent.parent
if str(V46_ROOT) not in sys.path:
    sys.path.insert(0, str(V46_ROOT))

from miller_layout import (
    COLUMN_ANIM_MS,
    DIVIDER_WIDTH,
    MAX_VISIBLE_COLUMNS,
    NARROW_PREVIEW_HIDE_THRESHOLD,
    PREVIEW_MIN_WIDTH,
    PREVIEW_SLIDE_MS,
    STANDARD_COLUMN_WIDTH,
    clamp_column_width,
    compute_layout,
    compute_max_column_width,
)
from miller_columns import MillerColumnsView, MillerEntry, SlimScrollbar


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def sample_tree(tmp_path: Path) -> Path:
    """Create a 4-level nested directory tree with sibling folders and files."""
    root = tmp_path / 'ProjectRoot'
    root.mkdir()
    (root / 'readme.txt').write_text('root readme', encoding='utf-8')
    (root / 'notes.md').write_text('root notes', encoding='utf-8')

    # Level 1 folders
    a = root / 'Alpha'
    b = root / 'Beta'
    a.mkdir()
    b.mkdir()
    (b / 'beta_doc.pdf').write_text('beta pdf', encoding='utf-8')
    (b / 'beta_sub').mkdir()
    (b / 'beta_sub' / 'deep_beta.txt').write_text('deep beta', encoding='utf-8')

    # Level 2 under Alpha
    (a / 'alpha_file.txt').write_text('alpha text', encoding='utf-8')
    (a / 'alpha_very_long_engineering_specification_document_rev_2026_final.dwg').write_text('cad', encoding='utf-8')
    a1 = a / 'L2_Sub'
    a1.mkdir()

    # Level 3 under L2_Sub
    (a1 / 'l2_spec.pdf').write_text('l2 spec', encoding='utf-8')
    a2 = a1 / 'L3_Sub'
    a2.mkdir()

    # Level 4 under L3_Sub (mix of folders and files)
    l4_dir = a2 / 'L4_Folder'
    l4_dir.mkdir()
    (l4_dir / 'inside_l4.txt').write_text('inside l4', encoding='utf-8')
    (a2 / 'file_a.txt').write_text('file a content', encoding='utf-8')
    (a2 / 'file_b.txt').write_text('file b content', encoding='utf-8')

    return root


@pytest.fixture(scope='module')
def tk_root():
    root = tk.Tk()
    root.withdraw()
    root.geometry('1360x700+0+0')
    root.update_idletasks()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


@pytest.fixture(autouse=True)
def _cleanup_tk_children(request):
    yield
    if 'tk_root' in request.fixturenames:
        root = request.getfixturevalue('tk_root')
        for child in list(root.winfo_children()):
            try:
                child.destroy()
            except tk.TclError:
                pass


def _make_view(tk_root: tk.Tk, root_path: Path, width: int = 1200, height: int = 700, **kwargs):
    tk_root.geometry(f'{width}x{height}+0+0')
    view = MillerColumnsView(tk_root, root_path=root_path, reduced_motion=True, **kwargs)
    view.place(x=0, y=0, width=width, height=height)
    tk_root.update_idletasks()
    tk_root.update()
    return view


# ---------------------------------------------------------------------------
# 1. Pure Layout Geometry Unit Tests (miller_layout.py)
# ---------------------------------------------------------------------------
class TestMillerLayoutMath:
    def test_constants_match_spec(self):
        assert STANDARD_COLUMN_WIDTH == 300
        assert PREVIEW_MIN_WIDTH == 300
        assert NARROW_PREVIEW_HIDE_THRESHOLD == 240
        assert MAX_VISIBLE_COLUMNS == 3
        assert COLUMN_ANIM_MS == 220
        assert PREVIEW_SLIDE_MS == 260

    def test_max_column_width_never_below_300(self):
        assert compute_max_column_width(1360, sidebar_width=0, preview_min_width=300) == 1059
        assert compute_max_column_width(500, sidebar_width=0, preview_min_width=300) == 300
        assert compute_max_column_width(200, sidebar_width=0, preview_min_width=300) == 300
        assert clamp_column_width(150, 1360) == 300
        assert clamp_column_width(2000, 1360) == 1059

    def test_window_width_changes_absorbed_only_by_columns_viewport(self):
        """Below the 3-column cap, Columns Viewport absorbs window width changes while preview
        preserves its manual width; above the 3-column cap, viewport caps at 3 columns so
        Right Pane stays wide and clear.
        """
        widths = [300, 300, 300, 300]
        # Narrower than 3 columns + 340 preview (902 + 1 + 340 = 1243): viewport absorbs +100px
        snap_960 = compute_layout(
            container_width=960,
            sidebar_width=0,
            column_widths=widths,
            focused_col=3,
            scroll_x=0,
            focused_is_folder=False,
            has_selected_file=True,
            session_preview_min_width=340,
            auto_scroll=True,
        )
        snap_1060 = compute_layout(
            container_width=1060,
            sidebar_width=0,
            column_widths=widths,
            focused_col=3,
            scroll_x=snap_960.scroll_x,
            focused_is_folder=False,
            has_selected_file=True,
            session_preview_min_width=340,
            auto_scroll=True,
        )
        assert snap_960.right_pane_width == 340
        assert snap_1060.right_pane_width == 340
        assert snap_1060.viewport_width - snap_960.viewport_width == 100

        # Wider than 3 columns + 340 preview: viewport caps at 3 columns (902px), preview expands
        snap_1360 = compute_layout(
            container_width=1360,
            sidebar_width=0,
            column_widths=widths,
            focused_col=3,
            scroll_x=0,
            focused_is_folder=False,
            has_selected_file=True,
            session_preview_min_width=340,
            auto_scroll=True,
        )
        snap_1460 = compute_layout(
            container_width=1460,
            sidebar_width=0,
            column_widths=widths,
            focused_col=3,
            scroll_x=snap_1360.scroll_x,
            focused_is_folder=False,
            has_selected_file=True,
            session_preview_min_width=340,
            auto_scroll=True,
        )
        assert snap_1360.viewport_width == 902
        assert snap_1460.viewport_width == 902
        assert snap_1360.right_pane_width == 457
        assert snap_1460.right_pane_width == 557
        assert snap_1360.columns[0].visible_width == 0

    def test_zero_jitter_folder_to_file_handoff_math(self):
        """Focused column screen_x and Right Pane / child column X are 100% invariant."""
        widths_folder = [300, 300, 300, 300, 300]
        snap_folder = compute_layout(
            container_width=1200,
            sidebar_width=0,
            column_widths=widths_folder,
            focused_col=3,
            scroll_x=0,
            focused_is_folder=True,
            has_selected_file=False,
            auto_scroll=True,
        )
        snap_file = compute_layout(
            container_width=1200,
            sidebar_width=0,
            column_widths=widths_folder[:4],
            focused_col=3,
            scroll_x=snap_folder.scroll_x,
            focused_is_folder=False,
            has_selected_file=True,
            auto_scroll=False,
        )
        assert snap_folder.scroll_x == snap_file.scroll_x
        assert snap_folder.columns[3].screen_x == snap_file.columns[3].screen_x
        # Child column (col 4) starts at the EXACT same X where Right Pane preview starts!
        assert snap_folder.columns[4].screen_x == snap_file.right_pane_x


# ---------------------------------------------------------------------------
# 2. Section-8 End-to-End Verification Scenarios on MillerColumnsView
# ---------------------------------------------------------------------------
class TestSection8Scenarios:
    def test_scenario_1_deep_navigation_zero_jitter_and_no_scroll_on_up_down(self, tk_root, sample_tree):
        """Scenario 1: Navigate 3-4 folders deep via Right, move Up/Down across folders & files.
        Focused column X NEVER shifts; Right Pane alternates cleanly between child column and preview
        at the exact same X coordinate.
        """
        previewed = []
        hidden_count = [0]
        view = _make_view(
            tk_root,
            sample_tree,
            width=1200,
            on_preview_file=lambda p: previewed.append(Path(p).name),
            on_hide_preview=lambda: hidden_count.__setitem__(0, hidden_count[0] + 1),
        )

        # Select Alpha (first folder in col 0) and descend 3 levels deep -> col 3 (L3_Sub)
        view.handle_key_action('down')  # Alpha
        assert view.get_selected_entry().name == 'Alpha'
        view.handle_key_action('right')  # Col 1 (Alpha), selects L2_Sub
        assert view.get_focused_column_index() == 1
        assert view.get_selected_entry().name == 'L2_Sub'
        view.handle_key_action('right')  # Col 2 (L2_Sub), selects L3_Sub
        assert view.get_focused_column_index() == 2
        assert view.get_selected_entry().name == 'L3_Sub'
        view.handle_key_action('right')  # Col 3 (L3_Sub), selects L4_Folder
        assert view.get_focused_column_index() == 3
        assert view.get_selected_entry().name == 'L4_Folder'
        assert len(view.columns) == 5  # root, Alpha, L2_Sub, L3_Sub, L4_Folder

        # Record focused column X, scroll_x, and lent child column X while on folder L4_Folder
        focused_x_on_folder = view.get_column_screen_x(3)
        scroll_on_folder = view.scroll_x
        right_x_on_folder, _ = view.get_right_pane_rect()
        assert view.get_layout_snapshot().right_pane_lent_to_child is True

        # Press Down -> moves to file_a.txt (file!)
        view.handle_key_action('down')
        assert view.get_selected_entry().name == 'file_a.txt'
        assert view.get_column_screen_x(3) == focused_x_on_folder
        assert view.scroll_x == scroll_on_folder
        right_x_on_file, right_w_on_file = view.get_right_pane_rect()
        assert right_x_on_file == right_x_on_folder
        assert right_w_on_file >= PREVIEW_MIN_WIDTH
        assert previewed[-1] == 'file_a.txt'

        # Press Down -> moves to file_b.txt (file!)
        view.handle_key_action('down')
        assert view.get_selected_entry().name == 'file_b.txt'
        assert view.get_column_screen_x(3) == focused_x_on_folder
        assert view.scroll_x == scroll_on_folder
        assert previewed[-1] == 'file_b.txt'

        # Press Up twice -> back to folder L4_Folder
        view.handle_key_action('up')
        view.handle_key_action('up')
        assert view.get_selected_entry().name == 'L4_Folder'
        assert view.get_column_screen_x(3) == focused_x_on_folder
        assert view.scroll_x == scroll_on_folder
        assert view.get_right_pane_rect()[0] == right_x_on_file

    def test_scenario_2_space_dismiss_persistence_and_reserved_slot(self, tk_root, sample_tree):
        """Scenario 2: Space dismisses preview without reclaiming reserved slot;
        Down onto another file keeps preview closed; Space again resumes following selection.
        """
        previewed = []
        view = _make_view(
            tk_root,
            sample_tree,
            width=1360,
            on_preview_file=lambda p: previewed.append(Path(p).name),
        )

        # Navigate to L3_Sub and select file_a.txt
        view.navigate_to(sample_tree / 'Alpha' / 'L2_Sub' / 'L3_Sub' / 'file_a.txt')
        assert view.get_selected_entry().name == 'file_a.txt'
        assert view.get_layout_snapshot().preview_content_visible is True
        focused_x_before = view.get_column_screen_x(3)
        reserved_w_before = view.get_layout_snapshot().right_pane_width

        # Press Space -> dismiss preview
        view.handle_key_action('space')
        snap = view.get_layout_snapshot()
        assert view.is_preview_dismissed is True
        assert snap.preview_content_visible is False
        # Reserved slot MUST stay intact and focused column X MUST NOT shift!
        assert snap.right_pane_width == reserved_w_before
        assert view.get_column_screen_x(3) == focused_x_before

        # Press Down -> select file_b.txt; preview MUST stay dismissed
        preview_count = len(previewed)
        view.handle_key_action('down')
        assert view.get_selected_entry().name == 'file_b.txt'
        assert view.is_preview_dismissed is True
        assert view.get_layout_snapshot().preview_content_visible is False
        assert len(previewed) == preview_count  # Did not preview while dismissed!

        # Press Space again -> preview resumes immediately for file_b.txt
        view.handle_key_action('space')
        assert view.is_preview_dismissed is False
        assert view.get_layout_snapshot().preview_content_visible is True
        assert previewed[-1] == 'file_b.txt'

        # Turning off preview_reserved in settings releases the slot when dismissed
        view.dismiss_preview()
        view.set_preview_reserved(False)
        assert view.get_layout_snapshot().right_pane_width == 0

    def test_scenario_3_sibling_folder_swap_and_parent_file_click_closes_deeper(self, tk_root, sample_tree):
        """Scenario 3: Clicking a sibling folder in a parent column swaps child column in place
        and closes deeper old columns without shifting strip; clicking a file in parent column
        immediately closes all deeper columns and previews the file.
        """
        previewed = []
        view = _make_view(
            tk_root,
            sample_tree,
            width=1360,
            on_preview_file=lambda p: previewed.append(Path(p).name),
        )

        # Open 3 columns deep: ProjectRoot -> Alpha -> L2_Sub (all 3 visible)
        view.navigate_to(sample_tree / 'Alpha' / 'L2_Sub')
        assert len(view.columns) == 3
        col1_x_before = view.get_column_screen_x(1)

        # Click sibling folder 'Beta' in col 0 (index 1, after 'Alpha' at index 0)
        col0_entries = [e.name for e in view.columns[0].get_visible_entries()]
        beta_idx = col0_entries.index('Beta')
        view._on_column_row_click(0, beta_idx)

        # Child column 1 swapped IN PLACE to Beta, deeper column (L2_Sub) closed!
        assert len(view.columns) == 2
        assert view.columns[1].dir_path.name == 'Beta'
        assert view.get_column_screen_x(1) == col1_x_before

        # Descend deep so col 0 slides out, then click Beta in col 0 -> restores col 0 on left
        view.navigate_to(sample_tree / 'Alpha' / 'L2_Sub' / 'L3_Sub' / 'L4_Folder')
        assert len(view.columns) == 5
        assert view.get_layout_snapshot().columns[0].visible_width == 0
        view._on_column_row_click(0, beta_idx)
        assert len(view.columns) == 2
        assert view.columns[1].dir_path.name == 'Beta'
        assert view.scroll_x == 0
        assert view.get_layout_snapshot().columns[0].visible_width == STANDARD_COLUMN_WIDTH

        # Descend into Beta -> beta_sub so we have 3 columns open
        view.handle_key_action('right')
        assert len(view.columns) == 3

        # Now click a file ('readme.txt') in parent column 0
        readme_idx = col0_entries.index('readme.txt')
        view._on_column_row_click(0, readme_idx)

        # All deeper trailing columns closed immediately and readme.txt is previewed!
        assert len(view.columns) == 1
        assert view.get_selected_entry().name == 'readme.txt'
        assert view.get_layout_snapshot().preview_content_visible is True
        assert previewed[-1] == 'readme.txt'

    def test_scenario_4_divider_drag_sibling_ease_and_double_click_autofit(self, tk_root, sample_tree):
        """Scenario 4: Dragging a column divider resizes live and on release eases all sibling
        columns to match + persists via callback; double-click autofits ONLY that column.
        """
        persisted_widths = []
        view = _make_view(
            tk_root,
            sample_tree,
            width=1400,
            on_column_width_changed=lambda w: persisted_widths.append(w),
        )
        view.navigate_to(sample_tree / 'Alpha' / 'L2_Sub')
        assert len(view.columns) == 3
        assert [c.current_width for c in view.columns] == [300, 300, 300]

        # Live drag on col 0 divider -> only col 0 changes during drag
        view.resize_column_live(0, 360)
        assert view.columns[0].current_width == 360
        assert view.columns[1].current_width == 300

        # Release drag -> sibling columns ease to 360 and callback fires
        view.finish_column_resize(0)
        view.flush_animations()
        assert [c.current_width for c in view.columns] == [360, 360, 360]
        assert persisted_widths == [360]

        # Double-click col 1 divider (Alpha has a very long .dwg filename!) -> ONLY col 1 autofits
        view.autofit_column(1)
        view.flush_animations()
        assert view.columns[1].current_width > 360
        assert view.columns[0].current_width == 360
        assert view.columns[2].current_width == 360

    def test_scenario_5_narrow_window_hide_and_widen_restore(self, tk_root, sample_tree):
        """Scenario 5: Shrink window so <240px remains for preview -> hides preview content,
        calls on_pause_media, shows 'Widen window to show preview' hint, keeps focused column intact;
        widen window -> auto-restores same file and manual preview width.
        """
        previewed = []
        paused_count = [0]
        view = _make_view(
            tk_root,
            sample_tree,
            width=1000,
            on_preview_file=lambda p: previewed.append(Path(p).name),
            on_pause_media=lambda: paused_count.__setitem__(0, paused_count[0] + 1),
        )
        view.navigate_to(sample_tree / 'Alpha' / 'alpha_file.txt')
        view.resize_preview_min_live(360)
        assert view.get_layout_snapshot().preview_content_visible is True
        assert view.session_preview_min_width == 360

        # Shrink window to 500px -> focused col is 300px, remaining right pane = 199px (< 240px!)
        view.place(x=0, y=0, width=500, height=700)
        tk_root.update_idletasks()
        tk_root.update()

        snap_narrow = view.get_layout_snapshot()
        assert snap_narrow.narrow_preview_hidden is True
        assert snap_narrow.preview_content_visible is False
        assert paused_count[0] >= 1
        assert view.narrow_hint_label.cget('text') == 'Widen window to show preview'
        # Focused column stays 100% intact (width 300, fully visible)
        assert snap_narrow.columns[view.focused_col].visible_width == 300

        # Widen window back to 1000px -> preview auto-restores with same file & manual width (360)
        view.place(x=0, y=0, width=1000, height=700)
        tk_root.update_idletasks()
        tk_root.update()

        snap_wide = view.get_layout_snapshot()
        assert snap_wide.narrow_preview_hidden is False
        assert snap_wide.preview_content_visible is True
        assert view.session_preview_min_width == 360
        assert previewed[-1] == 'alpha_file.txt'


# ---------------------------------------------------------------------------
# 3. Additional Feature & Edge-Case Tests
# ---------------------------------------------------------------------------
class TestMillerAdditionalBehaviors:
    def test_left_ascends_keeping_deeper_trailing_columns_open(self, tk_root, sample_tree):
        view = _make_view(tk_root, sample_tree, width=1200)
        view.navigate_to(sample_tree / 'Alpha' / 'L2_Sub' / 'L3_Sub')
        count_before = len(view.columns)
        assert view.focused_col == 2

        view.handle_key_action('left')
        assert view.focused_col == 1
        assert len(view.columns) == count_before  # Deeper columns kept open!

    def test_handle_entry_deleted_mirrors_replacement_automatically(self, tk_root, sample_tree):
        previewed = []
        view = _make_view(
            tk_root,
            sample_tree,
            width=1360,
            on_preview_file=lambda p: previewed.append(Path(p).name),
        )
        target_a = sample_tree / 'Alpha' / 'L2_Sub' / 'L3_Sub' / 'file_a.txt'
        view.navigate_to(target_a)
        assert view.get_selected_entry().name == 'file_a.txt'

        # Delete file_a.txt on disk and notify MillerColumnsView
        target_a.unlink()
        view.handle_entry_deleted(view.focused_col, target_a)

        # Replacement file_b.txt is automatically selected and mirrored in Right Pane!
        assert view.get_selected_entry().name == 'file_b.txt'
        assert previewed[-1] == 'file_b.txt'

    def test_clipped_parent_column_reveal_scrolls_left(self, tk_root, sample_tree):
        view = _make_view(tk_root, sample_tree, width=1000)
        view.navigate_to(sample_tree / 'Alpha' / 'L2_Sub' / 'L3_Sub' / 'file_a.txt')
        # 4 columns (1200px) in 1000px window -> col 0 is clipped on the left!
        snap = view.get_layout_snapshot()
        assert snap.scroll_x > 0
        assert snap.columns[0].clipped_left is True

        view.reveal_column(0)
        snap_after = view.get_layout_snapshot()
        assert snap_after.scroll_x == 0
        assert snap_after.columns[0].clipped_left is False

    def test_per_column_filter_and_sort(self, tk_root, sample_tree):
        view = _make_view(tk_root, sample_tree, width=1200)
        col0 = view.columns[0]
        assert len(col0.get_visible_entries()) == 4  # Alpha, Beta, notes.md, readme.txt

        # Quick filter
        col0.open_filter_bar()
        col0.filter_var.set('beta')
        tk_root.update_idletasks()
        assert [e.name for e in col0.get_visible_entries()] == ['Beta']

        # Esc closes filter bar
        view.handle_key_action('escape')
        assert col0.filter_open is False
        assert len(col0.get_visible_entries()) == 4

        # Sort descending
        col0.set_sort('name', desc=True)
        names = [e.name for e in col0.get_visible_entries()]
        assert names == ['Beta', 'Alpha', 'readme.txt', 'notes.md']

    def test_hover_folder_peeking_restores_previous_state(self, tk_root, sample_tree):
        view = _make_view(tk_root, sample_tree, width=1200, folder_peeking=True)
        # Select readme.txt (file) in col 0
        col0_names = [e.name for e in view.columns[0].get_visible_entries()]
        view._on_column_row_click(0, col0_names.index('readme.txt'))
        assert len(view.columns) == 1
        assert view.get_selected_entry().name == 'readme.txt'

        # Hover peek Alpha without committing focus/selection
        view._start_folder_peek(0, sample_tree / 'Alpha')
        assert len(view.columns) == 2
        assert view.columns[1].is_peek is True
        assert view.get_selected_entry().name == 'readme.txt'  # Selection unchanged!

        # End peek -> restores cleanly to 1 column
        view._end_folder_peek(restore=True)
        assert len(view.columns) == 1
        assert view.get_selected_entry().name == 'readme.txt'

    def test_mount_preview_widget_and_blank_click_semantics(self, tk_root, sample_tree):
        view = _make_view(tk_root, sample_tree, width=1200)
        lbl = tk.Label(view.preview_content_host, text='Mounted Preview')
        view.mount_preview_widget(lbl)
        assert lbl.winfo_manager() == 'pack'

        # Select readme.txt
        col0_names = [e.name for e in view.columns[0].get_visible_entries()]
        view._on_column_row_click(0, col0_names.index('readme.txt'))
        assert view.get_selected_entry().name == 'readme.txt'

        # Clicking blank area in column clears selection
        view._on_column_blank_click(0)
        assert view.get_selected_entry() is None


# ---------------------------------------------------------------------------
# 4. v0.46 UX Polish Tests: Max-3 Sliding Window, Slim Scrollbar, Live Resize
# ---------------------------------------------------------------------------
class TestV46PolishFeatures:
    def test_sliding_window_max_3_visible_columns_deep_and_back(self, tk_root, sample_tree):
        """Navigating 4-5 levels deep caps visible columns at MAX_VISIBLE_COLUMNS (3)
        by hiding oldest leftmost columns; navigating back restores them smoothly.
        """
        view = _make_view(tk_root, sample_tree, width=1600, height=700)

        # Initially at root: 1 visible column
        assert view.get_visible_column_indices() == [0]

        # Select Alpha (folder 1): col 0 + child col 1 = 2 visible columns
        view.handle_key_action('down')
        assert view.get_selected_entry().name == 'Alpha'
        assert view.get_visible_column_indices() == [0, 1]

        # Enter Alpha -> selects L2_Sub (folder 2): 3 visible columns [0, 1, 2]
        view.handle_key_action('right')
        assert view.get_selected_entry().name == 'L2_Sub'
        assert view.get_visible_column_indices() == [0, 1, 2]

        # Enter L2_Sub -> selects L3_Sub (folder 3, f_idx=2): navigated cols [0, 1, 2] + child 3 in Right Pane
        view.handle_key_action('right')
        assert view.get_selected_entry().name == 'L3_Sub'
        assert len(view.columns) == 4
        assert view.focused_col == 2
        assert view.get_visible_column_indices()[:3] == [0, 1, 2]

        # Enter L3_Sub -> selects L4_Folder (f_idx=3): col 0 hides completely! Navigated cols [1, 2, 3]
        view.handle_key_action('right')
        assert view.get_selected_entry().name == 'L4_Folder'
        assert len(view.columns) == 5
        assert view.focused_col == 3
        assert view.get_visible_column_indices()[:3] == [1, 2, 3]
        assert view.get_layout_snapshot().columns[0].visible_width == 0

        # Enter L4_Folder (f_idx=4) -> col 0 & col 1 hide; navigated cols [2, 3, 4]
        view.handle_key_action('right')
        assert view.focused_col == 4
        assert view.get_visible_column_indices() == [2, 3, 4]
        assert view.get_layout_snapshot().columns[0].visible_width == 0
        assert view.get_layout_snapshot().columns[1].visible_width == 0

        # Click the 1st (leftmost) visible column (col 2) -> col 2 becomes the 3rd/last navigated column
        # and BOTH parent columns behind it (col 0 and col 1) reappear!
        view.focus_column(2, auto_scroll=True)
        assert view.focused_col == 2
        assert view.get_visible_column_indices()[:3] == [0, 1, 2]
        assert view.get_layout_snapshot().columns[0].visible_width > 0
        assert view.get_layout_snapshot().columns[1].visible_width > 0

        # Navigate back with Left -> col 1 focused, [0, 1, 2] visible
        view.handle_key_action('left')
        assert view.focused_col == 1
        assert view.get_visible_column_indices() == [0, 1, 2]

        # Direct navigation to deep file keeps max 3 columns visible + generous preview pane
        view.navigate_to(sample_tree / 'Alpha' / 'L2_Sub' / 'L3_Sub' / 'file_a.txt')
        snap = view.get_layout_snapshot()
        assert view.get_visible_column_indices() == [1, 2, 3]
        assert snap.columns[0].visible_width == 0
        assert snap.viewport_width == 902
        assert snap.right_pane_width == 1600 - 902 - DIVIDER_WIDTH
        assert snap.preview_content_visible is True

    def test_custom_slim_themed_scrollbar_replaces_tk_scrollbar_and_scrolls(self, tk_root, tmp_path):
        """Every MillerColumn uses SlimScrollbar (no default tk.Scrollbar), auto-hides
        when items fit, and supports mousewheel, track click, and thumb drag when overflowing.
        """
        # Create a folder with 40 files so vertical scrolling is needed
        many_dir = tmp_path / 'ManyFiles'
        many_dir.mkdir()
        for i in range(40):
            (many_dir / f'item_{i:02d}.txt').write_text(f'content {i}', encoding='utf-8')

        few_dir = tmp_path / 'FewFiles'
        few_dir.mkdir()
        (few_dir / 'only_one.txt').write_text('one', encoding='utf-8')

        view = _make_view(tk_root, few_dir, width=1000, height=300)
        col = view.columns[0]

        # Must be SlimScrollbar and NO tk.Scrollbar descendants anywhere in column
        assert isinstance(col.vbar, SlimScrollbar)
        def _has_tk_scrollbar(widget):
            if isinstance(widget, tk.Scrollbar):
                return True
            return any(_has_tk_scrollbar(ch) for ch in widget.winfo_children())
        assert _has_tk_scrollbar(col) is False

        # Few items fit without scrolling -> thumb auto-hides
        tk_root.update_idletasks()
        tk_root.update()
        assert col.vbar.is_thumb_visible is False

        # Switch to 40-item directory -> thumb becomes visible and scrolling works
        view.set_root(many_dir)
        tk_root.update_idletasks()
        tk_root.update()
        col = view.columns[0]
        assert isinstance(col.vbar, SlimScrollbar)
        assert col.vbar.is_thumb_visible is True
        assert col.canvas.yview()[0] == pytest.approx(0.0, abs=0.01)

        # Mousewheel scroll down
        class _WheelEvent:
            delta = -360
        col._on_mousewheel(_WheelEvent())
        tk_root.update_idletasks()
        after_wheel = col.canvas.yview()[0]
        assert after_wheel > 0.0

        # Click lower on the scrollbar track -> jumps further down
        class _ClickEvent:
            def __init__(self, y):
                self.y = y
        bar_h = max(100, col.vbar.winfo_height())
        col.vbar._on_press(_ClickEvent(int(bar_h * 0.85)))
        col.vbar._on_release(_ClickEvent(int(bar_h * 0.85)))
        tk_root.update_idletasks()
        after_track_click = col.canvas.yview()[0]
        assert after_track_click > after_wheel

        # Drag thumb back up toward top
        thumb_mid = int((col.vbar._thumb_y0 + col.vbar._thumb_y1) / 2)
        col.vbar._on_press(_ClickEvent(thumb_mid))
        col.vbar._on_motion(_ClickEvent(4))
        col.vbar._on_release(_ClickEvent(4))
        tk_root.update_idletasks()
        assert col.canvas.yview()[0] < after_track_click

    def test_live_preview_resize_propagation_on_divider_drag_and_window_resize(self, tk_root, sample_tree):
        """Dragging the preview divider or resizing the window notifies on_preview_resized(w, h)."""
        resized_events = []
        view = _make_view(
            tk_root,
            sample_tree,
            width=1200,
            height=700,
            on_preview_resized=lambda w, h: resized_events.append((w, h)),
        )

        # Navigate to a file so preview is active
        view.navigate_to(sample_tree / 'Alpha' / 'L2_Sub' / 'L3_Sub' / 'file_a.txt')
        tk_root.update_idletasks()
        tk_root.update()
        assert len(resized_events) >= 1
        initial_w, initial_h = resized_events[-1]
        assert initial_w >= PREVIEW_MIN_WIDTH
        assert initial_h > 0

        # Drag preview divider live -> preview widens and callback fires immediately
        resized_events.clear()
        view.resize_preview_min_live(480)
        tk_root.update_idletasks()
        tk_root.update()
        assert len(resized_events) >= 1
        assert resized_events[-1][0] == 480

        # Resize window -> preview expands and callback fires with updated dimensions
        resized_events.clear()
        view.place(x=0, y=0, width=1480, height=760)
        tk_root.update_idletasks()
        tk_root.update()
        assert len(resized_events) >= 1
        new_w, new_h = resized_events[-1]
        assert new_w > 480
        assert new_h == 760
