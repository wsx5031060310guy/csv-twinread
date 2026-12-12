"""Invoke a packaged console entry point without relying on PATH."""

from importlib.metadata import entry_points
import sys


command = sys.argv[1]
sys.argv = [command, *sys.argv[2:]]
raise SystemExit(entry_points(group="console_scripts")[command].load()())
