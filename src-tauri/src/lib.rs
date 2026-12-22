//! RASD Tauri v2 shell - thin IPC gateway over `rasd-core` + `rasd-platform`.

mod cad_window;
mod commands;
mod google_hub;
mod prewarmer;
mod protocols;
mod quest_service;
mod shutdown;
mod state;
#[cfg(desktop)]
mod tray;

use state::{default_shortcut_spec, AppState};
use std::sync::atomic::Ordering;
use std::sync::Arc;
use tauri::{AppHandle, Emitter, Manager, WindowEvent};

/// Installs the default `Win+Space` workspace launcher hook. Failures are graceful:
/// the in-app launcher button keeps working even when the global hook is unavailable.
fn install_default_hook(app: &AppHandle) {
    let Some(state) = app.try_state::<AppState>() else {
        return;
    };
    if let Ok(mut guard) = state.hotkey.lock() {
        *guard = None;
    }
    let spec = default_shortcut_spec();
    let handle = app.clone();
    let callback: rasd_platform::ShortcutCallback = Arc::new(move || {
        let _ = handle.emit("rasd://toggle-palette", ());
    });
    if let Ok(hook) = state.platform.install_win_shortcut_hook(&spec, callback) {
        if let Ok(mut guard) = state.hotkey.lock() {
            *guard = Some(hook);
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .register_uri_scheme_protocol("rasd-thumb", |app, request| {
            protocols::handle_thumb(app, request)
        })
        .register_uri_scheme_protocol("rasd-media", |app, request| {
            protocols::handle_media(app, request)
        })
        .setup(|app| {
            let state = AppState::bootstrap().map_err(|e| {
                Box::new(std::io::Error::other(e)) as Box<dyn std::error::Error>
            })?;
            app.manage(state);
            // Apply a queued update before starting the UI (Windows only).
            if commands::updater_cmd::apply_pending_update_on_startup(app.handle()) {
                shutdown::perform_teardown(app.handle());
                app.handle().exit(0);
                return Ok(());
            }
            install_default_hook(app.handle());
            commands::platform_cmd::apply_startup_app_icon(app.handle());
            prewarmer::spawn(app.handle().clone());
            quest_service::spawn_background(app.handle().clone());
            #[cfg(desktop)]
            if let Err(e) = tray::setup(app.handle()) {
                eprintln!("[rasd] system tray unavailable: {e}");
            }
            Ok(())
        })
        .on_window_event(|window, event| match event {
            WindowEvent::CloseRequested { api, .. } if window.label() == "main" => {
                let app = window.app_handle();
                let Some(state) = app.try_state::<AppState>() else {
                    return;
                };
                if state.exit_requested.load(Ordering::SeqCst) {
                    return;
                }
                // Never close the main window directly: the UI offers tray/exit.
                api.prevent_close();
                google_hub::hide_all(app);
                let busy = state.busy_tasks();
                let _ = app.emit(
                    "rasd://close-requested",
                    serde_json::json!({ "busyTasks": busy }),
                );
            }
            WindowEvent::CloseRequested { .. } | WindowEvent::Destroyed => {
                cad_window::handle_window_closed(window.app_handle(), window.label());
            }
            _ => {}
        })
        .invoke_handler(tauri::generate_handler![
            commands::app_cmd::get_app_info,
            commands::app_cmd::get_db_status,
            commands::app_cmd::set_workspace_shortcut,
            commands::app_cmd::get_workspace_shortcut,
            commands::config_cmd::get_config,
            commands::config_cmd::set_config_key,
            commands::security_cmd::password_enabled,
            commands::security_cmd::verify_password,
            commands::security_cmd::store_password,
            commands::security_cmd::clear_password,
            commands::platform_cmd::get_system_snapshot,
            commands::platform_cmd::read_keyboard_indicators,
            commands::platform_cmd::open_external,
            commands::platform_cmd::reveal_in_file_manager,
            commands::platform_cmd::list_printers,
            commands::platform_cmd::open_printer_properties,
            commands::platform_cmd::pick_file,
            commands::platform_cmd::pick_folder,
            commands::platform_cmd::set_theme_app_icon,
            commands::log_map_cmd::log_map_layout,
            commands::log_map_cmd::log_map_cached,
            commands::log_map_cmd::log_map_watch,
            commands::log_map_cmd::log_map_unwatch,
            commands::relations_cmd::relations_list,
            commands::relations_cmd::relations_get,
            commands::relations_cmd::relations_project_files,
            commands::relations_cmd::relations_create_tree,
            commands::relations_cmd::relations_update_tree,
            commands::relations_cmd::relations_delete_tree,
            commands::relations_cmd::relations_add_node,
            commands::relations_cmd::relations_remove_node,
            commands::relations_cmd::relations_set_root,
            commands::relations_cmd::relations_update_node,
            commands::relations_cmd::relations_relocate_node,
            commands::relations_cmd::relations_add_edge,
            commands::relations_cmd::relations_update_edge,
            commands::relations_cmd::relations_delete_edge,
            commands::relations_cmd::relations_link_files,
            commands::relations_cmd::relations_export_json,
            commands::relations_cmd::relations_import_json,
            commands::print_cmd::print_files_plan,
            commands::print_cmd::print_files_job,
            commands::sync_cmd::sync_export_tree,
            commands::sync_cmd::sync_list_exports,
            commands::sync_cmd::sync_cancel,
            commands::sync_cmd::sync_export,
            commands::sync_cmd::sync_inspect_zip,
            commands::sync_cmd::sync_import,
            commands::projects_cmd::list_projects,
            commands::projects_cmd::create_project,
            commands::projects_cmd::set_project_cover,
            commands::projects_cmd::clear_project_cover,
            commands::projects_cmd::toggle_project_favorite,
            commands::projects_cmd::hibernate_project,
            commands::projects_cmd::delete_projects,
            commands::projects_cmd::change_log_path,
            commands::projects_cmd::list_project_images,
            commands::projects_cmd::get_project_workspace_data,
            commands::projects_cmd::add_project_specialty,
            commands::projects_cmd::remove_project_specialty,
            commands::projects_cmd::empty_project_trash,
            commands::projects_cmd::export_project_backup,
            commands::projects_cmd::clear_all_relations,
            commands::projects_cmd::list_workspace_tools,
            commands::projects_cmd::list_merged_workspace_tools,
            commands::projects_cmd::create_workspace_tool,
            commands::projects_cmd::update_workspace_tool,
            commands::projects_cmd::delete_workspace_tool,
            commands::projects_cmd::import_workspace_tools,
            commands::projects_cmd::list_bookmarks,
            commands::projects_cmd::list_all_bookmarks,
            commands::projects_cmd::create_bookmark,
            commands::projects_cmd::update_bookmark,
            commands::projects_cmd::delete_bookmark,
            commands::projects_cmd::reorder_bookmarks,
            commands::projects_cmd::resolve_bookmark_icon,
            commands::projects_cmd::get_app_setting,
            commands::projects_cmd::set_app_setting,
            commands::projects_cmd::create_app_backup,
            commands::projects_cmd::list_app_backups,
            commands::projects_cmd::restore_app_backup,
            commands::window_cmd::window_minimize,
            commands::window_cmd::window_toggle_maximize,
            commands::window_cmd::window_is_maximized,
            commands::window_cmd::window_close,
            commands::window_cmd::window_start_dragging,
            commands::explorer_cmd::scan_project_files,
            commands::explorer_cmd::start_project_watch,
            commands::explorer_cmd::stop_project_watch,
            commands::explorer_cmd::list_explorer_items,
            commands::explorer_cmd::get_item_preview,
            commands::explorer_cmd::get_explorer_overview,
            commands::explorer_cmd::get_project_map,
            commands::explorer_cmd::get_project_tags,
            commands::explorer_cmd::apply_tags_to_paths,
            commands::explorer_cmd::set_project_tags,
            commands::explorer_cmd::get_folder_specialties_matrix,
            commands::explorer_cmd::add_folder_specialty,
            commands::explorer_cmd::set_folder_specialties,
            commands::explorer_cmd::remove_folder_specialty,
            commands::explorer_cmd::toggle_item_favorite,
            commands::explorer_cmd::create_folder,
            commands::explorer_cmd::add_external_files,
            commands::explorer_cmd::copy_move_items,
            commands::explorer_cmd::rename_item,
            commands::explorer_cmd::soft_delete_items,
            commands::explorer_cmd::restore_recycled_items,
            commands::explorer_cmd::empty_recycle_bin_items,
            commands::explorer_cmd::open_file_record,
            commands::explorer_cmd::print_explorer_item,
            commands::explorer_cmd::delete_activity_log,
            commands::explorer_cmd::get_view_state,
            commands::explorer_cmd::save_view_state,
            commands::search_cmd::search_files,
            commands::search_cmd::get_search_state,
            commands::search_cmd::save_search_state,
            commands::search_cmd::list_saved_searches,
            commands::search_cmd::save_search,
            commands::search_cmd::delete_saved_search,
            commands::search_cmd::list_search_history,
            commands::search_cmd::record_search_history,
            commands::search_cmd::clear_search_history,
            commands::preview_cmd::preview_pdf_page,
            commands::preview_cmd::preview_image,
            commands::preview_cmd::preview_text,
            commands::preview_cmd::preview_word_text,
            commands::preview_cmd::export_office_pdf,
            commands::preview_cmd::excel_page,
            commands::preview_cmd::video_info,
            commands::preview_cmd::extract_video_poster,
            commands::preview_cmd::archive_list,
            commands::preview_cmd::archive_extract,
            commands::cad_cmd::cad_window_context,
            commands::cad_cmd::cad_open_viewer,
            commands::cad_cmd::cad_close_viewer,
            commands::cad_cmd::cad_load_document,
            commands::cad_cmd::cad_clear_cache_reload,
            commands::cad_cmd::cad_viewport_buffer,
            commands::cad_cmd::cad_osnap,
            commands::cad_cmd::cad_pick_block,
            commands::cad_cmd::cad_select_similar,
            commands::cad_cmd::cad_block_schedule,
            commands::cad_cmd::cad_match_legend,
            commands::cad_cmd::cad_export_qs_schedule,
            commands::cad_cmd::cad_space_images,
            commands::cad_cmd::cad_load_markups,
            commands::cad_cmd::cad_save_markups,
            commands::cad_cmd::cad_clear_markups,
            commands::cad_cmd::cad_export_pdf,
            commands::cad_cmd::cad_export_png,
            commands::cad_cmd::cad_print,
            commands::cad_cmd::cad_open_in_autocad,
            commands::cad_cmd::cad_converter_status,
            commands::cad_cmd::cad_set_converter_path,
            commands::cad_cmd::cad_fast_preview,
            commands::cad_cmd::cad_prewarm_status,
            commands::cad_cmd::cad_set_resource_mode,
            commands::window_cmd::window_hide_to_tray,
            commands::window_cmd::app_exit,
            commands::quest_cmd::profile_get,
            commands::quest_cmd::profile_set,
            commands::quest_cmd::quest_get_state,
            commands::quest_cmd::quest_add_task,
            commands::quest_cmd::quest_toggle_task,
            commands::quest_cmd::quest_delete_task,
            commands::quest_cmd::quest_clear_completed,
            commands::quest_cmd::quest_refresh_calendar,
            commands::google_cmd::google_client_status,
            commands::google_cmd::google_save_client,
            commands::google_cmd::google_import_credentials_text,
            commands::google_cmd::google_import_credentials_file,
            commands::google_cmd::google_connect,
            commands::google_cmd::google_cancel_connect,
            commands::google_cmd::google_disconnect,
            commands::google_cmd::google_sync_now,
            commands::updater_cmd::updater_check,
            commands::updater_cmd::updater_download,
            commands::updater_cmd::updater_snooze,
            commands::updater_cmd::updater_state,
            google_hub::google_hub_open,
            google_hub::google_hub_sync_bounds,
            google_hub::google_hub_hide,
            google_hub::google_hub_back,
            google_hub::google_hub_reload,
            google_hub::google_hub_focus,
            google_hub::google_hub_status,
        ])
        .run(tauri::generate_context!())
        .expect("error while running RASD");
}
