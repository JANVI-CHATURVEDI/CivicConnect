# CivicConnect UI Direction

A study of [landing.love](https://www.landing.love/) and the sites it showcases, turned into
rules for CivicConnect. Use this when you change any screen.

## References studied

landing.love is a curated gallery of animated landing pages. Each entry has full-page video,
screenshots, section tags and a short editor note. Categories: Minimal (1,430), Portfolio,
Studio, Agency, SaaS (100), AI, 3D, Dark Mode, Editorial.

Sites read in detail:

| Site | What it does well | CivicConnect can borrow |
| --- | --- | --- |
| monolayer | Pure typography. Light grey page, huge tight lowercase type, thin rules, giant step numerals. No images. | Let type carry the story. One type family and rules can replace boxes. |
| Feather | Product shown as real UI on the landing page. Soft cards, calm canvas. | Show the report form, map and status timeline as real product pictures. |
| Slate | Pale page, one deep-green colour, rounded pill nav, rounded cards, clear 3-step flow. | One accent on a quiet surface. Pill nav. Show a workflow instead of describing it. |
| Osborne Systems | Black hero, huge light grotesk, one mint accent, mono labels, pill menu. | Mono uppercase labels for data and status. Restraint with a single signal colour. |
| Saturn | Report-led hero, trust line, three clear solution blocks. Regulated topic made modern. | Trust comes from visible data, not decoration. |
| The Fold | Broadsheet layout, huge serif headline, cream panel on charcoal, stat strip. | Editorial serif display for the civic record. A public-record feel. |
| Clay | Scroll story in one saturated blue, chapter tags, captions, chart cards. | A page can be a story with chapters. Keep captions short. |
| The others (jjangik, neundex, sonywalkman) | Strong single idea, tactile detail, one memorable moment. | One wow moment per page. Not five. |
| Clipo (hello.clipo.one) | See the study below. | Oversized type, numbered product scenes, plain concrete copy. |

## Study: Clipo (hello.clipo.one)

A Mac moodboard app landing page, built in Framer. Read on 29 Dec 2026.

**Look.** White and pale grey (`#F7F7F5`), near-black `#131313` type, electric blue
`#2336f1`. Magenta `#ec3acc` and yellow `#fad84c` are used as small, loud accents:
a yellow round menu button, a pink download pill, ribbon rollers in blue, pink, orange and green.
The live site (checked in the browser on 29 Dec 2026) uses one type family, **Ronzino**, not Inter as
in the older landing.love capture. At a 1440px viewport the hero words are 72px, weight 700,
uppercase, line-height 0.88, tracking -0.04em. The page is about 25,000px tall.

**Hero.** `FROM LINKS DIRECTLY TO YOUR CANVAS` in huge black uppercase, three lines, stepped
indent on line three. Right side: a short bold line, three lines of copy, then two pill buttons
(blue filled, white outline). A 3D scene of paper ribbons with printed UI tiles runs through
rollers and changes as you scroll. A small circular progress dial named `Hello` sits at the bottom.

**Story sections.**
- The problem: `Your ideas are scattered across a dozen platforms` in plain words, next to the 3D scene.
- Each feature gets a real product picture in a numbered row (`1`, `2`, `3`), with a plain caption
  under it: `Bring your library`, `Straight into Figma`, `Collect for later`. Arrows sit under the row.
- A giant list of view names (Board, Grid, Map, Lens as oversized type) works as a switcher.
- Product shots show the app itself: screens, tiles, folders, tags. No abstract art.
- A small blue mascot and a pink arrow cursor add warmth.
- The bottom nav lists every link twice with spaced letters, as a marquee.

**Copy.** Short, plain, active sentences. Benefit first, then the concrete fact.
Examples: `What took four apps now takes one.` `Pay once, keep it lifetime.`
`A thousand pictures at once.` Each feature has a small bold title and one or two lines of proof.

**Views section (seen live).** A giant two-line heading, `ONE BOARD / FOUR WAYS TO LOOK`. Below it a
rounded panel split in two: on the left a list of view names in big type (`BOARD`, `GRID`, `MAP`,
`LENS`). The open row shows a grey `01` in the corner and a short paragraph; the other rows are
closed. On the right, a real app screenshot sits inside the same panel. Thin rules divide rows.
The header keeps a pink pill `Download for Mac` and a yellow round menu button at all times.

**Motion.** Lenis smooth scroll, scroll-driven 3D ribbons, numbered carousels that slide sideways,
a section dial that names where you are, a small cursor hint pill (`Drag & drop`). The dial is a
small black tag at the bottom centre of the viewport (`Views`, `Collect`), with short tick marks
under it showing how far through the page you are.

**What CivicConnect can take from it.**
- A giant uppercase (or very large) hero headline with a stepped second line. Keep Fraunces or use
  Inter 800 for a few words. One idea, three or four words per line.
- One big-type list section where only the open row shows its paragraph and picture, with a grey
  row number. For CivicConnect: `REPORT`, `TRACK`, `CONFIRM` next to one real screen.
- Numbered product scenes: `01 Report`, `02 Track`, `03 Confirm`. Put a real CivicConnect
  screen in each, with a plain caption under it.
- Plain, concrete copy with a number or a fact: `From report to repair, on the record.`
  `A public record of every fix.` Avoid vague words like `seamless` or `empower`.
- Small loud accents: one yellow round button, one magenta or blue pill. Use sparingly on the calm base.
- A small progress dial or label at the bottom of the home page that names the current section.

**What not to take.** The full rainbow palette, 3D paper ribbons, constant floating widgets and
the doubled marquee nav. That is Clipo's voice, not CivicConnect's.

## What "landing.love quality" means here

1. **One clear idea per screen.** The hero says one thing, in large type.
2. **Type does the heavy lifting.** Huge display line, small calm body. Few sizes, strong contrast.
3. **Restraint.** Mostly neutral surface, one accent colour. No gradient soup.
4. **Whitespace, not boxes.** Space and rules separate sections. Do not put a card in a card.
5. **Show the product.** Real report rows, maps and status changes beat stock art.
6. **Tactile detail.** One crafted touch: a mono label, a stat strip, a ticked rule, a serif italic word.
7. **Motion with purpose.** Reveal, lift, settle. Fast, soft ease. Always respect reduced motion.
8. **A point of view.** CivicConnect is the public record of a city's repairs. It should feel like a
   record: calm, factual, editorial, trustworthy. Not a generic SaaS dashboard.

## CivicConnect rules

### Type
- Display: **Fraunces** for h1 and section headlines. Big, tight, editorial. Italic for one emphasis word.
- Interface: **Inter** at 400–600. Body 16–18px, line-height 1.45–1.6. Do not use 12–13px for body text.
- Labels and data: **IBM Plex Mono**, uppercase, small, wide tracking. Use for overlines, dates, status, IDs.
- Keep the sizes in `static/tokens.css`. Do not add new tracking values like `-.065em` in one-off CSS.

### Colour
- Paper `#f4f7fc`, ink `#0a1f3c`, accent `#1769ff`. Use the tokens only.
- One accent per screen. Semantic colours (amber, danger, success) stay for status only.
- Calm surfaces. No full-page blue gradients behind content. Use a flat paper tone.

### Layout
- Max width `--content` (1240px). Generous section gap (80–120px on desktop).
- Asymmetric hero: large type on the left, one real product object on the right.
- Sections separated by whitespace and thin 1px rules, not by wrapping every block in a card.
- One idea, one column of text. Keep body copy near 60–70 characters per line.

### Components
- Buttons: pill shape, one primary filled, one outline. Use `--radius-xl`.
- Cards: radius 18–24px, `--shadow-sm` only. Hover lift 2px.
- Live data: show a real record with date, place and status. Never a fake stat.
- Nav: quiet, pill menu on mobile. The current header is acceptable; keep it light.
- Stats: large number, small mono label, one thin rule. See the stat strip in Saturn and The Fold.

### Motion
- Ease: `var(--ease-out)`. Duration 300–700ms for section reveals, 150–220ms for hover.
- Hero text and product object arrive in a short stagger. Cards lift on hover.
- Respect `prefers-reduced-motion`. No scroll hijack, no custom cursor.

### Do not
- Do not add new decorative illustrations or 3D city art when a photo or real UI will do.
- Do not stack gradients, glass blur and heavy shadows on one element.
- Do not shrink text to fit. Cut copy instead.
- Do not use more than two font families on one screen.
- Do not copy a reference site's colours or content. Copy the decision, not the skin.

## Check before you ship a screen
- [ ] Can I say the screen's one idea in a short sentence?
- [ ] Is the h1 the largest, boldest thing on the page?
- [ ] Is there exactly one accent colour doing the pointing?
- [ ] Did I remove at least one box, gradient or icon?
- [ ] Is body text at least 16px with comfortable line-height?
- [ ] Does it look like a public record, not a generic SaaS template?
- [ ] Does it still work with motion off and on a 360px screen?
