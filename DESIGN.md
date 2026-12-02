---
name: Simple Dash
description: A guarded internal query and dashboard tool with a calm, native-feeling surface.
colors:
  accent-blue: "#0057d9"
  accent-blue-deep: "#0049b8"
  accent-wash: "#e8f0fd"
  on-accent: "#ffffff"
  ground: "#f5f5f7"
  panel: "#ffffff"
  sunken: "#f2f2f5"
  ink: "#1d1d1f"
  muted: "#6e6e73"
  faint: "#737378"
  hairline: "#e8e8ed"
  hairline-strong: "#d2d2d7"
  sidebar-frost: "rgba(242,242,245,.78)"
  nav-text: "#3a3a3c"
  nav-active-wash: "rgba(0,87,217,.12)"
  nav-active-text: "#0049b8"
  night-nav-text: "#c7c7cc"
  night-nav-active-text: "#9cc4ff"
  good-green: "#1b7f45"
  good-wash: "#e5f6ea"
  warn-amber: "#a65400"
  warn-wash: "#fdf1dc"
  bad-red: "#c4001a"
  bad-wash: "#fde8ea"
  ai-violet: "#8944ab"
  refresh-wash: "#e3edfd"
  badge-red: "#d70015"
  avatar-graphite: "#6e6e73"
  avatar-graphite-deep: "#48484a"
  toast-glass: "rgba(29,29,31,.88)"
  toast-ok: "#30d158"
  toast-bad: "#ff453a"
  night-ground: "#111113"
  night-panel: "#1c1c1e"
  night-accent: "#1f6feb"
typography:
  large-title:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Display, Inter, Segoe UI, Roboto, Helvetica Neue, sans-serif"
    fontSize: "34px"
    fontWeight: 700
    lineHeight: 1.08
    letterSpacing: "-0.022em"
  display-number:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Display, Inter, Segoe UI, Roboto, Helvetica Neue, sans-serif"
    fontSize: "64px"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "-0.035em"
    fontFeature: "tnum"
  headline:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Display, Inter, Segoe UI, Roboto, Helvetica Neue, sans-serif"
    fontSize: "28px"
    fontWeight: 700
    lineHeight: 1.12
    letterSpacing: "-0.022em"
  section-title:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Display, Inter, Segoe UI, Roboto, Helvetica Neue, sans-serif"
    fontSize: "20px"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.02em"
  title:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Display, Inter, Segoe UI, Roboto, Helvetica Neue, sans-serif"
    fontSize: "17px"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "-0.015em"
  body:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Inter, Segoe UI, Roboto, Helvetica Neue, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.47
    letterSpacing: "-0.005em"
  table:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Inter, Segoe UI, Roboto, Helvetica Neue, sans-serif"
    fontSize: "13.5px"
    fontWeight: 400
    fontFeature: "tnum"
  label:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Inter, Segoe UI, Roboto, Helvetica Neue, sans-serif"
    fontSize: "13px"
    fontWeight: 500
  caption:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Inter, Segoe UI, Roboto, Helvetica Neue, sans-serif"
    fontSize: "12.5px"
    fontWeight: 600
  pill:
    fontFamily: "-apple-system, BlinkMacSystemFont, SF Pro Text, Inter, Segoe UI, Roboto, Helvetica Neue, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    lineHeight: "18px"
  mono:
    fontFamily: "ui-monospace, SF Mono, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.6
rounded:
  xs: "6px"
  sm: "8px"
  control: "9px"
  md: "10px"
  lg: "12px"
  panel: "14px"
  sheet: "20px"
  pill: "999px"
spacing:
  xxs: "4px"
  xs: "8px"
  sm: "12px"
  md: "16px"
  lg: "20px"
  grid: "24px"
  head: "28px"
  page: "40px"
