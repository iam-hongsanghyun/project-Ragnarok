# Plan: choose what a run solves

Status: agreed with the owner 2027-01-02. **Step 1 is built** ([as built](#step-1-as-built)); steps 2 and 3 are not started.

## The problem

What a run solves is set by switches on many pages (the site of Procurement, market clearing, rolling, N-1 and others), and some functions have a start button of their own. The run dialog shows the window and the
resolution, but not whether it solves the grid or the site of a buyer. A switch left on from earlier starts the wrong run.

## The rule

| | Run | Flow |
|---|---|---|
| does | solves one problem | solves several in order, and hands the result of one to the next |
| several things | its conditions are decided together with it and act on each other | the result of the first is the input of the second |
| set by the user | the one thing to solve, and its conditions | order, values handed on, stop rule |

Two objectives are never added into one: the least cost of the grid and the least cost of a buyer are different problems.

The chain LT-PASA-MT-ST and the simulation of companies solve in steps too, but their order and what they hand on is fixed, so each is one choice in Run.

## The choices

**A run solves exactly one thing** (owner, 2027-01-02). There is no way in Run to choose several; that is for Flow.

**What to solve: one of these**

| Choice | Grey when |
|---|---|
| Grid optimisation (the run of today) | the model is empty |
| Stages in order (LT-PASA-MT-ST) | no stages are defined |
| Simulation of companies over the years | companies or rules are missing |
| Market clearing (merit order, auction) | a needed setting is missing |
| Procurement of a site | there is no site |
| Grid check (power flow, N-1 contingency) | there are no lines |
| Flow: the one that the project has, as it is built | there is no Flow, it has no box that solves, or a box lacks something |

Flow is how several are solved in order: grid and site in turn is a Flow, and so are any two others of this list. What solves a problem of its own is only in this list and never a condition of another.

**The conditions of that solve: several, where they go together.** They are no choices beside the one above but say how it is solved and what is decided with it. Only those that the chosen one takes are shown.

- How it is solved: investment periods, rolling horizon, day-ahead and real time, stochastic scenarios, sampled blocks, N-1 constraints (SCLOPF).
- What is decided or studied with it: operating reserve, capacity market, retirement, near-optimal alternatives (MGA), bidding and revenue studies, and the other studies of a run.

The simulation of companies and Flow take none: the one has settings of its own, the boxes of the other hold them.

Fuel prices, carbon price, policies and constraints are part of the model and no choice. The screen lists what of them is in the run.

The climate risk analysis starts from its own page and is not in the list.

## The screen

1. *Run* opens the first page: what to solve, one list with one choice and nothing else. The function of the current page is chosen if it can run, else the grid optimisation; from the page of Flow it is the Flow.
2. What cannot be chosen is grey, with the reason and a link to the page where it is entered.
3. A project in which two things to solve are switched on shows that. Nothing is chosen until the user picks one; starting it switches the others off.
4. *Next* opens the second page: the run dialog of today, with the choice in its title and the conditions that it takes. A condition that does not go with another turns grey with the reason; taking the other back frees it.
   A condition that is on in the project and that the choice does not take stays in sight, in red, and the run cannot start until it is taken back.
5. For Flow the second page shows its name and how many solves are to be made. *Run Flow* starts what is not solved yet, as the page of Flow does, and opens that page.
6. A choice that is only preselected changes no saved setting. What a start switched off is saved in the switches of the pages. What it switched on holds for that run only: a module is on in later runs only if the user switched it on at its own page (owner, 2027-01-02).
7. The queue, History and the result say what the run solved.
8. *Cancel* stands on both pages of the box: it closes the box, starts nothing and changes no saved setting. *Back* goes from the conditions to the choice.
9. A run that is going can be cancelled from *Running* in the top bar, without opening the queue.

## One list, one set of rules

What exists, when it can run, and what goes with what comes from the backend: one list with the reason of each grey item. The screen, MCP and Flow read it. The reasons are those of the checks that refuse a run today
(`mode_conflicts`, the `guard` hooks, `required_inputs`, `GET /api/session/run-settings/problems`), not a second copy in the screen. A module registers its own choice, so a removed module is not in the list. A function that is
experimental is **not in the list at all** while the switch of the project is off (decided by the owner 2027-01-02; before that the plan had it grey).

A run over MCP or the API that does not state a choice works as today. One that names two things to solve, or has two switched on, is refused, and the reason points to Flow.

**Where a problem is said** (owner, 2027-01-02). No page has a standing warning. What is missing is said in the run box for what is chosen there, when a dry run or a run is started, and when the user presses a check
button of a page: the input by name and where to enter it. A module that is not chosen, and an experimental one while the switch of the project is off, causes no warning.

## Steps

| Step | Content | Done when |
|---|---|---|
| 1 | list and rules in the backend, MCP tool, the choice before the run dialog, label in queue and History | each choice starts the run it names; each refused pair of the backend is grey with the same reason |
| 2 | the same list in the solve box of Flow, so that stages, companies, clearing and site can be a box | a box of each kind runs and its result can be handed on |
| 3 | ready Flows for common pairs, the first is grid and site | such a Flow runs without an edit, or says what is missing |

## To find out

- Done in step 1: the simulation of companies accepts **no** condition. It reads no option of a run; its years, stages and market rules are settings of its own.
- What a box of stages or of companies can hand on to the next box: step 2.

## Step 1 as built

**One list.** `backend/run/scenarios/run_choices.py`; each part registers its rows in its own `hooks.py` (kind `run_choice`). `GET /api/session/run-choices` and the MCP tool `list_run_choices` give it. A reason is not written in the
list: the checks of the run are asked once with the row and once without it, and what is new is the reason. So a grey row says what the run would say, and a new rule of the run is in the list without an edit.

| Group | Rows |
|---|---|
| What to solve (one, page 1) | grid optimisation; stages in order (LT-PASA-MT-ST); simulation of companies; market clearing; procurement of a site; grid check: power flow; grid check: N-1 contingency; Flow |
| Conditions, way of solving (page 2) | investment periods, rolling horizon, sampled blocks, two-stage sizing, day-ahead and real time, N-1 constraints (SCLOPF), stochastic scenarios, line expansion in rounds |
| Conditions, decided or studied with it (page 2) | MGA, operating reserve, capacity market, retirement, merchant, bid strategy, outage Monte Carlo, correlated sampling, ELCC, convergence, LMP decomposition, PPA, asset swap, ESS, ramp limits, demand response |
| Part of the model, no choice | fuel prices, carbon price, policies and limits, constraints |

**What differs from the plan**

- The grid check is two rows, because power flow and N-1 contingency are two functions with settings of their own.
- Two-stage sizing and line expansion in rounds are ways of solving as well.
- Power flow on a model without a line is not grey: no check of the run refuses it. N-1 contingency is grey then, because the run refuses it.
- MGA, asset swap, bid strategy and merchant solve again, but on the result of the grid and never without it, so they are conditions and not things to solve.
- A condition is not taken by a choice if the run refuses it with that choice and not with the grid optimisation; the row says so (`accepted`).
- The check of a Flow is that of its *Dry Run*. Its boxes start from the switches of the project, so two things switched on there turn the Flow grey too.
- A Flow whose boxes wait for a result is run again when the result is there, from Run or from its page; nothing drives it on by itself.
- What is known only once the network is built, or only once an earlier stage is solved, is a note on the chosen row (retirement, capacity market, stages, procurement, market clearing).
- *Dry run*, *Force LP*, *Export LP*, *Queue next Run* and *Add as Scenario* are absent where the way of the choice has none; the second page names each with the reason.
- The buttons for the resolution stay on the second page. They change the workbook at once, as before, and *Cancel* does not undo that; the page says so.
- A switch of an experimental function that is on while the functions are off is named on the second page, and a start switches it off. A run over MCP or the API that names its choice is without it too; one that names none is refused, and the
  reason names the function.
- *Add as Scenario* makes the new scenario the active one only if its choice switched nothing on: the active scenario is the one whose settings the project has.
- A run over the API or MCP can name its choice (`options.runChoice = {solve, with}`, `submit_solve(run_choice=...)`). Without one it works as before.
- The chain refuses a window of fewer than two snapshots before it is queued, not in its MT stage.
