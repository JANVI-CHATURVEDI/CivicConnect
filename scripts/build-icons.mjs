/**
 * Build the static Keyline icon sprite.
 *
 * Source of truth: @keyline-icons/react (stroke set, 24x24 grid).
 * Output: static/icons/keyline.svg, an SVG sprite with one <symbol> per icon.
 *
 * Templates use:
 *   <svg class="icon" aria-hidden="true"><use href="{% static 'icons/keyline.svg' %}#map-pin"></use></svg>
 *
 * Run after changing the icon list: npm run icons
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import * as keyline from "@keyline-icons/react";
import { writeFileSync, mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const output = resolve(here, "../static/icons/keyline.svg");

const ICONS = [
  // interface
  "Menu", "X", "Bell", "ChevronDown", "ChevronRight", "ChevronLeft",
  "ArrowRight", "ArrowLeft", "ArrowUpRight", "MoreHorizontal", "Plus", "Minus",
  "Check", "Clock", "Calendar", "Search", "Filter", "ListFilter",
  "SlidersHorizontal", "GripVertical", "LoaderCircle", "RefreshCw",
  // places and actions
  "MapPin", "Camera", "Image", "Upload", "Download", "Eye", "PenLine",
  "User", "Users", "LogOut", "LayoutDashboard", "ChartBar", "Settings",
  "Phone", "Mail", "Lock", "Info", "SquareArrowOutUpRight", "Link", "Share2",
  "Printer", "Copy", "Send", "Flag", "Folder", "Database", "Server", "Cpu",
  // status and structure
  "CircleCheck", "CircleAlert", "TriangleAlert", "ShieldCheck", "Sparkles",
  "FileText", "Star", "ThumbsUp", "Sun", "Moon", "Wrench", "Hammer",
  "Construction", "Signpost", "Landmark", "Megaphone", "Play", "Pause",
  "Ban", "Circle", "Dot", "Buildings", "House", "Inbox", "ClipboardList",
  "Activity", "Recycle", "Droplets", "Lightbulb", "TreeDeciduous", "CircleDot",
  "TrafficLight", "CirclePlus", "Building", "Map",
];

const kebab = (name) => name.replace(/([a-z0-9])([A-Z])/g, "$1-$2").toLowerCase();

const symbols = [];
const missing = [];

for (const name of ICONS) {
  const Component = keyline[name];
  if (typeof Component !== "function") {
    missing.push(name);
    continue;
  }
  const markup = renderToStaticMarkup(createElement(Component, { size: 24 }));
  const inner = markup.replace(/^<svg[^>]*>/, "").replace(/<\/svg>$/, "");
  const id = kebab(name);
  // Presentation attributes live on the symbol so <use> inherits them; weight is
  // left to CSS (stroke-width) so one icon set can serve 16px and 24px uses.
  symbols.push(
    `<symbol id="${id}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round">${inner}</symbol>`
  );
}

if (missing.length) {
  console.error(`Unknown Keyline exports: ${missing.join(", ")}`);
  process.exitCode = 1;
}

const sprite = `<svg xmlns="http://www.w3.org/2000/svg" width="0" height="0" aria-hidden="true" focusable="false">
<defs>
${symbols.join("\n")}
</defs>
</svg>
`;

mkdirSync(dirname(output), { recursive: true });
writeFileSync(output, sprite, "utf8");
console.log(`Wrote ${symbols.length} icons to ${output}`);
