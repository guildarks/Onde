; Installeur d'Onde. Fabriqué par outils/fabriquer.py, qui donne NOM, EDITEUR, VERSION, SOURCE et SORTIE.
; ESSAI : sans registre ni droits administrateur, tout dans le dossier donné par /DIR.
;
; 1. La nouvelle version est extraite dans un dossier temporaire et se contrôle elle-même, puis l'ancien Onde est fermé.
;    Tout échec annule l'installation avant la moindre modification (PrepareToInstall).
; 2. Elle est copiée à côté de l'ancienne (dossier v1.2, Onde-nouveau.exe).
; 3. Onde-nouveau.exe prend la place d'Onde.exe, en un seul renommage. L'ancien dossier ne part qu'ensuite.
; Attention : dans [Files], une erreur d'AfterInstall est affichée puis IGNORÉE par Inno Setup. D'où la variable Bascule.

#define ID "7E0A5C64-2C0B-4B7E-9A53-61D1B8F0C2A9"
#ifdef ESSAI
  #define SUFFIXE "-essai"
  #define ARG " --essai ""{app}"""
#else
  #define SUFFIXE ""
  #define ARG ""
#endif

[Setup]
AppId={{{#ID}}{#SUFFIXE}
AppName={#NOM}
AppVersion={#VERSION}
AppVerName={#NOM} {#VERSION}
AppPublisher={#EDITEUR}
VersionInfoVersion={#VERSION}
DefaultDirName={autopf}\{#NOM}
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
UsePreviousAppDir=no
UsePreviousLanguage=no
UninstallDisplayIcon={app}\Onde.exe
UninstallDisplayName={#NOM}
SetupIconFile=..\onde\onde.ico
OutputDir={#SORTIE}
OutputBaseFilename=Onde-Setup-{#VERSION}{#SUFFIXE}
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
CloseApplications=no
RestartApplications=no
; Couleurs et logo d'Onde. Images : outils/images_installeur.py.
WizardStyle=modern dark hidebevels
WizardBackColor=#24121b
WizardImageFile=images\grande-*.png
WizardImageBackColor=#190b12
WizardSmallImageFile=images\petite-*.png
WizardSmallImageBackColor=none
#ifdef ESSAI
PrivilegesRequired=lowest
CreateUninstallRegKey=no
Compression=lzma2/fast
#else
PrivilegesRequired=admin
SetupMutex=Onde-Setup
Compression=lzma2/max
SolidCompression=yes
#endif

[Languages]
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"

[Messages]
SetupWindowTitle=Installer %1
WizardSelectTasks=Installer {#NOM} {#VERSION}
SelectTasksDesc=Égaliseur, volumes et profils pour le son de ton PC
SelectTasksLabel2=Clique sur Installer. À la fin, tu cliqueras sur Terminer pour ouvrir {#NOM} et régler ton son.
WizardPreparing=Vérification
PreparingDesc=La nouvelle version est contrôlée avant de changer quoi que ce soit.
WizardInstalling=Installation
InstallingLabel={#NOM} s'installe. Cela prend quelques secondes.
FinishedHeadingLabel={#NOM} est installé.
FinishedLabelNoIcons=Clique sur Terminer pour régler ton son.
FinishedLabel=Clique sur Terminer pour régler ton son.
ClickFinish={#NOM} s'ouvrira alors. Tu le retrouveras aussi dans le menu Démarrer.
ExitSetupTitle=Quitter l'installation
ExitSetupMessage=L'installation n'est pas finie. Si tu quittes maintenant, elle ne sera pas faite.%n%nQuitter ?
ConfirmUninstall=Désinstaller %1 maintenant ?%n%nRien n'a encore été changé.
UninstalledAll=%1 n'est plus installé sur ce PC.
UninstalledAndNeedsRestart=%1 n'est plus installé.%n%nIl reste à redémarrer le PC pour finir. Jusque-là, un jeu ou un appareil audio peut se tromper de sortie, et il ne faut pas réinstaller VB-CABLE.%n%nRedémarrer maintenant ?
FinishedRestartLabel=VB-CABLE demande de redémarrer le PC. {#NOM} s'ouvrira ensuite tout seul pour continuer.%n%nSi tu préfères plus tard, utilise bien « Redémarrer » : « Arrêter » ne suffit pas toujours.%n%nRedémarrer maintenant ?

[Tasks]
Name: "bureau"; Description: "Créer un raccourci sur le Bureau"; Flags: unchecked
; Jamais coché d'avance, même si une installation d'avant l'avait demandé (CurPageChanged). Déjà installé : pas montré.
Name: "vbcable"; Description: "Installer VB-CABLE pour le surround 7.1"; GroupDescription: "Facultatif, en essai. VB-CABLE est un pilote audio de VB-Audio (www.vb-cable.com). C'est un donationware : chaque don est bienvenu. Son installeur s'ouvrira et il faudra redémarrer le PC."; Flags: unchecked; Check: not CablePresent and not CableMoitie

[InstallDelete]
; Reste d'une installation coupée en route. La version en service n'est jamais celle-ci (voir PrepareToInstall).
Type: filesandordirs; Name: "{app}\v{#VERSION}"
Type: files; Name: "{app}\Onde-nouveau.exe"

[Files]
Source: "{#SOURCE}\v{#VERSION}\*"; DestDir: "{app}\v{#VERSION}"; Flags: recursesubdirs createallsubdirs ignoreversion
; En dernier : la bascule.
Source: "{#SOURCE}\{#NOM}.exe"; DestDir: "{app}"; DestName: "Onde-nouveau.exe"; Flags: ignoreversion; AfterInstall: Basculer

[Icons]
#ifdef ESSAI
Name: "{app}\menu\{#NOM}"; Filename: "{app}\Onde.exe"; Check: EnService
Name: "{app}\bureau\{#NOM}"; Filename: "{app}\Onde.exe"; Tasks: bureau; Check: EnService
#else
Name: "{autoprograms}\{#NOM}\{#NOM}"; Filename: "{app}\Onde.exe"; Check: EnService
Name: "{autodesktop}\{#NOM}"; Filename: "{app}\Onde.exe"; Tasks: bureau; Check: EnService
#endif

[INI]
Filename: "{app}\installation.ini"; Section: "Onde"; Key: "Version"; String: "{#VERSION}"; Check: EnService

[UninstallDelete]
Type: files; Name: "{app}\Onde.exe"
Type: files; Name: "{app}\installation.ini"
Type: filesandordirs; Name: "{app}\v{#VERSION}"

[Code]
var
  Bascule: Boolean;
  Avant: String; // version remplacée, ou vide
  CableInstalle: Boolean; // VB-CABLE vient d'être installé : redémarrage à proposer

function AllowSetForegroundWindow(Programme: DWORD): BOOL;
  external 'AllowSetForegroundWindow@user32.dll stdcall';

function MoveFileEx(Ancien, Nouveau: String; Options: DWORD): BOOL;
  external 'MoveFileExW@kernel32.dll stdcall';

// Retire le premier champ de S et le rend.
function Champ(var S: String): Int64;
var
  P: Integer;
begin
  P := Pos('.', S);
  if P = 0 then P := Length(S) + 1;
  Result := StrToInt64Def(Copy(S, 1, P - 1), 0);
  S := Copy(S, P + 1, Length(S));
end;

// -1, 0 ou 1, champ par champ : 0.9 est plus ancienne que 0.10.
function Comparer(A, B: String): Integer;
var
  X, Y: Int64;
  I: Integer;
begin
  Result := 0;
  for I := 1 to 4 do begin
    X := Champ(A);
    Y := Champ(B);
    if X <> Y then begin
      if X < Y then Result := -1 else Result := 1;
      Exit;
    end;
  end;
end;

function WebView2: Boolean;
var
  V: String;
begin
  Result := (RegQueryStringValue(HKLM32, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', V)
    or RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', V))
    and (V <> '') and (V <> '0.0.0.0');
end;

// Version en service, ou vide.
function Installee: String;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\Onde.exe')) then
    Result := GetIniString('Onde', 'Version', '', ExpandConstant('{app}\installation.ini'));
end;

// Dans les Applications installées de Windows, sous le nom que lui donne VB-Audio.
function CablePresent: Boolean;
begin
#ifdef ESSAI
  Result := ExpandConstant('{param:CABLE|0}') = '1';
#else
  Result := RegKeyExists(HKLM64, 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\VB:VBCABLE {87459874-1236-4469}')
    or RegKeyExists(HKLM32, 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\VB:VBCABLE {87459874-1236-4469}');
#endif
end;

// Désinstallé, mais Windows montre encore ses appareils : il attend un redémarrage pour finir.
function CableMoitie: Boolean;
#ifdef ESSAI
begin
  Result := ExpandConstant('{param:CABLE|0}') = 'moitie';
#else
var
  Noms: TArrayOfString;
  F, I: Integer;
  Cle, Carte: String;
  Etat: Cardinal;
begin
  Result := False;
  if CablePresent then Exit;
  for F := 0 to 1 do begin
    Cle := 'SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\';
    if F = 0 then Cle := Cle + 'Render' else Cle := Cle + 'Capture';
    if RegGetSubkeyNames(HKLM64, Cle, Noms) then
      for I := 0 to GetArrayLength(Noms) - 1 do
        if RegQueryDWordValue(HKLM64, Cle + '\' + Noms[I], 'DeviceState', Etat) and (Etat = 1)
          and RegQueryStringValue(HKLM64, Cle + '\' + Noms[I] + '\Properties', '{b3f8fa53-0004-438e-9003-51a46e139bfc},6', Carte)
          and (Carte = 'VB-Audio Virtual Cable') then
          Result := True;
  end;
#endif
end;

// Une mise à jour sans questions continue : elle n'installe jamais VB-CABLE.
function InitializeSetup: Boolean;
begin
  Result := not CableMoitie or (SuppressibleMsgBox('VB-CABLE est désinstallé, mais Windows attend un redémarrage pour finir.' + #13#10#13#10
    + 'Redémarre le PC, puis relance cet installeur. Tu pourras alors réinstaller VB-CABLE.' + #13#10#13#10
    + 'Installer {#NOM} quand même, sans VB-CABLE ?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDYES) = IDYES);
end;

var
  TachesVues: Boolean; // le choix d'une installation précédente n'est pas repris pour VB-CABLE
  CableVu: Boolean;

// L'installeur de VB-Audio s'ouvre, lancé par Onde avec les droits de l'utilisateur : Windows demande alors son accord. Un refus ou un échec
// ne change rien pour Onde. Jamais pendant une mise à jour sans questions.
procedure InstallerCable;
var
  Programme, Options: String;
  Code: Integer;
begin
  if not WizardIsTaskSelected('vbcable') or CablePresent or CableMoitie then Exit;
  Programme := ExpandConstant('{app}\Onde.exe');
  Options := '--vbcable';
#ifdef ESSAI
  Programme := ExpandConstant('{param:VBCABLE}');
  Options := '';
  if Programme = '' then Exit;
#else
  if WizardSilent then Exit;
#endif
  WizardForm.StatusLabel.Caption := 'VB-CABLE : clique sur « Install Driver » dans la fenêtre de VB-Audio.';
  if not ExecAsOriginalUser(Programme, Options, '', SW_SHOWNORMAL, ewWaitUntilTerminated, Code) then Code := -1;
  Log('VB-CABLE : ' + IntToStr(Code));
  CableInstalle := Code = 10;
  if Code = 4 then
    SuppressibleMsgBox('VB-CABLE n''a pas été installé : Windows n''a pas fini de retirer l''ancien. Redémarre le PC, puis installe-le dans la page Casque.', mbInformation, MB_OK, IDOK)
  else if (Code <> 10) and (Code <> 0) then
    SuppressibleMsgBox('VB-CABLE n''a pas été installé. {#NOM} marche normalement, sans le surround 7.1.' + #13#10#13#10 + 'Tu pourras réessayer dans la page Casque.', mbInformation, MB_OK, IDOK);
end;

// Inno Setup le demande une fois les fichiers en place, juste avant ssPostInstall : après, le redémarrage ne serait plus proposé.
function NeedRestart: Boolean;
begin
  if Bascule and not CableVu then begin
    CableVu := True;
    InstallerCable;
  end;
  Result := CableInstalle;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpSelectTasks then
    WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall);
  if (CurPageID = wpSelectTasks) and not TachesVues then begin
    TachesVues := True;
    if not WizardSilent then WizardSelectTasks('!vbcable');
  end;
  if (CurPageID = wpFinished) and CableInstalle then WizardForm.NoRadio.Checked := True; // jamais forcé
  WizardForm.FilenameLabel.Visible := False; // chemins des fichiers copiés : la barre suffit
  if (CurPageID = wpSelectTasks) and (Installee <> '') then
    WizardForm.SelectTasksLabel.Caption := 'Clique sur Installer pour passer de la version ' + Installee + ' à la {#VERSION}. Tes réglages sont gardés.';
  if (CurPageID = wpFinished) and (Avant <> '') then begin
    WizardForm.FinishedHeadingLabel.Caption := '{#NOM} est à jour';
    if not CableInstalle then // sinon, la question du redémarrage reste
      WizardForm.FinishedLabel.Caption := 'Version {#VERSION}. Tes réglages sont gardés.' + #13#10#13#10 + 'Clique sur Terminer pour ouvrir {#NOM}.';
  end;
  // Sans bascule, la dernière page dirait quand même que tout s'est bien passé.
  if (CurPageID = wpFinished) and not Bascule then begin
    WizardForm.FinishedHeadingLabel.Caption := 'L''installation a échoué';
    WizardForm.FinishedLabel.Caption := 'La nouvelle version n''a pas pu être mise en place. S''il y avait déjà une version, elle est toujours là. Redémarre le PC, puis réessaie.';
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Actuelle, Nouveau: String;
  Code: Integer;
begin
  Result := '';
  Actuelle := Installee;
  Avant := Actuelle;
  if Actuelle <> '' then begin
    if Comparer('{#VERSION}', Actuelle) < 0 then
      Result := 'La version ' + Actuelle + ' est déjà installée, et elle est plus récente. Rien n''a été changé.'
    else if Comparer('{#VERSION}', Actuelle) = 0 then
      Result := 'La version ' + Actuelle + ' est déjà installée. Rien n''a été changé.';
  end;
  if (Result = '') and not WebView2 then
    Result := 'Il manque un composant de Windows, WebView2. Installe « Evergreen Bootstrapper » depuis developer.microsoft.com/microsoft-edge/webview2, puis relance cet installeur.';
  if Result <> '' then Exit;
  ExtractTemporaryFiles('{app}\*');
  Nouveau := ExpandConstant('{tmp}') + '\{app}\Onde-nouveau.exe';
  if not Exec(Nouveau, '--verifier "' + ExpandConstant('{tmp}\rapport.json') + '"', '', SW_HIDE, ewWaitUntilTerminated, Code) then Code := -1;
  Log('Contrôle : ' + IntToStr(Code));
  if Code <> 0 then
    Result := 'La nouvelle version ne fonctionne pas sur ce PC (contrôle ' + IntToStr(Code) + '). Rien n''a été changé.'
  else if not Exec(Nouveau, ExpandConstant('--fermer{#ARG}'), '', SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
    Result := '{#NOM} ne se ferme pas. Quitte-le par son icône près de l''horloge, puis recommence.';
end;

procedure Basculer;
var
  Essai: Integer;
begin
  for Essai := 1 to 20 do begin
    // Remplacer, et écrire sur le disque avant de continuer.
    Bascule := MoveFileEx(ExpandConstant('{app}\Onde-nouveau.exe'), ExpandConstant('{app}\Onde.exe'), 9);
    if Bascule then Exit;
    Sleep(250);
  end;
  DeleteFile(ExpandConstant('{app}\Onde-nouveau.exe'));
  DelTree(ExpandConstant('{app}\v{#VERSION}'), True, True, True);
  SuppressibleMsgBox('Windows refuse de remplacer Onde.exe. L''ancienne version reste en place.', mbError, MB_OK, IDOK);
end;

function EnService: Boolean;
begin
  Result := Bascule;
end;

// Sans bascule, Inno Setup croirait avoir réussi.
function GetCustomSetupExitCode: Integer;
begin
  if Bascule then Result := 0 else Result := 20;
end;

// Une seule fenêtre à la fois : Onde s'ouvre après le clic sur « Terminer » (ou à la fin d'une mise à jour sans questions), sans droits
// administrateur. Aussi après une mise à jour : c'est ce lancement qui corrige « Lancer Onde avec Windows ».
procedure OuvrirOnde;
var
  Programme: String;
  Code: Integer;
begin
  Programme := ExpandConstant('{app}\Onde.exe');
#ifdef ESSAI
  Programme := ExpandConstant('{param:OUVRIR}'); // programme d'essai, à la place du vrai Onde
  if Programme = '' then Exit;
#endif
  AllowSetForegroundWindow($FFFFFFFF); // sinon Windows laisserait sa fenêtre derrière les autres
  if not ExecAsOriginalUser(Programme, '--devant', '', SW_SHOWNORMAL, ewNoWait, Code) then
    Log('Onde non ouvert : ' + SysErrorMessage(Code));
  WizardForm.Hide;
end;

// Les anciennes versions ne partent qu'une fois la nouvelle en service.
procedure CurStepChanged(CurStep: TSetupStep);
var
  R: TFindRec;
  Code: Integer;
begin
  if (CurStep = ssDone) and Bascule and not CableInstalle then OuvrirOnde;
#ifndef ESSAI
  // La veille du surround tient l'ancien dossier : elle s'arrête, le nouvel Onde la relance.
  if (CurStep = ssPostInstall) and Bascule then
    ExecAsOriginalUser(ExpandConstant('{app}\Onde.exe'), '--fermer-surround', '', SW_HIDE, ewWaitUntilTerminated, Code);
#endif
  if (CurStep = ssPostInstall) and Bascule and FindFirst(ExpandConstant('{app}\v*'), R) then
    try
      repeat
        if (R.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0) and (R.Attributes and $400 = 0) and (Length(R.Name) > 1)
          and (R.Name[2] >= '0') and (R.Name[2] <= '9') and (CompareText(R.Name, 'v{#VERSION}') <> 0) then
          DelTree(ExpandConstant('{app}\') + R.Name, True, True, True);
      until not FindNext(R);
    finally
      FindClose(R);
    end;
end;

// --- Désinstallation : la page de choix, la confirmation d'Inno Setup, le travail, puis le bilan. Rien ne change avant la confirmation.
var
  ToutSupprimer, RetirerCable, RetirerApo, ARedemarrer: Boolean;
  Garder, Supprimer: TNewRadioButton;
  Continuer: TNewButton;

function ApoPresent: Boolean;
var
  D: String;
begin
  Result := RegQueryStringValue(HKLM64, 'SOFTWARE\EqualizerAPO', 'InstallPath', D) and FileExists(AddBackslash(D) + 'EqualizerAPO.dll');
end;

function Reglages: String;
begin
#ifdef ESSAI
  Result := ExpandConstant('{app}\Onde');
#else
  Result := ExpandConstant('{userappdata}\Onde');
#endif
end;

procedure Choisi(Sender: TObject);
begin
  Continuer.Enabled := Garder.Checked or Supprimer.Checked;
end;

function Texte(F: TSetupForm; Quoi: String; X, Y, H, Taille: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(F);
  Result.Parent := F;
  Result.AutoSize := False;
  Result.WordWrap := True;
  Result.SetBounds(ScaleX(X), ScaleY(Y), F.ClientWidth - ScaleX(X + 24), ScaleY(H));
  Result.Font.Size := Taille;
  Result.Caption := Quoi;
end;

function Choix(F: TSetupForm; Quoi: String; Y: Integer): TNewRadioButton;
begin
  Result := TNewRadioButton.Create(F);
  Result.Parent := F;
  Result.SetBounds(ScaleX(24), ScaleY(Y), F.ClientWidth - ScaleX(48), ScaleY(24));
  Result.Font.Size := 11;
  Result.Font.Style := [fsBold];
  Result.Caption := Quoi;
  Result.OnClick := @Choisi;
end;

function ApoParOnde: Boolean;
var
  T: AnsiString;
begin
  Result := LoadStringFromFile(Reglages + '\assistant.json', T) and (Pos('"par_onde": true', String(T)) > 0);
end;

// Coché d'avance seulement si c'est Onde qui l'a installé.
function Case_(F: TSetupForm; Quoi: String; Y: Integer; ParOnde: Boolean): TNewCheckBox;
begin
  Result := TNewCheckBox.Create(F);
  Result.Parent := F;
  Result.SetBounds(ScaleX(24), ScaleY(Y), F.ClientWidth - ScaleX(48), ScaleY(24));
  Result.Font.Size := 10;
  Result.Caption := Quoi;
  Result.Checked := ParOnde;
end;

// Aucun choix d'avance pour les réglages : le bouton reste gris tant que rien n'est choisi. Faux : annulé.
function PageReglages: Boolean;
var
  F: TSetupForm;
  Annuler: TNewButton;
  Cable, Apo: TNewCheckBox;
begin
  F := CreateCustomForm(500, 424, False, False);
  try
    F.Caption := 'Désinstaller {#NOM}';
    Texte(F, 'Que faire de tes réglages ?', 24, 20, 30, 14);
    Garder := Choix(F, 'Garder mes réglages', 66);
    Texte(F, 'Tes réglages, tes profils et la sauvegarde de « Rendre le son » restent sur ce PC. Tu les retrouveras si tu réinstalles {#NOM}.', 44, 92, 44, 9);
    Supprimer := Choix(F, 'Tout supprimer', 146);
    Texte(F, 'Tes réglages, tes profils et la sauvegarde de « Rendre le son » sont effacés. Impossible de revenir en arrière.', 44, 172, 44, 9);
    if CablePresent or CableMoitie or ApoPresent then
      Texte(F, 'Retirer aussi', 24, 228, 24, 11).Font.Style := [fsBold];
    if CablePresent then
      Cable := Case_(F, 'VB-CABLE, le câble du surround 7.1', 256, FileExists(Reglages + '\cable.json'))
    else if CableMoitie then
      Texte(F, 'VB-CABLE est déjà désinstallé : il attend un redémarrage du PC.', 24, 258, 24, 9);
    if ApoPresent then
      Apo := Case_(F, 'Equalizer APO, le moteur de l''égaliseur', 284, ApoParOnde);
    if CablePresent or ApoPresent then
      Texte(F, 'D''autres logiciels peuvent s''en servir. VB-CABLE part d''abord, puis Equalizer APO, avec leurs propres désinstalleurs. Un seul redémarrage sera proposé, à la fin.', 24, 316, 48, 9);
    Annuler := TNewButton.Create(F);
    Annuler.Parent := F;
    Annuler.SetBounds(F.ClientWidth - ScaleX(114), F.ClientHeight - ScaleY(46), ScaleX(90), ScaleY(28));
    Annuler.Caption := 'Annuler';
    Annuler.ModalResult := mrCancel;
    Annuler.Cancel := True;
    Continuer := TNewButton.Create(F);
    Continuer.Parent := F;
    Continuer.SetBounds(F.ClientWidth - ScaleX(234), F.ClientHeight - ScaleY(46), ScaleX(110), ScaleY(28));
    Continuer.Caption := 'Désinstaller';
    Continuer.ModalResult := mrOk;
    Continuer.Enabled := False;
    F.ActiveControl := Annuler;
    Result := F.ShowModal = mrOk;
    ToutSupprimer := Supprimer.Checked;
    if Cable <> nil then RetirerCable := Cable.Checked;
    if Apo <> nil then RetirerApo := Apo.Checked;
  finally
    F.Free;
  end;
end;

// Sans fenêtre, les réglages restent, sauf avec /REGLAGES=supprimer.
function InitializeUninstall: Boolean;
begin
  Result := True;
  ToutSupprimer := CompareText(ExpandConstant('{param:REGLAGES|}'), 'supprimer') = 0;
  if not UninstallSilent then Result := PageReglages;
end;

// Ce qui est vraiment sur le disque, pas ce qui était demandé.
function Bilan: String;
begin
  if not DirExists(Reglages) then
    Result := 'SUPPRIMÉ : {#NOM}, tes réglages, tes profils et la sauvegarde de « Rendre le son ».'
  else if ToutSupprimer then
    Result := 'SUPPRIMÉ : {#NOM}.' + #13#10#13#10 + 'PAS SUPPRIMÉ : tes réglages. Windows a refusé d''effacer ce dossier, tu peux le supprimer toi-même :' + #13#10 + Reglages
  else
    Result := 'SUPPRIMÉ : {#NOM}.' + #13#10#13#10 + 'GARDÉ : tes réglages, tes profils et la sauvegarde de « Rendre le son », dans :' + #13#10 + Reglages;
  // La DLL d'Equalizer APO reste jusqu'au redémarrage : c'est son inscription dans Windows qui compte.
  if RegKeyExists(HKLM64, 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\EqualizerAPO') then
    Result := Result + #13#10#13#10 + 'Equalizer APO reste. Il a son propre désinstalleur, dans « Applications installées ».'
  else if RetirerApo then
    Result := Result + #13#10#13#10 + 'RETIRÉ : Equalizer APO. Ses fichiers de réglage restent dans son dossier.';
  if CableMoitie then
    Result := Result + #13#10#13#10 + 'RETIRÉ : VB-CABLE. Il disparaîtra au redémarrage : ne le réinstalle pas avant. Vérifie ensuite ton micro et ta sortie dans Windows.'
  else if CablePresent then
    Result := Result + #13#10#13#10 + 'VB-CABLE reste. Pour l''enlever : « Applications installées », VBCABLE, Désinstaller, puis « Remove Driver », et redémarre.';
end;

// Proposé, jamais forcé ; sans fenêtre, rien ne redémarre.
function UninstallNeedRestart: Boolean;
begin
  Result := ARedemarrer and not UninstallSilent;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Code: Integer;
  Options: String;
begin
  // Le son d'abord : si Onde n'arrive pas à remettre l'état d'avant, aucun fichier n'est retiré.
  if (CurUninstallStep = usUninstall) and FileExists(ExpandConstant('{app}\Onde.exe')) then begin
    Options := ExpandConstant('--desinstaller{#ARG}');
    if UninstallSilent then Options := Options + ' --silencieux';
    if ToutSupprimer then Options := Options + ' --effacer-reglages';
    if RetirerCable then Options := Options + ' --retirer-cable';
    if RetirerApo then Options := Options + ' --retirer-apo';
    if not Exec(ExpandConstant('{app}\Onde.exe'), Options, '', SW_SHOW, ewWaitUntilTerminated, Code) or ((Code <> 0) and (Code <> 10)) then begin
      SuppressibleMsgBox('{#NOM} n''a pas été désinstallé. Tu peux réessayer plus tard.', mbInformation, MB_OK, IDOK);
      Abort;
    end;
    ARedemarrer := Code = 10;
  end;
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    MsgBox(Bilan, mbInformation, MB_OK);
end;
