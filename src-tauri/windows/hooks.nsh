; Rasd (رصد) — Production Bilingual (Arabic / English) NSIS Installer Hooks (Tauri v2).
;
; Macros provided to Tauri v2 installer.nsi:
;   - NSIS_HOOK_PREINSTALL    : Running Instance Guard (gracefully closes rasd.exe / tray)
;   - NSIS_HOOK_POSTINSTALL   : Add/Remove Programs metadata reinforcement
;   - NSIS_HOOK_POSTUNINSTALL : Interactive bilingual data-safety prompt (skipped on /S & /UPDATE)
;
; Guarantees:
;   - Silent updates (/S or /UPDATE) NEVER show blocking popups.
;   - The user's Log projects folder ($LOCALAPPDATA\Rasd\Log or custom Log path) is NEVER touched.

!macro NSIS_HOOK_PREINSTALL
  ; Running Instance Guard: close any running Rasd window or System Tray instance
  ; before replacing rasd.exe so upgrades and /S silent auto-updates never fail on file locks.
  nsExec::ExecToStack 'taskkill /IM "${MAINBINARYNAME}.exe"'
  Pop $0
  Pop $1
  ${If} $0 = 0
    ; Process received graceful close signal; wait briefly for clean teardown.
    Sleep 1200
  ${EndIf}
  ; Force-close any remaining background / tray instance and child processes (e.g. CAD converter).
  nsExec::ExecToStack 'taskkill /IM "${MAINBINARYNAME}.exe" /T /F'
  Pop $0
  Pop $1
  ${If} $0 = 0
    Sleep 400
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREFINISHPAGE
  ; Fresh interactive per-machine installs create the Desktop shortcut on the Finish page
  ; (after NSIS_HOOK_POSTINSTALL). Wrap it so the newly created shortcut also grants
  ; BUILTIN\Users (S-1-5-32-545) Modify permission for UAC-free live theme icon updates.
  Function RasdCreateDesktopShortcutWithAcl
    Call CreateOrUpdateDesktopShortcut
    ${If} ${FileExists} "$DESKTOP\${PRODUCTNAME}.lnk"
      nsExec::ExecToStack 'icacls "$DESKTOP\${PRODUCTNAME}.lnk" /grant "*S-1-5-32-545:(M)"'
      Pop $0
      Pop $1
    ${EndIf}
  FunctionEnd
  !undef MUI_FINISHPAGE_SHOWREADME_FUNCTION
  !define MUI_FINISHPAGE_SHOWREADME_FUNCTION RasdCreateDesktopShortcutWithAcl
!macroend

!macro NSIS_HOOK_POSTINSTALL
  ; Reinforce Add/Remove Programs metadata (icon, publisher, GitHub links).
  ; Start Menu shortcut, Desktop shortcut, and "Launch Rasd" finish-page toggle
  ; (auto-skipped on /S) are configured by Tauri v2 installer.nsi.
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\${MAINBINARYNAME}.exe,0"
  WriteRegStr SHCTX "${UNINSTKEY}" "Publisher" "ENG. Amr Hesham"
  WriteRegStr SHCTX "${UNINSTKEY}" "URLInfoAbout" "https://github.com/engamrhesham2002-cell/Rasd"
  WriteRegStr SHCTX "${UNINSTKEY}" "URLUpdateInfo" "https://github.com/engamrhesham2002-cell/Rasd/releases"
  WriteRegStr SHCTX "${UNINSTKEY}" "HelpLink" "https://github.com/engamrhesham2002-cell/Rasd"
  ; Allow standard users to update Rasd shortcut IconLocation in-place on live theme switches
  ; without UAC prompts or duplicate Desktop shortcuts (S-1-5-32-545 = BUILTIN\Users).
  ${If} ${FileExists} "$DESKTOP\${PRODUCTNAME}.lnk"
    nsExec::ExecToStack 'icacls "$DESKTOP\${PRODUCTNAME}.lnk" /grant "*S-1-5-32-545:(M)"'
    Pop $0
    Pop $1
  ${EndIf}
  ${If} ${FileExists} "$SMPROGRAMS\${PRODUCTNAME}.lnk"
    nsExec::ExecToStack 'icacls "$SMPROGRAMS\${PRODUCTNAME}.lnk" /grant "*S-1-5-32-545:(M)"'
    Pop $0
    Pop $1
  ${EndIf}
  ${If} ${FileExists} "$SMPROGRAMS\${PRODUCTNAME}\${PRODUCTNAME}.lnk"
    nsExec::ExecToStack 'icacls "$SMPROGRAMS\${PRODUCTNAME}\${PRODUCTNAME}.lnk" /grant "*S-1-5-32-545:(M)"'
    Pop $0
    Pop $1
  ${EndIf}
  ; Refresh Windows Explorer icon cache immediately so updated RASD desktop/Start Menu icons appear.
  System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, i 0, i 0)'
  nsExec::ExecToStack 'ie4uinit.exe -show'
  Pop $0
  Pop $1
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ; Never delete user data during an in-place update (/UPDATE).
  ${If} $UpdateMode = 1
    Goto rasd_postuninstall_done
  ${EndIf}

  ; Ensure $LOCALAPPDATA points to the active user profile.
  SetShellVarContext current

  ; Check whether Rasd app-data or Google Hub profile folders exist.
  StrCpy $R0 "0"
  IfFileExists "$LOCALAPPDATA\Rasd\.rasd_data\*.*" 0 +2
    StrCpy $R0 "1"
  IfFileExists "$LOCALAPPDATA\Rasd\google_web_profile\*.*" 0 +2
    StrCpy $R0 "1"

  ${If} $R0 == "0"
    Goto rasd_postuninstall_done
  ${EndIf}

  ; Silent uninstall (/S): zero blocking popups. Only remove app data if /DELETEAPPDATA was explicitly passed.
  ${If} ${Silent}
    ${If} $DeleteAppDataCheckboxState = 1
      Goto rasd_postuninstall_remove
    ${EndIf}
    Goto rasd_postuninstall_done
  ${EndIf}

  ; Interactive uninstall: clear bilingual (Arabic/English) confirmation dialog.
  ; Default button is NO (MB_DEFBUTTON2) so user data is safe unless explicitly confirmed.
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 \
    "هل تريد حذف بيانات تطبيق رصد (الإعدادات، الفهرس، الوسوم، المهام اليومية والنسخ الاحتياطية)؟$\r$\n($LOCALAPPDATA\Rasd\.rasd_data)$\r$\n$\r$\nملاحظة هامة: مجلد مشاريعك (Log) لن يتم لمسه أو حذفه أبداً.$\r$\n$\r$\nDelete Rasd app data (settings, index DB, tags, daily quests & backups)?$\r$\nYour Log projects folder will NEVER be touched or deleted.$\r$\n$\r$\n[Yes / نعم = Delete app data | No / لا = Keep data]" \
    /SD IDNO IDYES rasd_postuninstall_remove IDNO rasd_postuninstall_done

  rasd_postuninstall_remove:
    RMDir /r "$LOCALAPPDATA\Rasd\.rasd_data"
    RMDir /r "$LOCALAPPDATA\Rasd\google_web_profile"
    ; Non-recursive RMDir: only removes $LOCALAPPDATA\Rasd when completely empty.
    ; The user's Log folder ($LOCALAPPDATA\Rasd\Log or custom path) is NEVER touched.
    RMDir "$LOCALAPPDATA\Rasd"

  rasd_postuninstall_done:
!macroend
