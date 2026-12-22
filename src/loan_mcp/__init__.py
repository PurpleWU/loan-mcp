"""loan-mcp：零依赖的贷款测算 MCP。"""

from importlib.metadata import PackageNotFoundError, version as _dist_version

try:
    # 以已安装的分发包元数据为唯一事实来源，避免版本号写死在代码里，
    # 与 pyproject.toml 脱节（0.1.1 时就出现过：代码是 0.1.1、serverInfo 仍报 0.1.0）。
    __version__ = _dist_version("loan-mcp")
except PackageNotFoundError:  # 源码目录下未安装直接运行
    __version__ = "0.0.0+unknown"

__all__ = ["__version__"]
