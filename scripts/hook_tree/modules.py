"""Write the register of the modules (``backend/data/config/modules.json``) from what every module states itself. How-to: ``docs/module-register.md``.

    python scripts/hook_tree/modules.py [--dry-run]

No fact stands in this file. The name, the place and the pages of a function are read from its ``menu.tsx``, what is experimental from
``experimental.json``, what it solves from its ``run_choice`` hooks, and what it takes in from its ``inputs`` and ``run_setting`` hooks.
A function whose folder is gone is gone here too.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend import experimental, module_register
from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry import statements
from backend.paths import BACKEND_DIR, PART_FOLDERS, REPO_ROOT

SCREEN = REPO_ROOT / "frontend" / "Ragnarok_default" / "src"
TABS = SCREEN / "app" / "shell" / "tabs"
#: How an entry of ``items`` in a ``menu.tsx`` is written: a literal, or a call of one of the four helpers of the screen.
_LITERAL = re.compile(r"\{ id: '([^']+)', label: '([^']+)'")
_HELPER = re.compile(r"(forgeTool|compositesItem|outagesItem|marketPage)\('([^']+)'(?:, '([^']+)')?")


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _words(text: str, name: str) -> str | None:
    """The value of ``name: '...'`` of the menu itself (two spaces in), or ``None``."""
    found = re.search(rf"^  {name}: '((?:[^'\\]|\\.)*)'", text, re.M)
    return found[1].replace("\\'", "'") if found else None


def _items(path: Path, text: str) -> list[dict[str, str]]:
    """``[{id, label}]`` of the pages, in their order.

    Raises:
        ValueError: an entry is written in a form that this script does not know.
    """
    body = re.search(r"^  items: \[(.*?)^  \],|^  items: \[()\],", text, re.M | re.S)
    if body is None:
        raise ValueError(f"{path}: no items")
    tools = dict(re.findall(r"\{ id: '(\w+)', label: '([^']+)', group:", _text(TABS / "forgeTools.ts")))
    composites = re.search(r"compositesItem = .*?label: '([^']+)'", _text(SCREEN / "app" / "composites" / "menuItem.tsx"), re.S)
    out = []
    for line in (body[1] or "").splitlines():
        if not re.match(r"    \S", line) or line.lstrip().startswith(("//", "/*", "*", "}", ")")):
            continue
        if literal := _LITERAL.match(line.strip()):
            out.append({"id": literal[1], "label": literal[2]})
        elif (call := _HELPER.match(line.strip())) and call[1] == "forgeTool":
            out.append({"id": f"forge:{call[2]}", "label": tools[call[2]]})
        elif call and call[1] == "compositesItem" and composites:
            out.append({"id": call[2], "label": composites[1]})
        elif call and call[3]:
            out.append({"id": call[2], "label": call[3]})
        else:
            raise ValueError(f"{path}: this entry of items is written in no form the register knows: {line.strip()}")
    return out


def _menus() -> Iterator[tuple[Path, str]]:
    """The ``menu.tsx`` of every function folder, in the order of the menu bar: groups and parts as in ``parts.ts``, then the function's own ``order``."""
    parts = _text(TABS / "parts.ts")
    groups = parts.split("GROUPS: readonly", 1)[1].split("\n];", 1)[0]
    places = ["/".join(at) for at in _places(groups)]
    right = re.search(r"RIGHT_PARTS[^=]*= \[(.*?)\]", parts, re.S)
    last = re.findall(r"'(\w+)'", right[1] if right else "")
    found = []
    for path in SCREEN.rglob("menu.tsx"):
        folder = path.parent.relative_to(SCREEN).as_posix()
        text = _text(path)
        order = re.search(r"^  order: (\d+)", text, re.M)
        place = next((at for at in ("/".join(folder.split("/")[:2]), folder.split("/")[0]) if at in places), None)
        fn_id = _words(text, "id")
        at = places.index(place) if place else len(places) + (last.index(fn_id) if fn_id in last else len(last))
        found.append((at, int(order[1]) if order else 0, folder, path))
    for _, _, folder, path in sorted(found):
        yield path, folder


def _places(groups: str) -> Iterator[tuple[str, ...]]:
    """Every part of every group, and the group itself after its parts (what stands beside the parts comes after them)."""
    for group in re.split(r"^  \{", groups, flags=re.M)[1:]:
        name, *its = re.findall(r"id: '(\w+)'", group)
        yield from ((name, part) for part in its)
        yield (name,)


