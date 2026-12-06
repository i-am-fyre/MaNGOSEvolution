"""MaNGOS Evolution - move your MaNGOS characters to the next expansion.

    python main.py            interactive menu
    python main.py --help     options for unattended runs
"""
import sys

from lib.cli import main

if __name__ == "__main__":
    sys.exit(main())
