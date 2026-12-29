import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from remote_keys.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
