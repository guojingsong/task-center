@echo off
rem V2 任务中心命令行客户端包装（W3 / tccloud 本机使用；默认连 127.0.0.1:8900）
setlocal
set "PYTHONPATH=C:\rhgc\task-center\backend"
if "%TASK_CENTER_URL%"=="" set "TASK_CENTER_URL=http://127.0.0.1:8900"
"C:\Users\Administrator\AppData\Local\Programs\Python\Python312\python.exe" -m taskcenter.cli %*
endlocal
