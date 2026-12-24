"""Write the lines of the table (``backend/app/hook_registry/table.py``) from the imports the guard reads. How-to: ``docs/hook-tree.md``.

    python scripts/hook_tree/generate.py [--dry-run]

One line for every place that a unit takes from another one, by import or by its name. A line keeps the name it has; a line nobody needs goes.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.app.hook_registry.table import TABLE  # noqa: E402
from backend.paths import REPO_ROOT  # noqa: E402
from backend.tests import _hook_tree as tree  # noqa: E402

FILE = REPO_ROOT / 'backend' / 'app' / 'hook_registry' / 'table.py'
START, END = 'TABLE: dict[str, str] = {\n', '}\n'


def lines() -> dict[str, str]:
    """``{name: place}`` of the whole table, sorted by name. A place written as text needs no line."""
    names = tree.names_for({use.place for use in tree.present() if use.how != 'text'})
    return dict(sorted((name, place) for place, name in names.items()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dry-run', action='store_true', help='print the counts and write nothing')
    dry = parser.parse_args().dry_run
    new = lines()
    print(f'{len(new)} lines: {len(new.keys() - TABLE.keys())} new, {len(TABLE.keys() - new.keys())} gone, for {len({n.split(".")[0] for n in new})} units')
    if dry:
        return
    head, rest = FILE.read_text(encoding='utf-8').split(START)
    tail = rest.split(END, 1)[1]
    FILE.write_text(head + START + ''.join(f'    "{n}": "{p}",\n' for n, p in new.items()) + END + tail, encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
