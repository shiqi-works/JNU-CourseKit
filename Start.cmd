@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
title JNU-CourseKit
set "PYEXE=D:\scoop\apps\python\3.14.5\python.exe"
if not exist "%PYEXE%" set "PYEXE=python"
"%PYEXE%" -I -B launcher.py %*
if errorlevel 1 pause
