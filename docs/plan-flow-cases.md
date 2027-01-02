# Plan: modules and cases in Flow

Status: **agreed with the owner 2027-01-02; built (*As built* below). Every function that takes something in is a module of Flow by itself; nothing is registered for it by hand.** It builds on [plan-flow.md](./plan-flow.md) (Flow as built) and [plan-run-choice.md](./plan-run-choice.md) (a Run solves one thing; several things are a Flow).

## The problem

A Flow starts with a base, a baseline and a solve box. What a module holds cannot be brought in: an edit is typed as sheet, column and value.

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

**Adding with +.** Each band of the Flow and each box has a **+**. It opens *What to add?* at that place: one search over everything that a Flow can hold, the boxes of the Flow and every function of the menus. A chosen function becomes a box with one case that follows the project. There is no list of modules beside the Flow and nothing to drag (owner, 2027-01-02). What can be solved, and the reason where it cannot,
comes from the list of [plan-run-choice.md](./plan-run-choice.md), not from a second one. An experimental module is not found while the switch of the project is off.

**Cases.** *Add case* makes a new one that follows the project, or a copy of another. Cases of several modules are not combined by themselves: the user says under which case of the box above a case hangs. *Under all* is a button. Before a start the Flow says how many solves it makes.

**The popup.** A case opens in a popup that nearly fills the window, over the Flow. It has two views of the same case:

- *Inputs*: the page of the module itself, with its rail and sub-tabs, not a copy of it. The title says the module and the case, and changes to another case there. What differs from the project is marked, and can be taken back one by one.
- *Compare*: inputs as rows; the project and each case as columns. At first only rows that differ; *Show all* gives the rest. A cell is edited in place. Cases are added and copied here too. A series shows its name, and leads to its place in *Inputs*.

*Save* writes to the case. *Cancel* takes back all since the popup was opened; with changes in it, it asks once. The popup has no run button: the Flow runs.

## Run > Scenarios is something else

A scenario is a single run that the user has set up. A case is a part of a Flow. Run > Scenarios, *Add as Scenario* and their MCP tools stay as they are, and nothing of them moves to Flow (owner, 2027-01-02).

## What has to change in the code

- The pages of modules write straight into the project. One place says where a page reads and writes: the project, or a case. It is decided once, below the pages, and not page by page.
- Rows of a case are found by name: a row added, changed or removed by the case. A row that the project has renamed or removed is reported in the case, not dropped silently.
- A solve box names what it solves, by the list of the run choice.
- What a module has (its page, sheets, settings) comes from the register of the modules, so a removed module is not found, and a new one is without a line for it.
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
- **The modules** are the functions of [module-register.md](./module-register.md) that take something in (`backend/run/flow/modules.py`), in the order of the menus. See *As built: every function*.
- The currency is that of the project; a case cannot state one.

Limit: a case is compared with the project, not with the case above it. A row that only the upper case adds is not shown in the lower one; a change of it can be entered by its name and is stored as an added row, which the run writes over that of the upper case and says so.

## As built: the screen

Code: `src/run/flow/cases/` (`CaseWindow` the popup, `CompareTable`, `FlowDialogs`, `useFlowCases`), `src/run/flow/logic/cases.ts`, `src/app/place/` (where a page reads and writes), and in the backend `run/flow/place.py` (the copy) and `app/session/in_case.py` (what is refused).

- **Rail and bands.** The Flow is one grid (`.flow-canvas-inner`) with a row for each group: its cell of the rail (`FlowRailCell.tsx`) and its band. So both have one height whatever is in them, and nothing is computed or matched. The rail holds the groups and nothing else, and stays at the left while the bands are scrolled sideways. All groups are always shown; a folded one is as low as its name. The earlier view of the selected group alone is gone, for there the rail had groups that the main area had not. A Flow without groups shows one.
- **Adding** (`cases/AddPanel.tsx`, `logic/adding.ts`). The search looks through the name, the pages and the place in the menus, all from the register; every typed word has to be there, also as a part of a word (`matches` in `modules.py` does the same for `list_flow_modules`). Arrow keys, Enter and Escape work. Below the results is what a new solve box below a function solves. Where + was pressed says the place:
  - on a box: below that box;
  - on a band: an *Edit* or *Policy* stands beside those in the band; a *Solve*, a function and what reads a result hang under the boxes of the band, or of the nearest band above that has any. Where there are several, the user is asked;
  - a function has a band of its own, for its cases: an empty band becomes it (`into`), else it comes below what it hangs under. In the band of a module + also offers *Case*; a box of the Flow that is added there goes into the band below. In a loop it goes into a group of the loop;
  - in a Flow without boxes a function brings a base box with it.
