# 应用日志规范与 Runner 日志分流

## 1. 应用日志规范

### 1.1 采集和展示

每次应用执行单独记录完整 DEBUG 日志。应用的显示等级只影响用户看到的内容。界面可以合并重复等待，但不得因此丢失诊断记录。业务代码不得依据界面等级跳过诊断所需的采集。

| 等级 | 记录时机 | 示例 |
| --- | --- | --- |
| DEBUG | 逐轮观察、判断、控制指令及流转 | 已发送点击，等待目标画面 |
| INFO | 任务进度、已验证的结果和恢复 | 已识别到战斗画面 |
| WARNING | 出现预期外的降级，仍有可用路径 | 进程音频不可用，改用默认输出设备 |
| ERROR | 发生程序错误或任务无法完成 | 等待目标画面超时，重试已耗尽 |
| CRITICAL | 关键服务不可用，程序无法继续运行 | 核心运行环境初始化失败 |

### 1.2 记录可验证的事实

- 识别层记录本轮观察。未识别到目标不代表目标不存在。正常识别、等待和重试不为诊断保存截图。
- 控制层说明发送了什么指令。只有验证目标画面后才能报告已进入该画面。
- 业务层记录影响下一步的判断依据。框架负责记录节点原始结果、重试决策与最终去向。重试耗尽后应能看出 RETRY 转为 FAIL，以及是否转入恢复节点。
- 应用层记录执行结果。程序异常即使被捕获后重试成功，也要保留错误和原始堆栈。正常等待、预期内的条件不满足及主动停止本身不记作错误。
- 同一异常向上返回时保留原始原因，避免各层重复打印相同堆栈。独立发生的错误分别留证。

### 1.3 故障现场与反馈

运行标识随子操作和异步任务传递。每次错误或卡死发生时立即记录时间、节点、原因、异常栈和日志序号，在恢复前只截取当时的一张画面。子操作只留证，不触发打包。不得附带正常运行的历史截图。

