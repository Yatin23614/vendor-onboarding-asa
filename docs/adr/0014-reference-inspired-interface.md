# ADR-0014: Reference-inspired interface and background

**Status:** Accepted
**Date:** 2026-12-03

## Context

The owner requested the UI and background of https://www.6minded.com/ applied to this project. This replaces ADR-0004's blue accent and plain background choices while retaining its separation of translucent controls and solid content.

## Decision

- Use the reference's near-black background (#050212), vertical grid, cyan (#00a5c9), violet (#6e56ff), lime (#92eb00), white pill actions and generous display typography.
- Adapt the visual language to the existing application. Keep vendor onboarding branding, product-specific copy, forms, route permissions, staff-only evidence and decision rules.
- Make dark the default regardless of system colour scheme. Retain an explicit light palette and the existing reduced-motion, reduced-transparency, increased-contrast and forced-colour accommodations.
- Self-host the open-licensed Inter Tight variable font as WOFF2, including its OFL license. Use original CSS orbit artwork rather than the reference's proprietary display font, brand marks, marketing content or tracking scripts.
- Give sign-in an editorial introduction beside the existing form. Give the dashboard a display heading and live submission/review/vendor counts; keep the existing working queue, filters, tables and actions. Apply the shared theme to all existing pages.
- Limit the exact violet accent to large headings and large numbers (WCAG AA 3:1). Small links and focus indicators use a lighter violet (4.5:1 for normal text). Read palette values from the shipped CSS in the contrast checker to prevent drift.

## Verification

Build the frontend, run portal unit checks and the contrast script, and inspect sign-in, dashboard, run details, forms, models, account, signup and vendor pages at desktop and 380px widths. Check intermediate widths, keyboard access and the increased-contrast/reduced-motion modes. No backend model, reader, prompt, role or decision logic changes are needed.
