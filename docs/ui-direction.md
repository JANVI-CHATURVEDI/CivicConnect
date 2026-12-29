# CivicConnect interface direction

CivicConnect is a public record of civic reports and repairs. Its visual language should feel clear, accountable, and local. The city image remains the homepage's defining visual. Live reports, real counts, and status history provide the proof.

## Reference study

| Reference | Observed pattern | CivicConnect application |
| --- | --- | --- |
| [Mobbin](https://mobbin.com/explore/web) | Shipped product screens use stable navigation, compact controls, and distinct hierarchy for dense work surfaces. | Keep reporting and operations screens calm and scannable. |
| [OH, LOOK!](https://www.behance.net/gallery/258528333/OH-LOOK-AI-Reference-Moodboard-Platform-UIUX) | Strong grid, oversized type, small data labels, and semantic accents in a mostly neutral interface. | Use measured typography and reserve color for action and status. |
| [Solyn](https://www.behance.net/gallery/256422897/Solyn-Visual-reference-platform-for-designers) | Soft atmospheric backdrop around a clear white product surface; concise headline and focused primary action. | Let the hero image create atmosphere while forms and records stay legible. |
| [Behance UI reference gallery](https://www.behance.net/search/projects?search=ui%20reference), including [Olium](https://www.behance.net/gallery/260041343/Olium-Visual-Reference-Platform-UXUI-Design) | Editorial compositions use image, type, and whitespace to create identity without decorating every control. | Use one memorable visual idea per public section. |
| [Awwwards UI design gallery](https://www.awwwards.com/websites/ui-design/), including [Fitosauna](https://www.awwwards.com/sites/fitosauna) and [5000.WORLD](https://www.awwwards.com/sites/5000-world) | Limited palettes, large type, deliberate image placement, and motion tied to the story. | Keep the city illustration, use restrained motion, and maintain usable data layouts. |
| [Keyline Icons](https://keylineicons.com/) | Related icons share a 24 × 24 grid, consistent stroke and corner treatment. | Use one icon family and optical size per component role. |

Supporting guidance: [Carbon's spacing system](https://www.carbondesignsystem.com/building-blocks/foundations/spacing/overview) links distance to information hierarchy; the [GOV.UK focus guidance](https://design-system.service.gov.uk/get-started/focus-states/) keeps keyboard focus visible; [MDN's reduced-motion guidance](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/At-rules/%40media/prefers-reduced-motion) informs the site's motion fallback.

## System

- **Canvas:** white and pale blue. Dark navy ink carries headings and body text. Blue marks primary action and navigation; amber, red, and green belong to semantic states.
- **Typography:** Inter for interface and headings, IBM Plex Mono for small overlines and data labels, Fraunces only for the homepage's italic emphasis. Large headings use a tight line height; body copy keeps a comfortable reading width.
- **Width and spacing:** one `--content` width of 1240px for header, content, and footer. Desktop home sections use 88–136px of separation. Functional screens use tighter spacing within records and broader spacing between groups.
- **Surfaces:** the city hero and its metric ribbon establish the first impression. Process cards, category rows, and interior page headers use thin rules and little or no shadow. The dark impact band anchors the otherwise white home page.
- **Controls:** clear primary and secondary actions, 44px minimum button height, visible focus, hover that preserves contrast, and active feedback without large movement.
- **Motion:** short hover lifts and restrained entrance animation; reduce or remove them when the user requests reduced motion.
- **Responsive behavior:** navigation becomes a compact menu, grids collapse without horizontal overflow, and the city hero remains legible on narrow screens.

## Site-wide revamp

The city hero and existing copy remain the visual and editorial anchor. The public pages use a white canvas, navy type, blue rules, and restrained imagery. The staff workspace uses a navy masthead and navigation rail so operational controls are immediately distinct from public content. Metrics form a continuous ledger; report tables and forms use flat boundaries and clear focus states.

This direction follows the large type and contrasting editorial pacing in [OH, LOOK!](https://www.behance.net/gallery/258528333/OH-LOOK-AI-Reference-Moodboard-Platform-UIUX), the documented 12-column grid and 24px gutters in [Solyn](https://www.behance.net/gallery/256422897/Solyn-Visual-reference-platform-for-designers), and the real screen and flow emphasis in [Mobbin](https://mobbin.com/explore). [Awwwards' UI collection](https://www.awwwards.com/websites/ui-design/) informed the balance between expressive public presentation and usable controls. The existing Keyline icon sprite follows [Keyline's](https://keylineicons.com/) consistent 24px drawing grid and stroke family.

The shared rules live in `static/css/civic-elevation.css`, after the existing page styles. Page-specific layout remains with its page stylesheet. Keep text and data bindings intact when adjusting presentation.