应用最终失败，或子操作重试超过上限后用户手动停止，才发布一条反馈并归档一次。最终成功或其他停止均释放临时现场，不计未读、不高亮。异常和卡死也遵循同一规则。应用应按[业务目标的最终结果](operation.md#5-父子操作与目标结果)区分恢复成功与失败后放弃。

无故障不打包，有故障则异步发布一份 ZIP，包含起始至结束的完整 DEBUG 日志、最终运行结果和按发生顺序排列的故障现场。截图失败时保留日志并标明缺图，打包失败后重试不得补拍。无所属应用时，仅显式登记的系统故障（如启动失败）单独归档，普通错误日志不会自动生成报告。遮罩后的截图逐张暂存于本次运行的临时目录，打包失败时保留供重试，成功发布或无需归档时清理。进程被强制终止时可能残留临时文件，尚未生成 ZIP。

禁止记录密码、令牌、Cookie 或完整配置。反馈前提醒用户检查截图中的个人信息。插件问题优先引导到已核实的插件仓库 Issues，内置应用使用主仓 Issues。提供 QQ 频道入口时须说明不保证有人跟进。未经用户操作不得上传诊断包。

### 1.4 关键节点的日志评审

仅在 Review 时用本节评判本次改动涉及的关键节点。关键节点指判断结果会改变下一步动作、目标或任务结局的位置。逐个检查这些判断能否从同一次运行的日志中还原。即使任务最终成功，也要能解释程序为什么选了这个目标、跳过了另一个目标。

| 场景 | 日志应能回答的问题 |
| --- | --- |
| 等待或重试 | 期望遇到什么？本轮实际观察到什么，哪个条件仍未满足？如果重试，已用多少次机会？ |
| 成功 | 本轮命中了什么标志或规则？为什么足以判定成功并执行下一步？ |
| 选择或跳过 | 有哪些可选目标？哪条规则决定取舍？为什么选它或跳过它？ |
| 降级或兜底 | 原路径在哪个条件上走不通？为什么改走当前路径？ |
| 终止失败 | 哪个目标没达成？最后一次判断依据是什么？重试耗尽后走向哪里？ |

INFO 用简短的话交代关键判断和动作。重复观察留在 DEBUG。框架已记录的节点名、重试次数和流转去向，业务日志无需重复。评审看信息是否足以解释决定，不要求固定句式或每个分支单独打一行。

### 1.5 何时需要完整的 DEBUG 上下文

当结论依赖多个候选、动态配置、识别结果或多层规则时，DEBUG 要保留足以重做本次判断的输入和中间结果。只记录实际参与决策的数据，区分未命中、被过滤和未执行的规则。

以迷失之地藏品选择为例，INFO 交代需选和已选数量、选中对象及理由。若未选中，区分候选为空、全部被忽略、规则未命中且未开启补位等情况，并说明下一步。DEBUG 补齐以下依据。

- 识别和筛选时，记录去重前后的候选、保留或移除的原因、主选和次选分组以及被忽略的对象。
- 匹配时，记录本轮生效的优先级、放弃组、补位开关，以及实际检查过的规则分别命中了谁或未命中。
- 排序和选择时，记录候选入队原因、顺序及最终取舍。若按已选数量判断完成，保留计数来源和目标值，区分界面读数与点击次数估算。

### 1.6 入口判断示例

以下为同一节点不同轮次的示例。重试时保留未满足的条件，成功时写清判定依据。OCR 原文只代表识别结果，不能把未经判断的弹窗原因写成程序结论。

```text
DEBUG 前往枯萎之都 | 期望=入口的街区标志 | 本轮未命中，找到“枯萎之都”选项，已点击，等待验证
DEBUG 前往枯萎之都 | OCR 原文=资源下载、缺少相关资源、取消、确定
DEBUG 前往枯萎之都 | 重试 3/20 | 未命中入口的街区标志，也未找到“枯萎之都”选项，等待后重新识别
INFO  前往枯萎之都 | 命中入口的街区标志，确认已进入，继续选择任务类型
```

## 2. Runner 日志分流设计

### 2.1 背景

`script_runner` 以独立命令行进程运行脚本链。这个进程里会同时出现两类日志：

- runner 主流程日志：脚本链状态、脚本 stdout、启动失败、监控超时、进程清理异常。
- OneDragon 框架日志：配置读取、上下文初始化、推送服务、HTTP 请求、通知渠道异常。

这两类日志关注点不同。runner 主日志面向脚本链运行排查，框架日志面向底层服务排查。它们如果写入同一个轮转文件，在 Windows 下还可能因为多个 `TimedRotatingFileHandler` 同时持有同一个文件句柄，导致归档时出现 `WinError 32`。

### 2.2 目标

- GUI 默认日志行为不变，继续使用框架默认 `log.txt`。
- runner 主流程日志写入 `script_chainer_runner.log`。
- runner 进程中触发的框架日志写入 `script_chainer_framework.log`。
- 不让两个 logger 共享同一个文件 handler 或同一个轮转文件。
- 日志分流能力由 OneDragon 框架提供，但默认不启用。
- 各项目根据自己的运行场景显式开启日志分流。

### 2.3 非目标

- 不重写所有框架模块的 logger 获取方式。
- 不把 OneDragon 全局 `log` 改成依赖注入。
- 不改变 GUI、配置编辑器等常规进程的默认日志文件。

### 2.4 框架层设计

`one_dragon.utils.log_utils` 提供通用日志配置能力。

默认 logger：

```text
OneDragon -> <work_dir>/.log/log.txt
```

显式分流入口：

```python
configure_project_runtime_logging(
    project_logger_name: str,
    project_log_file_path: str,
    framework_log_file_path: str,
    *,
    level: int = logging.INFO,
    project_add_console_handler: bool = False,
    framework_add_console_handler: bool = False,
    framework_logger_name: str = LOGGER_NAME,
) -> ProjectRuntimeLoggingContext
```

这个 API 会分别配置：

```text
project_logger_name -> project_log_file_path
framework_logger_name -> framework_log_file_path
```

返回值 `ProjectRuntimeLoggingContext` 包含：

- `project_logger`
- `framework_logger`
- `project_log_file_path`
- `framework_log_file_path`

该能力是 opt-in。项目不调用 `configure_project_runtime_logging(...)` 时，框架默认日志仍然写 `log.txt`。

### 2.5 Handler 管理

框架创建的 handler 会带上 `_one_dragon_logger_owner` 标记。重新配置 logger 时，只移除同一 logger 上由框架托管的 handler，不移除外部手动挂载的 handler。

这样可以支持：

- 默认 logger 初始化。
- 运行态重新配置。
- 保留第三方或调用方额外挂载的 handler。

文件日志使用 `TimedRotatingFileHandler`：

```text
when = midnight
interval = 1
backupCount = 3
delay = True
```

`delay=True` 表示 handler 创建时不立即打开文件，第一次写日志时才打开。这样可以减少 import 阶段的文件句柄占用。

### 2.6 ScriptChainer 适配层

`script_chainer.win_exe.runner_logging` 是 ScriptChainer runner 的日志适配层。它不重新实现日志系统，只定义 runner 场景下的项目配置：

```text
RUNNER_LOGGER_NAME = ScriptChainerRunner
RUNNER_LOG_FILE_NAME = script_chainer_runner.log
RUNNER_FRAMEWORK_LOG_FILE_NAME = script_chainer_framework.log
```

路径策略：

- 打包运行时：使用 `sys.executable` 所在目录下的 `.log/`
- 源码运行时：沿用框架默认工作目录 `.log/`

runner 适配层暴露：

```python
log = logging.getLogger(RUNNER_LOGGER_NAME)
configure_runner_runtime_logging()
```

`configure_runner_runtime_logging()` 内部调用框架的 `configure_project_runtime_logging(...)`。

### 2.7 Runner 使用方式

`script_runner.py` 只导入 runner 适配层提供的 logger 和配置函数：

```python
from script_chainer.win_exe.runner_logging import (
    configure_runner_runtime_logging,
    log,
)
```

在 `run_chain()` 开始时调用：

```python
configure_runner_runtime_logging()
```

之后 `script_runner.py` 中的 `log.info(...)` / `log.error(...)` 都写入 `script_chainer_runner.log`。

runner 进程中框架模块直接使用的 `one_dragon.utils.log_utils.log` 会写入 `script_chainer_framework.log`。

### 2.8 日志文件布局

打包运行时：

```text
<exe_dir>/.log/script_chainer_runner.log
<exe_dir>/.log/script_chainer_framework.log
```

GUI 默认：

```text
<work_dir>/.log/log.txt
```

### 2.9 失败模式与规避

Windows 下同一个日志文件不能可靠地被多个 `TimedRotatingFileHandler` 同时轮转。当前设计通过分文件规避：

```text
ScriptChainerRunner -> script_chainer_runner.log
OneDragon -> script_chainer_framework.log
```

每个日志文件只有一套框架托管的 file handler，归档时不会互相占用同一个文件。

### 2.10 权衡

当前 OneDragon 代码中很多模块直接使用全局 `log`。完整改造成 logger 注入会带来较大改动。日志分流选择在进程启动时显式重定向框架 logger，可以用较小改动达成隔离目标。

这也保留了清晰边界：

- 框架提供可选分流能力。
- 项目决定何时启用。
- runner 只关心自己的 logger。
- GUI 默认行为不受影响。
