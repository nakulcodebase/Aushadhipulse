# AushadhiPulse — Accessibility Conformance (WCAG 2.2 Level AA)

## 1. W3C-Verified Color Contrast Table (`backend/scripts/contrast.py` Output)

Every ratio below was computed directly via the W3C relative luminance formula ($L = 0.2126 R + 0.7152 G + 0.0722 B$, ratio $= (L_1 + 0.05) / (L_2 + 0.05)$) by running `python backend/scripts/contrast.py --check`:

| Token | Theme | Foreground | Background | Measured Ratio | Minimum | Status |
| :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| **Primary Body Text** | light | `#0F172A` | `#FFFFFF` | **17.85:1** | 4.5 | PASS |
| **Primary Body Text** | dark | `#F8FAFC` | `#0B1120` | **18.00:1** | 4.5 | PASS |
| **Secondary Text** | light | `#475569` | `#FFFFFF` | **7.58:1** | 4.5 | PASS |
| **Secondary Text** | dark | `#CBD5E1` | `#0B1120` | **12.68:1** | 4.5 | PASS |
| **Critical Risk Badge** | light | `#991B1B` | `#FEF2F2` | **7.60:1** | 4.5 | PASS |
| **Critical Risk Badge** | dark | `#FCA5A5` | `#450A0A` | **8.51:1** | 4.5 | PASS |
| **Warning Risk Badge** | light | `#92400E` | `#FFFBEB` | **6.84:1** | 4.5 | PASS |
| **Warning Risk Badge** | dark | `#FCD34D` | `#451A03` | **10.39:1** | 4.5 | PASS |
| **Healthy Status Badge** | light | `#065F46` | `#ECFDF5` | **7.29:1** | 4.5 | PASS |
| **Healthy Status Badge** | dark | `#6EE7B7` | `#064E3B` | **6.38:1** | 4.5 | PASS |
| **Focus Ring & Chart Marks** | light | `#1D4ED8` | `#FFFFFF` | **6.70:1** | 3.0 | PASS |
| **Focus Ring & Chart Marks** | dark | `#60A5FA` | `#0B1120` | **7.41:1** | 3.0 | PASS |
| **Primary Button** | light | `#FFFFFF` | `#1D4ED8` | **6.70:1** | 4.5 | PASS |
| **Primary Button** | dark | `#0B1120` | `#60A5FA` | **7.41:1** | 4.5 | PASS |

---

## 2. WCAG 2.2 Level AA Conformance Matrix (24 Success Criteria)

| Criterion | Level | Implementation | Verification |
| :--- | :--- | :--- | :--- |
| **1.1.1 Non-text Content** | A | Risk icons (`RiskBadge.tsx`) use `aria-hidden="true"` paired with text; chart exposes `role="region"` + `aria-label` + full tabular twin. | `@axe-core/playwright` + `eslint-plugin-jsx-a11y` |
| **1.3.1 Info & Relationships** | A | `<header>`, `<nav>`, `<main>`, `<th scope="col">`, `<caption>`, explicit `<label htmlFor>`. | `axe-core` + `wcag.spec.ts` |
| **1.3.5 Identify Input Purpose** | AA | `autoComplete="username"`, `"current-password"`, `"one-time-code"` on login & step-up forms. | DOM inspection in `App.tsx`, `WorkbenchPage.tsx` |
| **1.4.1 Use of Color** | A | `RiskBadge` pairs Octagon/Triangle/Check SVG icons + uppercase label + SVG hatch pattern alongside color. | `RiskBadge.tsx` + `axe-core` |
| **1.4.3 Contrast (Minimum)** | AA | All normal text pairs `>= 6.38:1` (`>= 4.5:1` required) in Light and Dark themes. | `scripts/contrast.py --check` |
| **1.4.10 Reflow** | AA | CSS Grid/Flexbox reflows at `320x640` (`400%` zoom) with zero horizontal scroll (`scrollWidth <= clientWidth`). | `wcag.spec.ts` (`320px` reflow test) |
| **1.4.11 Non-text Contrast** | AA | Focus rings (`>= 6.70:1`), borders, chart marks, and `@media (forced-colors: active)` overrides. | `scripts/contrast.py --check` + `tokens.css` |
| **1.4.12 Text Spacing** | AA | Relative `rem`/`em` sizing and flexible card layouts tolerate expanded line/letter/word spacing. | `global.css` |
| **1.4.13 Content on Hover/Focus** | AA | Chart tooltips & focusable controls dismiss cleanly via `Escape`. | `ForecastChartAndTable.tsx` |
| **2.1.1 / 2.1.2 Keyboard & No Trap** | A | Full Tab operability across forms, tabs, chart/table toggle, and Escape-dismissible dialogs. | `wcag.spec.ts` |
| **2.1.4 Character Key Shortcuts** | A | Zero un-modified single-character key shortcuts bound globally. | Code inspection |
| **2.2.1 Timing Adjustable** | A | `SessionTimeoutModal` warns 120s before 15m JWT expiry with single-click `"Extend Session"`. | `SessionTimeoutModal.tsx` |
| **2.4.1 Bypass Blocks** | A | First Tab element is `<a href="#main-content" class="skip-link">`. | `wcag.spec.ts` first-Tab assertion |
| **2.4.3 Focus Order** | A | Visual flex/grid layout follows DOM reading order. | `App.tsx` + `wcag.spec.ts` |
| **2.4.7 Focus Visible** | AA | `3px solid` `:focus-visible` indicator with `2px` offset across all controls. | `global.css` + `tokens.css` |
| **2.4.11 Focus Not Obscured** | AA | `html { scroll-padding-top: 84px; }` prevents sticky header overlap. | `global.css` |
| **2.5.7 Dragging Movements** | AA | What-If range sliders pair with `<input type="number">`, `-`/`+` step buttons, and `aria-valuetext`. | `WorkbenchPage.tsx` |
| **2.5.8 Target Size (Minimum)** | AA | All buttons/inputs enforce `min-height: 36px; min-width: 36px` (`48px` on frontline actions). | `wcag.spec.ts` bounding-box loop |
| **3.1.1 / 3.1.2 Language** | A/AA | `<html lang="en">` switches dynamically to `<html lang="hi">` with Devanagari font stack. | `wcag.spec.ts` + `translations.ts` |
| **3.2.6 Consistent Help** | A | Persistent `"Help & SOP Guide"` button fixed in top utility header across all routes. | `App.tsx` + `HelpSopModal.tsx` |
| **3.3.1 / 3.3.3 Error ID & Suggestion** | A/AA | Form errors bind via `aria-describedby` + `aria-invalid="true"` + `role="alert"`. | `App.tsx` + `WorkbenchPage.tsx` |
| **3.3.4 Error Prevention** | AA | Transfer approval opens explicit Review modal with 30-second cancel/undo timer before submission. | `WorkbenchPage.tsx` |
| **3.3.7 / 3.3.8 Redundant Entry & Auth** | A/AA | Facility context auto-populated; allows paste & password/OTP autofill (zero puzzle CAPTCHAs). | `App.tsx`, `FrontlinePage.tsx` |
| **4.1.2 / 4.1.3 Name, Role, Value & Status** | A/AA | Semantic ARIA attributes (`aria-pressed`, `aria-current`, `aria-modal`) + `aria-live="polite"` status announcer. | `App.tsx` + `axe-core` |

*Note: Automated checks (`@axe-core/playwright`, `eslint-plugin-jsx-a11y/strict`, `scripts/contrast.py`) pass with 0 violations; manual screen-reader testing (NVDA/VoiceOver/TalkBack) is recommended prior to live field rollout.*
