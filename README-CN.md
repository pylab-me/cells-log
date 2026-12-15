# cells-log

[English](README.md) | [中文](README-CN.md)

## 1. 介绍

**cells-log** 是面向 Python 服务、命令行应用、异步 worker 与数据管道的轻量结构化日志库。它构建于 Python 标准库 `logging` 之上，提供结构化字段、请求级上下文、可配置的 text/JSON 输出、文件轮转，以及可选的有界队列投递。

- **Python：** 3.10+；运行时无强制第三方依赖。
- **导入：** `cells.log`。
- **默认：** JSON 输出到 stderr、同步投递、无 ANSI 颜色、不写日志文件、不接管 root logger。
- **所有权：** 应用代码发出事件；cells-log 管理格式化与投递。既有第三方 logger 可显式捕获。

本库追求可预测的行为：配置可替换、队列记录可排空、字段处理失败时不会回退为暴露未处理字段。

## 2. DFD — 数据流图

```mermaid
flowchart TD
    A[应用代码] --> B[BoundLogger: message + fields]
    X[第三方 stdlib logging] --> C[受管 stdlib Logger]
    B --> C
    V[ContextVar: trace ID + request fields] --> D[上下文快照]
    C --> E[SwitchingHandler]
    E --> D
    D --> F{启用队列?}
    F -->|否| H[Formatter + field processor]
    F -->|是| G[有界队列 + listener]
    G --> H
    F -.->|队列满: drop / block / sync fallback| J[背压处理]
    J -.->|Sync fallback| H
    H --> K[控制台: text / JSON]
    H --> L[汇总文件: text / JSON]
    H --> M[模块文件: text / JSON]
```

上下文快照在生产线程上、入队之前取得；字段处理器与渲染器在 sink 格式化记录时运行，且处理器对每条记录**至多运行一次**，即使启用了多个 sink。队列提供异步的**进程内**投递，不是持久化存储。Sink 失败与队列丢失可观测，但无法事后恢复。

## 3. 快速开始

