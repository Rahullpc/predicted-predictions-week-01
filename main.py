"""Sandbox entrypoint for predicted-predictions-week-01.

The race itself is traded live by bot.py on the entrant's own machine.
All the sandbox has to do is hand the bind receipt to the grader, byte
for byte, so this copies PREDICTED.json (which sits beside this file in
the repository, mounted at /bot) to /output/PREDICTED.json. Standard
library only, no network, no secrets.
"""

import os
import shutil
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    source = os.path.join(here, "PREDICTED.json")
    if not os.path.isfile(source):
        # Fall back to the documented mount point if __file__ is odd.
        source = "/bot/PREDICTED.json"
    os.makedirs("/output", exist_ok=True)
    shutil.copyfile(source, "/output/PREDICTED.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
