"""Run the CLI with one dependency unavailable to the child interpreter."""

import importlib.abc
import runpy
import sys


blocked = sys.argv[1]


class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == blocked or fullname.startswith(blocked + "."):
            raise ModuleNotFoundError("No module named " + repr(blocked), name=blocked)
        return None


sys.meta_path.insert(0, Block())
sys.argv = ["twinread", "tests/fixtures/ok.csv"]
runpy.run_module("twinread.cli", run_name="__main__")
