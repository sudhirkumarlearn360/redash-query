---
version: 1
slug: "dash-templates-dash-base-html"
primary_target: "dash/templates/dash/base.html"
related_targets: ["dash/templates"]
---

# Surface brief: Simple Dash application shell (all pages)

Scope: every authenticated page plus login: dashboards list, dashboard board, query editor, saved queries, history, downloads, approvals.
Visitor mode: Operate.
Audience and job: ops managers and leadership read dashboards and download data; analysts write SQL and build dashboards; approvers clear heavy queries.
Constraints: no change to functionality, URLs, permissions, ids/classes used by JS, or tested behaviour. Server-rendered Django templates, no build step. Neutral product palette (not company brand). Left sidebar navigation (user decision). Small purposeful motion.

## Direction contract

USER-PINNED REDIRECTION (2026-12-02): the user asked for an Apple-like calm on top of the enterprise shell. This replaces the earlier Markets Data Page world. Defaults the user accepted:
- a frosted light sidebar;
- the system font (SF Pro on Apple devices, Inter elsewhere);
- one deep blue accent;
- all-sans large titles.

THESIS: A calm, native-feeling work tool. Grouping comes from space and soft surfaces instead of rules and boxes; numbers stay tabular and right-aligned. This refuses both a costume of macOS controls and the generic flat admin template.

OWN-WORLD:
- Ground and sidebar: a #f5f5f7 ground; a frosted translucent sidebar (backdrop blur) with accent-blue icons and a tinted active pill.
- Surfaces: white 14px-radius panels with a whisper shadow.
- Colour: one deep blue accent (#0057d9, #1f6feb in dark mode). System-style state colours on pale tints. A system-hue chart palette, blue first.
- Controls: segmented controls in a grey trough; pill search; secondary buttons as grey fills.
- Dark mode: true near-black (#111113, #1c1c1e).

STORY: The visitor knows where they are from the sidebar and the large title. They read the headline numbers, then the charts, then the rows. State is shown in pills and soft tints. They act from one blue primary button per zone.

FIRST VIEWPORT:
- Left: a 248px frosted sidebar with the brand, a "New query" pill and nav, and the user and theme controls at the bottom.
- Main: a 34px bold large title with a status pill, a quiet meta line, actions on the right, no rule.
- Content: panels on a 24px grid.

FORM: user-pinned (Apple-like calm), which supersedes the roll. Earlier roll: seed:a17b73a092f293d4

SIGNATURE MOVE: spring motion (cubic-bezier(.32,.72,0,1)):
- soft rise on entry;
- popovers that scale in, on a frosted menu;
- a faint blue wash on refreshed panels;
- buttons that press to 0.97;
- a toast as a translucent pill.
All of it is off under reduced motion.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
