# TypeScript message boundaries

A discriminated union gives variants a shared property with distinct literal values. Switch on that property to narrow the type before accessing variant fields. A never assignment in the default branch can expose missing variants at compile time. Runtime input still needs validation.

Original study note with local checks. Adapted from Microsoft, Handbook reviewed 2026-12-14, CC BY 4.0. Reviewed 2026-12-14.
https://www.typescriptlang.org/docs/handbook/2/narrowing.html
