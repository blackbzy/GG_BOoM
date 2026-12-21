"""支持通过 `python -m focus_switch` 直接运行。"""

from .main import main

if __name__ == "__main__":
    raise SystemExit(main())
