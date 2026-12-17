<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->

## Project UI conventions

- **Wide tables:** a table that can be wider than the screen uses `<Table containerClassName="scrollbar-visible">`. macOS hides overlay scrollbars until you scroll, which leaves off-screen columns (such as row actions) undiscoverable. Headless browsers never draw these scrollbars, so check them in a visible window. Existing tables outside the Machines page are tracked in [`documentation/phases-1-8-loose-ends.md`](../documentation/phases-1-8-loose-ends.md).
- **Row actions:** a table with an actions column (a ⋯ menu or buttons such as Edit, Delete, Remove) pins that column to the right edge, so the actions stay visible without scrolling sideways. The Machines list is the reference: `sticky right-0 z-10 bg-card` on the header and cells (header labelled with an `sr-only` "Actions"), plus the row's hover color on the cell. A page for one item offers the same actions as its list row (shared hook, e.g. `useMachineActions`). Existing tables are tracked in the same loose-ends entry.
