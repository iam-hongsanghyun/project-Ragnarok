"""What the log writes (see :mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

from . import book, tree

mh = use("hook_registry.module_hooks")
Inputs = use("hook_registry.Inputs")

MODULE = "log"

mh.register("inputs", "log", lambda: [
    Inputs("log", series=(book.SERIES,),
           sheets={book.LOG: ("id",), book.CELLS: ("entry", "name"), book.ORIGINALS: ("sheet", "column", "name", "at", "after"), book.ROWS: ("entry", "sheet", "at"),
                   tree.TREE: ("point",), tree.BRANCHES: ("branch",), tree.CHANGES: ("point", "piece")},
           records=(book.LOG, book.CELLS, book.ORIGINALS, book.ROWS, book.SERIES, tree.TREE, tree.BRANCHES, tree.CHANGES)),
], module=MODULE)
