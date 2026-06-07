# Future KG Coaching Dashboard — Design System

## Brand Identity

**Product**: Future 1:1 Coaching — a premium personal training platform where certified coaches pair with members through an app for personalized, accountability-driven fitness programming.

**Brand position**: High-trust, crisp, athletic, personalized. **Dark canvas (near-black ink), white text, a single lime accent** — matching the product app screens. Not clinical, not enterprise, not developer-facing, and never dark-*neon* (the dark stays calm and disciplined, not glowing).

**Visual reference**: Bloom-style guided explainability — human-readable graph reasoning presented as coaching decisions, not database inspection.

## Target Audience

Certified personal trainers (Future coaches) using the dashboard to prepare sessions, review member context, and generate graph-grounded workout plans for their clients.

## Primary Business Goal

Enable coaches to build safe, personalized workout plans in under 2 minutes — with full graph-backed provenance visible on demand but never obstructing the workflow.

## Desired Emotional Effect

The coach should feel: efficient, informed, confident in the safety of every recommendation, supported by clear evidence. The interface should feel calm, premium, and fast — like a well-made coaching tool, not a data analytics console.

## Color Tokens

Authoritative source: the `:root` block in `index.html` (mirrors `future-design-system.md`).

| Token | Value | Usage |
|---|---|---|
| `--bg` | `#060A07` | Page background — near-black ink canvas |
| `--surface` | `#0E1410` | Card surfaces (lifted from the canvas) |
| `--surface-2` | `#161D18` | Nested panels, input backgrounds |
| `--ink` | `#010703` | Deepest inset (e.g. the muscle-map stage) |
| `--text` | `#FFFFFF` | Primary text — white on dark |
| `--text-muted` | `#B6B7B8` | Secondary labels, metadata |
| `--accent` | `#65D92B` | CTAs, active states — lime (the sole accent) |
| `--accent-hover` | `#58C424` | Accent hover |
| `--accent-soft` | `rgba(101,217,43,0.15)` | Lime tint for chips, backgrounds |
| `--ink-on-light` | `#74E03A` | AA-safe state text/badges on dark (bright lime) |
| `--warn-text` / `--warn-soft` | `#F5C04D` / `rgba(245,166,35,0.15)` | Caution, declining adherence |
| `--danger-text` / `--danger-soft` | `#FF8A7E` / `rgba(255,122,110,0.16)` | Filtered exercises, risk states |
| `--border` | `rgba(255,255,255,0.10)` | Card borders, dividers |

## Typography

**Families**: Hanken Grotesk (display — headings, eyebrows, buttons, numerals) over Inter (body/UI). JetBrains Mono for ids/codes only. Hierarchy via family, weight, and size.

| Role | Size | Weight |
|---|---|---|
| Page title / member name | 28–30px | 600 (semibold) |
| Panel title | 18–20px | 600 |
| Body | 14–15px | 400 |
| Metric label | 12–13px | 500 |
| Chip / annotation / meta | 12px | 400–500 |

**Rules**: Tight heading spacing. Comfortable body spacing (1.5 line-height). Tabular numerals for metrics. No all-caps except tiny overline labels. No decorative serif.

## Layout

3-zone desktop: left rail (280px) / center (flexible) / right rail (380px).
Stacked on mobile/tablet.

## Component Constraints

- Mostly flat or softly elevated cards (1px border, no heavy shadows)
- Rounded corners: 10–12px on cards, 6px on inputs, 999px on pills
- Thin borders, low-contrast shadows only
- Generous whitespace
- Sparse accent use — lime (`--accent`) only on CTAs and active states
- No bright gradients, no glowing nodes, no 3D graph visuals

## Must-Not-Generate (Anti-Slop Bans)

- No "Get Started" / "Learn More" vague CTAs — every button states exactly what it does
- No buzzword headers ("Unlock your potential", "Seamless experience")
- No decorative emoji in headings or section titles
- No dark **neon** graph-tool aesthetics — the dark canvas stays calm (ink + a single lime accent), never glowing/neon
- No dense edge-heavy graph canvases as primary UI
- No 3D visualizations, no gradient-heavy decoration
- No raw Cypher queries or ontology IDs in the main view
- No dual-axis charts, no chart gradients
- No center-aligned body text
- Charts are operational and restrained — not decorative
