#!/usr/bin/env python3
"""
生成 PyInstaller 模块清单的脚本
扫描源码目录中的所有导入，生成 module_manifest.py 用于 PyInstaller 依赖分析
"""

import ast
from pathlib import Path

# 常量配置
SEED_FILE_NAME = "module_manifest.py"  # 生成的清单文件名
SRC_DIR_NAME = "src"  # 源码目录名
DEPLOY_DIR_NAME = "deploy"  # 部署目录名

# 扫描排除项:相对 src/ 的路径前缀(as_posix 风格,如 "zzz_od/backend")。
# 命中前缀的目录下所有源码都不进 module_manifest.py → 其第三方依赖不会被收进打包版 exe。
# 用途:仅开发/调试用的可选服务 —— 依赖放 dev 组、不在普通用户安装面,
# 不该被打进分发给普通用户的 RuntimeLauncher bundle(否则 exe 白带用不上的依赖)。
# 新增 dev-only 可选模块时,把它的 src/ 相对路径加到这里。
EXCLUDE_SRCPATHS: list[str] = [
    "one_dragon/devtools",  # 开发/编译与源码启动器专用工具（依赖 polib/colorama 在 dev 组），不进集成启动器
    "one_dragon/utils/mini_map_angle_visualizer.py",  # 开发调试可视化工具（依赖 matplotlib 在 dev 组），运行时无调用方
    "zzz_od/backend",  # MCP/HTTP 服务层:独立可选 dev 服务,GUI 不依赖;依赖 mcp/uvicorn 在 dev 组
]

# 卫生级排除:扫描时跳过这些目录名(匹配路径任意层级,不仅 src/ 下)。
# 它们不是项目源码,而是工具产物 / 虚拟环境 —— 扫到会把第三方库源码当成项目代码,
# 严重污染清单(实测 src/zzz_od/gui/.install/uv_cache 被误扫进 1482 个无关 .py)。
# 不影响 CI(干净 checkout 无这些目录),但本地开发者跑 generate 会踩坑。
EXCLUDE_DIRNAMES: set[str] = {".install", ".venv", "__pycache__"}

# 项目路径
DEPLOY_DIR = Path(__file__).parent  # 当前脚本所在目录（deploy）
REPO_ROOT = DEPLOY_DIR.parent  # 仓库根目录
SRC_DIR = REPO_ROOT / SRC_DIR_NAME  # 源码目录
SEED_FILE = DEPLOY_DIR / SEED_FILE_NAME  # seed 文件路径


def get_src_roots(src_dir: Path) -> list[Path]:
    """
    获取需要扫描的源码目录
    自动扫描 src/ 下所有一级子文件夹
    """
    if not src_dir.exists():
        print(f"[warn] Source directory does not exist: {src_dir}")
        return []

    src_roots = []
    for item in src_dir.iterdir():
        if item.is_dir():
            src_roots.append(item)

    return sorted(src_roots)


def get_local_package_names(src_roots: list[Path]) -> set[str]:
    """
    获取本地包名
    基于实际扫描的目录
    """
    return {root.name for root in src_roots}


def get_top_package(name: str) -> str:
    """获取模块的顶级包名"""
    return name.split(".", 1)[0] if name else ""


def collect_imports_from_file(py: Path, repo_root: Path) -> tuple[set[str], dict[str, set[str]]]:
    """
    返回该文件中出现的导入信息

    Returns:
        (import_stmts, from_imports)
        - import_stmts: 'import xxx' 语句的模块名集合
        - from_imports: {module: {name1, name2, ...}} 的字典
    """
    imports: set[str] = set()
    from_imports: dict[str, set[str]] = {}

    try:
        src = py.read_text(encoding="utf-8", errors="ignore")
        tree = ast.parse(src, filename=str(py))
    except SyntaxError as e:
        print(f"[warn] Syntax error {py.relative_to(repo_root)}: {e}")
        return imports, from_imports
    except Exception as e:
        print(f"[warn] Parsing failed {py.relative_to(repo_root)}: {e}")
        return imports, from_imports

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name:
                    imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            # 跳过相对导入
            if not node.level and node.module:
                module = node.module
                if module not in from_imports:
                    from_imports[module] = set()
                for alias in node.names:
                    if alias.name:
                        from_imports[module].add(alias.name)

    return imports, from_imports


