"""PyInstaller 入口：cornerstone-agent-ui"""
import sys
import traceback

from cornerstone_agent.ui.main import main

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc(file=sys.stderr)
        raise