def _names_of_places() -> dict[str, str]:
    """Folder of a group or a part -> its name in the menu bar: ``market/policy`` -> ``Policy``."""
    out: dict[str, str] = {}
    names = _text(TABS / "parts.ts").split("GROUPS: readonly", 1)[1].split("\n];", 1)[0]
    for group in re.split(r"^  \{", names, flags=re.M)[1:]:
        (name, label), *parts = re.findall(r"id: '(\w+)',\s*label: '([^']+)'", group)
        out |= {name: label, **{f"{name}/{part}": its for part, its in parts}}
    return out


def _experimental() -> set[tuple[str, str]]:
    """``(function, page)`` of everything that is experimental."""
    return {(entry["function"], item) for entry in experimental.load_experimental_config()["entries"] for item in entry.get("items") or ()}


class _Taken:
    """What the pages take in, by function and page, from the statements."""

    def __init__(self, functions: list[dict[str, Any]]) -> None:
        self.at: dict[tuple[str, str], dict[str, Any]] = {}
        self.solves: dict[tuple[str, str], list[dict[str, str]]] = {}
        self.sheets: dict[str, dict[str, Any]] = {}
        self.folders: dict[str, set[str]] = {}
        #: What is stated for a page that the menu does not have.
        self.homeless: list[str] = []
        self._pages: dict[str, list[str]] = {}
        for fn in functions:
            for item in fn["items"]:
                self._pages.setdefault(item["id"], []).append(fn["id"])
        for hook in mh.hooks("inputs"):
            for stated in hook.fn():
                self._inputs(stated, hook.fn.__module__)
        for setting in statements.run_settings().values():
            for fn in self._functions(setting.item, "", setting.key):
                self._of(fn, setting.item)["settings"].append(setting.key)
        for hook in mh.hooks("run_choice"):
            for choice in hook.fn():
                for fn in self._functions(choice.item, "", choice.choice_id):
                    self.solves.setdefault((fn, choice.item), []).append({"id": choice.choice_id, "group": choice.group, "label": choice.label})

    def _functions(self, item: str, function: str, what: str) -> list[str]:
        found = [fn for fn in self._pages.get(item, []) if not function or fn == function]
        if not found:
            self.homeless.append(f"{what}: page {item!r}{f' of {function}' if function else ''}")
        return found

    def _of(self, fn: str, item: str) -> dict[str, Any]:
        return self.at.setdefault((fn, item), {"sheets": [], "columns": {}, "series": [], "rows": {}, "settings": []})

    def _sheet(self, name: str, key: tuple[str, ...], **more: Any) -> None:
        new = {"key": list(key), **{k: v for k, v in more.items() if v}}
        if self.sheets.setdefault(name, new) != new:
            raise ValueError(f"sheet {name} is stated in two ways: {self.sheets[name]} and {new}")

    def _inputs(self, stated: statements.Inputs, place: str) -> None:
        for fn in self._functions(stated.item, stated.function, "inputs"):
            self.folders.setdefault(fn, set()).add(place.rpartition(".")[0].replace(".", "/"))
            into = self._of(fn, stated.item)
            into["sheets"] += [*stated.sheets, *stated.series]
            into["series"] += stated.shared_series
            into["rows"].update(stated.rows)
            into["settings"] += [*stated.settings, *stated.limits, *stated.numbers]
            for sheet, columns in stated.columns.items():
                into["columns"][sheet] = [*into["columns"].get(sheet, []), *columns]
        for name, key in stated.sheets.items():
            self._sheet(name, key, record=name in stated.records)
        for name in stated.series:
            self._sheet(name, ("snapshot",), series=True, of=stated.series_of.get(name), record=name in stated.records)
        for name in stated.shared_series:
            self._sheet(name, ("snapshot",), series=True, of=name.partition("-")[0])


def _studies() -> Iterator[tuple[statements.Study, str]]:
    """Each stated result with the folder that states it."""
    for hook in mh.hooks("study_index"):
        for study in hook.fn():
            yield study, hook.fn.__module__.rpartition(".")[0].replace(".", "/")


def _backend_folder(folder: str, stated_from: set[str]) -> str | None:
    """The folder of the server that belongs to a function: the one with the same place, else the one that states its inputs."""
    if (BACKEND_DIR / folder).is_dir():
        return f"backend/{folder}"
    return min(stated_from, default=None)


