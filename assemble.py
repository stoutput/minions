#!/usr/bin/env python3
"""Configure local agent harnesses using only the Python standard library."""

import argparse
import sys

if sys.version_info < (3, 8):
    raise SystemExit("Python 3.8 or newer is required")

from contextlib import contextmanager
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path
import re
import select
import shutil
import stat
import subprocess
import tempfile
import termios
import textwrap
import time
import tty

from minions_art import SUBTITLE, header_art, screen_light, selection_icon

ROOT = Path(__file__).resolve().parent
ALIASES = {"chatgpt": "codex", "codex/chatgpt": "codex"}
LABELS = {"claude": "Claude Code", "codex": "Codex / ChatGPT", "dsh": "dsh", "zcode": "ZCode"}
HARNESS_COLORS = {"claude": "31", "codex": "32", "dsh": "36", "zcode": "35"}


def yellow(text):
    if "NO_COLOR" in os.environ or os.environ.get("TERM") == "dumb":
        return text
    return "\033[1;33m" + text + "\033[0m"


def harness_titles(text, colored=True):
    if not colored or "NO_COLOR" in os.environ or os.environ.get("TERM") == "dumb":
        return text
    for harness, label in LABELS.items():
        text = text.replace(label, f"\033[1;{HARNESS_COLORS[harness]}m{label}\033[0m", 1)
    return text


def animation_enabled():
    return (os.environ.get("TERM") != "dumb" and "NO_COLOR" not in os.environ
            and os.environ.get("MINIONS_NO_ANIMATION") != "1")


def terminal_size():
    size = shutil.get_terminal_size((80, 24))
    return os.terminal_size((size.columns or 80, size.lines or 24))


def configuration_header(size, content_rows=10):
    light = screen_light(time.monotonic()) if animation_enabled() else 0
    budget = min(size.lines-10, max(10, size.lines-content_rows))
    return header_art(light, size.columns, max_rows=max(1, budget))


def draw_screen(lines, previous=()):
    """Clear on page changes; update only changed rows while animating."""
    if os.environ.get("TERM") == "dumb":
        if lines != previous:
            print("\n".join(lines), file=sys.stderr, flush=True)
        return lines
    if not previous:
        output = "\033[2J\033[H" + "\n".join(lines) + "\n"
    else:
        output = "".join(f"\033[{row+1};1H{line}\033[K" for row, line in enumerate(lines)
                         if row >= len(previous) or line != previous[row])
        if len(previous) > len(lines):
            output += f"\033[{len(lines)+1};1H\033[J"
        if output:
            output += f"\033[{len(lines)+1};1H"
    if output:
        print(output, end="", file=sys.stderr, flush=True)
    return lines


def navigation_steps(harnesses, dry_run=False):
    names = {"claude": "Claude", "codex": "Codex", "dsh": "dsh", "zcode": "ZCode"}
    return ["Harnesses"] + [names[name] for name in harnesses] + ["Review", "Done" if dry_run else "Install"]


def navigation_lines(navigation, columns):
    if navigation is None:
        return []
    steps, current = navigation
    active = "[" + steps[current] + "]"
    trail = " > ".join(active if index == current else name for index, name in enumerate(steps))
    return [line.replace(active, yellow(active)) for line in textwrap.wrap(trail, width=max(1, columns-1))]


@dataclass(frozen=True)
class Item:
    kind: str
    name: str
    path: Path
    description: str = ""
    display_name: str = ""

    @property
    def label(self):
        return self.display_name or self.name


def resource_description(path, field="description", default="No description provided"):
    """Read a package or frontmatter text field, including quoted and folded values."""
    if path.suffix == ".json":
        metadata = json.loads(path.read_text())
        value = metadata.get(field, "") if isinstance(metadata, dict) else ""
    else:
        text = path.read_text()
        frontmatter = re.match(r"\A---\n(.*?)\n---(?:\n|\Z)", text, re.DOTALL)
        header = frontmatter.group(1) if frontmatter else ""
        match = re.search(rf"^{re.escape(field)}:[ \t]*(.*)$", header, re.MULTILINE)
        value = match.group(1).strip() if match else ""
        if value in (">", ">-", "|", "|-"):
            continuation = header[match.end():].splitlines()
            parts = []
            for line in continuation:
                if line and not line[0].isspace():
                    break
                parts.append(line.strip())
            value = " ".join(parts)
        elif value.startswith('"'):
            value = json.loads(value)
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1].replace("''", "'")
    return " ".join(value.split()) if isinstance(value, str) and value.strip() else default


def harness_home(harness):
    variable = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "dsh": "DSH_HOME", "zcode": "ZCODE_HOME"}[harness]
    path = Path(os.environ.get(variable, str(Path.home() / ("." + harness)))).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{variable} must be an absolute path: {path}")
    return path


def detected(harness):
    return harness_home(harness).is_dir() or shutil.which(harness) is not None


