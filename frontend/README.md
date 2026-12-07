# Frontend

The Next.js 16 web interface for the Kubernetes Platform. See the [root README](../README.md) for setup and
[documentation/architecture.md](../documentation/architecture.md#frontend-architecture) for design notes.

| Command | Purpose |
|---|---|
| `npm run dev` | Development server on :3000 (proxies `/api/*` to `BACKEND_URL`, default `http://localhost:8000`) |
| `npm run build` / `npm start` | Production build / server |
| `npm run typecheck` | Generate route types and run `tsc` |
| `npm run lint` | ESLint (flat config) |
| `npm test` | Vitest unit tests |

Layout: `app/` holds thin route files, `features/` holds page-level UI, `components/` holds shared UI
(`ui/` is shadcn), and `lib/` holds the API client, navigation model and formatting.

The top-right account menu's **Help** opens `/help`, an in-app searchable version
of the project PDF. Browse 23 topics or search headings and content across 77
sections, expand a matching section, or open its full topic. Tables and diagrams
are retained. The PDF is an optional download rather than the primary Help view.
The shared header uses compact search and cluster controls on small screens so
the account menu, including Help, stays within the viewport.

The content comes from [`documentation/kube-platfrom.html`](../documentation/kube-platfrom.html),
the editable source used to create the PDF. Its snapshot date is displayed on the
page; converting it does not update historical claims. After editing the source
guide (and regenerating its PDF when appropriate), refresh the frontend assets:

```sh
# From the repository root:
python scripts/generate-help-guide.py
```

This deterministically generates `features/help/guide.json` and copies the PDF to
`public/help/kube-platfrom.pdf`, so a frontend-only Docker build includes both.
Do not hand-edit the generated JSON. Only committed, trusted guide HTML is rendered;
search terms are processed as text and are never inserted into HTML. Search is
case-insensitive, requires all query words within a section/topic heading, supports
partial words, and treats short acronyms such as HA as complete words. No backend
or cluster query is needed for Help search. Existing authenticated viewer/operator
access is sufficient.
