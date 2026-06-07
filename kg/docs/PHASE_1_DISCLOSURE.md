# Phase 1 — Disclosure

## Goal

Make the non-regulatory coaching boundary visible to coaches in API responses and UI.

## Build

1. Add optional `productDisclaimer` to `RecommendationResponse` and `CopilotAnswer`
2. `api/main.py` — attach `PRODUCT_DISCLAIMER` on every response (additive field)
3. `web/index.html` — disclaimer banner, expanded footer, copilot sublabel

## Acceptance criteria

- API JSON includes `productDisclaimer` without breaking existing test assertions
- UI banner states coaching-not-clinical purpose before the prompt form
- Footer references synthetic seed data and links to docs path in copy

## Files touched

- `src/kg/models.py`
- `api/main.py`
- `web/index.html`