components:
  button-primary:
    backgroundColor: "{colors.accent-blue}"
    textColor: "{colors.on-accent}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    padding: "0 16px"
    height: "36px"
  button-primary-hover:
    backgroundColor: "{colors.accent-blue-deep}"
  button-secondary:
    backgroundColor: "{colors.sunken}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 16px"
    height: "36px"
  button-danger:
    backgroundColor: "transparent"
    textColor: "{colors.bad-red}"
    rounded: "{rounded.control}"
    padding: "0 16px"
    height: "36px"
  button-danger-hover:
    backgroundColor: "{colors.bad-wash}"
  new-query-pill:
    backgroundColor: "{colors.accent-blue}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.pill}"
    height: "36px"
  input:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "36px"
  search-pill:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.ink}"
    rounded: "{rounded.pill}"
    padding: "0 12px 0 16px"
    height: "36px"
    width: "260px"
  segment:
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "0 14px"
    height: "28px"
  segment-active:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.ink}"
  nav-item:
    textColor: "{colors.nav-text}"
    rounded: "{rounded.control}"
    padding: "0 10px"
    height: "34px"
  nav-item-active:
    backgroundColor: "{colors.nav-active-wash}"
    textColor: "{colors.nav-active-text}"
  panel:
    backgroundColor: "{colors.panel}"
    rounded: "{rounded.panel}"
    padding: "20px 22px"
  status-pill-good:
    backgroundColor: "{colors.good-wash}"
    textColor: "{colors.good-green}"
    typography: "{typography.pill}"
    rounded: "{rounded.pill}"
    padding: "2px 10px"
  status-pill-warn:
    backgroundColor: "{colors.warn-wash}"
    textColor: "{colors.warn-amber}"
    rounded: "{rounded.pill}"
    padding: "2px 10px"
  status-pill-bad:
    backgroundColor: "{colors.bad-wash}"
    textColor: "{colors.bad-red}"
    rounded: "{rounded.pill}"
    padding: "2px 10px"
  status-pill-draft:
    backgroundColor: "{colors.sunken}"
    textColor: "{colors.muted}"
    rounded: "{rounded.pill}"
    padding: "2px 10px"
  badge:
    backgroundColor: "{colors.badge-red}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.pill}"
    padding: "0 6px"
    height: "20px"
  toast:
    backgroundColor: "{colors.toast-glass}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.pill}"
    padding: "12px 20px 12px 40px"
---

# Design System: Simple Dash

## Overview

**Creative North Star: "The Quiet Native Tool"**

Simple Dash should feel like a well-made app that belongs on the machine, not a web admin template and not a costume of macOS controls. Grouping comes from space and soft surfaces rather than rules and boxes. A pale grey ground carries white panels with a whisper of shadow. A frosted, translucent sidebar holds the navigation. One deep blue accent marks the action in each zone. Numbers stay tabular and right-aligned, and the large title tells the visitor where they are.

The density serves two speeds. Managers get calm, obvious paths: a big bold title, headline numbers, then charts, then rows. Analysts get dense, keyboard-fast tools in the same system: compact tables with sticky headers, a mono editor, and segmented filters. State is shown with pills on pale tints, never with loud fills. Motion is small and springy: things rise in, popovers scale in, refreshed panels flush faintly blue, buttons press. All of it switches off under reduced motion.

Dark mode is a true near-black version of the same world, not an inversion. It follows the OS by default, and the user can pin Light or Dark.

