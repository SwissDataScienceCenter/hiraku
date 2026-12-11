# Hiraku Studio frontend

React/Vite frontend for the local Hiraku Studio API. Its built static assets are
bundled into the Hiraku Python package. The installed application serves those
bundled files, so running `hiraku studio` does not require Node.js or Bun.

## Run Hiraku from a checkout

Install Python 3.11 or newer, [uv](https://docs.astral.sh/uv/getting-started/installation/),
and a supported [Node.js LTS release](https://nodejs.org/en/download/) (npm is
included). From the repository root, install Hiraku's Python dependencies and
build the Studio frontend once:

```bash
uv sync
cd studio
npm install
npm run build
cd ..
uv run hiraku studio
```

`npm run build` writes the frontend assets into `src/hiraku/studio/static/`.
They are ignored by Git, so each person running Studio from a source checkout
must build them locally. Published Hiraku packages include the assets and do not
need Node.js/npm just to run Studio.

## Frontend development server

For hot reload, start the API in one terminal from the repository root:

```bash
uv run hiraku studio
```

In another terminal, start Vite:

```bash
cd studio
npm install
npm run dev
```

Open the Vite URL printed in that terminal (usually `http://localhost:5173`).
Vite forwards API requests to the local Studio API on port 8000.

Bun is an optional alternative to Node.js/npm. The repository includes
`bun.lock`, so install dependencies with `bun install --frozen-lockfile` and
use `bun run dev` or `bun run build`. Node.js/npm are needed at runtime if you
choose an ACP adapter that Hiraku launches with `npx`; Bun can launch supported
adapters with `bunx` instead. See [the Studio guide](../docs/guides/studio.md)
for project setup and persistence details.