从 [Pypi](https://pypi.org/project/cells-log/) 安装:

```bash
pip install cells-log
```

从仓库安装：

```bash
python -m pip install -e .
```

在应用启动时配置一次，然后按稳定的模块名取得 logger：

```python
from pathlib import Path

from cells.log import LogConfig, configure_logging, get_logger, log_context, shutdown_logging

configure_logging(
    LogConfig(
        app_name="checkout",
        level="INFO",
        format="json",
        format_for_console="text",
        format_for_file="json",
        log_dir=Path("./logs"),
        enable_total_file=True,
    ),
    strict=True,
)

try:
    log = get_logger("checkout.payment").bind(component="payments")
    with log_context(trace_id="trace-123", request_id="req-42"):
        log.info("payment.authorized", order_id="o-17", amount=199.0)
        try:
            raise RuntimeError("gateway unavailable")
        except RuntimeError:
            log.exception("payment.failed", order_id="o-17")
finally:
    shutdown_logging()
```

控制台输出可读文本；`./logs/checkout.log` 接收结构化 JSON 行。`format_for_console` 与 `format_for_file` 为 `None` 时继承 `format`。文件输出为 opt-in，且要求 `log_dir`。

仅为控制台文本日志启用终端颜色：

```python
LogConfig(format_for_console="text", console_color="auto")  # 仅当 stdout/stderr 是 TTY
LogConfig(format_for_console="text", console_color="always")  # 经管道也强制 ANSI
```

默认 `console_color=False`，避免在 CI、文件、JSON 与日志采集器中出现 ANSI 转义。

对既有框架 logger，按精确名称 opt-in 捕获，而不是自动接管 root logger：

```python
LogConfig(capture_loggers=("uvicorn.error", "sqlalchemy.engine"))
```

被捕获 logger 的 handler 会被临时替换，并在 shutdown 时恢复。不要同时捕获 `get_logger()` 拥有的 logger 名。

## 4. 公共 API

| API | 用途 |
|---|---|
| `LogConfig(...)` | 配置 sink、格式、轮转、队列与可选集成。 |
| `configure_logging(config, force=True, strict=False)` | 激活或替换日志配置；`strict=True` 时拒绝无效的显式配置。 |
| `bootstrap_logging(app_name="app", env_prefix="CELLS_LOG")` | 早期启动的纯控制台日志（禁用文件与队列）。 |
| `config_from_env(...)` | 构建 `LogConfig`，不激活。 |
| `configure_logging_from_env(...)` | 构建并激活环境驱动的配置。 |
| `get_logger(name=None)` | 取得 `BoundLogger`；用模块名，不要用动态的用户/请求 ID。 |
| `log.bind(**fields)` | 返回带持久字段的新 logger；不修改原 logger。 |
| `log.trace/debug/info/success/warning/error/fail/critical(message, **fields)` | 以命名的结构化字段发出消息。`success` = INFO；`fail` = ERROR。 |
| `log.exception(message, **fields)` | 以 ERROR 发出并附当前异常 traceback（通常在 `except` 内）。 |
| `log.is_enabled_for(level)` | 检查某级别是否启用。 |
| `log.timings(event, metrics=(), **fields)` | 收集阶段耗时并发出单条汇总。 |
| `log_context(trace_id=None, **fields)` | 作用域化的 trace ID 与字段，退出时自动恢复。 |
| `set_trace_id` / `reset_trace_id` | 低层 trace 上下文 token 管理。 |
| `bind_log_context` / `reset_log_context` | 低层字段上下文 token 管理。 |
| `get_trace_id()` / `get_log_context()` | 读取当前上下文。 |
| `flush_logging(timeout=None)` | 排空已接受的队列记录并 flush 活跃 sink；返回 `bool`。 |
| `get_queue_stats()` | 读取队列接受、丢弃、fallback、错误与延迟计数。 |
| `shutdown_logging()` | 排空、关闭 sink、恢复受管的外部 logger 状态。 |

`BoundLogger` 方法接受 **`message, **fields`**，不是标准 `logging` 的位置插值写法（`log.info("x=%s", x)`）。标准 logging 集成仍遵循 stdlib 约定，继续使用既有 `logging.getLogger(...)` 调用。

其它导出名包括 `TimingCollector`、`LogStage`、`TRACE_LEVEL_NUM`、`parse_log_level`、`FieldProcessor` 与 `JsonDumps`；普通应用代码很少需要直接导入它们。

## 5. 环境变量

使用 `configure_logging_from_env(env_prefix="CELLS_LOG")`。按需把 `CELLS_LOG` 换成自己的前缀。显式 `app_name` 优先于 `base.app_name`；环境值覆盖 base 配置中的受支持字段。

| 变量 | 值 / 作用 |
|---|---|
| `CELLS_LOG_LEVEL` | 级别：`TRACE`、`DEBUG`、`INFO`、`WARNING`、`ERROR`、`CRITICAL`。 |
| `CELLS_LOG_FORMAT` | 默认格式：`json` 或 `text`。 |
| `CELLS_LOG_FORMAT_FOR_CONSOLE` | 控制台覆盖：`json` 或 `text`。 |
| `CELLS_LOG_FORMAT_FOR_FILE` | 文件覆盖：`json` 或 `text`。 |
| `CELLS_LOG_DIR` | 文件 sink 的目录。 |
| `CELLS_LOG_FILE` | 汇总文件名/路径。 |
| `CELLS_LOG_ENABLE_CONSOLE` | 启用或禁用控制台 sink。 |
| `CELLS_LOG_CONSOLE_COLOR` | `false`（默认）、`true`/`auto`（仅 TTY），或 `always`（文本控制台强制 ANSI）。 |
| `CELLS_LOG_ENABLE_MODULE_FILE` | 启用按模块轮转文件。 |
| `CELLS_LOG_ENABLE_TOTAL_FILE` | 启用汇总轮转文件。 |
| `CELLS_LOG_ROTATION` | `daily` 或 `size`。 |
| `CELLS_LOG_RETENTION` | 轮转备份数量（整数）。 |
| `CELLS_LOG_SIZE_LIMIT` | 单文件上限，如 `100MB`。 |
| `CELLS_LOG_USE_QUEUE` | 使用有界进程内队列（默认：`false`）。 |
| `CELLS_LOG_QUEUE_CAPACITY` | 队列容量（默认：`10000`）。 |
| `CELLS_LOG_QUEUE_FULL_POLICY` | `drop`、`block` 或 `sync_fallback`。 |
| `CELLS_LOG_QUEUE_FALLBACK_MIN_LEVEL` | 可选优先级阈值，如 `ERROR`。 |
| `CELLS_LOG_CAPTURE_LOGGERS` | 逗号分隔的**精确**第三方 logger 名。 |
| `CELLS_LOG_CAPTURE_WARNINGS` | 捕获 Python warnings。 |
| `CELLS_LOG_MANAGE_ROOT_LOGGER` | Opt-in 接管 root logger。 |
| `CELLS_LOG_TIMEZONE` | `local`（默认；宿主时区，宿主未配置时为 UTC）或 `utc`（强制 UTC）。 |

颜色仅适用于**控制台文本**输出，永不用于 JSON 输出或文件日志。`LogConfig(console_color=False)` 为默认；`True` 等同 `"auto"`，检查所选输出流（`stdout` 或 `stderr`）。Auto 模式同样尊重 `NO_COLOR` 与 `TERM=dumb`。`"always"` 刻意绕过 TTY 与 `NO_COLOR` 检查：仅当 Docker 日志管道末端的终端能渲染 ANSI 时使用。`docker compose logs -f` 本身不会让进程的 stdout/stderr 成为 TTY。在服务部署中改用例如 `CELLS_LOG_FORMAT_FOR_CONSOLE=text` 加 `CELLS_LOG_CONSOLE_COLOR=always`。向日志聚合器供数时不要强制颜色。

该设置**仅控制 cells-log 生成的 ANSI 级别前缀**。第三方消息内容与 `LogRecord` extra 字段照旧保留，包括 Uvicorn 提供的任何 ANSI 序列或 `color_message`。该设置不控制第三方 logger 自身生成的颜色。

布尔值接受 `1/true/yes/y/on` 与 `0/false/no/n/off`（不区分大小写）。无效的环境布尔与整数会产生警告并保留 fallback 值。`strict=True` 校验显式 `LogConfig`；它不会把环境解析器变成严格解析器。其它选项，包括 `field_processor`、`json_dumps`、`queue_block_timeout` 与 `module_name_prefixes`，在 Python 中配置。

时间跟随输出格式。JSON 记录携带 `timestamp_ms`（epoch 毫秒整数，无时区需解析）。Text 记录携带人类可读的 ISO 时间戳，毫秒精度、显式偏移，位于配置的时区：`LogConfig(timezone="local")`（默认）使用宿主时区——宿主未配置时为 UTC——`timezone="utc"` 强制 UTC。每日轮转在同一时区的午夜滚动，文件日期与 text 时间戳一致。

## 6. Flush 屏障

```python
from cells.log import flush_logging, get_queue_stats

if not flush_logging(timeout=3.0):
    raise TimeoutError("Logging did not drain before the deadline")

stats = get_queue_stats()
print(stats["dropped_records"], stats["delivery_errors"])
```

`flush_logging()` 持有日志交接屏障，等待先前已接受的队列工作完成，并对控制台与所有活跃文件流调用 `flush()`。同步模式下同样有效。

- 进程内屏障完成时返回 `True`；锁获取或队列排空超时返回 `False`。
- `timeout=None` 无期限等待。超时**不约束**单个 sink 自身阻塞的 `flush()`。
- 成功返回**不意味着** `fsync`、崩溃安全持久化、远程投递，或恢复先前已丢弃的记录。
- 它是阻塞调用：不要从队列 listener、日志 sink 或延迟敏感的事件循环中调用。

队列满时默认 `drop`。`block` 时生产者最多等待 `queue_block_timeout`；`sync_fallback` 在生产者线程写入。`queue_fallback_min_level="ERROR"` 可让该级别及以上的事件在队列满时走同步 fallback，代价是可能阻塞与乱序投递。`get_queue_stats()` 报告接受、丢弃、fallback 与派发结果；计数在重新配置时重置，且**不是**持久投递确认。

## 7. 上下文传播

`ContextVar` 使请求/任务字段在 asyncio task 间隔离。优先在**请求或 job** 外围开作用域，而不是每条日志调用外围：

```python
from cells.log import get_logger, log_context

log = get_logger(__name__)


async def process_request(request_id: str) -> None:
    with log_context(trace_id="trace-abc", request_id=request_id):
        log.info("request.started")
        await perform_work()
        log.info("request.completed")
```

嵌套的 `log_context()` 作用域临时覆盖字段并在退出时恢复，包括抛异常时。同步 `with` 可在 `async def` 内使用；无需单独的异步上下文管理器。

字段优先级为 **context < 标准 logging `extra` < logger `bind()` < 调用点字段**（后值胜）。`trace_id` 是独立的顶层属性。低层集成时，在 `try/finally` 中使用 `set_trace_id()` / `reset_trace_id()` 与 `bind_log_context()` / `reset_log_context()` token。

Asyncio task 创建继承当前上下文的快照；普通新线程**不**自动继承。使用线程池或自定义线程 worker 时显式传播上下文。入队的日志记录在离开生产线程前捕获其上下文，但嵌套可变字段对象只是浅拷贝，并未冻结。

## 8. Hook 模型

内核不硬编码应用特定的序列化或脱敏。在 `LogConfig` 上配置两个可选 hook：

| Hook | 契约 | 用例 |
|---|---|---|
| `field_processor(fields)` | 接收合并字段的浅拷贝；返回 mapping。跨 sink 对每条记录至多调用一次。 | 脱敏、改名、规范化、裁剪。 |
| `json_dumps(obj, **kwargs)` | 返回 JSON `str`；以 `ensure_ascii=False` 调用，遇 `TypeError` 时去掉该关键字重试。 | 应用特定的自定义数据类型编码。 |

```python
import json
from cells.log import LogConfig, configure_logging


def redact(fields: dict) -> dict:
    fields = dict(fields)
    if "authorization" in fields:
        fields["authorization"] = "[REDACTED]"
    return fields


configure_logging(
    LogConfig(field_processor=redact, json_dumps=json.dumps),
    strict=True,
)
```

**安全保证与限制：** 若 `field_processor` 抛错或返回无效 mapping，cells-log 丢弃原始字段字典，仅发出净化后的 `_field_processor_error` 类型标记。这是**结构化字段的 fail-closed**，不是通用秘密扫描器：自由文本消息与异常文本不经字段 hook 脱敏。Hook 在格式化时运行（队列模式下在 listener 线程），因此敏感字段可能在脱敏前存在于队列记录的内存中。避免在消息、异常或可变对象中记录秘密，不要把队列当作安全边界。
