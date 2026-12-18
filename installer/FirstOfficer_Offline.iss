#define MyAppName "First Officer"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "First Officer Flight Deck"
#define MyAppExeName "FirstOfficer.exe"
#define DefaultModel "models/gemini-3.1-flash-live-preview"

[Setup]
AppId={{8D6E4B9E-5F2B-4B7A-9F53-3287B9D412A1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\FirstOfficer
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
WizardStyle=modern dynamic
OutputDir=..\dist
OutputBaseFilename=FirstOfficer_Setup
SetupIconFile=..\assets\first_officer.ico
Compression=lzma2/fast
SolidCompression=yes
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\FirstOfficer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
var
  ApiPage: TInputQueryWizardPage;

function JsonEscape(const S: String): String;
begin
  Result := S;
  StringChangeEx(Result, '\', '\\', True);
  StringChangeEx(Result, '"', '\"', True);
end;

function ReadExistingJsonField(const FilePath, Key: String): String;
var
  RawContent: AnsiString;
  Content, Pattern, Rest: String;
  P, Q: Integer;
begin
  Result := '';
  if not LoadStringFromFile(FilePath, RawContent) then Exit;
  Content := String(RawContent);
  Pattern := '"' + Key + '"';
  P := Pos(Pattern, Content);
  if P = 0 then Exit;
  Rest := Copy(Content, P + Length(Pattern), Length(Content));
  P := Pos(':', Rest);
  if P = 0 then Exit;
  Rest := Copy(Rest, P + 1, Length(Rest));
  P := Pos('"', Rest);
  if P = 0 then Exit;
  Rest := Copy(Rest, P + 1, Length(Rest));
  Q := Pos('"', Rest);
  if Q > 0 then
    Result := Copy(Rest, 1, Q - 1);
end;

procedure InitializeWizard;
var
  SettingsPath, ExistingKey, ExistingModel: String;
begin
  ApiPage := CreateInputQueryPage(
    wpSelectDir,
    'Gemini API Configuration',
    'Configure your AI Co-Pilot credentials',
    'Enter your Gemini API Key to enable voice & vision co-pilot features (updatable later in app Settings).'
  );
  ApiPage.Add('Gemini API Key (Required):', True);
  ApiPage.Add('Gemini Live Model:', False);

  SettingsPath := ExpandConstant('{localappdata}\FirstOfficer\settings.json');
  ExistingKey := ReadExistingJsonField(SettingsPath, 'api_key');
  ExistingModel := ReadExistingJsonField(SettingsPath, 'model');
  if ExistingModel = '' then ExistingModel := '{#DefaultModel}';

  ApiPage.Values[0] := ExistingKey;
  ApiPage.Values[1] := ExistingModel;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  KeyVal: String;
begin
  Result := True;
  if CurPageID = ApiPage.ID then begin
    KeyVal := Trim(ApiPage.Values[0]);
    if (KeyVal = '') or (KeyVal = 'your_gemini_api_key_here') then begin
      MsgBox('A valid Gemini API Key is required to configure First Officer.', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ConfigDir, SettingsPath, ApiKey, ModelVal, JsonBody: String;
begin
  if CurStep = ssPostInstall then begin
    ConfigDir := ExpandConstant('{localappdata}\FirstOfficer');
    ForceDirectories(ConfigDir);
    SettingsPath := ConfigDir + '\settings.json';
    ApiKey := Trim(ApiPage.Values[0]);
    ModelVal := Trim(ApiPage.Values[1]);
    if ModelVal = '' then ModelVal := '{#DefaultModel}';
    JsonBody := '{' + #13#10 +
      '  "api_key": "' + JsonEscape(ApiKey) + '",' + #13#10 +
      '  "model": "' + JsonEscape(ModelVal) + '"' + #13#10 +
      '}' + #13#10;
    SaveStringToFile(SettingsPath, AnsiString(JsonBody), False);
  end;
end;
