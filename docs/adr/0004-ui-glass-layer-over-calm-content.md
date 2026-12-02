# ADR-0004: An Apple-style interface: glass controls over calm content

**Status:** Accepted (built 2026-11-29)

**As built, three changes from the plan below:**
- The Approve / Reject / Send corrections buttons stay inside the solid verdict panel instead of a floating glass bar. They sit next to the reasons they act on, and a floating bar would cover check rows on a phone. The live-progress pill under the nav is glass instead: it is a status control, and it disappears when the run ends.
- Light-mode action blue went from `#0a63e0` to `#0958c8`: the contrast check (`frontend/scripts/contrast.py`) measured 4.49:1 on glass over the brightest point of the field, just under 4.5.
- No web font. With `system-ui` first in the list, every current system uses its own interface font (SF on Apple, Segoe UI on Windows, Roboto on Android), so the self-hosted Inter was never shown. It was removed (7 font files, about 200 KB); the list is now `system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`.
- (2026-12-02, minimal pass) The three-hue `--field` gradient was replaced by one calm page colour (`--bg`) with a single soft glow of the accent hue at the top (`--bg-glow`) that fades to nothing. The glass still has light to bend at the top of a page and content to bend once scrolled; `contrast.py` now also checks text straight on both ends of the page background.
**Date:** 2026-11-29
**Deciders:** Yatin (owner)

## Context

The case study grades UI quality and clarity for a non-technical buyer. The current UI is a clean, flat ops tool: Public Sans, paper `#f3f5f8`, ink `#14213d`, status colours. The ask is a new look inspired by Apple's OS 27 releases.

What "OS 27" means in practice: Apple's design language since the 26 releases is **Liquid Glass**. That's a translucent material that bends and tints whatever is behind it, used for controls and navigation that float above the content. The 27 releases keep it as it is; they add no new glass material. So the reference is Liquid Glass and the principles around it:
- Content comes first. Glass is only for the layer of controls *above* the content: toolbars, tab bars, sheets, floating buttons. Lists, text and data stay solid.
- Never glass on glass.
- Glass needs something behind it to refract. Over a flat colour it's just a grey box.
- Rounded shapes nest inside each other (concentric corners).
- Accessibility is built in: Reduce Transparency frosts the glass, Increase Contrast adds edges, and text on glass keeps at least 4.5:1 contrast.

Constraints for us:
- It's a **web app** (React + Vite), not SwiftUI. We imitate the material with CSS (`backdrop-filter`); we don't get Apple's renderer.
- **SF Pro may not be shipped on the web.** Its licence covers Apple platforms only. `system-ui` shows SF on Apple devices, and we need a fallback elsewhere.
- **The data must stay readable.** Check rows, status badges and the risk score are the product. A blurred, low-contrast table in a demo video costs more points than glass earns.
- The demo is screen-recorded at 1080p, and must hold at 380px width.
- `backdrop-filter` is costly on large or many surfaces; the live run view animates while events stream in.

## Decision

Adopt the **Liquid Glass structure, not a glass coat of paint**. There are two layers with strict jobs.

**Content layer (solid, never glass):** dashboard table, check list, extractions, verdict, email, audit trail, Models page cards. Solid surfaces on a soft, slowly shifting background. Concentric radii: page 28px → panel 20px → row 12px → badge 999px.

**Control layer (glass, small and few):**
- floating top bar (wordmark, Dashboard / New submission / Models), as a glass capsule;
- the stage spine of the live run, as a glass rail that the current stage's light moves through;
- the bottom action bar on a run (Approve / Reject / Send corrections), and sheets (review form, vendor email preview);
- on phones, the top bar becomes a bottom tab capsule.

```
 ┌────────────────────────────────────────────────────────────┐
 │  ◯ Vendor onboarding   Dashboard  New  Models     (glass) │  ← floats, 12px from edges
 └────────────────────────────────────────────────────────────┘
   ░░ soft gradient field (gives the glass something to bend) ░░
 ┌ glass rail ┐ ┌──────────── solid content panel ────────────┐
 │ ● Receive  │ │ Kestrel Facility Services        Pending    │
 │ ● Complete │ │ ─────────────────────────────────────────── │
 │ ◉ Read docs│ │  ✓ Tax ID format        passed              │
 │ ○ Formats  │ │  ✕ Bank account holder  vendor must fix     │
 │ ○ Cross    │ │  …                                          │
 └────────────┘ └─────────────────────────────────────────────┘
          ┌──────── glass action bar (sticky) ────────┐
          │  Send the vendor's corrections   Approve  │
          └───────────────────────────────────────────┘
```

**Tokens (replacing the current set):**

