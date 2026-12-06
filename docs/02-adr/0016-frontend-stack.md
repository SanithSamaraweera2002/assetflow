# ADR-0016: Frontend stack and TypeScript pin

**Status:** Accepted

## Context
The frontend is a React 19 single-page app: TypeScript strict, Vite, TanStack Query, Zod, ESLint + Prettier and Vitest.

## Verification evidence (2026-12-06, from the npm registry)
Latest: React 19.3.1, Vite 8.4.1 (Node ≥ 20.19 or ≥ 22.12; we have 22.23.1), TypeScript 7.0.2, TanStack Query 5.108.5, Zod 4.6.7, Vitest 5.1.2, Playwright 1.65.2, ESLint 10.16.0.
**Conflict found:** `typescript-eslint@8.74.0` declares peer `typescript >=4.8.4 <6.1.0`, so **TypeScript 7 is unsupported by the lint toolchain**.

## Decision
- Pin **TypeScript 6.0.3** (latest below the peer ceiling); revisit when typescript-eslint supports 7.
- React 19 + Vite 8 + `@vitejs/plugin-react` 6; **npm** with a committed `package-lock.json` (`npm ci` in CI and the image build).
- Data layer: TanStack Query; **Zod schemas validate every API response at runtime** (the contract is generated from OpenAPI to types, then checked at the boundary).
- Auth: access token in memory; silent refresh via cookie; ETag/`If-Match` stored per entity.
- Styling and components: **Tailwind CSS v4** with oklch design tokens in `index.css` (light and dark, one semantic palette for status colours), and **shadcn/ui-style components built on Radix primitives** (dialog, select, dropdown, tabs, tooltip) copied into the repo, plus lucide icons, recharts and sonner. One `StatusBadge` and one data table are used on every screen so the app looks and behaves the same everywhere. Accessible by default (Radix focus management, labelled forms, keyboard support).
- Tests: Vitest + Testing Library for the lifecycle tables, formatting, the API client (refresh, 401 retry, problem details) and the login form. Browser end-to-end tests (Playwright) are not written yet.
- Delivery: routes are code-split; the production image is nginx serving the build and proxying `/api/` to the API, so the browser sees one origin and the refresh cookie needs no CORS. The API accepts a same-origin `Origin` for the CSRF check.
- Security: strict CSP (no inline scripts), no `dangerouslySetInnerHTML`, output encoding by React.

## Consequences
We forgo TS 7's speed for a supported toolchain. Peer constraints are re-checked by Dependabot PRs.

## Trade-offs
A component kit means more dependencies than plain CSS, but the components are source files we own, Radix handles the hard accessibility cases, and the result is a conventional, consistent dashboard. pnpm stalled on the development machine's slow drive, so npm is used; the lockfile makes installs reproducible either way.
