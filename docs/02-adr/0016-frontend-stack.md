# ADR-0016: Frontend stack and TypeScript pin

**Status:** Accepted

## Context
The frontend uses React 19, TypeScript strict, Vite, TanStack Query, Zod, ESLint + Prettier, Vitest and Playwright. The backend is the focus, so the frontend aims to be correct and clean rather than elaborate.

## Verification evidence (2026-12-06, from the npm registry)
Latest: React 19.3.1, Vite 8.4.1 (Node ≥ 20.19 or ≥ 22.12; we have 22.23.1), TypeScript 7.0.2, TanStack Query 5.108.5, Zod 4.6.7, Vitest 5.1.2, Playwright 1.65.2, ESLint 10.16.0.
**Conflict found:** `typescript-eslint@8.74.0` declares peer `typescript >=4.8.4 <6.1.0`, so **TypeScript 7 is unsupported by the lint toolchain**.

## Decision
- Pin **TypeScript 6.0.3** (latest below the peer ceiling); revisit when typescript-eslint supports 7.
- React 19 + Vite 8 + `@vitejs/plugin-react` 6; **pnpm 12** with a committed lockfile.
- Data layer: TanStack Query; **Zod schemas validate every API response at runtime** (the contract is generated from OpenAPI to types, then checked at the boundary).
- Auth: access token in memory; silent refresh via cookie; ETag/`If-Match` stored per entity.
- Styling: plain CSS modules with a small token set (no heavy UI kit); accessible by default (semantic HTML, keyboard, labelled forms).
- Tests: Vitest + Testing Library for units; Playwright for two critical flows (login→create ticket→transition; asset assign/return with a conflict case).
- Security: strict CSP (no inline scripts), no `dangerouslySetInnerHTML`, output encoding by React.

## Consequences
We forgo TS 7's speed for a supported toolchain. Peer constraints are re-checked by Dependabot PRs.

## Trade-offs
Using a UI kit would be faster to build; skipped to keep bundle, dependency surface and supply-chain risk small. The frontend is built last and is the first thing to cut if time is short.
