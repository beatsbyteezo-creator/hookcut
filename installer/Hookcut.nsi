Unicode true
Name "Hookcut"
OutFile "..\Hookcut-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\Hookcut"
RequestExecutionLevel user
Icon "..\frontend\hookcut.ico"
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Section
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  File /r "..\dist\Hookcut\*"
  FileOpen $0 "$INSTDIR\installed.marker" w
  FileClose $0
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$DESKTOP\Hookcut (instalado).lnk" "$INSTDIR\Hookcut.exe"
  CreateShortcut "$SMPROGRAMS\Hookcut.lnk" "$INSTDIR\Hookcut.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Hookcut" "DisplayName" "Hookcut"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Hookcut" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$DESKTOP\Hookcut (instalado).lnk"
  Delete "$SMPROGRAMS\Hookcut.lnk"
  Delete "$INSTDIR\Hookcut.exe"
  Delete "$INSTDIR\installed.marker"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir /r "$INSTDIR\_internal"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Hookcut"
SectionEnd