def catalog(harness, root=ROOT):
    items = []
    persona_root = root / "personas"
    items.extend(Item("persona", path.stem, path, resource_description(path),
                      resource_description(path, "display_name", ""))
                 for path in sorted(persona_root.glob("*.md"), key=lambda path: (path.stem != "occam", path.name)) if path.is_file())
    names = set()
    for path in sorted((root / "skills").rglob("SKILL.md")):
        name = path.parent.name
        if name in names:
            raise ValueError(f"Duplicate skill directory name: {name}")
        names.add(name)
        items.append(Item("skill", name, path.parent, resource_description(path)))
    if harness == "dsh":
        for kind in ("plugin", "preset"):
            for path in sorted((root / (kind + "s") / "dsh").glob("*/package.json")):
                items.append(Item(kind, path.parent.name, path.parent, resource_description(path)))
    return items


@contextmanager
def terminal_input():
    descriptor = sys.stdin.fileno()
    previous = termios.tcgetattr(descriptor)
    try:
        tty.setcbreak(descriptor)
        print("\033[?25l", end="", file=sys.stderr, flush=True)
        yield
    finally:
        termios.tcsetattr(descriptor, termios.TCSADRAIN, previous)
        print("\033[?25h", end="", file=sys.stderr, flush=True)


def read_key(timeout=None):
    if timeout is not None and not select.select([sys.stdin], [], [], timeout)[0]:
        return ""
    key = os.read(sys.stdin.fileno(), 1)
    if key == b"\x1b":
        sequence = b""
        while len(sequence) < 2 and select.select([sys.stdin], [], [], 0.08)[0]:
            sequence += os.read(sys.stdin.fileno(), 1)
        return {b"[A": "up", b"[B": "down", b"OA": "up", b"OB": "down", b"[D": "back", b"OD": "back", b"[C": "next", b"OC": "next"}.get(sequence, "cancel")
    if key in (b"", b"q", b"\x03", b"\x04"):
        return "cancel"
    return {b"k": "up", b"j": "down", b" ": "toggle", b"\r": "enter", b"\n": "enter", b"a": "all", b"b": "back", b"\x7f": "back", b"y": "yes", b"Y": "yes", b"n": "no", b"N": "no"}.get(key, "")


