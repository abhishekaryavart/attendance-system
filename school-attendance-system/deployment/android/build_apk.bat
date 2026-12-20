@echo off
echo Building IndicPro Mobile Production Release APK (HTTPS: https://erp.indicpro.com)...
cd /d "%~dp0..\..\mobile_app"
flutter build apk --release ^
  --dart-define=API_BASE_URL=https://erp.indicpro.com/api ^
  --dart-define=ERP_BASE_URL=https://erp.indicpro.com/api/erp ^
  --dart-define=ERP_REQUIRE_HTTPS=true
echo Build check complete. APK located under mobile_app\build\app\outputs\flutter-apk\
pause
