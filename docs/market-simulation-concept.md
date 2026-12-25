# Concept: a power market simulation with optimisation as its baseline

2026-12-23. Stage 0a (the tables that are exchanged and an invented example) is set out in [market-exchange.md](market-exchange.md). The module set `market` is being built from it. Statements about rules and data that have not been checked are gathered in [11. To check](#11-to-check).

## 1. Summary

Today's Ragnarok has one actor that knows the future and makes the total cost as small as possible. In reality many actors decide, each with its own goal, without knowing the future, within the rules and the money they have. This concept simulates those decisions one after another, year by year and day by day, and uses optimisation as a part inside it and as the standard to compare with.

The same system data is run in three ways and compared.

| Way | Investment decision | Question it answers |
|---|---|---|
| 1. Whole-horizon optimisation | All at once, knowing the whole future | The cheapest path in the ideal case |
| 2. Sequential optimisation | Each year, with the information up to then | The least cost when the future is not known |
| 3. Simulation by actor | Each year, each actor with its own returns and money | What really happens |

The difference between 1 and 2 is the **cost of not knowing the future**. The difference between 2 and 3 is the **cost that comes from money, rules and each actor's own interest**. A policy can be judged by how close it brings 3 to 2.

There are three research questions to answer.

1. By which path, and by how much, does each policy change the WACC of each technology?
2. As a result, how do investment in generation, storage and transmission, and emissions, change?
3. Is the lower financing cost a real saving, or a risk moved to the government, the seller and the consumers?

## 2. Directions decided

These were settled in discussion.

- **What is built is a framework, not numbers.** It builds actors, decisions, rules, states, accounts and the links between them. Values such as costs, interest rates, whether compensation is paid, and forecast errors are all inputs from the user; the tool does not make values up. If something is empty, it says what is empty.
- Actors, projects, policy instruments and market rules can be added or changed; their number and kinds are not fixed. No particular country's rules or companies go into code, column names, defaults or wording. K0–K7 are an example set of policies placed on top.
- The framework is verified with small invented cases whose answer is known. Reproducing the past with real data is a separate job that shows whether a real case can be trusted.
- In LT, MT and ST, each actor decides, not the system.
- LT is yearly. At most it is monthly. **Investment decisions are also made every year.**
- Feedback has a time lag. It is not an iteration that looks for an equilibrium within the same year. Sequential investment is the default, and whole-horizon optimisation is for comparison.
- Policies are not optimised. The results of carrying out each policy set (K0–K7) are compared.
- In ST, generating companies do not consider the network. The network is the job of the system operator and the line owner.
- MT is monthly, and each generating company decides which generator to maintain and when.
- ST runs one day at a time and updates the state at the end of each day. A year is not solved in one go.
- Constraints such as a minimum yearly output are removed, or turned into rules that have an owner, such as the system operator.
- In the day-ahead market the system operator sets the least constrained running that is needed, and the long-term plan sits above that.
- There are not only existing generating companies but also new ones entering.
- Each company's way of operating can change after it sees past results.
- **Location matters, and cost differs by project.** Even for the same technology, no single national average unit cost is used.
- Investment is decided on the outlook for the year of completion, and plant already under construction is included.
- Owning the lines, selling electricity and being the parent of another company are roles that any actor can be given. If one actor holds several, a loss on sales carries over to its room for transmission investment. There are no accounts or rules for one particular actor only.
- Three ways are compared: whole-horizon optimisation, yearly sequential optimisation, and simulation by actor.
- Connection cost is counted in one place only.
- **Ragnarok is in the middle, and mago and PyPSA do not know each other.** mago makes all of the actors' decisions, including the daily ones, and PyPSA does the dispatch. All numbers are in Ragnarok.
- The framework is built first. When a real case is put on it, the past 1–2 years are reproduced to see the patterns, and then each actor's rules are added.

## 3. Overall structure

### Order of the stages

> LT (every year) → PASA → MT (every month) → PASA → ST (every day: day-ahead market, same-day adjustment if needed, settlement)

The day-ahead market is not a stage after ST. It is a market that runs every day inside ST.

### How information travels

```
User -> Ragnarok -- power pack --> mago     actors' decisions (investment, retirement, maintenance, bids, demand)
                 <-- power pack --
        Ragnarok ----------------> PyPSA    ST dispatch (supply optimisation)
                 <----------------          output, prices, constrained running
```

| When | Received from mago | Received from PyPSA | What Ragnarok does |
|---|---|---|---|
| Start of year | Investment, retirement, entry, sites and yearly demand | Investment optimisation, only in comparison runs | Finance calculation, completion of plant |
| Every month | Maintenance, fuel, monthly demand | | Checks supply margin with PASA |
| Every day | Demand, available quantity or bids | Dispatch, constrained running | SMP by the market rules, settlement, saving the state |
| End of year | | | Balancing the accounts, the state to pass to the next year |

The user runs it once in Ragnarok. Ragnarok makes the round trips, and the results are also seen in the Ragnarok screens and MCP. PyPSA's shadow price is not used as the SMP as it is. The SMP is calculated by the market rules.

### Three cycles

| Stage | Cycle | Decision | What it passes on |
|---|---|---|---|
| Upper plan | When the government revises it | Capacity targets and retirement schedule of the long-term plan, transmission plan, rules | Targets, permitted and tendered quantities, rules |
| LT | Yearly | Investment, replacement, retirement, entry, exit | That year's plant, new lines, contracted quantities |
| PASA | After LT, after MT | Checks supply margin. Passes if it is stable | If short: securing capacity, delaying retirement, adjusting maintenance |
| MT | Monthly | Maintenance timing, fuel contracts, sharing out water and emission limits | Maintenance schedule, monthly shares, water value |
| ST | Decisions by day, calculation by hour | Available quantity (or bids), constrained running, awards | Prices, output, profit and loss by company, the updated state |

PASA is checked once more after MT, because maintenance changes the supply margin.

### The course of a day

1. Take over the state of the day before: which generators are on and for how long, last output, stored energy, remaining commitments and limits.
2. Each actor looks at the forecast and submits its available quantity (and a price too, under a price-bidding market).
3. The system operator sets the constrained running.
4. The market is cleared.
5. Optional: same-day dispatch is matched again to real weather, outages and demand. This is needed only to see the cost of forecast errors.
6. Settle, and calculate profit and loss by company.
7. Update states, balances and forecasts, and go to the next day.

If exactly 24 hours are solved, storage empties itself by midnight, and generators switched off at night cannot start in the morning. So 36–48 hours are solved and only the first 24 are fixed. For longer storage, the water value from MT is attached to the end of the day.

### The course of a year

Every year follows the same order, and the end-of-year state is passed to the next year.

0. **Demand:** set new sites and closing sites, and yearly use by purpose.
1. **A Finance:** from the policies and the state at the end of last year, calculate each project's financing terms, WACC and needed price.
2. **Investment decision:** generating companies and new entrants decide on profitability, and the line owner decides on the network. In comparison runs, sequential optimisation (B) takes this place.
3. **Completion:** plant and lines decided some years ago come into operation this year.
4. **Operation:** MT shares out maintenance and fuel, and ST runs one day at a time.
5. **C Market and accounts:** calculate the SMP and settlement, and each actor's profit and loss and balance.
6. Save the end-of-year state.

End-of-year state: each actor's outstanding debt and borrowing rate, plant by year of completion, plant and lines under construction, outstanding loan by project, outstanding guarantees, curtailment rate by region and technology, SMP, and the government's cumulative spending. The state at the start of this year must equal the state at the end of last year. The first year's state is set from actual records, with the source given.

**What to keep to when deciding every year**

- Plant decided this year runs some years later. So the decision uses the **outlook for the year of completion**, not this year's prices. Sequential optimisation likewise solves with the demand of the year of completion and with the plant already under construction.
- If plant under construction is left out, the same shortage is seen every year and is built for twice.
- There is an upper limit on how much can be built each year.
- New financing terms apply only to that year's new projects. Existing loans are not changed.

LT does not solve hourly dispatch, but the value of the time of day must be in it. Solar sells only in the daytime, storage earns from price differences, and LNG relies on a few hundred hours of high prices and on the capacity payment. So ST passes on a summary by type of plant: the average price actually received, utilisation, curtailed energy, yearly margin per kW, and hours of supply shortage.

### What changes when

- **Every day:** plant state, stored energy, remaining commitments, forecasts. Under a price-bidding market, the bid margin.
- **Every month:** assessed fuel cost, maintenance plan.
- **Every year:** settlement coefficients, company strategy, investment.
- **On set dates:** the government's changes to the rules.

## 4. Actors

| Actor | LT | MT | ST |
|---|---|---|---|
| Government | Long-term plan, subsidies, interest support, emission targets | Seasonal coal limits | |
| System operator | Securing capacity, checking supply margin | Coordinating generator and line maintenance | Constrained running that reflects the network, awards |
| Line owner | Transmission expansion | Line maintenance | Provides the given network |
| Seller | PPAs, long-term contracts, borrowing | Tariffs | Purchase, settlement |
| Financial institutions | Loan limits, interest rates, DSCR | | |
| Generating companies that are subsidiaries | Replacement, retirement | Maintenance, fuel | Available quantity |
| Private LNG | New plant, direct fuel import | Fuel contracts, maintenance | Available quantity |
| Renewable developers | Entry, location | | Submit forecasts |
| Storage and flexibility operators | Entry | | Charging and discharging |
| Large users, data centres | Location, PPAs, own generation | Contracts | Demand reduction, shifting in time, shifting in space |
| General consumers | | | Pay the tariff (do not decide) |

Every actor is written in the same form: **what it sees, what it has, its goal, the decisions it can make, its memory.** This is so that a new type can be added as a table, without code. Some 10 large companies are kept separate, and small ones are grouped by type and region.

### Demand is not one lump

A region's demand is not a total but **a collection of demands, each labelled with what kind of demand it is**. How far it can move comes from the attributes of the demand.

> Company (who decides) → site (where it is and how much it can take) → use (what it is for and how it moves)

| Attribute | What it sets |
|---|---|
| Company | The actor that decides. Demand moves only between sites of the same company. |
| Site | Bus, plant capacity, connection capacity |
| Use | Can it be reduced, can it move in time, can it move in place? Example: a data centre's live services are fixed, training jobs can move |
| Range | The share that can move, the sites it can move to, deadline, rate of change, cost |
| Contract | Tariff, PPA, demand reduction contract |

**The definition of demand differs from today's.** Today's load is "hourly MW attached to a bus". In the framework demand comes first, and hourly MW is one of its attributes (the baseline use before anything moves).

| Table | What one row means | Main columns |
|---|---|---|
| Company | One deciding actor | Name, industry |
| Site | One place of a company | Company, bus, plant capacity, connection capacity |
| Demand | One use at one site | Site, use, baseline use (hourly MW), range, contract |
| Move | A pair of sites demand can move between | Demand, receiving site, maximum MW, cost, loss |

- **The simulation handles demand, and PyPSA handles supply.** Companies, sites, uses and moves exist only inside the simulation. PyPSA receives the demand, already decided, as totals by bus and hour, and optimises only the supply.
- The one exception is demand that sells reductions to the market. The reduction is then passed as a supply-side bid (bus, MW, price). PyPSA does not know whose demand it is or of what kind.
- PyPSA's prices go back to the demand actors and are used in their next decision. The same day is not solved again to make them match.
- Results are split again by company, site and use with the simulation's tables, and shown.
- A model that has only today's loads is read with each load as one demand that does not move. So older models still run as they are.

- Moving to another company is not a move but a change of customer. It does not happen in ST. If needed, it is handled as a contract change in LT.
- The limit of a receiving site counts the demand that was already there and the demand that moved in **together**.
- Demand with no attributes written is treated as demand that does not move.
- When grouping, only demands with the same company, region, use and range are grouped. A record is kept of which demand went into which group.

**Demand decides different things at each stage.** Long-term demand is not forecast hour by hour.

| Stage | What is set | Unit |
|---|---|---|
| LT | Sites opening and closing, yearly use by purpose, contracts (PPA, tariff) | Yearly MWh, plant capacity MW |
| MT | Split by season and month, regular plant maintenance | Monthly MWh |
| ST | When and where to use it | Hourly MW |

- The hourly shape is an attribute of the use. Yearly use multiplied by the shape of each use, then added up, gives the region's hourly demand. When the mix of uses changes (electric vehicles, data centres, the switch to electric heating), the overall shape changes by itself.
- LT supply investment needs the differences between hours, because peak demand and the value of solar come from there. Instead of an hourly forecast, it uses representative periods or a load duration curve made from the shapes above.
- Patterns of use that change in ST are reflected in the next year's shapes by use and in peak demand.

### New entry and exit

Expected return exceeds the required return → some apply → permits and waiting for grid connection → some drop out → construction → operation → registered as a new generating company.

- The required return, size of funds and information differ by type.
- The higher the return, the more enter. It is not made so that everyone builds the moment the threshold is passed.
- The difference between the quantity applied for and the quantity in operation comes from the queue.
- If losses continue, plant is sold, mothballed or retired.

### One actor can hold several roles

Owning the lines, buying and selling electricity, and being a parent company are roles, and the user gives them to any actor. All actors use the same accounts, and a parent company is viewed as a consolidated whole. Take the case where one actor both sells electricity and owns the lines. If the tariff is below cost, borrowing grows, and as borrowing grows there is less room to build lines. **This link, where a loss on sales spreads to network investment**, is one of the core feedbacks.

### How far ahead do investors look

If all build by looking only at last year's margin, over-investment and shortage take turns. If they see everything others are building, the result gets close to the theoretical equilibrium. This is a setting that can differ by actor. With perfect competition and the same information and discount rate, the result is almost the same as the overall optimisation, so **what differs between actors** is the key input.

## 5. Who considers the network

| Stage | Generating company | System operator | Line owner |
|---|---|---|---|
| ST | Submits only cost and available quantity. Does not look at the network | Sets constrained running and dispatch from the given network data | Provides the given network |
| MT | When to maintain its own generators | Coordinates so that generator and line maintenance do not overlap | When to maintain the lines |
| LT | Chooses the **location** from whether it can connect and from past curtailment | Reports the reinforcement needed | Decides which line to expand and when |

- **In ST the network is an input.** Line capacity, maintenance and outages are given data, and the system operator's dispatch is simulated on top of them. Nobody changes the network in ST.
- **The generating company receives only the result.** How much it could not run because of the network, and how much it was paid in settlement, goes into next year's investment decision.
- **The line owner's expansion rule:** starting from the existing plan, it compares the extra generation cost caused by congestion with the cost of the line, and chooses within its borrowing room and the construction time. In the comparison optimisation, line capacity is a real investment variable and the existing plan is the lower bound.
- **Costs are split:** connection assets paid by the developer go into the project's investment cost (A), and the shared transmission network goes into the line owner's investment cost. They are not put in both.

### There must be a location signal

If the whole country receives the same SMP and all curtailment is compensated, a generating company has no reason to avoid a congested place. The network shortage then builds up only as a cost of the line owner, not in the decisions of the generating companies. Four signals change location: refused connection and waiting, curtailment without compensation, prices by location (LMP), and connection costs or transmission charges by region. **Which signals are switched on is a setting of the rules**, and it changes the result greatly.

### Cost differs by project

A generating company chooses a **candidate project**, not a technology. Even without the signals above, cost and revenue differ by site.

| Item | Why it differs by project |
|---|---|
| Utilisation | Sunlight, wind speed, cooling water and fuel supply conditions |
| Investment cost | Terrain, land price, size, water depth and distance from shore for offshore wind |
| Connection cost | Distance to the substation, remaining connection capacity, reinforcement needed |
| Time | Permits, talks with residents, waiting for connection. Delay raises the interest during construction. |
| Curtailment | Past curtailment rate of the region and plant still to come in |
| Financing terms | Revenue variability, size, the developer's credit |

- Each candidate has a bus (or region), a maximum capacity and values for the items above. Good sites are used up first, so projects built later cost more.
- The needed price and the WACC are calculated for each candidate, and the generating company chooses among the candidates whose expected revenue exceeds the needed price.
- Where there is no data by site, start by grouping into region × cost band, and change to individual projects as data becomes available.

## 6. Rules

### CBP is the default

- The **system operator** minimises total generation cost using assessed costs. This is almost the same as today's PyPSA optimisation.
- The **generating company** maximises its profit. It does not set the network or the price itself, so it acts through fuel procurement, available capacity and maintenance timing, efficiency, and investment.

> Profit = (SMP − actual cost) × output + capacity payment × available capacity ± settlement adjustment

The dispatch order is set by assessed cost, and profit and loss by actual cost. A generating company that is a subsidiary has less reason than a private one to cut costs, because of the settlement adjustment, so its objective function is set differently. A company with many units can move the SMP through maintenance timing and available quantity.

### Price bidding is a scenario

Bid price = fuel cost + variable operating cost + carbon cost + share of start-up cost + opportunity cost (water, storage, fuel commitments) + margin. Quantity = available capacity − maintenance and outages − reserve − quantity already contracted. Fixed cost is usually not included; it is recovered from the difference to the market price and from the capacity payment.

### Constrained running

| Reason | How it is made |
|---|---|
| Transmission limits, reserve | Comes out of the network calculation |
| Voltage, inertia | Rules such as a minimum number of units by region |
| Heat supply for district heating | Combined heat and power rules |
| Seasonal coal limits | Government rules |

Solve once without the constraints and once with them. The difference between the two is the cost of the constraints. Which of the two sets the SMP, and how the difference is settled, are settings.

### The long-term plan is a plan, not a constraint

Targets → steering through permits and tenders → decisions of the generating companies → transmission delays → actual plant. Plant that goes almost to plan is taken as fixed, and plant that depends on profitability is decided by the generating companies. The typical use is to ask whether things go to plan and, if not, where and why they get stuck.

### Today's yearly constraints find their owners

| Today's constraint | What it becomes | Owner |
|---|---|---|
| Minimum yearly output or utilisation, set to match reality | Removed. It must come out as a result | None |
| Must-run, reserve, coal limits | Daily dispatch rules | System operator, government |
| LNG commitment | Adjusted every day in view of the remaining commitment | Generating company, gas supplier |
| Emission allowances, RPS | Buying, reducing output or investing in view of the balance | Generating company |
| PPA | Contract obligation and settlement | Parties to the contract |
| Reservoir water | Water value | Hydro operator |

For an obligation of the kind "within this year", the actor holds a balance and updates it one day at a time. MT splits it by month and ST adjusts for the deviation. If it cannot be met in the end, the run does not stop as infeasible; the actor pays a penalty or buys the shortfall. The yearly constraint feature of the optimisation approach stays as the baseline.

## 7. Finance and policy

### A. Project finance model

The unit of a project is the candidate project. Where there is no data, projects are grouped by technology × region × cost band. Why cost differs by project is in [chapter 5](#cost-differs-by-project).

> CFADS = revenue − operating cost − tax
> r_d = base rate + spread (revenue risk, guarantee)
> Debt D = min(maximum debt ratio × net investment cost, present value of CFADS(P90) ÷ DSCR until the loan matures)
> Needed price = the unit price at which the NPV of the equity cash flow, discounted at r_e, is 0

The WACC is a calculated result, not an input. r_e is an assumption of the user. It may differ by type of company, and a policy may state another one; results then show both values.

| Policy instrument | Item it changes |
|---|---|
| Subsidy | Net investment cost |
| Interest support, policy loans | r_d, share and maturity of low-interest loans |
| Guarantee | Spread, DSCR |
| Long-term contract | Revenue variability → DSCR, spread |
| Public funding of the network | Capital cost of the transmission network |
| Carbon price | Variable cost of thermal plant, wholesale price |
| Cost-reflective tariff | Revenue and borrowing of the seller |
| Base rate | r_d of all technologies, borrowing rate of each actor |

| Scenario | Content |
|---|---|
| K0 | RPS kept |
| K1 | K0 + subsidy + interest support |
| K2 | K0 + policy loans + guarantee |
| K3 | Long-term contract |
| K4 | K3 + subsidy + interest support |
| K5 | K3 + public funding of the network |
| K6 | K3 + carbon price floor + more paid allowances |
| K7 | K6 + cost-reflective tariff + rebate |

When policies are compared, learning is switched off and the same random numbers are used, so that the effect of a policy is not mixed with chance.

### Choosing policies, using them together, limits

Decided on 2026-12-23. It applies to every policy in the same way. The user enters all values in the policy tab.

**How it applies.** One is chosen for each policy.

| Way | Meaning |
|---|---|
| Forced | Applies to everything eligible. It does not appear in the combination table and is not counted |
| Automatic | Received if the conditions are met. It follows the combination table, and in a conflict the one higher in the policy list comes first |
| Company's choice | The company compares its profit under each allowed combination and applies. It cannot choose one that may not be used with automatic support it already receives |

**Using them together.** One table where each pair of switched-on policies is clicked to allowed / not allowed, and one maximum number that a project can receive. At first everything is allowed, and an empty maximum means no limit. There are no groups, no minimum number and no conditions that require another policy. Even if a pair is allowed, the same MWh is not sold twice.

**Limits by year.** Set for each policy and year as cost, capacity (MW) and output (MWh). If there are several, it stops at the one reached first. The user chooses how to share out when there are too many applications (tender, priority, pro rata), how the budget is counted (that year's spending or the total commitment), and whether what is left carries over. A company that is not awarded applies for its next best combination, does not build, or applies again the next year.

### PPA and RPS

- PPA electricity also flows through the grid and is dispatched in the same way. A contract changes only the flow of money. Only an on-site PPA, inside the site, is subtracted from demand first.
- The generating company's lowest price = the contract price at which the equity profit equals that of selling another way (including the loan terms that change with the contract). If the other way makes a loss, it is the needed price with the contract.
- The buyer's highest price = the tariff in the hours where less is bought because of the contract − network charge − additional charges + the value of using renewable energy. The tariff is that of the hours of generation, not the average.
- If lowest ≤ highest, the contract is made, and the price between them is set by a sharing rule. The pair with the largest gain contracts first, and the next pair is found with the remaining quantity.
- take-or-pay: payment = price × max(quantity taken, minimum share × contract quantity). Minimum supply: penalty = max(0, minimum supply − supply) × penalty rate, or it is filled by buying in the market. The settlement period, unused electricity, obligations during curtailment, minimum contract size and form of contract are set for each contract; if left empty, only what was used is settled.
- If the RPS obligation is switched on, the obliged companies obtain RECs for their share. The REC price is entered directly, or is set where the obligation meets the supply, with the penalty as the upper limit.
- In an LT that minimises cost, money changing hands does not by itself change investment. The investment effect of a PPA or a CfD appears only when LT is run as a simulation.

### C. Market and accounts

The accounts of developers, financial institutions, the line owner, the seller, the government and consumers are made every year. Transfers sum to 0. The SMP is set by the chosen market rule, and the shadow price of the optimisation is not called the SMP.

### Three things to fix

1. **The yearly cost made from the WACC and the needed price can disagree.** The loan ends before the project's life, so the debt share falls every year, but a WACC with the first year's share does not know this. For the investment calculation, the yearly cost that gives the same value as the needed price is worked out backwards and passed on.
2. **The answer to research question 3 can be decided by one assumption.** If the cost of a guarantee is taken only as default probability × loss rate × outstanding amount, only the average loss is included, and the price of taking on the risk is missing. Both results are given: with the average loss only, and with the price of risk as well.
3. **The same benefit is easily counted twice.** A long-term contract changes both the risk in A and the income in C, so both must come from one contract table. Connection assets are placed in only one of the investment cost in A and the variables of the optimisation.

## 8. Learning

| Cycle | Result it looks at | What changes |
|---|---|---|
| ST | Awards, price received, profit missed | Bid margin, quantity |
| MT | Prices during maintenance, profit and loss on fuel contracts | Month of maintenance, share of long-term contracts |
| LT | Difference between expected and actual return | Price outlook, required return, size of investment |

There are three methods: adjustment rules (raise when it goes well, lower when it does not), comparison of experience (choose strategies that did well more often), and reinforcement learning. **Comparison of experience** is proposed, because the reasons can be kept as a record.

- Under CBP no price is submitted, so learning to bid makes sense only in the price-bidding scenario.
- Prices can rise together even without an agreement. It must be told apart whether this is market power or an effect of the learning method.
- The answer differs with the starting values and random numbers, so it is run many times and read as a range.

## 9. Roles of the tools

| Tool | What it does |
|---|---|
| Ragnarok | System data, the clock of years and days, finance model, settlement and accounts, PASA, results, screens, MCP |
| PyPSA | Supply optimisation for the given demand: the system operator's dispatch and constrained running, unit commitment, reserve, transmission network, the two optimisation baselines |
| mago | The actors' rules, memory, investment and entry judgements, demand decisions (how much to use, when and where) |

This was confirmed by reading the code and the manuals. It was not run. The mago side is based on the latest manual, and the version installed in Ragnarok is an earlier commit.

- **In Ragnarok:** split solves that carry the state over, day-ahead and real-time operation, forecast errors, random outages, reserve, maintenance plans, flexible demand, fuel contracts, bid auctions, water values, line expansion, profit maximisation for one owner, company finance calculation.
- **Not in Ragnarok:** a clock that links day to day, rules by actor, a process where behaviour changes after seeing results, sequential investment (today's investment by year solves the whole horizon at once).
- **Not found in Ragnarok:** RPS and REC income, policy loans and guarantees, accounts by actor.
- **In the mago engine:** rules and memory by actor, a record of the reasons for decisions, the market price at each step, delays, a feature that fits values to past data.
- **Not in the mago power pack:** unit commitment, ramps, transmission between different markets. Investment, retirement and maintenance decisions by company were not found in the manual either. A finished learning rule that changes the margin by itself was not found either.

### mago is used only through the connector and the power pack

Ragnarok does not call mago directly. There is one path.

> Ragnarok project (`project.db`) → connector (`backend/mago`) → power pack (`mago-ragnarok`) → mago engine → run result file → Ragnarok

- **Numbers are only in Ragnarok.** Companies, projects, costs, demand, contracts, states and accounts are saved in the project file. The pack and mago hold no values.
- **The connector** is thin. It only hands over the project and reads the results.
- **The power pack** is a translator. It turns the project's tables into actors, rules and states, and does not solve anything itself.
- **The mago engine** moves the actors.
- **What works now:** the whole project is handed over once, and the market clearing result is received once.
- **What the pack still needs:** words that turn candidate projects and investment, retirement and maintenance decisions into rules; taking in and giving back states such as plant under construction and cash; running just one year or one day.
- **The engine is not changed.** One run is one step. It takes the starting state as tables, runs, and gives back the end state as tables. The next step starts fresh from those tables, so the engine does not need to pause and resume.

**The tables that Ragnarok and the pack exchange** are in [market-exchange.md](market-exchange.md). mago's format follows what already exists, and the pack does the work of fitting to it. Design and development of the pack belong to the mago side (Mago Central).

**How it goes back and forth every day.** Tomorrow's decision needs today's price, and PyPSA produces the price. So mago cannot run a year alone; it must return to Ragnarok every day. One mago run is one day, and memory and state are passed as tables. mago and PyPSA are each called 365 times a year, so the **time per call** sets the run time. With today's connector, a very small model (2 generators, 4 hours) takes about 0.2 seconds per call (measured on 2026-12-23). For 365 calls that is a little over 1 minute. The time with dozens of actors and 24 hours, and the time on the PyPSA side, were not measured. If it is slow, days on which decisions do not change are grouped into one call, or only representative weeks are run day by day.

## 10. Order of work

The finance research and the market simulation overlap in their first part. For the accounts (C) to be right, the SMP and output must be reproduced, and that is also the first stage of the simulation.

| Stage | Work | What it gives |
|---|---|---|
| 0a | The frame of the framework: table formats for actors, decisions, rules, states and accounts | A common format that every stage uses |
| 0b | Power pack and connector: mago takes the tables of 0a, runs one step and gives back the state | Actors' decisions can be left to mago |
| 0c | Run one year to the end with an invented case of two or three generating companies and two regions | Check that the frame is right |
| 1a | Finance model worked by hand for one solar project (K0–K3) | The path by which policies change the WACC |
| 1b | Reproduce the daily operation of the past 1–2 years | Dispatch, constrained running, SMP, rules |
| 2 | The whole finance model, settlement and five accounts | Research question 1 and part of 3 |
| 3 | Yearly sequential optimisation and transmission expansion | Investment and emissions by policy (research question 2) |
| 4 | Lagged feedback (curtailment and SMP → finance, actors' borrowing → transmission) | The path that continues from year to year |
| 5 | Replace investment with decisions by actor, maintenance and new entry | Comparison of the three ways |
| 6 | Price bidding, learning, demand actors | Adaptation to changes in the rules |

### Building in parallel

Once the tables of 0a are set, the following are built at the same time. They are tested on the same invented example, and each strand can be tested alone without the others.

| Strand | What is built | How it is tested alone | Who does it |
|---|---|---|---|
| a. Clock and state | Runs years, months and days and passes the state on | Fake actors that always give the same answer | Ragnarok |
| b. Daily dispatch | PyPSA dispatch from the given demand and bids, constrained running, SMP rules | Fixed demand and quantities | Ragnarok |
| c. Finance and completion | WACC and needed price by project, waiting for completion | One project solved by hand | Ragnarok |
| d. Settlement and accounts | Money between actors, sum 0 | Fixed prices and output | Ragnarok |
| e. Actors' decisions | The power pack's translation, the connector | Fixed starting state | mago side |

Each strand builds its screens and MCP together. When all are done, they are joined and one year is run on the invented example (0c).

Stage 0 can be done without data. 1a and 1b can be done separately without waiting for each other. Up to stage 4 is the finance research, and from stage 5 on is the simulation. Stage 6 is closer to research and is decided after seeing the earlier results. Each stage stops, looks at the results and decides what comes next.

### 1b: reproducing the past

The scope is a few large companies, CBP, constrained running rules, daily ST, and settlement by company.

1. Dispatch one day at a time on cost alone.
2. See when, which generator, and by how much it differs from reality.
3. Find the reason, add rules one at a time, and record how much the difference shrank.
4. Check by applying them unchanged to another year that was not used to make the rules. A year with very different fuel prices is good.

| What the data shows | Likely reason | Owner |
|---|---|---|
| Always on although expensive | Voltage, heat supply, transmission | System operator |
| Output held down although cheap | Transmission limits, coal limits | System operator, government |
| LNG use changes at the end of the year | Committed quantity | Generating company |
| Stops cluster in spring and autumn | Maintenance practice | Generating company, system operator |
| Not switched off at night even at a loss | Start-up cost, restart time | Generator |
| Running rates differ between subsidiaries and private companies | Settlement, fuel procurement | Company |

Rules are added as **reasons**, not patterns. It must be written as "this region needs at least 3 units", not "utilisation 60%", so that it still holds when the rules or the plant change. A difference whose reason is not found is not forced to fit; its size is shown as an "unexplained difference".

**Verdict:** without forced constraints such as a minimum yearly output, does it reproduce the actual SMP and output by fuel better than today's optimisation? If not, it stops here. Even then, daily dispatch, constrained running and settlement by company stay in Ragnarok.

For investment, 1–2 years show no pattern. Delays and cancellations are studied by comparing several past editions of the long-term plan with actual completions, and planned with completed lines.

### Principles to keep

- Forecast errors, rules and learning can be switched on and off one by one.
- With forecast errors, rules and learning all switched off, daily operation must give the same answer as the optimisation solved with the same window.
- With all policy instruments switched off, it must equal the reference case, and with feedback switched off, it must equal the result of running only A → investment → C.
- With transmission cost set very high, expansion must be 0; set very low, congestion must disappear. This is tested without the lower bound from the existing plan.
- The opening balance of each year equals the closing balance of the year before. Transfers sum to 0.
- Every input carries one of official data, actual case, assumption or calculation, with its source and unit. Without a basis, it is run as a range.
- Nominal and real, before tax and after tax, are not mixed.
- A rule that could not be confirmed against the past is marked "assumption" in the results.
- If making actors smarter does not change the result, go back to the simple rule.

## 11. To check

### Risks

- **Data:** much of each company's actual fuel cost, cost of funds and contracted quantity is not public. It is estimated or given as a range.
- **Verification:** there are few cases of investment, so it is hard to confirm that the rules are right. LT results are stated not as a forecast but as what happens under given conditions.
- **Run time:** running 15 years day by day, 20 times with random numbers, solves about 110,000 daily problems. Comparing 8 policies is 8 times that. Assuming 10 seconds per day, it takes over 12 days in a single line. The actual time was not measured. It is reduced with one representative week per month, a simplified transmission network and parallel runs. The difference between the 365-day result and the representative-week result is measured in stage 1b. Finance and accounts are not hourly problems, so calculating them every year is a small load.
- **Scope:** trying to put everything in and never finishing.

### Not checked yet

- [ ] How much is public of hourly SMP, output by generator or by fuel, assessed costs, and maintenance and outage records. **Whether stage 1b can be done depends on this.**
- [ ] The current operating rules of the power market: how the SMP is set, settlement of constrained running, settlement adjustment coefficients, capacity payment
- [ ] Whether curtailment is compensated and how connection cost is shared. The location signal is set here.
- [ ] Cost data by project: generation permits and completions, utilisation by site, spare connection capacity by substation, actual connection costs. How much is public
- [ ] Actual financing terms of domestic projects: debt ratio, interest rate, DSCR, maturity
- [ ] The line owner's investment criteria and borrowing limit
- [ ] Similar tools: AMIRIS, PowerACE, ASSUME. What already works and what is different
- [ ] The time to solve one 48-hour problem

### Not decided yet

- How to align demand when comparing the three ways. The proposal is to keep yearly use by purpose and the shapes the same, and to let hourly demand differ by way. To isolate the difference on the supply side, one more run is added with hourly demand also kept the same.
- Feedback lag. 1 year is the default, compared with 2 and 3 years.
- Location signals to switch on: waiting for connection, curtailment compensation, LMP, connection cost by region
- Years in which ST runs all 365 days, and years in which it runs representative weeks
- The year to reproduce
- Companies to keep separate and companies to group
- The basis for splitting the difference from the optimisation by cause. The shares depend on the order in which things are switched on.
- Whether to make it one run mode of Ragnarok or a separate tool
