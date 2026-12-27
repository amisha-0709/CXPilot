# CXPilot design system

**Direction:** instrument at night. Precise, calm, alert. The page is a dark workshop; the only thing that glows is the problem worth looking at.

**Reference:** the ZeBeyond engineering-platform site by Phenomenon Studio, viewed in the studio's case study. Learned from it: near-black green ground, an emerald light source, hairline engineering grid, light sections between dark ones, large light-weight headlines, a real diagram in the hero. Not copied: its logo, copy, illustrations, device mock-ups, V-diagram or cyan-green gradient text. UXKIN was not connected, so no other sites were compared.

## Color
One look, no theme switch: night sections and paper sections alternate.

| Token | Value | Role |
|---|---|---|
| `--night` | `#07110E` | main dark ground |
| `--panel` | `#0E1D18` | product panels on night |
| `--line` | `#1E332C` | hairlines on night (decoration only) |
| `--edge` | `#567068` | control borders on night |
| `--glow` | `#0E8F6A` | the one light source behind the hero; never behind body text |
| `--text` | `#EDF5F1` | text on night |
| `--muted` | `#9DB3AA` | secondary text on night |
| `--mint` | `#3DF0B4` | primary action, focus ring, "normal" data |
| `--on-mint` | `#04120D` | text on mint |
| `--signal` | `#FF7A59` | complaints and alerts only, never decoration |
| `--paper` | `#F3F6F4` | light ground |
| `--ink` | `#0B1714` | text on paper |
| `--ink-muted` | `#4B5C55` | secondary text on paper |
| `--ink-edge` | `#7A8C85` | control borders on paper |
| `--mint-ink` | `#0A7355` | links and "normal" data on paper |
| `--signal-ink` | `#B8391A` | complaints on paper; form errors |

Measured contrast: all text pairs at least 5.3:1, control borders at least 3.3:1. Colour never carries meaning alone: every signal also has a label.

## Typography
Host Grotesk for everything, with `system-ui` as fallback. Numbers in charts and tables use tabular figures.

| Size | Line height | Weight | Use |
|---|---|---|---|
| clamp(40px, 6vw, 76px) | 1.02 | 400, -0.03em | h1 |
| clamp(30px, 4vw, 48px) | 1.08 | 400, -0.02em | h2 |
| 22px | 1.3 | 500 | h3, key sentences |
| 18px | 1.55 | 400 | lead text |
| 16px | 1.6 | 400 | body, buttons (500) |
| 14px | 1.45 | 400 | chart labels, captions |

Headlines are one colour (no gradient text) and sentence case. Body lines stay under 68 characters.

## Spacing and layout
- Scale: 4, 8, 12, 16, 24, 32, 48, 72, 112px.
- Section padding: 112px desktop, 72px phone. Content width 1200px, gutters 24px (16px phone).
- Left-aligned by default; text and product panel sit off-centre, about 5:7.

## Shape and depth
- Radius: 6px controls, 12px panels. No pills.
- No shadows. Depth comes from panel colour, hairlines and the hero glow.

## Components
- **Primary button:** mint, `--on-mint` text, 48px high. Hover lightens; press moves down 1px. One per section at most.
- **Secondary button:** transparent, `--edge` border.
- **Focus:** 2px ring with a 3px gap: mint on night, `--mint-ink` on paper.
- **Inputs:** 48px, visible label above, error text below in words.
- **Product panel:** `--panel`, hairline border, real CXPilot output redrawn in HTML/SVG, always captioned when the data is sample data.
- **Navigation:** wordmark, up to three links, one button. On phones the links move to the footer.

## Imagery and icons
Product output is the imagery. No stock photos, no 3D devices, no icon cards.

## Motion
120ms for hover, 300ms for state changes, 600ms for the hero chart, `cubic-bezier(.16,1,.3,1)`. The hero chart draws once and the alert marker lands last. Nothing else animates on scroll. Under `prefers-reduced-motion` everything appears in its final state.

## Web app
The app uses the same tokens in a working layout: a `--night` sidebar, a `--paper` workspace and white panels with 12px corners.
- Sentences first, statistics second: say "17 of 79 reviews", and keep p and q values in an expander.
- `--signal-ink` marks the current rise, a worse-than-normal result or a decision that is waiting. Everything else in a chart is `--mint-ink`, with a dark tick for "normal".
- One primary button per panel. Codes such as `pending_approval` are never shown.
