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
