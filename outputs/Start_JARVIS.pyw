"""Double-click to start the J.A.R.V.I.S. HUD without a console window."""
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from main import Jarvis


if __name__ == "__main__":
    Jarvis().run()
