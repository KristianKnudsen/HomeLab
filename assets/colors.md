# Design System — Color Palette

## Philosophy

Gold (#EBBC64) is used like Claude uses terracotta — extremely sparingly. Only the **icon/logo mark** and **one key feature or CTA** may use it. Everything else stays neutral. Gold is a punctuation mark, not the sentence.

## Palette

### Backgrounds (dark mode)
| Token | Hex | Use |
|-------|-----|-----|
| `--bg-void` | `#0F0F0F` | Page canvas, hero sections |
| `--bg-charcoal` | `#1A1A18` | Cards, nav bar |
| `--bg-slate` | `#252523` | Elevated surfaces, modals |

### Text
| Token | Hex | Use |
|-------|-----|-----|
| `--text-primary` | `#E8E6E1` | Headings, body text |
| `--text-secondary` | `#9C9A92` | Captions, supporting text |
| `--text-muted` | `#5C5B56` | Placeholders, disabled text |

### Borders
| Token | Hex | Use |
|-------|-----|-----|
| `--border-default` | `#2E2E2B` | Dividers, card borders |
| `--border-strong` | `#3A3A36` | Hover borders, emphasis |

### Accent — ONLY for icon + one key feature
| Token | Hex | Use |
|-------|-----|-----|
| `--accent-gold` | `#EBBC64` | Icon mark, single primary CTA |
| `--accent-gold-hover` | `#D4A84E` | Hover state on gold elements |
| `--accent-gold-wash` | `rgba(235,188,100,0.12)` | Subtle tint behind featured element |
| `--accent-gold-text` | `#3D2E0A` | Text ON gold backgrounds |

### Supporting
| Token | Hex | Use |
|-------|-----|-----|
| `--color-teal` | `#3D7A7A` | Links, secondary actions |
| `--color-seafoam` | `#5FAD6E` | Success states |
| `--color-clay` | `#C85A4A` | Errors, destructive actions |
| `--color-violet` | `#8272A8` | Protected/system items (e.g. the storage users folder) |

## Rules

1. **Gold is earned.** Max two elements site-wide: the logo/icon and one key CTA or feature badge. No exceptions.
2. **Never use gold as body text.** It fails WCAG AA on dark backgrounds. Use `--text-primary` (#E8E6E1) for readable text. Gold is for fills, borders, and icons only.
3. **Teal carries interaction.** Links, hover states, and secondary buttons use the teal family.
4. **Warmth comes from neutrals.** The off-white and warm grays carry the brand feel — not the accent.
5. **Usage ratio:** ~65% dark surfaces, ~20% text/neutrals, ~10% supporting (teal), ~5% gold.

## CSS Variables

```css
:root {
  --bg-void: #0F0F0F;
  --bg-charcoal: #1A1A18;
  --bg-slate: #252523;
  --text-primary: #E8E6E1;
  --text-secondary: #9C9A92;
  --text-muted: #5C5B56;
  --border-default: #2E2E2B;
  --border-strong: #3A3A36;
  --accent-gold: #EBBC64;
  --accent-gold-hover: #D4A84E;
  --accent-gold-wash: rgba(235, 188, 100, 0.12);
  --accent-gold-text: #3D2E0A;
  --color-teal: #3D7A7A;
  --color-seafoam: #5FAD6E;
  --color-clay: #C85A4A;
  --color-violet: #8272A8;
}
```