def is_local_package(name: str, local_pkg_names: set[str]) -> bool:
    """判断 name 是否属于本地包（需要排除）"""
    if not name:
        return False
    # 检查顶级包名
    return get_top_package(name) in local_pkg_names


def is_excluded(py: Path) -> bool:
    """判断文件是否应排除出依赖清单。两类:

    1. 业务级(EXCLUDE_SRCPATHS):相对 src/ 的路径前缀,dev-only 可选模块不进打包版;
    2. 卫生级(EXCLUDE_DIRNAMES):路径任意层级的目录名命中工具产物 / 虚拟环境。
    """
    # 1) 业务级:相对 src/ 的路径前缀
    try:
        rel = py.relative_to(SRC_DIR).as_posix()
        for ex in EXCLUDE_SRCPATHS:
            if rel == ex or rel.startswith(ex + "/"):
                return True
    except ValueError:
        # 文件不在 src/ 下,跳过业务级判断(继续走卫生级)
        pass
    # 2) 卫生级:路径中任一段目录名命中黑名单
    return any(part in EXCLUDE_DIRNAMES for part in py.parts)


def scan_all_imports(src_roots: list[Path], repo_root: Path, local_pkg_names: set[str]) -> list[str]:
    """扫描所有源码文件，收集第三方库和标准库导入"""
    # 验证源码目录存在
    missing = [p for p in src_roots if not p.is_dir()]
    if missing:
        raise SystemExit(f"[ERROR] 源码目录不存在: {', '.join(map(str, missing))}")

    all_imports: set[str] = set()
    all_from_imports: dict[str, set[str]] = {}
    py_files = []

    # 收集所有 Python 文件(跳过 EXCLUDE_SRCPATHS 下的 dev-only 可选服务)
    for root in src_roots:
        for py in root.rglob("*.py"):
            if is_excluded(py):
                continue
            py_files.append(py)

    print(f"Scanning {len(py_files)} Python files...")

    # 解析所有文件的导入
    for py in py_files:
        imports, from_imports = collect_imports_from_file(py, repo_root)
        all_imports |= imports
        # 合并 from imports
        for module, names in from_imports.items():
            if module not in all_from_imports:
                all_from_imports[module] = set()
            all_from_imports[module] |= names

    # 生成导入语句列表
    statements = []

    # 处理 import 语句
    for module in sorted(all_imports):
        if not is_local_package(module, local_pkg_names):
            statements.append(f"import {module}")

    # 处理 from...import 语句（合并同一模块的导入）
    for module in sorted(all_from_imports.keys()):
        if module == "__future__":  # 排除 __future__
            continue
        if not is_local_package(module, local_pkg_names):
            names = sorted(all_from_imports[module])
            statements.append(f"from {module} import {', '.join(names)}")

    print(f"Found {len(statements)} external dependencies")
    return statements


def write_seed_script(seed_file: Path, mods: list[str], repo_root: Path) -> None:
    """
    生成 seed 脚本文件，用于 PyInstaller 依赖分析

    Args:
        seed_file: seed 文件路径
        mods: 完整的导入语句列表
        repo_root: 仓库根目录
    """
    if not mods:
        print("[warn] No external dependencies found")
        seed_file.write_text("# AUTO-GENERATED — DO NOT EDIT\npass\n", encoding="utf-8", newline="\n")
        return

    # 生成导入语句
    content = "# AUTO-GENERATED — DO NOT EDIT\n"
    content += "import sys\n"
    content += "if not getattr(sys, 'frozen', False):\n"
    for mod in mods:
        content += f"    {mod}\n"

    seed_file.write_text(content, encoding="utf-8", newline="\n")
    print(f"Writing -> {seed_file.relative_to(repo_root)} ({len(mods)} imports)")


def main() -> set[str]:
    """主函数，返回本地包名集合。"""
    src_roots = get_src_roots(SRC_DIR)

    if not src_roots:
        raise RuntimeError(f"No source directories found under {SRC_DIR}")

    print(f"Found {len(src_roots)} source packages: {', '.join(r.name for r in src_roots)}")

    local_pkg_names = get_local_package_names(src_roots)

    # 扫描并生成
    mods = scan_all_imports(src_roots, REPO_ROOT, local_pkg_names)
    write_seed_script(SEED_FILE, mods, REPO_ROOT)

    print("Done!")

    return local_pkg_names


if __name__ == "__main__":
    main()
