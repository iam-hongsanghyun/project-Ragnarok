# Documentation Assets

This directory holds screenshots, diagrams, and demo recordings referenced by the root [`README.md`](../../README.md) **UI Preview** section.

Keeping assets out of the preview embed until captured ensures the repository never ships broken image links. Once a file below is added, replace its placeholder row in `README.md` with the corresponding Markdown image tag.

## Recommended Slots

| Filename | Format | Recommended Size | Aspect Ratio | What to Capture |
|---|---|---:|---:|---|
| `hero-overview.png` | PNG | `1600 x 900` | `16:9` | Main workspace with a bundled example loaded (network map + sidebar/editor + top menu bar). |
| `analytics-dashboard.png` | PNG | `1600 x 900` | `16:9` | Solved run results showing dispatch stack, KPI cards, emissions, and selected period controls. |
| `flow-scenario-tree.png` | PNG | `1600 x 900` | `16:9` | Graphical **Flow** scenario tree (`Experimental`) with process groups, connectors, and node inspector. |
| `market-sim.png` | PNG | `1600 x 900` | `16:9` | Market simulation / company financial results view (pure PyPSA / `table` mode, no private extensions). |
| `quick-demo.gif` | GIF (or MP4) | `1280 x 720` | `16:9` | Short walkthrough (`<= 15 s`, `< 8 MB`): load example -> submit solve -> inspect analytics. |

## Capture Guidelines

- **Resolution & DPI**: Capture at `1x` or `2x` cleanly scaled to the target width above (`1600 px` wide for stills, `1280 px` for GIFs).
- **Clean state**: Use a bundled starter project (e.g. `three_bus` or a clean multi-bus example) with no personal paths, API keys, or private extensions enabled.
- **Language**: Ensure the UI is in English and the window has no OS notifications or browser extension overlays.
- **File size**: Optimize PNGs losslessly (`optipng` / `pngquant`) and keep GIFs compact (`< 8 MB`) for fast GitHub README rendering.
- **Wiring into `README.md`**: After committing an asset, embed it with a relative path such as:
  ```markdown
  ![Ragnarok workspace overview](docs/assets/hero-overview.png)
  ```
