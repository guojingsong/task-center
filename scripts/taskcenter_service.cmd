@echo off
rem V2 任务中心常驻看护启动脚本（W3 / tccloud：C:\rhgc\task-center）
cd /d C:\rhgc\task-center
if not exist "C:\rhgc\task-center\logs" mkdir "C:\rhgc\task-center\logs"
"C:\Users\Administrator\AppData\Local\Programs\Python\Python312\python.exe" "C:\rhgc\task-center\scripts\taskcenter_service.py" >> "C:\rhgc\task-center\logs\service.out" 2>&1