def _without_menu(menus: set[str]) -> list[str]:
    """Function folders of the server that no page belongs to."""
    out = []
    for part in PART_FOLDERS:
        children = [] if part in menus else [f for f in sorted((BACKEND_DIR / part).iterdir()) if f.is_dir() and any(f.rglob("*.py"))] if (BACKEND_DIR / part).is_dir() else []
        out += [f"backend/{part}/{f.name}" for f in children if f"{part}/{f.name}" not in menus]
    return out


def build() -> tuple[dict[str, Any], list[str]]:
    """The register, and what is stated for a page that no menu has."""
    places, experimental_pages = _names_of_places(), _experimental()
    functions: list[dict[str, Any]] = []
    for path, folder in _menus():
        text = _text(path)
        function_id, label = _words(text, "id"), _words(text, "label")
        above = folder.split("/")[:-1]
        fn: dict[str, Any] = {
            "id": function_id, "folder": folder, "backend": None, "label": label,
            "place": [*(places["/".join(above[: n + 1])] for n in range(len(above))), label],
            "hint": _words(text, "hint"),
        }
        if plain := _words(text, "hintWithoutExperimental"):
            fn["hintWithoutExperimental"] = plain
        if action := _words(text, "action"):
            fn["action"] = action
        functions.append({**fn, "items": _items(path, text)})
    taken = _Taken(functions)
    for fn in functions:
        fn["backend"] = _backend_folder(fn["folder"], taken.folders.get(fn["id"], set()))
        for item in fn["items"]:
            at = (fn["id"], item["id"])
            inputs = {k: v for k, v in taken.at.get(at, {}).items() if v}
            item.update(experimental=at in experimental_pages, solves=taken.solves.get(at, []), inputs=inputs or None)
        fn["experimental"] = bool(fn["items"]) and all(item["experimental"] for item in fn["items"])
    register = {
        "version": 1,
        "description": "Generated by scripts/hook_tree/modules.py. Do not edit: a module states its own facts (docs/module-register.md).",
        "functions": functions,
        "sheets": dict(sorted(taken.sheets.items())),
        "scenarioBlocks": sorted(statements.blocks()),
        "studies": {s.study_id: {"backend": folder, "title": s.title, "optionKey": s.option or None, "resultKeys": list(s.results),
                                 "hook": s.study_id if s.hook == "" else s.hook, "enable": s.enable} for s, folder in _studies()},
        "withoutMenu": _without_menu({fn["folder"] for fn in functions} | {(fn["backend"] or "").removeprefix("backend/") for fn in functions}),
    }
    return register, taken.homeless


def as_text(register: dict[str, Any]) -> str:
    """The file: one line for each page and each sheet, so a change of one module is a change of its own lines."""
    def line(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    functions = ",\n".join(
        "  {" + ", ".join(f"{line(k)}: {line(v)}" for k, v in fn.items() if k != "items") + ', "items": [' + ",".join(f"\n    {line(i)}" for i in fn["items"])
        + ("\n  ]}" if fn["items"] else "]}") for fn in register["functions"])
    sheets = ",\n".join(f"  {line(name)}: {line(sheet)}" for name, sheet in register["sheets"].items())
    rest = ",\n".join(f"  {line(folder)}" for folder in register["withoutMenu"])
    studies = ",\n".join(f"  {line(name)}: {line(study)}" for name, study in register["studies"].items())
    return (f'{{\n"version": {register["version"]},\n"description": {line(register["description"])},\n"functions": [\n{functions}\n],\n'
            f'"sheets": {{\n{sheets}\n}},\n"scenarioBlocks": {line(register["scenarioBlocks"])},\n"studies": {{\n{studies}\n}},\n"withoutMenu": [\n{rest}\n]\n}}\n')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="print the counts and write nothing")
    dry = parser.parse_args().dry_run
    register, homeless = build()
    items = [i for fn in register["functions"] for i in fn["items"]]
    print(f"{len(register['functions'])} functions, {len(items)} pages ({sum(1 for i in items if i['inputs'])} with inputs), {len(register['sheets'])} sheets, "
          f"{len(register['withoutMenu'])} folders without a page")
    for what in homeless:
        print(f"no page for {what}")
    if not dry:
        module_register.PATH.write_text(as_text(register), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
