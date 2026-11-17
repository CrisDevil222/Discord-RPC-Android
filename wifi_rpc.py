"""Backwards-compatible launcher forwarding to main.py."""

import sys

from main import main


if __name__ == "__main__":
    sys.exit(main())
