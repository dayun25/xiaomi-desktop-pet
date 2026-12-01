@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [小咪] 正在启动桌面宠物...
uv run python -m app.main %*
echo.
echo [小咪] 进程已退出（错误码: %ERRORLEVEL%），按任意键关闭窗口。
pause >nul
