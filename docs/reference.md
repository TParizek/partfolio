# Partfolio reference

For people who want the details: the command line, the workshop folder, what a build checks, and how to work on Partfolio itself. The [README](../README.md) covers installing and first use.

## Command line

The Mac app is a window around a local web app, and the `partfolio` command runs the same thing without it:

```sh
partfolio setup           # install the CAD packages (the Mac app does this for you)
partfolio init            # create a workshop folder (default ~/Partfolio) and remember it
partfolio serve --open    # open the web app in your browser at http://127.0.0.1:8766
```

The Mac app installs this command too. `brew install tparizek/partfolio/partfolio` installs the command alone, for use without the app; install one or the other, not both. After `brew upgrade`, the app reinstalls the CAD packages when they changed; from the command line, run `partfolio setup` again if `partfolio doctor` says so. Upgrading never touches your workshop folder.

### Commands

```sh
partfolio list
partfolio new cable-guide --title "Cable guide"
partfolio context cable-guide
partfolio build cable-guide [--no-render]
partfolio review cable-guide RUN_ID --decision accepted --notes "What you saw in the renders."
partfolio status cable-guide paused
partfolio delete cable-guide --yes
partfolio group new|add|import|show|build|export|delete GROUP ...
partfolio export [FILE.zip]
partfolio import FILE.zip
partfolio gallery | tiles | doctor | self-test
```

Statuses (`idea`, `designing`, `ready-for-slicer`, `print-testing`, `paused`, `complete`, `archived`) are labels you maintain. They are never inferred from a successful build.

Deleting is permanent. `delete` removes the project and unlinks it from every group; `group delete` removes the group and keeps its projects.

## Terminals and safety

Terminals are real sessions owned by the server. They survive page reloads and stop when the server stops.

**The page can run anything a terminal can.** The server listens on loopback only, every request needs a per-launch token, and the terminal connection also requires the page's own origin. It is not a sandbox: agents start in a project folder but are not confined to it.

## Workshop folder

Your designs live in a plain folder that you own, separate from the app, and suitable for a Git repository of your own:

```text
~/Partfolio/
  AGENTS.md                    your rules for agents: conventions, verified tolerances
  printer.json                 printer details, edited under Settings in the web app
  projects/<slug>/
    project.json               title, description, lifecycle status
    BRIEF.md                   purpose, dimensions, interfaces, assumptions
    STATE.md                   decisions, checked state, next action
    PRINT_LOG.md               measured physical test results
    model.py / params.json     editable parametric source
    contract.json / checks.py  independent acceptance checks
    runs/<run-id>/             frozen inputs, STEP/STL, report, renders, review
  groups/<slug>/               projects planned as one print
```

Partfolio finds the workshop through `PARTFOLIO_HOME`, otherwise the folder given to the last `partfolio init`. `init` on an existing folder adopts it without overwriting anything of yours.

An export (Settings, or `partfolio export`) is this folder as one ZIP, without generated files. An import adds what is missing and never overwrites: a project or group that already exists is skipped.

## Model and validation contract

All coordinates are millimeters. Put each part in its print orientation with its bottom at Z=0.

`model.py` exports `build(params)` and returns a dictionary of named CadQuery Workplanes or Shapes, one connected solid per part. `contract.json` independently states the expected part names and bounding dimensions, with an optional analytic volume:

```json
{"parts": {"plate": {"dimensions_mm": [40, 25, 4], "volume_mm3": 3886.9}}}
```

`checks.py` exports `check(parts, params)`: raise on a failed requirement and return a non-empty list describing the checks performed. Never compute the contract from the generated model.

A build checks CAD validity, one solid per part, bounds (0.05 mm), Z=0, optional volume (0.1%), your feature checks, and the reloaded STL (finite, watertight, consistent winding, one component, bounds and volume agreeing with the CAD). It then renders five views and a contact sheet. These are geometric checks. Wall thickness, strength, supports and fit still need a slicer and a printed sample.

Every build is a new timestamped run, including failures, with a snapshot of its inputs. A revision is "current" while the project's inputs, the renderer, the dependency lock and Partfolio's build version are unchanged; otherwise the page shows that a rebuild is needed. Numerical pass, visual review and physical testing are recorded separately. `model.py` and `checks.py` run as local Python with your permissions: read unfamiliar project code before building it.

## Development

To run from a checkout instead of Homebrew, clone the repository and put its folder on your `PATH`; Python 3.14 must be `python3`, or name it in `PARTFOLIO_BASE_PYTHON`.

`partfolio self-test` runs the test suite. `scripts/workshop.py` holds projects, builds and groups; `gallery.py` the page and part viewer; `server.py` and `terminal.py` the web app; `macos/` the Mac app, a window around that page (`macos/build.sh` builds it). The page uses a vendored copy of [xterm.js](https://xtermjs.org) (MIT). The logo's wordmark is drawn from [Space Grotesk](https://github.com/floriankarsten/space-grotesk) (SIL Open Font License). Bump `BUILD_VERSION` in `workshop.py` only when a change alters what a build produces.

To release, set `VERSION` in `scripts/workshop.py`, add a `## <VERSION>` section to `CHANGELOG.md` with one change per line, and push a `v<VERSION>` tag. Those lines become the release notes and what the app shows when it offers the update. The release workflow tests the tag, builds, signs and notarizes the Mac app, publishes a GitHub release and updates the [Homebrew formula and cask](https://github.com/TParizek/homebrew-partfolio).
