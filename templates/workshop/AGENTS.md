# Workshop instructions

This folder is a Partfolio workshop: `projects/<slug>/` holds one printable design each, `groups/<slug>/` links projects planned as one print. Use the `partfolio` command for every project and group operation, and the `print-project` skill (`.agents/skills/print-project/SKILL.md`) for the design, build and review loop. Scope changes to the project you were asked about.

- Models use CadQuery, millimeters, named parameters and separately named solids. Python source is the editable source of truth; STEP and STL are exports. Blender renders the exported STL without smoothing or repair.
- Before modeling, establish purpose, critical dimensions and interfaces, expected parts and visual acceptance criteria in the project's `BRIEF.md`. Ask for missing decision-critical dimensions. Label exploratory assumptions. Printer, material, nozzle, bed and tolerances are unknown unless written below or confirmed in that project.
- Resume by reading the project's `project.json`, `AGENTS.md`, `BRIEF.md`, `STATE.md` and the latest run report and review (`partfolio context SLUG`). Update `STATE.md` with decisions, what was checked and the next concrete action before switching away. Do not rely on chat history.
- Build revisions are immutable. Every build gets a fresh run folder; never edit a run's geometry. Reports distinguish numerical validation, image inspection and physical print results. A numerical pass is not print readiness.
- Inspect the contact sheets and the relevant full-size renders with an image tool, then record what you actually saw with `partfolio review`. Never accept a revision merely because images exist. Slicer and physical-fit outcomes go in `PRINT_LOG.md` with run IDs.
- `model.py` and `checks.py` execute local Python: read unfamiliar project code before building it, and do not execute downloaded models without reviewing the source. Printing and uploading are separate actions for the person; this system only exports files.
- For linked components, read the group's `group.json`, `STATE.md` and interface notes as well as each member project. Never infer assembly readiness from group membership.
- Deleting is permanent and only on an explicit request naming the target: `partfolio delete PROJECT --yes`, `partfolio group delete GROUP --yes`. Git cannot restore untracked or ignored files.
- On macOS, Blender crashes when launched inside a restricted agent sandbox. Use `partfolio build SLUG --no-render` for numerical checks there and run full builds unsandboxed. Do not bypass the guard.

## This workshop's printer and materials

The printer, maximum print volume, nozzle and other notes the person entered in the web app are in `printer.json`; `partfolio context SLUG` prints them. Treat them as confirmed. Record anything else you have verified, such as materials and tolerances, here.