**Key Characteristics:**
- Pale grey ground (#f5f5f7) with white 14px panels and a whisper shadow.
- A frosted, translucent sidebar (blur 24px, saturate 180%) with blue icons and a tinted active pill.
- One deep blue accent; system-style state colours on pale tints.
- The system font stack: SF Pro on Apple devices, Inter elsewhere. Titles are bold and set tight.
- Spring easing (cubic-bezier(.32,.72,0,1)) on every purposeful movement.

## Colors

The palette is neutral greys plus one deep blue, with system-style state hues kept on pale washes.

### Primary
- **Deep System Blue** (accent-blue): primary buttons, the "New query" pill, focus rings, sidebar icons, links, active pager page, chart series and the brand mark tile. In dark mode it becomes **Night Blue** (night-accent) for fills, and links and the chart series move to #78b0ff.
- **Pressed Blue** (accent-blue-deep): the hover state of every blue fill, and the active nav text.
- **Blue Wash** (accent-wash): the info tint behind informational states.

### Neutral
- **Cloud Ground** (ground): the page ground. In dark mode it is Night Ground (night-ground).
- **Panel White** (panel): panels, inputs, the search pill, the active segment and sticky table headers. In dark mode it is Night Panel (night-panel).
- **Sunken Grey** (sunken): secondary buttons, row hover, code chips, draft pills and expanded SQL.
- **Ink** (ink): body text and titles. **Muted** (muted): meta lines, labels, column headers and axis ticks. **Faint** (faint): placeholders, NULL cells and widget timestamps.
- **Hairline** (hairline): row dividers and the panel border (at 60% strength). **Hairline Strong** (hairline-strong): input strokes, header underlines, axis base lines and scrollbar thumbs.
- **Sidebar Frost** (sidebar-frost): the translucent sidebar fill, always paired with backdrop blur. It sits on nav-line hairlines (rgba(0,0,0,.08)).

### Semantic
- **Good Green / Good Wash**: approved, free and Fast states, and success flashes.
- **Warn Amber / Warn Wash**: pending, needs-approval and Slow states, and the too-large notice.
- **Bad Red / Bad Wash**: rejected, Will choke and errors, and the quiet danger button.
- **AI Violet** (ai-violet): the AI review panel only, as a 35% border and a 6% tint.
- **Refresh Wash** (refresh-wash): the faint blue a panel flushes to when its data refreshes (the `--tick` token).
- **Badge Red** (badge-red): the pending-approvals count badge in the sidebar. It is a fixed value that does not change in dark mode.
- **Avatar Graphite** (avatar-graphite to avatar-graphite-deep): the user avatar is a top-to-bottom graphite gradient with a white initial.
- **Toast Glass / Toast OK / Toast Bad**: the toast is a near-black translucent pill with a green or red status dot.

### Chart palette
Pie slices use system-style hues, blue first: #0057d9, #ff9500, #28a745, #af52de, #ff2d55, #5ac8fa, #a2845e, #8e8e93. Dark mode uses a lighter set (see the sidecar). Bars and lines use the single series colour (accent-blue, #78b0ff in dark mode).

### Named Rules
**The One Blue Rule.** Blue is the only accent. Each zone has one blue primary action; everything else is a grey fill or a link.

**The Pale Tint Rule.** State colour appears as text on its own pale wash (a pill, a notice, a health box), never as a saturated fill. The sidebar badge is the single exception, because it counts work waiting for the user.

## Typography

**Display Font:** the system display stack: -apple-system, SF Pro Display, then Inter (loaded from Google Fonts at 400 to 700), Segoe UI, Roboto.
**Body Font:** the same stack with SF Pro Text.
**Label/Mono Font:** ui-monospace, SF Mono, Menlo, Consolas, for SQL, code and the editor.

**Character:** One family at several weights does all the work. Titles are bold with tight negative tracking. Body text is 14px with a hair of negative tracking. The user chose this stack; the fallback to Inter keeps the look consistent off Apple devices.

### Hierarchy
- **Display number** (700, 64px, 1.0, -0.035em, tabular): the single-number widget. It is the largest thing on a board.
- **Large title** (700, 34px, 1.08, -0.022em): the page title, with a status pill inline and a muted meta line 8px below.
- **Headline** (700, 28px, 1.12): the query editor title and the login heading. H2 is 24px/1.15.
- **Section title** (700, 20px, 1.2, -0.02em): headings between groups of panels, with 36px above.
- **Title** (600, 17px, 1.3, -0.015em): panel headings, empty-state headlines and the sidebar brand (700, 17px). Dashboard names in lists are 600 at 16px.
- **Body** (400, 14px, 1.47): running text and meta lines.
- **Table** (13.5px, tabular figures): result and list tables. Column headers are 600 at 12.5px in muted.
- **Label** (500, 13px, muted): form labels, segment labels and menu items.
- **Pill** (600, 12px/18px): status pills and the badge (12px/20px).

### Named Rules
**The Tabular Figures Rule.** Every table, number widget, badge and timestamp uses tabular figures, and numeric columns are right-aligned.

**The Sentence Case Rule.** Labels, section names and headers are set in sentence case at normal tracking. Nothing is uppercase except the avatar initial.

## Layout

The shell is a two-column grid: a 248px sticky sidebar and a work area whose content is capped at 1440px and centred, with 36px top, 40px side and 64px bottom padding. The page head is a flex row: the title and meta on the left, actions pushed right, 28px below it and no rule. Panels sit on a 24px gap grid (auto-fill, 420px minimum). Dashboards use a six-column board with widgets spanning 2, 3, 4 or 6 columns. The editor uses a 280px sticky schema sidebar beside the editor column, with a 20px gap.

Spacing steps are 4, 8, 12, 16, 20, 24, 28 and 40px. Panels pad 20px by 22px. Tables pad cells 10px by 12px; list tables drop the outer cell padding so the text lines up with the panel heading.

Responsive behaviour: at 900px and below the sidebar collapses into a wrapping top bar. The brand text, section label and user name hide, the nav becomes a row of pills without icons, and main padding drops to 24px by 16px. Board widgets reflow to 3 or 6 columns at 1100px and to full width at 700px. The panel grid goes to one column at 480px, and the editor layout stacks at 800px.

## Elevation & Depth

The system is mostly tonal, with soft, diffuse shadows. Panels lift off the grey ground with a whisper shadow. Floating things (popovers, toasts, the login sheet, a hovered widget) use one deep, soft shadow. Translucency with backdrop blur marks the chrome that floats over content: the sidebar, the download menu, the toast and the login sheet.

### Shadow Vocabulary
- **Whisper** (`box-shadow: 0 1px 2px rgba(0,0,0,.04), 0 1px 8px rgba(0,0,0,.04)`): every panel at rest and the neutral flash. In dark mode it is `0 1px 2px rgba(0,0,0,.4)`.
- **Float** (`box-shadow: 0 18px 48px rgba(0,0,0,.14), 0 2px 8px rgba(0,0,0,.06)`): the download popover, toast, login sheet and a hovered dashboard widget. In dark mode it is `0 18px 48px rgba(0,0,0,.6)`.
- **Segment lift** (`box-shadow: 0 1px 3px rgba(0,0,0,.12), 0 0 0 .5px rgba(0,0,0,.04)`): the active segment in a segmented control.
- **Focus halo** (`box-shadow: 0 0 0 4px` accent at 18%): focused inputs. Keyboard focus elsewhere is a 3px outline at 45% accent.

### Named Rules
**The Frost Is Chrome Rule.** Backdrop blur (saturate 180%, blur 20 to 24px) is for chrome that floats over content: the sidebar, popovers, the toast and the login sheet. Content panels stay opaque.

## Shapes

Corners are soft and continuous. The scale runs from small inline targets to the pill: 6px for inline tool links and schema rows, 8px for segments, pager buttons and sidebar foot buttons, 9px for buttons, inputs and nav items, 10px for the segmented trough, the editor and the health and AI boxes, 12px for popovers, flashes and notices, 14px for panels, 20px for the login sheet, and a full pill for status pills, the badge, the toast, the "New query" button and the search field. The brand mark is a 28px blue tile with a 7.5px radius holding three white rising bars.

Borders are hairlines and appear only where they carry structure: table rows, input strokes, the sidebar edge, and a 60%-strength panel border. Dashed hairlines mark secondary sub-sections inside a box (the health gate, AI suggestions, confirmations) and drag and drop states.

Icons come from one inline SVG sprite on a 24px grid: stroke-only, 1.75 stroke, round caps and joins, drawn at 16px (18px in the sidebar).

## Components

### Buttons
Calm, solid and tactile. Every button presses to scale 0.97 on a spring.
- **Shape:** gently rounded (9px), 36px tall, 16px side padding, weight 600.
- **Primary:** Deep System Blue fill with white text, deepening to Pressed Blue on hover. Use one per zone.
- **Secondary:** a Sunken Grey fill with ink text (link-blue text on `button.secondary`). On hover it darkens to ink mixed at 9% into the panel colour.
- **Danger:** quiet: transparent with Bad Red text, taking the Bad Wash on hover. The board's danger variant adds a red border on hover.
- **Disabled:** 45% opacity and a not-allowed cursor.
- **New query pill:** the sidebar's primary action, a full-width pill in blue with a plus icon and a 1px soft shadow.

### Segmented controls and pill search
- **Segmented control:** a grey trough (ink at 7%, 10px radius, 2px inset) holding 28px segments (8px radius, 13px, weight 500). The active segment is a panel-white pill with the segment-lift shadow and weight 600. Hover shows panel white at 50%. Background and shadow change on the spring over 0.25s.
- **Pill search:** a 260px full-pill input on panel white with 16px left padding, beside a pill-shaped grey Search button.

### Pills and badge
- **Status pill:** a full pill, 2px by 10px, 600 at 12px/18px, with a 6px dot in the current colour before the text. Variants: approved and free (good), pending and needs approval (warn), rejected (bad), and draft (sunken with muted text). Health level pills use the same tints without the dot.
- **Badge:** the pending-approvals count. A 20px Badge Red pill, at least 20px wide, with white tabular figures, pushed to the right of its nav item.

### Panels
- **Corner style:** 14px.
- **Background:** Panel White with a hairline border at 60% and the whisper shadow.
- **Padding:** 20px by 22px. Headings are the Title style with tools on the right.
- **Dashboard widget:** a panel at least 200px tall. On hover it takes the float shadow over 0.3s. The tools row (timestamp, refresh, download, open) is muted at 12.5px, and each tool takes a sunken fill on hover. A pending widget is dashed on sunken grey.

### Tables
Light hairlines and tabular figures. Headers are sticky on panel white, muted at 12.5px/600, over a Hairline Strong underline. Rows are divided by Hairline, the last row has no divider, and hover fills the row with sunken grey. Sortable headers show a small blue arrow. NULL is italic faint text. The pager is a row of borderless 28px buttons; the current page is a blue fill.

### Inputs / Fields
- **Style:** 36px tall with a Hairline Strong stroke, a 9px radius and a panel-white fill. Textareas use mono at 13px. Labels sit above in muted at 13px/500.
- **Focus:** the border turns blue with a 4px blue halo at 18%.
- **Editor:** a CodeMirror box with a 10px radius and a sunken gutter, using the same blue border and halo on focus. Syntax colours are themed tokens (keyword magenta, string red, number indigo).

### Navigation
The frosted sidebar has the brand at the top, the "New query" pill, a muted sentence-case "Workspace" group label, then 34px nav items with 18px blue icons. Hover gives a faint ink wash. The active item is a blue-tinted pill with Pressed Blue text at weight 600. The footer, above a hairline, holds the avatar (30px graphite gradient circle), the user name, and two small grey theme and log-out buttons. On mobile it becomes a top bar (see Layout).

### Popover, toast and notices
- **Download popover:** a frosted panel (panel colour at 88% with blur) with a 12px radius and the float shadow, anchored top right. It scales in from 0.94 over 0.28s on the spring. Menu items take a blue fill with white text on hover.
- **Toast:** a translucent near-black pill centred 28px above the bottom edge, with white 13.5px/500 text and a 10px green (or red) status dot. It rises and scales in from 0.96 over 0.45s.
- **Flash and notices:** 12px-radius boxes on the matching pale wash. The neutral flash is panel white with the whisper shadow and rises in.

### Charts
Charts use Chart.js and follow the theme: ticks in muted, grid lines in hairline, axis base lines in Hairline Strong, and no vertical grid. Category bar charts with 40 bars or fewer, and non-numeric labels, render horizontally, 30px per bar, so every label can be read. Long labels are clipped in the middle so both ends stay visible, and the value axis sits on top. Bars are rounded (6px) and at most 40px thick, and take Pressed Blue on hover. Each axis uses one number format: plain below 10k, otherwise k or M for every tick. Lines are 2px with panel-filled points. Pies use the system palette with 2px panel-coloured borders and a right-hand point-style legend. Tooltips are near-black (rgba(29,29,31,.92)) with a 10px radius. Charts animate in over 600ms with an ease-out-quart curve.

### Motion
One spring curve, cubic-bezier(.32,.72,0,1), drives all movement.
- **Rise:** page sections fade up 10px from scale 0.995 over 0.6s, staggered 50ms apart; `.stagger` children are 60ms apart.
- **Popover:** scales in from 0.94 over 0.28s.
- **Refresh wash:** a refreshed panel flushes to Refresh Wash and settles back to the panel colour over 1.4s.
- **Press:** buttons scale to 0.97.
- **Toast:** a 16px rise from scale 0.96 over 0.45s.
- **Reduced motion:** every animation and transition collapses to 0.01ms, and the spinner stops.

## Do's and Don'ts

### Do:
- **Do** group with space and soft surfaces: 24px between panels, 28px under the page head, and no rule under the title.
- **Do** keep one blue primary action per zone; use grey fills for secondary actions and quiet red text for danger.
- **Do** show state as a pill or box on its pale wash, with the dot for workflow status.
- **Do** use tabular figures everywhere numbers appear, and right-align numeric columns.
- **Do** run all motion on cubic-bezier(.32,.72,0,1) and gate it behind prefers-reduced-motion.
- **Do** draw icons from the inline stroke sprite (24px grid, 1.75 stroke, round joins).
- **Do** define every colour for light, dark and pinned themes through the custom properties.

### Don't:
- **Don't** add a second accent hue to the interface chrome; violet is reserved for the AI review and the extra hues for charts.
- **Don't** fill large areas with saturated state colour; the badge is the only solid red.
- **Don't** put backdrop blur on content panels; frost is for chrome that floats.
- **Don't** imitate macOS window controls or traffic lights; the shell is native in feel, not in costume.
- **Don't** use uppercase tracked labels or eyebrow lines above titles.
- **Don't** use text glyphs as icons; new icons go into the SVG sprite.
