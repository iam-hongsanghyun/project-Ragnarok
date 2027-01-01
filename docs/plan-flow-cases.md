# Plan: modules and cases in Flow

Status: **agreed with the owner 2027-01-02; step 1 is built (*As built* below).** It builds on [plan-flow.md](./plan-flow.md) (Flow as built) and [plan-run-choice.md](./plan-run-choice.md) (a Run solves one thing; several things are a Flow).

## The problem

A Flow starts with a base, a baseline and a solve box. What a module holds cannot be brought in: an edit is typed as sheet, column and value. Cases can be made in two places, as branches of a Flow and under Run > Scenarios.

## The rules

1. A module holds one set of values, those of the project. Several cases of a module exist only in a Flow.
2. A case keeps only what differs from the project. What it does not change follows the project, also when the project changes later.
3. An edit in a Flow stays in the Flow. It never changes the project, also where the module was empty and is filled in the Flow. Only *Apply to project*, pressed by the user, copies the differences of one case to the project.
4. *Keep the values of now* fixes a case: it then holds all its values and no longer follows the project. It can be released again.
5. The page of a module does not know cases. Whoever edits there edits the project.

Example, Procurement with three cases; only the marked values are stored:

| Input | Project | Case A | Case B | Case C |
|---|---|---|---|---|
| PPA price | 70 | follows | **60** | follows |
| Battery | none | follows | follows | **5 MW** |
| Renewable target | 50 % | follows | follows | **80 %** |

## The screen

**Modules by drag and drop.** A list at the left of the Flow holds the modules. Dropped on the Flow, a module becomes a box with one case that follows the project. The same can be done with a button, for the keyboard. What can be solved, and the reason where it cannot,
comes from the list of [plan-run-choice.md](./plan-run-choice.md), not from a second one. An experimental module is not in the list while the switch of the project is off.

**Cases.** *Add case* makes a new one that follows the project, or a copy of another. Cases of several modules are not combined by themselves: the user says under which case of the box above a case hangs. *Under all* is a button. Before a start the Flow says how many solves it makes.

**The popup.** A case opens in a popup that nearly fills the window, over the Flow. It has two views of the same case:

- *Inputs*: the page of the module itself, with its rail and sub-tabs, not a copy of it. The title says the module and the case, and changes to another case there. What differs from the project is marked, and can be taken back one by one.
- *Compare*: inputs as rows; the project and each case as columns. At first only rows that differ; *Show all* gives the rest. A cell is edited in place. Cases are added and copied here too. A series shows its name, and leads to its place in *Inputs*.

*Save* writes to the case. *Cancel* takes back all since the popup was opened; with changes in it, it asks once. The popup has no run button: the Flow runs.

## Cases and Run > Scenarios

There is one place for cases: Flow. Saved scenarios become cases of a Flow, with their run settings and changed values, and none is lost. *Add as Scenario* in the run box becomes *Add to Flow*. The MCP tools for scenarios lead to the cases.

Flow is experimental, so it is hidden while the switch is off. Run > Scenarios is therefore removed only when Flow is no longer experimental, in the last step; until then both stay.

## What has to change in the code

- The pages of modules write straight into the project. They need one place that says where a page reads and writes: the project, or a case. This is the largest part, done module by module.
- Rows of a case are found by name: a row added, changed or removed by the case. A row that the project has renamed or removed is reported in the case, not dropped silently.
- A solve box names what it solves, by the list of the run choice.
- A module registers what it offers to Flow (its page, its sheets, its run settings), so a removed module is not in the list.
- Every step includes its MCP side: list modules, add a module, add, copy, change, compare and delete cases, apply to the project.

## As built: step 1

Code: `backend/run/flow/cases.py` (what a case is: differences found, put on a model, taken back, compared; no project is read or written there), `boxes.py` (modules and cases as boxes of a Flow, and *Apply to project*), `routes_cases.py`. Tools: `list_flow_modules`, `add_flow_module`, `add_flow_case`, `change_flow_case`, `compare_flow_cases`, `delete_flow_case`, `apply_flow_case`; a run is `run_flow`.

- **Where it is stored.** A module box is a group of the Flow with `module` and `cases`; a box of kind `case` (`params.caseId`) hangs a case under another box. A case under several boxes is stored once, so an edit holds in all places. An old Flow has neither, and reads, hashes and runs as before.
- **A case** holds `changes`, `settings` (run settings; `null` = blank) and `kept`. A change is of a row (`add`, `change`, `remove`; the row is found by the columns that are its name), of a series (one value for each snapshot, with a digest of the time axis they were entered for), or of a whole sheet where the rows have no name of their own.
- **Follow.** 60, 60.0 and "60" are one value, and so are an empty cell and a missing one. An edit to the value of the project is no difference and is not stored. A stored value stays stored when the project comes to the same value.
- **Keep** copies the sheets of the module, its rows and series in the shared sheets and its settings into the case. Later changes of the case lie on top, and release leaves these in place.
- **A row that is gone.** A *changed* row that the project has renamed or removed is a problem: the case, the plan and the comparison name it, and the run of that case is refused with the same words until it is taken back or entered again. So is a series whose snapshots are gone. *Removing* a row that is gone already, or *adding* one that the project has by now, is a note: the run goes on and says it.
- **In a run** the cases on the way to a solve box are put on the model in their order, between the edits of the other boxes. Settings of a case go into a copy of the settings of the project; the lower box wins. The input hash holds the cases and the project, so a change of either makes the solve stale.
- **What is solved.** A solve box with `solves` (the name of a run choice) switches that on, whatever the project has switched on, and keeps the rest of its settings. The name shown comes from the list of run choices where the modules register one.
- **Adding.** The untouched starter Flow gives way to the module. The first case under a box takes over the solve box that stood there when it solves the same; every other case gets one of its own. Where a case could hang under several boxes, the user is asked which. Deleting a case deletes what hangs below it, and the answer names it.
- **A module registers itself** with the hook `flow_module` (`FlowModule` in `module_hooks.py`): its sheets, the columns that name their rows, its settings, its rows in shared sheets, what is solved, and a check of an edit.
- The currency is that of the project; a case cannot state one.

Limit: a case is compared with the project, not with the case above it. A row that only the upper case adds is not shown in the lower one; a change of it can be entered by its name and is stored as an added row, which the run writes over that of the upper case and says so.

## Steps

| Step | Content | Done when |
|---|---|---|
| 1 | cases in the Flow: store differences, follow the project, keep, take back, apply; MCP | a case follows a change of the project except where it differs, and the project is never changed by a case |
| 2 | module list with drag and drop, solve boxes that name what they solve; Procurement with popup and compare table | two cases of Procurement with different PPA prices run from the Flow and are compared; the owner tries it |
| 3 | grid optimisation and the parts of the model it reads | the same for a case of the grid |
| 4 | the other modules, one by one | each opens, saves and runs in a case |
| 5 | saved scenarios move to Flow; Run > Scenarios is removed | an old project opens with its scenarios as cases |
