"""沙箱容器入口（可选）：执行挂载进来的脚本。

默认执行 /data/script.py；也可以通过参数指定，
例如 `docker run --rm <image> python /opt/runner.py /data/script.py`。
"""

from __future__ import annotations

import runpy
import sys


def main() -> None:
    """运行用户脚本；优先取参数中以 .py 结尾的路径。"""
    candidates = [argument for argument in sys.argv[1:] if argument.endswith(".py")]
    script = candidates[-1] if candidates else "/data/script.py"
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
