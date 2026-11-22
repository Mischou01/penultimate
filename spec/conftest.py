import os
import sys
from pathlib import Path

# The repository this file sits in, ahead of any editable install of another
# checkout: an `import src` must mean this tree.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
