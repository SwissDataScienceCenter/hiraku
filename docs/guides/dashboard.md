# Dashboard

The Hiraku dashboard lets you browse project records, inspect their runs, and
compare metrics in your browser. It runs locally as a [marimo](https://marimo.io)
notebook with a [Marimo Studio](https://marimo-team.github.io/marimo-studio/) view.

Install Hiraku with the dashboard extra:

```bash
uv tool install --force 'hiraku[dashboard]'
```

Add any tracking extras you use to the same install command. For example, use
`uv tool install --force 'hiraku[dashboard,mlflow]'` for MLflow.
See [installation options](../quickstart/installation.md).

## Browse your project

To open the dashboard, run this from inside your Hiraku project:

```bash
hiraku dashboard serve
```

Hiraku opens the dashboard in your browser and prints its local URL in the
terminal. For projects without `hiraku/dashboards/dashboard.py`, it opens the included
dashboard without writing project files. Press Ctrl-C to stop the server.

When you run `hiraku dashboard serve`, the server makes the records directory's
visible files available under `/records/` (after any `--base-url`). For example,
`/records/experiment/baseline.md` serves the original Markdown and front matter.
Record and asset URLs follow their file paths within the records directory.
The bundled view renders the selected record and loads images from their
published URLs. Use image paths relative to the Markdown file, such as
`![Example](figures/example.png)`.
Record bodies use CommonMark, with raw HTML shown as text.
Keep private files outside the records directory when sharing the server.

In the leaderboard's **Table** view, use **Columns** to show more metrics,
parameters, or run provenance.

| Option | What it does |
| --- | --- |
| `--record ID`, `--leaderboard NAME` | Select the initial record or leaderboard. |
| `--port PORT` | Use a specific port. By default, Marimo picks a free port. |
| `--host ADDRESS` | Bind to a specific address. The default is `127.0.0.1`. |
| `--base-url PATH` | Serve under a proxy path such as `/sessions/dashboard`. |
| `--no-browser` | Print the local URL without opening a browser. |
| `--watch` | Reload when the notebook file changes. |
| `--include-code` | Make read-only cell source available from Marimo’s menu. |

## Project dashboards

Copy the included dashboard into your project to customize the marimo notebook, layout and plots.

```bash
hiraku dashboard create
```

Edit the cells in `hiraku/dashboards/dashboard.py` directly or open the notebook
editor with `hiraku dashboard edit`. The Studio layout and styles
live in `hiraku/dashboards/studio/dashboard/html/`.
New dashboard copies use Studio's built-in Vanilla provider. The old
`hiraku/html` name also uses Vanilla. For existing copies with a local footer
image, remove the footer or inline its SVG directly in `index.html`.

To open your copy in the browser, run:

```bash
hiraku dashboard serve
```

Without a name, `serve`, `edit`, and `create` use `dashboard.py`. If it is missing,
`serve` runs the bundled dashboard and `edit` copies it into the project before
opening the editor. Pass a name to work with another dashboard. Use
`hiraku dashboard list` to see the available names.

For a plain Marimo starter, run
`hiraku dashboard create exploration --template notebook`. Edit and serve
`hiraku/dashboards/exploration.py` the same way. The notebook exposes `project`,
`records`, `leaderboard_names`, the selected `leaderboard`, and its `runs` to
other cells. It loads the sole leaderboard automatically, or you can use
the picker or `--leaderboard NAME` to select one.
