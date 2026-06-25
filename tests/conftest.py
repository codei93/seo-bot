"""Pytest path setup.

Adds the seo-bot root to sys.path so tests can `import config` and
`from app import ...` without installing the package.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
