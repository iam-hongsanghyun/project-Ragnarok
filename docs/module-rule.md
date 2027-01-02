# The rule of the modules

Agreed with the owner 2027-01-02. This is the one rule for how the program is divided and connected. Where another document or today's code says something else, this one holds.

Status: **the code does not follow it yet.** [hook-tree.md](./hook-tree.md) describes the register of today, which lists single functions and constants.

## 1. Three layers

| Layer | Example | What it is |
|---|---|---|
| Group | Structure | modules of a similar kind, put together for the menu |
| Subgroup | Stages | the same, one step finer; not every group has one (Market > Procurement) |
| **Module** | Chain | **one whole function** |

- Groups and subgroups are only for order. They have no code of their own, no interface and no line in the register.
- A module is one function, not one folder or one page. It may have many files and several pages: Procurement has eight pages with inputs and is one module.
- The test: a user who wants only this gets an answer, when the values that come from elsewhere are typed in. Then it is a module. If it has no meaning without another one, it is a part of that one.
- Each module has one folder of its own, at its place in the menu: `structure/stages/chain`. All its files are in it.

## 2. Outside: only through `interface.py`

- A module that gives something to others has one file `interface.py`, directly in its folder. It imports from the module's own files what others may use, lists it in `__all__`, and says what goes in and what comes out, with units.
- The register has **one line per module**, and it points to that file. A script writes it from the folders. It names no function and no constant.
- Another module gets the interface from the register, and never imports a file of the module.
- What the interface does not have is added to the interface, not fetched past it.
- A module that gives nothing to others has no `interface.py`.

```python
# structure/stages/chain/interface.py
from .paths import price_cap

__all__ = ["price_cap"]

# in another module
chain = use("chain")
chain.price_cap(...)
```

## 3. Inside: direct

- The files of a module import each other directly. There is no register inside a module.
- A class is for values that several functions share, not a way to connect files. A single calculation stays a function.
- One direction only: `interface.py` imports the inner files. No inner file uses the `interface.py` of its own module.

```python
# structure/stages/chain/runner.py
from .paths import price_cap
```

## 4. What is not in an interface

- **A helper that several modules use** is not a part of one of them. It goes to the shared code, `backend/app`.
- **A result that another module needs** is handed over as the value of an input. The user types it, or Flow fills it in. No module calls another one for its result.
- **How a module makes itself known to the program** (pages, inputs, what it does in a run, addresses of the API) is in its `hooks.py`. `interface.py` is for other modules, `hooks.py` for the program.

## 5. The screen

The same rule: one file per module stands for it to the outside, and the files inside import each other directly. Today that file is `offers.ts`.

## 6. What the tests check

- one register line per module, and it points to its `interface.py`;
- no module imports a file of another one while it runs (an annotation imports its type under `TYPE_CHECKING`, from the interface);
- nobody uses a name that is not in `__all__`, and no name in `__all__` is used by nobody;
- no inner file imports the interface of its own module;
- groups and subgroups have no code.

## Open

How the shared code (`backend/app`, 338 names in today's register) is reached: one `interface.py` for each shared folder, or directly.
