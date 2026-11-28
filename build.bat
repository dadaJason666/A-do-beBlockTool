@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo [1/3] 安装依赖 (pyinstaller + pywin32)...
python -m pip install --upgrade pyinstaller pywin32
if errorlevel 1 goto :err

echo [2/3] 清理旧构建...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

echo [3/3] 打包绿色单文件 exe...
python -m PyInstaller -F -w --uac-admin -n A-do-beBlockTool --noconfirm --add-data "donate_alipay_display.png;." --add-data "donate_wechat_display.png;." A-do-be_block_tool.py
if errorlevel 1 goto :err

echo.
echo 打包完成: %~dp0dist\A-do-beBlockTool.exe
pause
exit /b 0

:err
echo.
echo 打包失败，请检查上面的错误信息。
pause
exit /b 1
