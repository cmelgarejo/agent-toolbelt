# Terminal dashboard

ATB's TUI is an operator's view of saved software development work. The work
queue anchors selection; roles, phase metrics, and recent events describe that
selected run. The wide composition is a two-column, two-row instrument panel.
At widths below 110 cells or heights below 26 rows, use the compact browser.

Midnight is the default: dark navy surface, cyan work/activity borders, green
role evidence and yellow metric borders. Ember uses a warm dark surface; light
uses a light surface and dark text; terminal inherits the terminal background.
Labels and status words carry meaning independently of color. Unknown evidence
stays unavailable. Bars compare measured durations or reported tokens within
the selected run; they do not claim completion percentage or dollar costs.

Reports use Rich Markdown layout rather than raw source, with terminal-safe text,
headings, tables and code. Auto polling defaults to one second and is configurable
from 250 ms to 60 seconds. Polls preserve the selected run and report scroll.
Keyboard navigation retains Enter for details, p for report, Esc for back, f for
role filter, t for session theme selection, r for explicit refresh and q to exit.

Aurora, Ocean and Neon extend the dark theme family with six stable phase colors.
The selected row, role identity and compact metric line share the phase color.
A four-frame activity indicator updates independently of database polling and
shows elapsed time since the selected phase's recorded harness launch. It stops
when that invocation finishes; it never presents an invented completion percent.

English, Spanish and Brazilian Portuguese share the same layout and shortcuts.
Catalog messages are presentation only: event IDs, run IDs and stored handoffs
are never translated. The New task modal clears the underlying rectangle,
keeps the repository fixed to the TUI scope, and launches a detached worker in a
worktree. The modal can be cancelled and polling continues while editing.

Metrics now use one line per phase: reported time and tokens, with a Braille
spinner for pending measurements. An active retry can show previous reported
totals alongside the spinner; no total is invented. The configuration modal uses
scrollable named TOML fields, explicit Save/F2 and cancellation, retaining
comments and unrelated settings. Each new task can override its harness while
leaving project phase assignments intact. New tasks snapshot current atb.toml
into separate worktrees; the main checkout's uncommitted source is not copied.
