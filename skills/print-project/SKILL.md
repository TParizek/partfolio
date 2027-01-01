---
name: print-project
description: Create, resume, and revise parametric 3D-printing projects in a Partfolio workshop, including STL/STEP validation, rendered previews, project handoffs, and linked print groups.
---

Work inside the Partfolio workshop folder (`partfolio context SLUG` prints its paths; `PARTFOLIO_HOME` names it in a Partfolio terminal). Read the workshop's `AGENTS.md` once and the selected project's instructions and state before modifying a model. Run `partfolio` from any directory.

- Discover: `partfolio list`. If the user names a project, use its slug. If more than one matches, clarify. There is no global active-project state.
- Create: `partfolio new <slug> --title "Project name"`. Establish `BRIEF.md` before replacing the intentionally unimplemented model. Keep project-specific requirements in its `AGENTS.md`; do not copy shared rules.
- Resume: `partfolio context <slug>` prints the important paths, the person's printer, print volume and nozzle (they set these in the web app; the file is `printer.json` in the workshop folder), and the current handoff. Design for that printer, and ask about materials or anything else it does not state. Read the brief, parameters, contract, and latest report/review before editing.
- Model contract: `model.py` exports `build(params) -> dict[str, cadquery.Workplane | cadquery.Shape]`. `contract.json` independently specifies exact expected part names, dimensions in mm and optional volume in mm³. `checks.py` exports `check(parts, params)` for project-specific feature assertions; return a list of passed-check descriptions, and raise on failure. Do not derive acceptance dimensions from the generated shape or weaken a contract to mask a defect.
- Build: `partfolio build <slug>`. Read the report even on failure. Each run snapshots its source, parameters, contract, renderer, runner, and dependency lock. Failed runs remain visible. `--no-render` is for numerical iteration only.
- Inspect actual STL renders, then record: `partfolio review <slug> <run-id> --decision accepted --notes "Observed ...; remaining ..."`. Use `needs-changes` when appropriate. This records visual review, never physical approval.
- Finish or switch: update `STATE.md` (decisions, validation, unresolved items, next step), `PRINT_LOG.md` when a real print was tested, and lifecycle status with `partfolio status <slug> <status>`. Run `partfolio gallery` to refresh the web page after editing notes or metadata by hand. Keep output filenames tied to run IDs.

## Linked projects / one planned print

Use `partfolio group new GROUP --title TITLE`, `group import GROUP PROJECT=FILE ...`, and `group add GROUP EXISTING_PROJECT ...`. Import creates starter projects with exact prompt provenance; implement each brief before building. Read the group's `STATE.md` and interface notes in `groups/GROUP/` and each member's instructions. `group show GROUP` reports member status; `group build GROUP [--no-render]` records exact component runs and stops on first failure. Inspect each actual STL before recording visual reviews. `group export GROUP` bundles current accepted revisions and rejects stale or changed exports. Keep numerical assembly/interface checks separate from slicer/physical outcomes; record the group's next action. A group is not a packed build plate.

On macOS, Blender crashes when started inside a restricted agent sandbox. Use `--no-render` there and run full builds unsandboxed. Do not retry known-crashing sandbox launches or disable the guard.
