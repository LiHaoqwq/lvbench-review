@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 LVBench 标注检查工具...
python review_app.py
if errorlevel 1 (
  echo.
  echo 启动失败。请确认已安装 Python 3.8+，并且能在命令行运行 python。
  pause
)