- **The boxes.** A case box has *Open*, *Copy*, *Under...* (with *Under all*), *Keep* / *Release*, *Apply to project* and delete; the band of the module has *Compare* and *Results*. The number of solves, and of those still to run, stands beside *Run Flow*.
- **The popup** edits a copy of the project with the case on it, a hidden session of its own on the server (`flowcase-...`). *Save* folds what was edited in the copy into the case; a second copy, as it was when the pages had opened, tells an edit from what the pages fill in by themselves and from a change of the project in the meantime. The copies go when the popup closes; those left by a closed browser go after a day, when a case is next opened.
- ***Inputs* is the app itself in a frame**, opened at the page of the function on the session of the copy. So every page works there as in the project: every action, a link to another page (*Back to ...* leads back), the composite builder, a page that is added later. What the frame leaves out is the menu bar, the run button and the notices of the app.
- **Compare** edits in the same draft as *Inputs*, and *Save* stores both. Taking back is done there for every module; the pages of Procurement also have it beside the field.
- **Results** uses the table for comparing runs that a module has (`ComparedRuns` in `menu.tsx`), else says where the runs can be compared.

## As built: every function

**Addresses.** An input has one address: `sheet / row / column`, `sheet / series` or `setting`, with `@ case` behind it for the value in a case (`backend/module_register.py`, `backend/run/flow/addresses.py`). Nothing in the model is renamed. Two functions that state the same sheet share its addresses, so a cell is one value in a case whichever page wrote it. Where two cases on one way down change the same address, the lower box wins, and the plan names the address.

**Where a page reads and writes** is decided once, in `src/app/place/session.ts`: the session id (`PLACE_SESSION`) and the store of the settings (`placeStorage()`). In the frame of a case, `frame.ts` runs before everything else:

- the stores of the browser are replaced by ones in memory, which the app fills from the copy and saves into it;
- every request names the copy in the header `X-Ragnarok-Session`.

**The server holds a case to its copy.** A request from a case that names another session, or leaves it out where the route would take the project, is answered 409 and changes nothing. The same for what cannot be done in a case (`REFUSED` in `in_case.py`, each with its reason; a test checks that every one is a route that exists):

| Refused in a case | Why |
|---|---|
| a run, a market run, a game, *ST again*, the price loop of Procurement | the Flow runs: the solve box below the case |
| delete, rename or promote a stored run | stored runs belong to the project |
| open or import another model, project, example or country model; *Clear* | another model in the place of this one; the same in the project |
| a PyPSA-Earth build | a job of the installation that builds another model |
| add or remove the files of Siting and of the site screening | they are kept with the project; a case reads them |
| the Flow itself | it is changed in its own view |
| API keys, plug-ins, external modules, backends, data folder, reload of the configuration, deleting the log | of the installation, or of the project |

A workbook is read in the browser, with no request to refuse: there `refuseInCase` (`app/place/frame.ts`) refuses it, at the one place where another model is loaded. A file that a page only reads, such as a CSV, can be chosen in a case.

**A page that holds an edit until its own Save** says so with `usePlaceDraft(changed, save)`; *Save* of the popup then writes it too, and stays open with the reason when the server does not take it. `src/app/place/guard.test.ts` reads the source: no function may use the session of the app or the stores of the browser past `app/place/session.ts`, nor have a Save without this line.

**What a solve box solves** is the list of the Run box. A new one solves what the pages of its module solve where that is one thing, else the grid; the choice in *What to add?* and the field *Solves* of the box change it.

**Kept in the popup only, not in the case:** what a page remembers that is no input of the register: the fields of a tool before it is applied (Forge, the builders), the plan of a siting potential, filters and views. What the tool writes into the model is in the case.

## Steps

All built: cases and their MCP (1), the list, the popup and Procurement (2), and every other function from the register (3).
