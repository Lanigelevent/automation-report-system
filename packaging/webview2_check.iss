// WebView2 运行时探测（A-37 · WP-15）——被 packaging/installer.iss 的 [Code] 段 #include；
// 单源：安装器提示与行为测试（web/backend/tests/test_installer_webview2.py）共用这一份。
// 检测顺序：HKLM 64-bit WOW6432Node → HKLM 原生 → HKCU → HKCU WOW6432Node（同一客户端 GUID）。
const
  WebView2ClientGuid = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function WebView2VersionAt(RootKey: Integer; const SubKey: String): String;
var
  Ver: String;
begin
  Ver := '';
  if RegQueryStringValue(RootKey, SubKey, 'pv', Ver) then
  begin
    if (Ver <> '') and (Ver <> '0.0.0.0') then
      Result := Ver
    else
      Result := '';
  end
  else
    Result := '';
end;

function DetectWebView2Version(): String;
var
  Ver: String;
begin
  Ver := WebView2VersionAt(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\' + WebView2ClientGuid);
  if Ver = '' then
    Ver := WebView2VersionAt(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WebView2ClientGuid);
  if Ver = '' then
    Ver := WebView2VersionAt(HKCU, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WebView2ClientGuid);
  if Ver = '' then
    Ver := WebView2VersionAt(HKCU, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\' + WebView2ClientGuid);
  Result := Ver;
end;
