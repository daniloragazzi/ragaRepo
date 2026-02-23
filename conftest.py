"""
Pytest configuration — adds project root to sys.path so
`import robo.*` works without installing the package.
"""
import sys
from pathlib import Path

# Ensure project root is in the path
sys.path.insert(0, str(Path(__file__).parent))
