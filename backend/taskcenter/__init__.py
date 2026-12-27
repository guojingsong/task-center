"""V2 任务中心（Task Center）后端包。

模块划分：
  config   —— 运行配置（环境变量）
  domain   —— 状态机、角色权限、常量与错误类型
  db       —— SQLite 连接与表结构
  broker   —— SSE 事件广播
  service  —— 领域服务（唯一写入口，所有状态变化都落事件）
  app      —— FastAPI 路由与静态资源托管
  importer —— 从 V2 现有快照导入（只读）
  redaction —— 敏感信息脱敏（P-26 / B1）
  cli      —— 供执行 AI 使用的命令行客户端 taskctl
"""

__version__ = "2.2.0"
