; Installateur Windows de ZK Odoo Sync (Inno Setup 6).
; Compilé par construire_installateur.bat après la fabrication de dist\ZKOdooSync.exe.

#define AppName "ZK Odoo Sync"
#define AppVersion "1.6.0"
#define AppPublisher "Desamba Dieng"
#define AppExe "ZKOdooSync.exe"

[Setup]
AppId={{6B2C9A41-7D3E-4F0B-9C55-2A8E1D4F7B10}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=ZKOdooSync-Setup-{#AppVersion}
SetupIconFile=..\assets\logo.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
WizardImageFile=..\assets\wizard.bmp
WizardSmallImageFile=..\assets\wizard_small.bmp
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}

[Languages]
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Créer un raccourci sur le Bureau"; GroupDescription: "Raccourcis :"
Name: "nightly"; Description: "Synchroniser automatiquement chaque jour à 23:59 (tâche planifiée Windows, même logiciel fermé ; heure modifiable dans Paramètres)"; GroupDescription: "Synchronisation :"

[Dirs]
; Données partagées entre le logiciel et la tâche planifiée : modifiables par les utilisateurs.
Name: "{commonappdata}\{#AppName}"; Permissions: users-modify

[Files]
Source: "..\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; DestName: "Lisez-moi.md"; Flags: ignoreversion

[Registry]
; Démarrage avec Windows : la valeur est créée par le logiciel, supprimée à la désinstallation.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "{#AppName}"; Flags: uninsdeletevalue

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Synchroniser maintenant"; Filename: "{app}\{#AppExe}"; Parameters: "--sync"; IconFilename: "{app}\{#AppExe}"
Name: "{group}\Dossier des données"; Filename: "{commonappdata}\{#AppName}"
Name: "{group}\Désinstaller {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "--install-task 23:59"; Flags: runhidden waituntilterminated; Tasks: nightly; StatusMsg: "Création de la tâche planifiée…"
Filename: "{app}\{#AppExe}"; Description: "Lancer {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\{#AppExe}"; Parameters: "--remove-task"; Flags: runhidden waituntilterminated; RunOnceId: "DelTask"

[Code]
// Le logiciel reste actif près de l'horloge quand on ferme sa fenêtre : on l'arrête avant de le remplacer,
// sinon l'ancienne version continuerait de tourner (et l'exe, verrouillé, ne serait pas mis à jour).
procedure StopRunningApp();
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM {#AppExe}', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(800);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopRunningApp();
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  StopRunningApp();
  Result := True;
end;

// Les données (paramètres, historique) sont conservées sauf si l'utilisateur accepte de les supprimer.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    if MsgBox('Supprimer aussi les données (paramètres, présences et journaux) ?' + #13#10 +
              ExpandConstant('{commonappdata}\{#AppName}'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(ExpandConstant('{commonappdata}\{#AppName}'), True, True, True);
end;