| Token | Light | Dark | Use |
|---|---|---|---|
| `--field` | gradient `#e9eef6 → #f6f1f7 → #eaf4f1` | `#0e1320 → #181428 → #0f1d1c` | page background the glass bends |
| `--surface` | `#ffffff` | `#1b2030` | content panels (solid) |
| `--ink` | `#111827` | `#f3f4f6` | text |
| `--glass` | `rgb(255 255 255 / .55)` + blur 24px, saturate 180% | `rgb(30 34 48 / .5)` + same | control layer only |
| `--glass-edge` | inner 1px `rgb(255 255 255 / .7)` highlight + 0.5px `rgb(0 0 0 / .08)` | inner `rgb(255 255 255 / .12)` | the lens edge |
| `--action` | `#0a63e0` | `#4b9bff` | primary buttons, focus ring |
| status | approved `#1f8a4c`, pending `#b26a00`, rejected `#c62828`, review `#6b4bd8` | lighter tints | always paired with an icon and word, never colour alone |

**Type:** `system-ui, -apple-system, "Inter", "Segoe UI", sans-serif`. That's SF on Apple devices and Inter everywhere else, self-hosted. Large-title headings (34/41, semibold), body 15/22, numbers in tabular figures.

**Motion:** one moment that matters. The current stage's light travels down the glass rail as events arrive, and the verdict stamp settles when the run ends. Sheets rise from the action bar. Everything is gated by `prefers-reduced-motion`.

**Accessibility, built in:**
- `@media (prefers-reduced-transparency: reduce)` makes the glass opaque (frosted solid). `@media (prefers-contrast: more)` adds 1px borders and solid fills.
- `@supports not (backdrop-filter: blur(1px))` falls back to solid surfaces.
- Text on glass keeps ≥ 4.5:1 contrast, checked against the brightest and darkest point of the field behind it.
- Visible focus rings; 44px touch targets.

## Options considered

### Option A: Keep the current flat design
| Dimension | Assessment |
|---|---|
| Complexity | None |
| Cost | None |
| Scalability | Fine |
| Team familiarity | High |

**Pros:** clear, fast, tested at 380px.
**Cons:** reads as a generic admin tool; doesn't answer the ask.

### Option B: Glass everywhere
Every card, table and panel is translucent.
| Dimension | Assessment |
|---|---|
| Complexity | Low to build |
| Cost | Heavy GPU work; the live run view stutters on laptops |
| Scalability | Poor on low-end phones |
| Team familiarity | n/a |

**Pros:** looks striking in a still screenshot.
**Cons:** breaks Apple's own rules (glass on content, glass on glass); blurs the check rows a buyer needs to read; contrast fails over the gradient. **Rejected.**

### Option C: Glass control layer over solid content (chosen)
| Dimension | Assessment |
|---|---|
| Complexity | Medium: new tokens, a layout shell, a floating bar and rail, accessibility fallbacks |
| Cost | About 4 blurred surfaces on screen at once, so it stays smooth |
| Scalability | Fine on phones; degrades to solid where unsupported |
| Team familiarity | High: same React components, mostly CSS |

**Pros:** clearly "the new Apple look"; the data stays sharp; accessible by construction.
**Cons:** `backdrop-filter` looks different across browsers; needs checking in Chrome and Safari, light and dark.

### Option D: Use a ready-made glass component library
**Pros:** fast start.
**Cons:** most apply glass to everything (Option B), add a dependency for what is about 150 lines of CSS, and fight our tokens. **Rejected.**

## Trade-off analysis

Glass trades **legibility for depth**. Apple solves this with an adaptive renderer that we don't have on the web. So we spend glass only where a person *acts*, and keep everything they *read* solid. The one place both meet, the stage rail, holds only short labels and icons, which survive blur at 4.5:1.

The decisions don't depend on glass at all: status always has an icon and a word, so a buyer on a projector with transparency turned off still sees exactly the same information.

## Consequences

- Easier: a distinct, current look for the demo video. The live run (glowing rail plus a stamp) becomes the memorable shot.
- Easier: dark mode comes almost free from the token table.
- Harder: every screen must be checked six ways: light, dark, reduce transparency, more contrast, reduced motion, and 380px. Add Playwright screenshots for each.
- Harder: Safari needs `-webkit-backdrop-filter`. Firefox users with transparency reduced get the solid fallback (expected).
- Revisit: if Apple changes the material in a later release, only the `--glass*` tokens change; the layout stays the same.

## Action items

1. [ ] `index.css`: replace tokens with the table above. Add `--glass*`, the `--field` gradient, concentric radius scale, and accessibility media queries.
2. [ ] `App.jsx`: floating glass top bar (bottom tab capsule ≤ 480px), with the page content scrolling beneath it.
3. [ ] `Run.jsx`: glass stage rail with the travelling light; sticky glass action bar; review form and email preview as sheets.
4. [ ] `Dashboard.jsx`, `Models.jsx`: solid panels with concentric radii and tabular numbers. No glass on rows.
5. [ ] Self-host Inter as the non-Apple fallback; drop Public Sans.
6. [ ] Playwright screenshot matrix: 3 pages × light/dark × reduce-transparency × 380/1280 px. Use the screenshots for human review, not pixel-exact assertions (glass rendering varies by GPU).
7. [ ] Contrast check script over the field's brightest and darkest points for every text-on-glass pair.
