<p align="center">
  <img src="docs/logo-light.svg#gh-light-mode-only" alt="Partfolio" width="320">
  <img src="docs/logo-dark.svg#gh-dark-mode-only" alt="Partfolio" width="320">
</p>

<p align="center"><b>Design 3D-printable parts by describing them to a coding agent.</b><br>A Mac app that runs on your machine and keeps every design in a folder you own.</p>

<p align="center">
  <img src="docs/screenshot.png" alt="A project page in Partfolio: a 3D view of a two-colour lamp, its build status and part sizes" width="900">
</p>

## Install

```sh
brew install --cask tparizek/partfolio/partfolio
```

Open **Partfolio** from Launchpad or Spotlight. The first launch downloads the CAD packages (large, once) and creates your workshop folder in `~/Partfolio`.

You need:

- A Mac with Apple Silicon.
- [Claude Code](https://claude.com/claude-code) or Codex, installed and signed in.
- [Blender](https://www.blender.org) for the renders: `brew install --cask blender`.

Partfolio tells you at the top of the page when one of these is missing.

## How it works

1. **Describe a part.** Press **＋ Project**, start Claude or Codex in the project's terminal, and say what you need.
2. **The agent writes it as CAD.** Parts are parametric [CadQuery](https://github.com/CadQuery/cadquery) source, so "make it 2 mm wider" is a one-line change.
3. **Partfolio checks every build.** It validates the geometry against dimensions the agent had to state up front, renders the part, and keeps each revision.
4. **You review and print.** The 3D view, renders and status update on the page as the agent works. Download the STL or STEP when it looks right.

## What you get

- **A 3D viewer** for every part and assembly, with an exploded view.
- **A built-in terminal** per project, so the agent works where the design lives.
- **Your printer in Settings.** Agents design for its build volume and nozzle.
- **Groups** for parts that belong to one print.
- **Export and import** of everything as one ZIP.

## Good to know

- **Your designs are plain files** in `~/Partfolio`. Nothing is uploaded by Partfolio; your agent talks to its own service as usual. Once a day Partfolio asks GitHub whether a newer version exists, which you can turn off in Settings.
- **The terminal is a real terminal.** Agents start in a project folder but are not confined to it, the same as running them yourself. Partfolio listens on your machine only.
- **Checks are geometric.** They catch broken or wrong-sized parts. Strength, supports and fit still need a slicer and a test print.

## More

The [reference](docs/reference.md) covers the command line, the workshop folder, what a build checks, and development.

## License

MIT. See [LICENSE](LICENSE).
