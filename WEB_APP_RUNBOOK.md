# 本地 Web App 运行方式

推荐使用仓库根目录下的固定启动器，不再手动执行临时后台命令。

## 启动或重启

双击：

```text
start_stock_analysis_app.cmd
```

或在 PowerShell 中执行：

```powershell
& '.venv\Scripts\python.exe' scripts\manage_stock_app.py restart --replace-port-owner --open
```

启动成功后访问：

```text
http://127.0.0.1:8765/
```

## 查看状态

```powershell
& '.venv\Scripts\python.exe' scripts\manage_stock_app.py status
```

正常状态应显示：

```text
HTTP: ok
Port owners: <same pid as PID file>
```

## 停止

双击：

```text
stop_stock_analysis_app.cmd
```

或在 PowerShell 中执行：

```powershell
& '.venv\Scripts\python.exe' scripts\manage_stock_app.py stop --replace-port-owner
```

## 日志

- `stock_analysis_app/server_start.log`: 启动、绑定端口、监听状态
- `stock_analysis_app/server_error.log`: HTTP 请求日志和错误
- `stock_analysis_app/server_stdout.log`: 标准输出
- `stock_analysis_app/server.pid`: 当前服务 PID

## 日常刷新集成

`scripts/refresh_daily.py` 的最后一步会先执行 health check：

```powershell
& '.venv\Scripts\python.exe' scripts\manage_stock_app.py health --quiet --port 8765
```

如果服务已经正常运行，不会重启；如果服务不可访问，只会通过 cmd 入口启动：

```text
ensure_stock_analysis_app.cmd --port 8765
```