def choose(title, labels, selected=(), kinds=None, note="", required=False, descriptions=None, navigation=None, allow_back=False):
    """Space toggles entries; default choices are mutually exclusive."""
    selected = set(selected)
    cursor = 0
    message = note
    drawn = []
    previous_size = None
    with terminal_input():
        while True:
            size = terminal_size()
            if size != previous_size:
                drawn = []
                previous_size = size
            group_count = len(set(kinds)) if kinds else 0
            row_height = 3 if descriptions else 2
            trail = navigation_lines(navigation, size.columns)
            header = configuration_header(size, len(labels)*row_height + 5 + group_count + len(trail))
            available = size.lines - len(header) - 5 - group_count - len(trail)
            visible = max(1, min(len(labels), available // row_height))
            start = max(0, min(cursor - visible // 2, len(labels) - visible))
            heading = title[:max(1, size.columns-1)]
            heading = harness_titles(heading) if any(label in title for label in LABELS.values()) else yellow(heading)
            controls = "Up/down move  Space toggle  Enter/right next"
            controls += "  b/left back  q cancel" if allow_back else "  q cancel"
            lines = header + trail + [heading, controls[:size.columns-1]]
            for index in range(start, min(start + visible, len(labels))):
                if kinds and (index == start or kinds[index] != kinds[index - 1]):
                    lines.append(yellow(f"  {kinds[index].capitalize()}s"[:size.columns - 1]))
                icon = selection_icon(index in selected)
                marker = ">" if index == cursor else " "
                label = labels[index][:max(1, size.columns-10)]
                label = harness_titles(label)
                if index == cursor and not any(name in labels[index] for name in LABELS.values()):
                    label = yellow(label)
                description = textwrap.wrap(descriptions[index], width=max(1, size.columns-10)) if descriptions else []
                if len(description) > 2:
                    description[1] = description[1][:-3] + "..."
                lines.append(f"{marker} {icon[0]}  {label}")
                lines.append(f"  {icon[1]}  {(description + [''])[0]}")
                if descriptions:
                    lines.append("         " + (description + ["", ""])[1])
            lines.extend([f"  {len(selected)} selected  |  {start+1 if labels else 0}-{min(start+visible, len(labels))} of {len(labels)}  |  a toggles all"[:size.columns-1],
                          ("  " + message)[:size.columns-1]])
            drawn = draw_screen(lines, drawn)
            key = read_key(timeout=1 / 24 if animation_enabled() else None)
            if key == "cancel":
                raise KeyboardInterrupt
            if key == "back" and allow_back:
                return sorted(selected), True
            if key == "up" and labels:
                cursor = (cursor - 1) % len(labels)
            elif key == "down" and labels:
                cursor = (cursor + 1) % len(labels)
            elif key == "toggle" and labels:
                if cursor in selected:
                    selected.remove(cursor)
                else:
                    if kinds and kinds[cursor] == "default":
                        selected = {i for i in selected if kinds[i] != "default"}
                    selected.add(cursor)
            elif key == "all":
                eligible = {i for i in range(len(labels)) if not kinds or kinds[i] != "default"}
                selected = selected - eligible if eligible <= selected else selected | eligible
            elif key in ("enter", "next"):
                if required and not selected:
                    message = "Select at least one harness to continue"
                else:
                    return (sorted(selected), False) if allow_back else sorted(selected)


def review(plan, profile, dry_run=False, navigation=None, defaults=None):
    with io.StringIO() as output:
        summarize(plan, profile, colored=False, stream=output, defaults=defaults)
        summary = output.getvalue().strip().splitlines()[1:]
    offset, drawn, previous_size = 0, [], None
    finish_only = dry_run or not any(plan.values())
    with terminal_input():
        while True:
            size = terminal_size()
            if size != previous_size:
                drawn, previous_size = [], size
            header = configuration_header(size)
            trail = navigation_lines(navigation, size.columns)
            content = [part for line in summary for part in (textwrap.wrap(line, width=max(1, size.columns-2),
                       replace_whitespace=False, drop_whitespace=False) or [""])]
            visible = max(1, size.lines-len(header)-len(trail)-4)
            offset = min(offset, max(0, len(content)-visible))
            prompt = "Enter to finish without changes" if finish_only else "Install this selection? [Y/n]"
            lines = header + trail + [yellow("Review installation"[:size.columns-1])]
            lines += [harness_titles(line) for line in content[offset:offset+visible]]
            lines += [f"Up/down scroll {offset+1}-{min(offset+visible, len(content))}/{len(content)}  b/left back  q cancel"[:size.columns-1],
                      prompt[:size.columns-1]]
            drawn = draw_screen(lines, drawn)
            key = read_key(timeout=1 / 24 if animation_enabled() else None)
            if key == "cancel":
                raise KeyboardInterrupt
            if key == "back":
                return "back"
            if key == "up":
                offset = max(0, offset-1)
            elif key == "down":
                offset = min(max(0, len(content)-visible), offset+1)
            elif key == "no":
                return finish_only
            elif key == "enter" or (key == "yes" and not finish_only):
                return True


def confirm(question):
    if not sys.stdin.isatty():
        return False
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def inside_repo(path):
    return path == ROOT or ROOT in path.parents


def managed_sources():
    return {item.path.resolve() for harness in LABELS for item in catalog(harness)}


def prepare_destination(destination):
    """Keep existing files unless the user approves a numbered backup."""
    if destination.is_symlink():
        target = destination.resolve()
        if inside_repo(target) and target in managed_sources():
            destination.unlink()
            return
        if not inside_repo(target):
            raise ValueError(f"Refusing to replace external symlink: {destination} -> {target}")
        if not confirm(f"Replace repository link {destination} -> {target}?"):
            raise ValueError(f"Kept existing link: {destination}")
        destination.unlink()
    elif destination.exists():
        if not confirm(f"Back up and replace {destination}?"):
            raise ValueError(f"Kept existing path: {destination}")
        backup = destination.with_name(destination.name + ".cfg-harness.bak")
        suffix = 1
        while backup.exists() or backup.is_symlink():
            backup = destination.with_name(destination.name + f".cfg-harness.bak.{suffix}")
            suffix += 1
        destination.rename(backup)
        print(f"  Backed up {destination} to {backup}")


def ensure_link(destination, source):
    source = source.resolve()
    if destination.is_symlink() and destination.resolve() == source:
        print(f"  Already linked: {destination}")
        return
    prepare_destination(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.symlink_to(source, target_is_directory=source.is_dir())
    print(f"  Linked {destination} -> {source}")


PERSONA_DIRECTORY_MARKER = "<!-- Minions installed personas -->"
MANAGED_DEFAULT_MARKER = "<!-- Minions managed default persona -->"


def persona_directory(harness, home, default):
    lines = []
    registered = set()
    if harness == "dsh":
        # Bundles are shared across profiles, so list installations across this dsh home.
        for path in (home / "profiles").glob("*/package.json"):
            try:
                profile = json.loads(path.read_text())
            except (FileNotFoundError, json.JSONDecodeError):
                continue
            for name in profile.get("dsh", {}).get("profile", {}).get("bundles", []):
                source = profile.get("dependencies", {}).get(name)
                if isinstance(source, str):
                    registered.add((name, source))
    for item in catalog(harness):
        if item.kind != "persona" or item.name == default:
            continue
        if harness == "dsh":
            path = home / ".minions" / "personas" / item.name / "AGENTS.md"
            if not path.is_file() or path.is_symlink():
                continue
            if (f"@local/dsh-{item.name}-preset", f"link:{path.parent}") not in registered:
                continue
        else:
            path = home / "personas" / (item.name + ".md")
            if not path.is_symlink() or not path.is_file() or path.resolve() != item.path.resolve():
                continue
        lines.append(f"- **{item.label}** (`{item.name}`): `{path}` — {item.description}")
    if not lines:
        return ""
    guidance = ("Use a persona's preset when it is enabled in the active dsh profile."
                if harness == "dsh" else
                "For a chat-specific switch, read the requested persona file and adopt its guidance for that chat.")
    return ("\n\n" + PERSONA_DIRECTORY_MARKER + "\n## Other installed Minions personas\n\n"
            + guidance + " When delegation is authorized and supported, pass the relevant persona's "
            "instructions to the worker with its assignment.\n\n" + "\n".join(lines) + "\n")


def configure_agent_default(destination, source, directory):
    content = MANAGED_DEFAULT_MARKER + "\n" + source.read_text().rstrip() + directory.rstrip() + "\n"
    if destination.is_symlink() or (destination.exists() and (
            not destination.is_file() or not destination.read_text().startswith(MANAGED_DEFAULT_MARKER + "\n"))):
        prepare_destination(destination)
    if not destination.exists() or destination.read_text() != content:
        destination.write_text(content)
        print(f"  Updated {destination}")


def configure_claude(destination, source, directory=""):
    source = source.resolve()
    if destination.is_symlink():
        if destination.resolve() == source and not directory:
            print(f"  Already linked: {destination}")
            return
        prepare_destination(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)

    begin = "<!-- BEGIN cfg-harness shared AGENTS.md -->"
    end = "<!-- END cfg-harness shared AGENTS.md -->"
    escaped = str(source).replace("\\", "\\\\").replace(" ", "\\ ")
    import_line = f"@{escaped}"
    block = f"{begin}\n{import_line}{directory.rstrip()}\n{end}"
    text = destination.read_text() if destination.exists() else ""
    if begin in text and end in text:
        if text.count(begin) != 1 or text.count(end) != 1:
            raise ValueError(f"Multiple cfg-harness blocks in {destination}; edit it manually")
        start = text.index(begin)
        finish = text.index(end, start) + len(end)
        outside = text[:start] + text[finish:]
        if import_line in outside.splitlines():
            block = f"{begin}{directory.rstrip()}\n{end}" if directory else ""
        updated = text[:start] + block + text[finish:]
    elif begin in text or end in text:
        raise ValueError(f"Incomplete cfg-harness block in {destination}; edit it manually")
    elif import_line in text.splitlines():
        updated = text.rstrip() + f"\n\n{begin}{directory.rstrip()}\n{end}\n" if directory else text
    else:
        updated = text.rstrip() + ("\n\n" if text.strip() else "") + block + "\n"
    if updated != text:
        destination.write_text(updated)
        print(f"  Updated {destination}")
    else:
        print(f"  Already configured: {destination}")


def dsh_default_text(destination, preset):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", preset):
        raise ValueError(f"Invalid DSH preset id: {preset}")
    text = destination.read_text() if destination.exists() else ""
    lines = text.splitlines(keepends=True)
    rows = [i for i, line in enumerate(lines) if re.match(r"^- id:[ \t]*agent-preset-registry[ \t]*(?:#.*)?(?:\r?\n)?$", line)]
    if len(rows) > 1:
        raise ValueError(f"Multiple agent-preset-registry rows in {destination}; edit it manually")
    if not rows:
        row = (
            "- id: agent-preset-registry\n"
            '  name: "@deepseek-ai/dsh-agent-preset-registry"\n'
            "  config:\n"
            f"    selectedDefault: {preset}\n"
        )
        content = [i for i, line in enumerate(lines) if line.strip() and not line.lstrip().startswith("#")]
        empty = [i for i in content if re.fullmatch(r"\[\][ \t]*(?:#.*)?(?:\r?\n)?", lines[i])]
        if empty:
            if len(content) != 1 or len(empty) != 1:
                raise ValueError(f"Mixed empty-list content in {destination}; edit it manually")
            comment = re.fullmatch(r"\[\][ \t]*(#.*)?(?:\r?\n)?", lines[empty[0]]).group(1)
            replacement = ((comment + "\n") if comment else "") + row
            lines[empty[0]:empty[0] + 1] = replacement.splitlines(keepends=True)
            updated = "".join(lines)
        elif content and any(not lines[i][0].isspace() and not re.match(r"^-\s", lines[i]) for i in content):
            raise ValueError(f"Unsupported Cordis patch format in {destination}; edit it manually")
        else:
            updated = text.rstrip() + ("\n\n" if text.strip() else "") + row
    else:
        start = rows[0]
        end = next((i for i in range(start + 1, len(lines)) if re.match(r"^- id:", lines[i])), len(lines))
        selected = [i for i in range(start + 1, end) if re.match(r"^    selectedDefault[ \t]*:", lines[i])]
        if len(selected) > 1:
            raise ValueError(f"Multiple selectedDefault values in {destination}; edit it manually")
        if selected:
            index = selected[0]
            match = re.fullmatch(r"(    selectedDefault[ \t]*:[ \t]*)(.*?)([ \t]+#.*)?(\r?\n)?", lines[index])
            if not match:
                raise ValueError(f"Unsupported selectedDefault value in {destination}; edit it manually")
            prefix = match.group(1)
            if not prefix.endswith((" ", "\t")):
                prefix += " "
            lines[index] = prefix + preset + (match.group(3) or "") + (match.group(4) or "")
        else:
            config = next((i for i in range(start + 1, end) if re.match(r"^  config[ \t]*:", lines[i])), None)
            if config is None:
                lines.insert(start + 1, "  config:\n    selectedDefault: " + preset + "\n")
            else:
                if not re.fullmatch(r"  config:[ \t]*(?:#.*)?(?:\r?\n)?", lines[config]):
                    raise ValueError(f"Inline config mapping in {destination}; edit it manually")
                if not lines[config].endswith("\n"):
                    lines[config] += "\n"
                lines.insert(config + 1, f"    selectedDefault: {preset}\n")
        updated = "".join(lines)

    return updated


def set_dsh_default(destination, preset):
    if destination.is_symlink():
        raise ValueError(f"Refusing to edit symlinked DSH profile patch: {destination}")
    updated = dsh_default_text(destination, preset)
    text = destination.read_text() if destination.exists() else ""
    if updated == text:
        print(f"DSH profile default already set to {preset}")
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        mode = stat.S_IMODE(destination.stat().st_mode) if destination.exists() else 0o644
        fd, temporary = tempfile.mkstemp(prefix=".cordis.patch.yml.", dir=destination.parent)
        try:
            with os.fdopen(fd, "w") as stream:
                stream.write(updated)
            os.chmod(temporary, mode)
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        print(f"Set DSH selectedDefault to {preset} in {destination}")


def default_selection(items):
    return [index for index, item in enumerate(items) if item.kind in ("persona", "skill")]


def dsh_persona_files(item, home):
    """Adapt a shared persona to dsh without maintaining another persona source."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", item.name):
        raise ValueError(f"DSH persona names must use lowercase letters, numbers, and hyphens: {item.name}")
    bundle = home / ".minions" / "personas" / item.name
    manifest = {
        "name": f"@local/dsh-{item.name}-preset", "version": "1.0.0", "private": True,
        "description": item.description, "minions": True,
        "dsh": {"bundle": {"patch": "./cordis.patch.yml"}},
    }
    replacements = {
        "__PERSONA_ID__": item.name,
        "__PERSONA_NAME__": json.dumps(item.display_name or item.name.replace("-", " ").title()),
        "__PERSONA_DESCRIPTION__": json.dumps(item.description),
        "__PERSONA_HOME__": json.dumps(str(bundle)),
    }
    template = (ROOT / "templates" / "dsh" / "cordis.patch.yml").read_text()
    for token, value in replacements.items():
        if token not in template:
            raise ValueError(f"DSH persona template is missing {token}")
    rendered = re.sub(r"__PERSONA_(?:ID|NAME|DESCRIPTION|HOME)__", lambda match: replacements[match.group()], template)
    files = {"package.json": json.dumps(manifest, indent=2) + "\n",
             "AGENTS.md": item.path.read_text(), "cordis.patch.yml": rendered}
    for path in [home / ".minions", bundle.parent, bundle, *(bundle / name for name in files)]:
        if path.is_symlink():
            raise ValueError(f"Refusing to overwrite symlinked generated persona path: {path}")
    if bundle.exists() and json.loads((bundle / "package.json").read_text()).get("minions") is not True:
        raise ValueError(f"Refusing to overwrite a bundle not generated by Minions: {bundle}")
    return bundle, files


def generate_dsh_persona(item, home, as_default=False):
    bundle, files = dsh_persona_files(item, home)
    instructions = bundle / "AGENTS.md"
    if as_default or (instructions.is_file() and PERSONA_DIRECTORY_MARKER in instructions.read_text()):
        files["AGENTS.md"] = files["AGENTS.md"].rstrip() + persona_directory("dsh", home, item.name).rstrip() + "\n"
    bundle.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        destination = bundle / name
        if not destination.exists() or destination.read_text() != content:
            destination.write_text(content)
    return Item("preset", item.name, bundle, item.description, item.display_name)


def dsh_preset_ids(patch):
    """Read IDs from the block-form preset plugin configs used by Cordis bundles."""
    lines = patch.splitlines()
    ids = []
    for index, line in enumerate(lines):
        match = re.fullmatch(r"( +)name:\s*['\"]?@deepseek-ai/dsh-agent-preset['\"]?\s*(?:#.*)?", line)
        if not match:
            continue
        indent = len(match.group(1))
        in_config = False
        for following in lines[index + 1:]:
            if not following.strip() or following.lstrip().startswith("#"):
                continue
            depth = len(following) - len(following.lstrip())
            if depth < indent:
                break
            if depth == indent:
                in_config = following.strip() == "config:"
            elif in_config and depth == indent + 2:
                identifier = re.fullmatch(r"id:\s*['\"]?([a-z0-9][a-z0-9-]*)['\"]?\s*(?:#.*)?", following.strip())
                if identifier:
                    ids.append(identifier.group(1))
    return ids


def bundle_manifest(item):
    manifest = json.loads((item.path / "package.json").read_text())
    if not isinstance(manifest, dict) or not isinstance(manifest.get("name"), str) or not manifest["name"]:
        raise ValueError(f"Package needs a name: {item.path / 'package.json'}")
    if item.kind == "preset":
        if manifest.get("dsh", {}).get("bundle", {}).get("patch") != "./cordis.patch.yml":
            raise ValueError(f"DSH bundle must declare ./cordis.patch.yml: {item.path}")
        patch = (item.path / "cordis.patch.yml").read_text()
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", item.name):
            raise ValueError(f"Invalid DSH preset id: {item.name}")
        required = ["@deepseek-ai/dsh-agent-preset"]
        for plugin in required:
            if not re.search(r"^\s+name:\s*['\"]?" + re.escape(plugin) + r"['\"]?\s*(?:#.*)?$", patch, re.MULTILINE):
                raise ValueError(f"DSH bundle {item.path} is missing {plugin}")
        if item.name not in dsh_preset_ids(patch):
            raise ValueError(f"DSH preset must declare config.id matching its folder name ({item.name}): {item.path}")
    return manifest


def preflight(plan, profile, defaults=None):
    defaults = defaults or {}
    if "dsh" in plan and not re.fullmatch(r"[a-z0-9][a-z0-9-]*", profile):
        raise ValueError(f"Invalid DSH profile name: {profile}")
    for harness, items in plan.items():
        home = harness_home(harness)
        default = defaults.get(harness)
        if default and not any(item.name == default and item.kind in ("persona", "preset") for item in items):
            raise ValueError(f"Default must be a selected persona or preset for {LABELS[harness]}: {default}")
        if harness != "dsh" and any(item.kind == "persona" for item in items) and (home / "personas").is_symlink():
            raise ValueError(f"Refusing to install into symlinked personas directory: {home / 'personas'}")
        if harness == "dsh" and any(item.kind != "skill" for item in items):
            for command in ("dsh", "pnpm"):
                if not shutil.which(command):
                    raise ValueError(f"{command} is required to install DSH personas, presets, and plugins")
            if default:
                patch = home / "profiles" / profile / "cordis.patch.yml"
                if patch.is_symlink():
                    raise ValueError(f"Refusing to edit symlinked DSH profile patch: {patch}")
                dsh_default_text(patch, default)
        for item in items:
            if harness == "dsh" and item.kind != "skill":
                if item.kind == "persona":
                    dsh_persona_files(item, home)
                else:
                    bundle_manifest(item)


def install_bundle(item, home, profile):
    name = bundle_manifest(item)["name"]
    profile_path = home / "profiles" / profile / "package.json"
    try:
        installed = json.loads(profile_path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        installed = {}
    source = f"link:{item.path}"
    same_source = installed.get("dependencies", {}).get(name) == source
    active = item.kind == "plugin" or name in installed.get("dsh", {}).get("profile", {}).get("bundles", [])
    if same_source and active:
        print(f"  Already installed: {item.label}")
    else:
        print(f"  Installing {item.kind}: {item.label}", flush=True)
        subprocess.run(["dsh", "plugin", "--profile", profile, "add", source], check=True)


def install(plan, profile, defaults=None):
    defaults = defaults or {}
    for harness, items in plan.items():
        if not items:
            continue
        home = harness_home(harness)
        print("\n" + harness_titles(LABELS[harness], sys.stdout.isatty()), flush=True)
        skills_root = home / "skills"
        if any(item.kind == "skill" for item in items) and skills_root.is_symlink():
            if not confirm(f"Use symlinked skills directory {skills_root} -> {skills_root.resolve()}?"):
                raise ValueError(f"Kept symlinked skills directory: {skills_root}")
        for item in items:
            if item.kind == "skill":
                ensure_link(skills_root / item.name, item.path)
            elif harness == "dsh":
                bundle = generate_dsh_persona(item, home) if item.kind == "persona" else item
                install_bundle(bundle, home, profile)
            else:
                ensure_link(home / "personas" / (item.name + ".md"), item.path)
        default = next((item for item in items if item.kind in ("persona", "preset")
                        and item.name == defaults.get(harness)), None)
        if default:
            if harness == "dsh":
                if default.kind == "persona":
                    generate_dsh_persona(default, home, as_default=True)
                set_dsh_default(home / "profiles" / profile / "cordis.patch.yml", default.name)
            else:
                directory = persona_directory(harness, home, default.name)
                if harness == "claude":
                    configure_claude(home / "CLAUDE.md", default.path, directory)
                else:
                    configure_agent_default(home / "AGENTS.md", default.path, directory)
        if harness == "zcode" and any(item.kind == "skill" for item in items):
            print("  Refresh Settings > Skills in ZCode to load the linked skills")


def summarize(plan, profile, colored=None, stream=None, title="Review installation", defaults=None):
    defaults = defaults or {}
    stream = sys.stdout if stream is None else stream
    colored = stream.isatty() if colored is None else colored

    def emit(text):
        print(text, file=stream)

    emit("\n" + (yellow(title) if colored else title) + "\n")
    for harness, items in plan.items():
        if not items:
            continue
        home = harness_home(harness)
        emit(f"  {harness_titles(LABELS[harness], colored)}  ->  {home}")
        if harness == "dsh":
            emit(f"    Profile: {profile}")
        previous_kind = None
        for item in items:
            if item.kind != previous_kind:
                emit(f"    {item.kind.capitalize()}s")
                previous_kind = item.kind
            if item.kind == "skill":
                destination = home / "skills" / item.name
            elif harness == "dsh":
                destination = home / "profiles" / profile
            else:
                destination = home / "personas" / (item.name + ".md")
            emit(f"      {item.label}  ->  {destination}")
            emit(f"        {item.description}")
            emit(f"        from {item.path}")
        default = next((item for item in items if item.kind in ("persona", "preset")
                        and item.name == defaults.get(harness)), None)
        if default:
            destination = (home / "profiles" / profile / "cordis.patch.yml" if harness == "dsh"
                           else home / ("CLAUDE.md" if harness == "claude" else "AGENTS.md"))
            emit(f"    Default: {default.label}  ->  {destination}")
        else:
            emit("    Default: unchanged")
    emit("\nUnselected items stay unchanged. Existing files require approval before backup/replacement.")


def initial_selection(harness, items, args):
    selection = set(default_selection(items))
    if args.preset and harness == "dsh":
        selection = {index for index in selection if items[index].kind != "persona"}
    for kind, requested, skip in (("persona", args.persona, args.no_persona),
                                  ("skill", args.skill, args.no_skills)):
        if skip or requested is not None:
            selection = {index for index in selection if items[index].kind != kind}
            for name in requested or []:
                matches = [index for index, item in enumerate(items) if item.kind == kind and item.name == name]
                if not matches:
                    raise ValueError(f"Unknown {kind} for {LABELS[harness]}: {name}")
                selection.update(matches)
    for kind, requested in (("plugin", args.plugin), ("preset", [args.preset] if args.preset else None)):
        for name in requested or []:
            if harness != "dsh":
                continue
            matches = [index for index, item in enumerate(items) if item.kind == kind and item.name == name]
            if not matches:
                raise ValueError(f"Unknown {kind} for dsh: {name}")
            selection.update(matches)
    return selection


def configure(harnesses, args):
    """Keep each harness's draft selection while moving through the wizard."""
    names = list(LABELS)
    available = {name: detected(name) for name in names}
    selected = [i for i, name in enumerate(names) if name in harnesses or not harnesses and available[name]]
    labels = [f"{LABELS[name]}  {'detected' if available[name] else 'not detected'}  {harness_home(name)}" for name in names]
    selections, catalogs, defaults = {}, {}, {}
    page = 0
    note = "Detected harnesses are selected. You can also configure one before installing it."
    while True:
        if page == 0:
            selected = choose("Choose harnesses", labels, selected, required=True, note=note,
                              navigation=(["Harnesses", "Content", "Review", "Done" if args.dry_run else "Install"], 0))
            harnesses = [names[index] for index in selected]
            if (args.plugin or args.preset) and "dsh" not in harnesses:
                note = "Select dsh to use --plugin or --preset."
                continue
            page = 1
            continue
        steps = navigation_steps(harnesses, args.dry_run)
        if page <= len(harnesses):
            harness = harnesses[page-1]
            if harness not in catalogs:
                catalogs[harness] = catalog(harness)
                selections[harness] = initial_selection(harness, catalogs[harness], args)
            items = catalogs[harness]
            content_note = "Select any personas; choose the default separately on the next screen"
            absent = [kind + "s" for kind in ("plugin", "preset") if not any(item.kind == kind for item in items)]
            if absent:
                content_note += ". No standalone " + " or ".join(absent) + " available"
            selection, back = choose(f"{LABELS[harness]}: choose content", [item.label for item in items],
                                     selections[harness], kinds=[item.kind for item in items],
                                     note=content_note if items else "No compatible content available",
                                     descriptions=[item.description for item in items],
                                     navigation=(steps, page), allow_back=True)
            selections[harness] = selection
            if back:
                page -= 1
                continue
            candidates = [items[i] for i in selection if items[i].kind in ("persona", "preset")]
            if candidates:
                default_names = [None] + [item.name for item in candidates]
                previous = defaults.get(harness, args.default)
                initial = default_names.index(previous) if previous in default_names else 0
                picked, back = choose(f"{LABELS[harness]}: choose default",
                                      ["Keep current default"] + [item.label for item in candidates],
                                      [initial], kinds=["default"] * len(default_names),
                                      note="Install all selected personas; activate at most one. Empty means unchanged.",
                                      navigation=(steps, page), allow_back=True)
                defaults[harness] = default_names[picked[0]] if picked else None
                if back:
                    continue
            else:
                defaults[harness] = None
            page += 1
            continue
        plan = {name: [item for i, item in enumerate(catalogs[name]) if i in selections[name]] for name in harnesses}
        approved = review(plan, args.profile, args.dry_run, navigation=(steps, len(steps)-2), defaults=defaults)
        if approved == "back":
            page -= 1
        else:
            return (plan, defaults) if approved else None


def main(argv=None):
    parser = argparse.ArgumentParser(prog="./assemble", description="Select harnesses and install personas, skills, and DSH bundles.")
    parser.add_argument("harnesses", nargs="*", metavar="HARNESS", help="claude, codex (or chatgpt), dsh, zcode")
    parser.add_argument("--yes", "-y", action="store_true", help="skip pickers; install all personas and skills unless selected explicitly; use --default to activate a persona")
    parser.add_argument("--dry-run", action="store_true", help="preview the selection without modifying harness files")
    parser.add_argument("--profile", default=os.environ.get("DSH_PROFILE", "web"), help="DSH profile (default: DSH_PROFILE or web)")
    parser.add_argument("--persona", action="append", metavar="NAME", help="install a persona by ID; repeat for multiple personas")
    parser.add_argument("--default", metavar="NAME", help="activate a selected persona/preset; omit to keep the current default")
    parser.add_argument("--no-persona", action="store_true", help="skip persona installation")
    parser.add_argument("--skill", action="append", metavar="NAME", help="select a skill, repeat for multiple skills")
    parser.add_argument("--no-skills", action="store_true", help="install without changing skills")
    parser.add_argument("--plugin", action="append", metavar="NAME", help="select a standalone DSH plugin, repeat for multiple plugins")
    parser.add_argument("--preset", metavar="NAME", help="install a standalone DSH preset")
    args = parser.parse_args(argv)
    if args.persona and args.no_persona or args.skill and args.no_skills:
        parser.error("a selection cannot be combined with its --no-* option")
    harnesses = list(dict.fromkeys(ALIASES.get(name, name) for name in args.harnesses))
    for name in harnesses:
        if name not in LABELS:
            parser.error(f"unknown harness: {name}")
    interactive = sys.stdin.isatty() and sys.stderr.isatty() and not args.yes
    if not interactive and not harnesses:
        parser.error("name at least one harness, or run in a terminal for the interactive picker")
    if not interactive and not (args.yes or args.dry_run):
        parser.error("non-interactive use requires --yes or --dry-run")
    if not interactive:
        print(f"\nMinions\n{SUBTITLE}\n", flush=True)
    if interactive:
        configured = configure(harnesses, args)
        if configured is None:
            print("No changes made.")
            return 0
        plan, defaults = configured
    else:
        defaults = {harness: args.default for harness in harnesses}
        if (args.plugin or args.preset) and "dsh" not in harnesses:
            parser.error("--plugin and --preset require the dsh harness")
        plan = {}
        for harness in harnesses:
            items = catalog(harness)
            selection = initial_selection(harness, items, args)
            plan[harness] = [item for i, item in enumerate(items) if i in selection]
        for harness, items in plan.items():
            if args.default and not any(item.name == args.default and item.kind in ("persona", "preset") for item in items):
                parser.error(f"--default must name a selected persona or preset for {LABELS[harness]}: {args.default}")
        summarize(plan, args.profile, defaults=defaults)
    if not any(plan.values()):
        print("Nothing selected. No changes made.")
        return 0
    if args.dry_run:
        if interactive:
            size = terminal_size()
            steps = navigation_steps(list(plan), True)
            draw_screen(configuration_header(size) + navigation_lines((steps, len(steps)-1), size.columns)
                        + ["Dry run complete. No changes made."])
        else:
            print("\nDry run complete. No changes made.")
        return 0
    preflight(plan, args.profile, defaults)
    if interactive:
        size = terminal_size()
        steps = navigation_steps(list(plan))
        draw_screen(configuration_header(size) + navigation_lines((steps, len(steps)-1), size.columns)
                    + ["Installing selected content..."])
    install(plan, args.profile, defaults)
    print("\nSetup complete. Restart your harness to pick up the changes.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        sys.exit(130)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"\nSetup stopped: {error}", file=sys.stderr)
        sys.exit(1)
