```text
     @@@@@@@@@@@@@*==@@@@==*@@@@@@@*  @@@@= @@@@@@@@    @@@@@@@%*=%@@@@@@@
   @@@@@%@@@@@%@@@@*.@@@@:=@@@@%@@@@*=@@@@:@@@@%%@@@@%*@@@@%@@@@*=@@@%**@
   @@@@::*@@@*:.@@@@ @@@@:*@@@*.:@@@*.@@@@*@@@::  @@@@*@@@:.=@@@% *@@@@@@@
   @@@@:.=@@@*. @@@@ @@@@.*@@@=.:@@@*.@@@@.%@@@**%@@@=*@@@:.:@@@%:**=*%@@@@
   @@@@:.=@@@*. @@@@ @@@@.@@@@=.:@@@@.@@@@. @@@@@@@@ .%@@@*.:@@@@%@@@@@@@@
```

A little crew of shared personas, skills, and harness bundles for Claude Code, Codex / ChatGPT, dsh, and ZCode

The `orchestrate` skill works across harnesses. It asks which model should orchestrate and how to access it when those choices are missing, then uses bounded tasks, concise handoffs, and searchable transcripts

## Quick start

Clone this repo, open a terminal in its folder, and run:

```sh
./assemble
```

Assemble your crew in three steps:

1. Choose harnesses, with detected harnesses selected by default
2. Choose content for each harness, including personas, skills, and/or plugins
3. Review the destination paths and approve installation

A harness is detected when its command is on `PATH` or its configuration directory exists. Undetected harnesses are still available, so you can prepare their configuration in advance.

## Requirements

- Python 3.8 or newer
- macOS, Linux, or Windows through WSL, on Intel/AMD or ARM
- dsh and pnpm on `PATH` when installing dsh personas, presets, or plugins

The shell script is a small launcher. You can also run `python3 assemble.py` directly. The installer configures existing harnesses, it does not download their applications

If Python is missing, too old, or unable to start, `./assemble` can offer to install it through an existing Homebrew installation on macOS, or apt/dnf on Linux and WSL. It shows the exact command and requires an explicit yes before running it. Linux installation may require administrator access. Python is checked again before setup continues

## Useful commands

```sh
# Open the picker with these harnesses selected
./assemble codex claude

# Preview default selections without writing anything
./assemble codex dsh --dry-run

# Install the first persona and all skills without opening the picker
./assemble codex --yes

# Install a specific skill, leaving the persona unchanged
./assemble codex --yes --no-persona --skill orchestrate

# Install just the Occam persona
./assemble claude --yes --persona occam --no-skills

# Configure a different dsh profile, default is web
./assemble dsh --profile web

./assemble --help
```

Repeat `--skill NAME` or `--plugin NAME` to select multiple entries. Use `--preset NAME` for a standalone dsh preset. Plugin and preset names refer to their folders under `plugins/dsh/` and `presets/dsh/`. Neither folder currently contains standalone bundles

Non-interactive runs require explicit harness names and either `--yes` or `--dry-run`. `--yes` skips the picker and installation confirmation, but does not approve replacing existing files

## What gets installed

| Content | Installation |
| --- | --- |
| Shared persona | Links `AGENTS.md` in the harness configuration directory |
| Claude persona | Adds a managed `@` import to `CLAUDE.md`, preserving other instructions |
| Skill | Links its folder into the harness's `skills/` directory |
| dsh persona | Builds a runtime bundle from the shared persona, installs it, and selects its default preset |
| Standalone dsh plugin or preset | Installs through `dsh plugin --profile NAME add link:PATH`, and selects the preset when applicable |

Personas come from the same `personas/*.md` files for every harness. Shared personas and skills are linked to this checkout. dsh receives a generated bundle containing a copy of the selected persona, so rerun the installer after editing its instructions. Keep the repo in its installed location for linked content

Rerunning the installer refreshes generated content and skips links and bundles that already match. Deselecting an item leaves its existing installation unchanged

Existing files or directories require permission before being moved to a numbered `.cfg-harness.bak` backup. External symlinks are preserved. Declining a replacement stops installation, and changes already completed remain in place

After installing ZCode skills, refresh **Settings > Skills**. Restart other harnesses to pick up changes

## Repository layout

```text
personas/
  occam.md                 Shared behavior instructions
skills/
  orchestrate/
    SKILL.md
templates/
  dsh/cordis.patch.yml      Shared runtime template, used for any persona
plugins/                   Standalone plugins, currently empty
presets/                   Standalone presets, currently empty
assemble                  Portable shell entry point
assemble.py               Interactive picker and installer
minions_art.py            Terminal artwork and reflected-light animation
```

Add personas as `personas/NAME.md` and skills as `skills/NAME/SKILL.md`. Persona names must use lowercase letters, numbers, and hyphens for dsh compatibility. Every harness discovers the same persona files

dsh uses one runtime template rather than separate persona plugins. At installation, Minions fills in the persona's name and description, copies its Markdown instructions, and generates a package under `~/.dsh/.minions/personas/NAME/`. The generated preset loads that copy through dsh's instruction loader. Generated files are installer-managed, so edit the source persona or template instead

Standalone dsh plugins use `plugins/dsh/NAME/package.json`. Standalone dsh presets use `presets/dsh/NAME/` with `package.json` and `cordis.patch.yml`, declare `dsh.bundle.patch` as `./cordis.patch.yml`, and match their folder names to their preset IDs. Plugins and presets for other harnesses are not currently supported

Keep a short `description` alongside each resource so the picker and installation preview can explain it:

| Resource | Description source |
| --- | --- |
| Persona, for every harness | Frontmatter in `personas/NAME.md` |
| Skill | Frontmatter in its `SKILL.md` |
| Standalone dsh plugin or preset | `description` in its `package.json` |

Markdown frontmatter supports plain text, single-quoted strings, JSON-style double-quoted strings, and indented `>` or `|` blocks. For example:

```yaml
---
name: occam
description: Practical coding guidance focused on simplicity and concise communication
---
```

## Configuration paths

| Harness | Default | Override |
| --- | --- | --- |
| Claude Code | `~/.claude` | `CLAUDE_CONFIG_DIR` |
| Codex / ChatGPT | `~/.codex` | `CODEX_HOME` |
| dsh | `~/.dsh` | `DSH_HOME` |
| ZCode | `~/.zcode` | `ZCODE_HOME` |

Overrides must be absolute paths. dsh uses `DSH_PROFILE` or `--profile`, falling back to `web`. `chatgpt` and `codex/chatgpt` are aliases for `codex`. The artwork uses Unicode half-blocks and 24-bit RGB color in modern terminals, including VS Code and Codex, with a 256-color fallback for Apple Terminal and plain ASCII for non-Unicode terminals. Set `NO_COLOR=1` to disable color and the glow, or `MINIONS_NO_ANIMATION=1` to keep the artwork still on every step. The header scales to leave room for controls; very small terminals use a compact title. Redirected output uses plain text without animation

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Tests use temporary configuration directories and a stub dsh executable, without changing your actual harness configuration

GitHub Actions runs these checks on pushes and pull requests, covering Linux and macOS, including Python 3.8 compatibility
