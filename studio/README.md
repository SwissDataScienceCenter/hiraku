# Hiraku Studio frontend

React/Vite frontend for the local Hiraku Studio API. Its built static assets are
bundled into the Hiraku Python package. The installed application serves those
bundled files, so running `hiraku studio` does not require Node.js or Bun.

## Frontend development

Install Node.js, which includes npm. From this directory, install dependencies
and start the Vite development server:

```bash
npm install
npm run dev
```

Build the production assets bundled into Hiraku with:

```bash
npm run build
```

The `hiraku studio` command then serves those built assets. A published Hiraku
package already includes them, so end users do not need Node.js/npm just to run
Studio. Bun is an optional alternative for frontend development; this
repository also includes `bun.lock`, so use `bun install --frozen-lockfile` and
`bun run dev` or `bun run build` if you prefer Bun. Node.js/npm are needed at
runtime if you choose an ACP adapter that Hiraku launches with `npx`; Bun can
launch supported adapters with `bunx` instead. See
[the Studio guide](../docs/guides/studio.md) for setup and persistence details.
