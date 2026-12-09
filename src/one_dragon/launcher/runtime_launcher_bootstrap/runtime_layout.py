"""集成启动器的目录布局、文件名和进程间约定。

本模块属于冻结启动内核，只能依赖标准库。启动内核、更新事务、发布脚本和
业务代码都从这里读取同一组名称，避免各处各写一份字符串。

冻结版本的本模块会被外部源码直接导入，所以这里的名称只增不改：
已发布的启动器不会随外部源码更新，改名会让新源码在旧启动器下导入失败。
"""

from typing import Literal

# ------------------- 启动内核传给业务代码的环境变量 -------------------

SOURCE_ROOT_ENV = 'ONE_DRAGON_SOURCE_ROOT'
"""当前进程唯一启用的业务源码根目录。"""

RUNTIME_MODE_ENV = 'ONE_DRAGON_RUNTIME_MODE'
"""当前进程使用外部源码还是内置源码，取值见 RuntimeMode。"""

RUNTIME_MODE_EXTERNAL = 'external'
RUNTIME_MODE_RECOVERY = 'recovery'
RuntimeMode = Literal['external', 'recovery']

RECOVERY_ARGUMENT = '--runtime-recovery'
"""以恢复模式重新拉起集成启动器时使用的隐藏参数。"""

SOURCE_SYNC_FAILURE_ENV = 'ONE_DRAGON_SOURCE_SYNC_FAILURE'
"""本次启动源码同步失败、但继续使用现有外部源码时的失败信息。

值为 JSON 对象，字段为 stage（阶段）、reason（原因摘要）、target（尝试同步的
tag 或分支）。启动内核每次正常启动都会先清除它，只描述本次启动，不落盘。
"""

# ------------------- 安装目录布局 -------------------

EXTERNAL_SOURCE_DIR = 'src'
"""安装目录下可由 Git 更新的外部源码目录。"""

RUNTIME_DIR = '.runtime'
"""PyInstaller contents_directory，存放 Python 运行时和第三方依赖。"""

RUNTIME_DIR_BACKUP = '.runtime.bak'

BUILTIN_SOURCE_DIR = 'builtin_src'
"""位于 .runtime 下的内置源码快照目录。"""

BUILTIN_SOURCE_SUBDIR = 'src'
"""内置源码快照中的源码根目录。"""

BUILTIN_MANIFEST = 'manifest.json'
"""内置源码快照的完整性清单。"""

BUILTIN_MANIFEST_SCHEMA_VERSION = 1
"""内置源码清单格式版本。"""

LOG_DIR = '.log'
STARTUP_ERROR_LOG = 'runtime_launcher_startup_error.log'
"""ready 前启动失败时写入的错误记录，位于 LOG_DIR 下。"""

# ------------------- 启动器文件与更新事务 -------------------

LauncherType = Literal['launcher', 'runtime']
"""launcher 为原始启动器，runtime 为集成启动器。"""

LAUNCHER_EXE = 'OneDragon-Launcher.exe'
LAUNCHER_BACKUP = 'OneDragon-Launcher.bak.exe'
LAUNCHER_UPDATE_MARKER = '.launcher.update.pending'

RUNTIME_LAUNCHER_EXE = 'OneDragon-RuntimeLauncher.exe'
RUNTIME_LAUNCHER_BACKUP = 'OneDragon-RuntimeLauncher.bak.exe'
RUNTIME_UPDATE_MARKER = '.runtime.update.pending'
