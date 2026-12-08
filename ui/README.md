# The Plenum web app

React + Vite + TypeScript. Builds to `../src/plenum/ui_dist/`, which
`plenum web` serves alongside the HTTP API, so an operator installs the
Python package and opens a browser.

```bash
cd ui
npm ci
npm run build          # → ../src/plenum/ui_dist/
```

Develop with the API running (`plenum web` on port 8420) and Vite's dev
server proxying `/api` to it:

```bash
npm run dev            # http://localhost:5173
```

Home (`/home`) is where the app opens. Spatial is the tree (`/tree`); the ontology check has its own page (`/ontology-check`). Each
page calls one or two routes in `src/plenum/web.py`; the types in
`src/api.ts` mirror the `plenum.ops` result dataclasses.

The build output is not committed; CI builds it and the wheel includes it.

## The look

`src/index.css` opens with the design tokens: colours for light and dark,
five type sizes (`--fs-xs` to `--fs-xl`), two radii (`--r-sm`, `--r`). Every
rule below draws from them.

- Need a colour, a size or a radius? Use a token. If none fits, add one to
  the token block with a comment saying what it is for; do not write a
  value into a rule or an inline `style`.
- Use the shared parts before making a new one: `button` (`.primary`,
  `.small`, `.danger`), `.panel`, `.pill` (`.ok`, `.advisory`, `.blocking`,
  `.status`), `table.checks` (add `.thin` for dense lists), `.ds-kinds` /
  `.ds-kind` for a strip of tabs, `.field` for a labelled input.
- A status is a dot and a word, never colour alone.
- Nothing to show? `Loading` and `Empty` from `src/States.tsx`; an error is
  `<div className="err">`. An empty state says what to do next.
- Explaining goes in the page's help file (`src/plenum/help/<topic>.md`),
  not on the screen; a field's hint is a tooltip (`data-tip`).
- Check both themes: the app follows the operating system's light or dark
  setting.

