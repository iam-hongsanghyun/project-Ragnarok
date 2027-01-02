# The register of the screen

The functions of the screen (`frontend/Ragnarok_default/src/<group>/[<part>/]<function>/`) reach each other, and the app reaches them, only through one register. It is written from the folders, so nobody keeps a list. The backend has the same idea in [hook-tree.md](./hook-tree.md).

## The rule

No file imports the folder of another function: no code, no type, no style sheet. Outside the functions only `app/register/generated.ts` and `generated.css` import them. What belongs to no function is in `app/` and is imported as usual. `src/app/register/register.test.ts` holds the rule, without exceptions. Tests may import what they need.

## What a function states

| File in its folder | What it states | Needed |
|---|---|---|
| `menu.tsx` | its entry in the menus: name, hint, place (`order`), and items. An item is a whole view (`tab` and `view(app)`) or a section (`render(props)`) | always: it makes the folder a function |
| `offers.ts` or `offers.tsx` | everything that others may take or show of it | when there is something |
| `_<name>.css` | styles that belong to the global sheet | rarely; a sheet of one component is imported by that component |

`scripts/generate-register.mjs` reads the folders and writes `generated.ts`, `generated.css` and `folders.json` in `src/app/register/`. The build and the development server call it. After adding or removing one of the files above by hand, run:

```powershell
node scripts/generate-register.mjs
```

A test fails when the written files are out of date. The order of the groups and parts stays in `app/shell/tabs/parts.ts`.

## To take one thing by name

```ts
import { use } from 'app/register/register';
const TablesPane = use('editor.TablesPane');        // a component
const fetchFlow = use('flow.fetchFlow');            // a call, a hook
```

- A name is `<function>.<what>`: the folder, and what its `offers.ts` exports. Two folders of one name add the folder above: `contracts_market`, `contracts_analysis`.
- The type is the one of the real thing, and TypeScript refuses a name that does not exist. `Offered<'flow.fetchFlow'>` is the type alone; types that several files need are in `app/register/taken.ts`.
- It is looked up at the call, so the line stands at the top of the file and the order of loading does not matter. Only components, hooks and functions are taken this way.
- Without the function a component draws nothing and a call says which function is missing. `has(name)` asks first. `optional(name)` is for a hook the app can do without: it then gives an empty object.
- A menu item that draws with another function says so in `needs`. Without that function it is not in the menus.

## To show what many functions have

The place asks for a kind, `allOf('resultCards')`, and names no function. A function exports a list under the name of the kind. The kinds are in `app/register/kinds.ts`:

| Kind | Shown or used by |
|---|---|
| `resultCards` | the dashboard |
| `marketCards` | the pages of the actor market |
| `expansionPlaces` | the buttons that lead to the expansion of a part |
| `compositeParts` | the composite builder: rules and results of a part |
| `runBlocks` | settings of a run: live settings, scenarios, the payload |
| `modelSettings` | settings that a model carries in a sheet |
| `appPieces` | the app: buttons of the top bar, dialogs, file inputs |
| `plainViews` | the app: a view that no menu lists |
| `beforeStart` | the start of the app |

Where the order is seen, the kind has an `order`.

## App.tsx

`App.tsx` calls the hooks and puts what they give into one object, `AppParts` (`app/shell/tabs/appParts.ts`). A view or a dialog takes what it needs of it in its own folder. The app draws no view by name.

## Without a function

Delete its folder and build: the script writes the register without it, and its menu entry, cards, settings and dialogs are gone. What it kept stays in a project, except the settings of a run: a scenario is saved without the block of a function that is not there.

Three functions carry the app itself and cannot be taken away: `run/queue`, `results/results/history` and `file/files`. `App.tsx` takes their hooks with `use`. The build does not check types. `npx tsc --noEmit` then lists every place that takes something of the removed function; such a place draws nothing there, or needs a `has`.

## Where a page reads and writes

A page can be open in the project or in a case of a Flow, and does not know which. Three rules make that work, and `src/app/place/guard.test.ts` checks them in the source:

- The session id is `PLACE_SESSION`, and the store of the settings is `placeStorage()` or `usePersistedState`, both from `app/place/session.ts`. No function uses `localStorage`, `sessionStorage`, `DEFAULT_SESSION_ID` or `'default'` itself.
- Every request that reads or writes a session names it. `postJson` and `postOr` (`app/utils/postJson.ts`) add it. One without it is refused in a case, with the address in the message.
- A page that holds an edit until its own Save calls `usePlaceDraft(changed, save)`, so *Save* of the window of a case writes it too.

Nothing else is needed for a function to be in Flow ([plan-flow-cases.md](./plan-flow-cases.md)).
