# Plan: choose what a run solves

Status: agreed with the owner 2027-01-02. **Step 1 is built** ([as built](#step-1-as-built)); steps 2 and 3 are not started.

## The problem

What a run solves is set by switches on many pages (the site of Procurement, market clearing, rolling, N-1 and others), and some functions have a start button of their own. The run dialog shows the window and the
resolution, but not whether it solves the grid or the site of a buyer. A switch left on from earlier starts the wrong run.

## The rule

| | Run | Flow |
|---|---|---|
| does | solves one problem | solves several in order, and hands the result of one to the next |
| several things chosen | they are decided together and act on each other | the result of the first is the input of the second |
| set by the user | what is solved together | order, values handed on, stop rule |

Two objectives are never added into one: the least cost of the grid and the least cost of a buyer are different problems.

The chain LT-PASA-MT-ST and the simulation of companies solve in steps too, but their order and what they hand on is fixed, so each is one choice in Run.

## The choices

**1. What to solve: exactly one**

| Choice | Grey when |
|---|---|
| Grid optimisation (the run of today) | the model is empty |
| Stages in order (LT-PASA-MT-ST) | no stages are defined |
| Simulation of companies over the years | companies or rules are missing |
| Market clearing (merit order, auction) | a needed setting is missing |
| Procurement of a site | there is no site |
| Grid check (power flow, N-1 contingency) | there are no lines |

Grid and site in turn is not in this list: it is a Flow. So are any two choices of this list together.

**2. How to solve it: several, where they go together.** Investment periods, rolling horizon, day-ahead and real time, stochastic scenarios, sampled blocks, N-1 constraints (SCLOPF).

**3. What to add: several.** Operating reserve, capacity market, retirement, near-optimal alternatives (MGA), bidding and revenue studies, and the other studies of a run.

Fuel prices, carbon price, policies and constraints are part of the model and no choice. The screen lists what of them is in the run.

Flow and the climate risk analysis start from their own pages and are not in the list.

## The screen

1. *Run* opens the choice. The function of the current page is chosen if it can run, else the grid optimisation.
2. What can be chosen is highlighted. What cannot is grey, with the reason and a link to the page where it is entered. After a choice, what does not go with it turns grey with that reason; taking the choice back frees it.
3. *Next* opens the run dialog of today, with only the conditions that the choice has, and the choice in its title.
4. A choice that is only preselected changes no saved setting. What the user starts is saved in the same settings as the switches of the pages, so both always show the same.
5. The queue, History and the result say what the run solved.
6. *Run several in order* goes to Flow with the chosen ones as boxes; order and values handed on are set there.
7. *Cancel* stands on both pages of the box, the choice and the conditions: it closes the box, starts nothing and changes no saved setting. *Back* goes from the conditions to the choice.
8. A run that is going can be cancelled from *Running* in the top bar, without opening the queue.

## One list, one set of rules

What exists, when it can run, and what goes with what comes from the backend: one list with the reason of each grey item. The screen, MCP and Flow read it. The reasons are those of the checks that refuse a run today
(`mode_conflicts`, the `guard` hooks, `required_inputs`, `GET /api/session/run-settings/problems`), not a second copy in the screen. A module registers its own choice, so a removed module is not in the list. A function that is
experimental is **not in the list at all** while the switch of the project is off (decided by the owner 2027-01-02; before that the plan had it grey).

A run over MCP or the API that does not state a choice works as today.

## Steps

| Step | Content | Done when |
|---|---|---|
| 1 | list and rules in the backend, MCP tool, the choice before the run dialog, label in queue and History | each choice starts the run it names; each refused pair of the backend is grey with the same reason |
| 2 | the same list in the solve box of Flow, so that stages, companies, clearing and site can be a box | a box of each kind runs and its result can be handed on |
| 3 | from Run to Flow with the chosen ones as boxes; ready Flows for common pairs, the first is grid and site | the Flow made from Run runs without an edit, or says what is missing |

## To find out

- Done in step 1: the simulation of companies accepts **none** of groups 2 and 3. It reads no option of a run; its years, stages and market rules are settings of its own.
- What a box of stages or of companies can hand on to the next box: step 2.

## Step 1 as built

**One list.** `backend/run/scenarios/run_choices.py`; each part registers its rows in its own `hooks.py` (kind `run_choice`). `GET /api/session/run-choices` and the MCP tool `list_run_choices` give it. A reason is not written in the
list: the checks of the run are asked once with the row and once without it, and what is new is the reason. So a grey row says what the run would say, and a new rule of the run is in the list without an edit.

| Group | Rows |
|---|---|
| What to solve | grid optimisation; stages in order (LT-PASA-MT-ST); simulation of companies; market clearing; procurement of a site; grid check: power flow; grid check: N-1 contingency |
| How to solve it | investment periods, rolling horizon, sampled blocks, two-stage sizing, day-ahead and real time, N-1 constraints (SCLOPF), stochastic scenarios, line expansion in rounds |
| What to add | MGA, operating reserve, capacity market, retirement, merchant, bid strategy, outage Monte Carlo, correlated sampling, ELCC, convergence, LMP decomposition, PPA, asset swap, ESS, ramp limits, demand response |
| Part of the model, no choice | fuel prices, carbon price, policies and limits, constraints |

**What differs from the plan**

- The grid check is two rows, because power flow and N-1 contingency are two functions with settings of their own.
- Two-stage sizing and line expansion in rounds are ways to solve as well, and are in group 2.
- Power flow on a model without a line is not grey: no check of the run refuses it. N-1 contingency is grey then, because the run refuses it.
- What is known only once the network is built, or only once an earlier stage is solved, is a note on the chosen row (retirement, capacity market, stages, procurement, market clearing).
- *Dry run*, *Force LP*, *Export LP*, *Queue next Run* and *Add as Scenario* are absent where the way of the choice has none; the second page names each with the reason.
- The buttons for the resolution stay on the second page. They change the workbook at once, as before, and *Cancel* does not undo that; the page says so.
- A switch of an experimental function that is on while the functions are off is named above the list, and a start switches it off.
- A run over the API or MCP can name its choice (`options.runChoice = {solve, with}`, `submit_solve(run_choice=...)`). Without one it works as before.
- The chain refuses a window of fewer than two snapshots before it is queued, not in its MT stage.

**Not in step 1:** *Run several in order* (point 6 of the screen), which is step 3.
