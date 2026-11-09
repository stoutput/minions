import contextlib
import io
import json
import os
import pty
import re
from pathlib import Path
import shutil
import select
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import assemble as cfg


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent setup ')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        for filename in ('assemble.py', 'minions_art.py', 'assemble'):
            shutil.copy2(REPO / filename, self.repo)
        for directory in ('personas', 'skills', 'templates'):
            shutil.copytree(REPO / directory, self.repo / directory, symlinks=True)
        self.env = dict(os.environ, HOME=str(self.root / 'home'),
                        CODEX_HOME=str(self.root / 'codex'), CLAUDE_CONFIG_DIR=str(self.root / 'claude'),
                        DSH_HOME=str(self.root / 'dsh'), ZCODE_HOME=str(self.root / 'zcode'),
                        DSH_PROFILE='web', NO_COLOR='1', TERM='xterm')
        self.bins = self.root / 'bin'
        self.bins.mkdir()
        self.env['PATH'] = str(self.bins) + os.pathsep + os.environ['PATH']
        self.env['TEST_DSH_LOG'] = str(self.root / 'dsh.log')

    def run_cli(self, *args, success=True):
        result = subprocess.run([sys.executable, str(self.repo / 'assemble.py'), *args],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result

    def fake_dsh(self):
        executable = self.bins / 'dsh'
        executable.write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys
assert sys.argv[1:5] == ['plugin', '--profile', 'web', 'add'], sys.argv
source = pathlib.Path(sys.argv[5][len('link:'):])
name = json.loads((source / 'package.json').read_text())['name']
profile = pathlib.Path(os.environ['DSH_HOME']) / 'profiles/web'
profile.mkdir(parents=True, exist_ok=True)
manifest = profile / 'package.json'
data = json.loads(manifest.read_text()) if manifest.exists() else {}
data.setdefault('dependencies', {})[name] = 'link:' + str(source)
bundles = data.setdefault('dsh', {}).setdefault('profile', {}).setdefault('bundles', [])
if name not in bundles:
    bundles.append(name)
manifest.write_text(json.dumps(data))
with open(os.environ['TEST_DSH_LOG'], 'a') as log:
    log.write(str(source) + '\\n')
''')
        executable.chmod(0o755)
        executable = self.bins / 'pnpm'
        executable.write_text('#!/bin/sh\nexit 0\n')
        executable.chmod(0o755)

    def test_shared_harnesses_and_repeated_runs(self):
        self.run_cli('codex', 'claude', 'zcode', '--yes', '--default', 'occam')
        for harness in ('codex', 'zcode'):
            self.assertIn((self.repo / 'personas/occam.md').read_text().strip(), (self.root / harness / 'AGENTS.md').read_text())
        claude = self.root / 'claude/CLAUDE.md'
        text = claude.read_text()
        self.assertIn('\\ ', text)
        self.run_cli('codex', 'claude', 'zcode', '--yes', '--default', 'occam')
        self.assertEqual(claude.read_text(), text)
        self.assertEqual(text.count('BEGIN cfg-harness'), 1)
        self.assertTrue((self.root / 'codex/skills/orchestrate').is_symlink())

    def test_only_selected_content_installed(self):
        self.run_cli('codex', '--yes', '--no-persona', '--skill', 'orchestrate')
        self.assertFalse((self.root / 'codex/AGENTS.md').exists())
        self.assertTrue((self.root / 'codex/skills/orchestrate').is_symlink())
        self.run_cli('zcode', '--yes', '--persona', 'occam', '--default', 'occam', '--no-skills')
        self.assertFalse((self.root / 'zcode/skills').exists())

    def test_dry_run_and_invalid_selection_make_no_changes(self):
        result = self.run_cli('codex', '--dry-run')
        self.assertIn('Dry run complete', result.stdout)
        self.assertFalse((self.root / 'codex').exists())
        self.run_cli('codex', '--yes', '--skill', 'missing', success=False)
        self.run_cli(success=False)
        self.assertFalse((self.root / 'codex').exists())

    def test_conflicts_are_preserved_even_with_yes(self):
        home = self.root / 'codex'
        home.mkdir()
        destination = home / 'AGENTS.md'
        destination.write_text('my instructions')
        self.run_cli('codex', '--yes', '--default', 'occam', success=False)
        self.assertEqual(destination.read_text(), 'my instructions')
        destination.unlink()
        external = self.root / 'external.md'
        external.write_text('external instructions')
        destination.symlink_to(external)
        self.run_cli('codex', '--yes', '--default', 'occam', success=False)
        self.assertEqual(external.read_text(), 'external instructions')
        self.assertTrue(destination.is_symlink())

    def test_dsh_install_and_idempotency(self):
        self.fake_dsh()
        self.run_cli('dsh', '--yes', '--persona', 'occam', '--default', 'occam')
        self.run_cli('dsh', '--yes', '--persona', 'occam', '--default', 'occam')
        bundle = self.root / 'dsh/.minions/personas/occam'
        self.assertEqual((self.root / 'dsh.log').read_text().splitlines(), [str(bundle)])
        self.assertEqual((bundle / 'AGENTS.md').read_text(), (self.repo / 'personas/occam.md').read_text())
        self.assertIn(json.dumps(str(bundle)), (bundle / 'cordis.patch.yml').read_text())
        self.assertIn('selectedDefault: occam', (self.root / 'dsh/profiles/web/cordis.patch.yml').read_text())
        source = self.repo / 'personas/occam.md'
        source.write_text(source.read_text() + '\nUpdated shared instructions\n')
        self.run_cli('dsh', '--yes', '--persona', 'occam', '--default', 'occam')
        self.assertIn('Updated shared instructions', (bundle / 'AGENTS.md').read_text())
        self.assertEqual(len((self.root / 'dsh.log').read_text().splitlines()), 1)

    def test_dsh_preflight_stops_all_harnesses_before_writes(self):
        self.fake_dsh()
        (self.repo / 'templates/dsh/cordis.patch.yml').unlink()
        self.run_cli('codex', 'dsh', '--yes', '--default', 'occam', success=False)
        self.assertFalse((self.root / 'codex').exists())
        self.assertFalse((self.root / 'dsh').exists())
        self.assertFalse((self.root / 'dsh.log').exists())

    def test_malformed_and_symlinked_dsh_patch_are_preserved(self):
        self.fake_dsh()
        destination = self.root / 'dsh/profiles/web/cordis.patch.yml'
        destination.parent.mkdir(parents=True)
        destination.write_text('- id: agent-preset-registry\n- id: agent-preset-registry\n')
        text = destination.read_text()
        self.run_cli('dsh', '--yes', '--default', 'occam', success=False)
        self.assertEqual(destination.read_text(), text)
        destination.unlink()
        external = self.root / 'external.yml'
        external.write_text('[]\n')
        destination.symlink_to(external)
        self.run_cli('dsh', '--yes', '--default', 'occam', success=False)
        self.assertEqual(external.read_text(), '[]\n')
        self.assertFalse((self.root / 'dsh.log').exists())

    def test_dsh_default_preserves_other_settings_and_comments(self):
        destination = self.root / 'cordis.patch.yml'
        destination.write_text('- id: agent-preset-registry\n  config:\n    selectedDefault: old # keep\n    other: true\n- id: unrelated\n  config: {}\n')
        with contextlib.redirect_stdout(io.StringIO()):
            cfg.set_dsh_default(destination, 'occam')
        self.assertIn('selectedDefault: occam # keep', destination.read_text())
        self.assertIn('other: true', destination.read_text())
        self.assertIn('- id: unrelated', destination.read_text())

    def test_detection_and_folder_discovery(self):
        with patch.dict(os.environ, self.env), patch.object(cfg.shutil, 'which', return_value=None):
            self.assertFalse(cfg.detected('codex'))
            (self.root / 'codex').mkdir()
            self.assertTrue(cfg.detected('codex'))
        items = cfg.catalog('dsh', self.repo)
        self.assertEqual([item.name for item in items if item.kind == 'persona'], ['occam', 'bob', 'kevin', 'stuart'])
        (self.repo / 'personas/extra.md').write_text('shared only')
        self.assertEqual([item.name for item in cfg.catalog('dsh', self.repo) if item.kind == 'persona'], ['occam', 'bob', 'extra', 'kevin', 'stuart'])
        self.assertEqual(cfg.catalog('dsh', self.repo), cfg.catalog('codex', self.repo))

    def test_stuart_display_name_preserves_installation_id(self):
        self.fake_dsh()
        item = next(item for item in cfg.catalog('codex', self.repo) if item.name == 'stuart')
        self.assertEqual(item.label, 'Stuart (Little)')
        self.assertEqual(item.description, 'Nimble, precise executor who turns bounded assignments into verified results for the crew')
        result = self.run_cli('codex', '--yes', '--persona', 'stuart', '--default', 'stuart', '--no-skills')
        self.assertIn('Stuart (Little)', result.stdout)
        self.assertIn((self.repo / 'personas/stuart.md').read_text().strip(), (self.root / 'codex/AGENTS.md').read_text())
        self.run_cli('dsh', '--yes', '--persona', 'stuart', '--default', 'stuart', '--no-skills')
        bundle = self.root / 'dsh/.minions/personas/stuart'
        self.assertIn('Stuart (Little)', (bundle / 'cordis.patch.yml').read_text())
        self.assertEqual((bundle / 'AGENTS.md').read_text(), item.path.read_text())

    def test_multiple_personas_install_without_changing_defaults(self):
        self.fake_dsh()
        harnesses = ('codex', 'claude', 'zcode', 'dsh')
        self.run_cli(*harnesses, '--yes', '--persona', 'occam', '--default', 'occam', '--no-skills')
        destinations = [self.root / path for path in ('codex/AGENTS.md', 'claude/CLAUDE.md',
                        'zcode/AGENTS.md', 'dsh/profiles/web/cordis.patch.yml')]
        before = [path.read_text() for path in destinations]
        result = self.run_cli(*harnesses, '--yes', '--persona', 'bob', '--persona', 'kevin', '--no-skills')
        self.assertIn('(We Are Bob)', result.stdout)
        self.assertIn('Kevin (Home Alone)', result.stdout)
        self.assertEqual([path.read_text() for path in destinations], before)
        for harness in harnesses:
            for name, label in [('bob', '(We Are Bob)'), ('kevin', 'Kevin (Home Alone)')]:
                with self.subTest(harness=harness, persona=name):
                    if harness == 'dsh':
                        bundle = self.root / 'dsh/.minions/personas' / name
                        self.assertEqual((bundle / 'AGENTS.md').read_text(), (self.repo / 'personas' / (name + '.md')).read_text())
                        self.assertIn(label, (bundle / 'cordis.patch.yml').read_text())
                    else:
                        self.assertEqual((self.root / harness / 'personas' / (name + '.md')).resolve(),
                                         self.repo / 'personas' / (name + '.md'))
        manifest = json.loads((self.root / 'dsh/profiles/web/package.json').read_text())
        self.assertEqual(len(manifest['dsh']['profile']['bundles']), 3)
        self.run_cli(*harnesses, '--yes', '--persona', 'bob', '--persona', 'kevin', '--default', 'bob', '--no-skills')
        self.assertIn((self.repo / 'personas/bob.md').read_text().strip(), (self.root / 'codex/AGENTS.md').read_text())
        self.assertIn((self.repo / 'personas/bob.md').read_text().strip(), (self.root / 'zcode/AGENTS.md').read_text())
        self.assertIn('personas/bob.md', (self.root / 'claude/CLAUDE.md').read_text())
        self.assertIn('selectedDefault: bob', destinations[-1].read_text())
        dsh_bob = self.root / 'dsh/.minions/personas/bob/AGENTS.md'
        for harness, instructions in zip(harnesses, destinations[:-1] + [dsh_bob]):
            with self.subTest(directory=harness):
                content = instructions.read_text()
                self.assertIn('Other installed Minions personas', content)
                for name in ('kevin', 'occam'):
                    path = (self.root / 'dsh/.minions/personas' / name / 'AGENTS.md' if harness == 'dsh'
                            else self.root / harness / 'personas' / (name + '.md'))
                    self.assertIn(str(path), content)
                self.assertNotIn('**Stuart (Little)**', content)
                self.assertNotIn('**(We Are Bob)**', content)
        self.assertEqual(len((self.root / 'dsh.log').read_text().splitlines()), 3)

    def test_install_does_not_implicitly_activate_a_persona(self):
        self.fake_dsh()
        self.run_cli('codex', 'claude', 'zcode', 'dsh', '--yes', '--persona', 'kevin', '--no-skills')
        for path in ('codex/AGENTS.md', 'claude/CLAUDE.md', 'zcode/AGENTS.md', 'dsh/profiles/web/cordis.patch.yml'):
            self.assertFalse((self.root / path).exists())

    def test_default_must_be_selected_even_in_dry_run(self):
        for mode in ('--yes', '--dry-run'):
            result = self.run_cli('codex', mode, '--persona', 'bob', '--default', 'kevin', success=False)
            self.assertIn('--default must name a selected', result.stderr)
            self.assertFalse((self.root / 'codex').exists())
        result = self.run_cli('codex', '--dry-run', '--persona', 'bob', '--persona', 'kevin', '--default', 'kevin')
        self.assertIn('Default: Kevin (Home Alone)', result.stdout)
        self.assertFalse((self.root / 'codex').exists())

    def test_symlinked_persona_directory_is_preserved(self):
        external = self.root / 'external'
        external.mkdir()
        home = self.root / 'codex'
        home.mkdir()
        (home / 'personas').symlink_to(external, target_is_directory=True)
        self.run_cli('codex', '--yes', '--persona', 'bob', success=False)
        self.assertEqual(list(external.iterdir()), [])

    def test_descriptions_come_from_resource_metadata(self):
        shared = cfg.catalog('codex', self.repo)
        self.assertIn('simplicity', shared[0].description)
        self.assertTrue(shared[1].description)
        self.assertEqual(shared[0].description, cfg.catalog('dsh', self.repo)[0].description)
        result = self.run_cli('codex', '--dry-run')
        self.assertIn(shared[0].description, result.stdout)
        path = self.root / 'example.md'
        for value, expected in [('plain description', 'plain description'),
                                ('"Quoted: description"', 'Quoted: description'),
                                ("'It''s concise'", "It's concise"),
                                ('>-\n  A folded\n  description', 'A folded description')]:
            path.write_text('---\nname: example\ndescription: ' + value + '\n---\nContent\n')
            self.assertEqual(cfg.resource_description(path), expected)

    def test_standalone_dsh_plugin_and_preset(self):
        self.fake_dsh()
        plugin = self.repo / 'plugins/dsh/helper'
        plugin.mkdir(parents=True)
        (plugin / 'package.json').write_text(json.dumps({'name': '@local/helper', 'description': 'A helper plugin'}))
        self.run_cli('dsh', '--yes', '--no-persona', '--no-skills', '--plugin', 'helper')
        self.assertEqual((self.root / 'dsh.log').read_text().splitlines(), [str(plugin)])
        self.assertFalse((self.root / 'dsh/AGENTS.md').exists())
        preset = self.repo / 'presets/dsh/compact'
        preset.mkdir(parents=True)
        (preset / 'package.json').write_text(json.dumps({'name': '@local/compact', 'description': 'A compact preset', 'dsh': {'bundle': {'patch': './cordis.patch.yml'}}}))
        (preset / 'cordis.patch.yml').write_text("- insert:\n    - id: preset-compact\n      name: '@deepseek-ai/dsh-agent-preset'\n      config:\n        id: compact\n")
        self.run_cli('dsh', '--yes', '--no-skills', '--preset', 'compact', '--default', 'compact')
        self.assertIn('selectedDefault: compact', (self.root / 'dsh/profiles/web/cordis.patch.yml').read_text())
        self.assertFalse((self.root / 'dsh/AGENTS.md').exists())
        self.run_cli('codex', '--yes', '--plugin', 'helper', success=False)
        destination = self.root / 'dsh/profiles/web/cordis.patch.yml'
        before = destination.read_text()
        (preset / 'cordis.patch.yml').write_text((preset / 'cordis.patch.yml').read_text().replace('id: compact', 'id: wrong'))
        self.run_cli('dsh', '--yes', '--no-skills', '--preset', 'compact', '--default', 'compact', success=False)
        self.assertEqual(destination.read_text(), before)

    def test_any_shared_persona_can_generate_a_dsh_bundle(self):
        self.fake_dsh()
        source = self.repo / 'personas/bob.md'
        source.write_text('---\nname: bob\ndescription: A helpful minion\n---\nDo good work\n')
        self.run_cli('dsh', '--yes', '--persona', 'bob', '--no-skills')
        bundle = self.root / 'dsh/.minions/personas/bob'
        manifest = json.loads((bundle / 'package.json').read_text())
        self.assertEqual(manifest['name'], '@local/dsh-bob-preset')
        self.assertEqual(manifest['description'], 'A helpful minion')
        self.assertEqual((bundle / 'AGENTS.md').read_text(), source.read_text())
        text = (bundle / 'cordis.patch.yml').read_text()
        self.assertIn('id: bob', text)
        self.assertNotIn('__PERSONA_', text)
        self.assertIn('{{model}}', text)

    def test_generated_persona_symlinks_and_unowned_files_are_preserved(self):
        self.fake_dsh()
        external = self.root / 'external'
        external.mkdir()
        parent = self.root / 'dsh/.minions'
        parent.parent.mkdir()
        parent.symlink_to(external)
        self.run_cli('dsh', '--yes', '--default', 'occam', success=False)
        self.assertEqual(list(external.iterdir()), [])
        parent.unlink()
        bundle = parent / 'personas/occam'
        bundle.mkdir(parents=True)
        (bundle / 'package.json').write_text('{"name": "my-bundle"}')
        self.run_cli('dsh', '--yes', '--default', 'occam', success=False)
        self.assertEqual((bundle / 'package.json').read_text(), '{"name": "my-bundle"}')

    def test_claude_preserves_text_matching_persona_content(self):
        home = self.root / 'claude'
        home.mkdir()
        destination = home / 'CLAUDE.md'
        destination.write_text('Use plain language\n')
        self.run_cli('claude', '--yes')
        self.assertTrue(destination.read_text().startswith('Use plain language\n'))
        self.run_cli('claude', '--yes')
        self.assertTrue(destination.read_text().startswith('Use plain language\n'))

    def test_noninteractive_banner_is_plain_text(self):
        result = self.run_cli('codex', '--dry-run')
        self.assertIn('Minions', result.stdout)
        self.assertNotIn('\x1b', result.stdout + result.stderr)
        self.assertEqual(result.stderr, '')

    def test_small_terminal_avoids_wrapping_art(self):
        with patch.dict(os.environ, {'TERM': 'xterm'}, clear=True), patch.object(cfg.shutil, 'get_terminal_size', return_value=os.terminal_size((40, 12))), patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg, 'read_key', return_value='enter'), patch.object(cfg, 'draw_screen', wraps=cfg.draw_screen) as draw, contextlib.redirect_stderr(io.StringIO()) as output:
            cfg.choose('Choose harnesses', ['Codex'], [0])
        self.assertIn('minions', output.getvalue())
        lines = draw.call_args.args[0]
        self.assertLess(len(lines), 12)
        self.assertTrue(all(len(re.sub(r'\x1b\[[0-9;]*m', '', line)) < 40 for line in lines))

    def test_selector_minion_tracks_selection_in_active_block(self):
        with patch.dict(os.environ, {'NO_COLOR': '1', 'TERM': 'xterm'}), patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg, 'read_key', side_effect=['toggle', 'enter']), patch.object(cfg, 'draw_screen', wraps=cfg.draw_screen) as draw, contextlib.redirect_stderr(io.StringIO()) as output:
            selected = cfg.choose('test', ['Codex'], [0])
        self.assertEqual(selected, [])
        frames = ['\n'.join(call.args[0]) for call in draw.call_args_list]
        self.assertIn('◉', frames[0])
        self.assertIn('▦', frames[0])
        self.assertNotIn('◉', frames[1])
        self.assertIn('○', frames[1])
        self.assertIn('Codex', frames[1])

    def test_static_selector_waits_without_timeout(self):
        with patch.dict(os.environ, {'MINIONS_NO_ANIMATION': '1'}), patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg, 'read_key', return_value='enter') as read, contextlib.redirect_stderr(io.StringIO()):
            cfg.choose('test', ['Codex'], [0])
        read.assert_called_once_with(timeout=None)

    def test_picker_multiple_personas_and_exclusive_default(self):
        labels = ['one', 'two', 'skill']
        # Toggle first persona off, move to second, enable it, and disable skill.
        with patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg, 'read_key', side_effect=['toggle', 'down', 'toggle', 'down', 'toggle', 'enter']), contextlib.redirect_stderr(io.StringIO()):
            selected = cfg.choose('test', labels, [0, 2], ['persona', 'persona', 'skill'])
        self.assertEqual(selected, [1])
        with patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg, 'read_key', side_effect=['down', 'toggle', 'enter']), contextlib.redirect_stderr(io.StringIO()):
            selected = cfg.choose('test', labels, [0], ['persona', 'preset', 'skill'])
        self.assertEqual(selected, [0, 1])
        with patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg, 'read_key', side_effect=['down', 'toggle', 'enter']), contextlib.redirect_stderr(io.StringIO()):
            selected = cfg.choose('default', labels, [0], ['default'] * 3)
        self.assertEqual(selected, [1])

    def test_picker_handles_unreported_terminal_size(self):
        output = io.StringIO()
        with patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg, 'read_key', return_value='enter'), patch.object(cfg.shutil, 'get_terminal_size', return_value=os.terminal_size((0, 0))), contextlib.redirect_stderr(output):
            cfg.choose('Choose harnesses', ['Codex'], [0])
        self.assertIn('Choose harnesses', output.getvalue())
        self.assertIn('Codex', output.getvalue())

    def test_review_scrolls_through_all_content_and_enter_approves(self):
        item = cfg.Item('skill', 'orchestrate', self.repo / 'skills/orchestrate', 'Delegate tasks')
        plan = {name: [item] for name in cfg.LABELS}
        with patch.dict(os.environ, self.env), patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg, 'read_key', side_effect=['down']*80 + ['enter']), patch.object(cfg, 'draw_screen', wraps=cfg.draw_screen) as draw, contextlib.redirect_stderr(io.StringIO()) as output:
            self.assertTrue(cfg.review(plan, 'web', navigation=(cfg.navigation_steps(list(plan)), 5)))
        frames = ['\n'.join(call.args[0]) for call in draw.call_args_list]
        text = '\n'.join(frames)
        self.assertTrue(all(label in text for label in cfg.LABELS.values()))
        self.assertIn('Delegate tasks', text)
        self.assertTrue(all('[Review]' in frame and 'Install this selection? [Y/n]' in frame for frame in frames))
        self.assertEqual(output.getvalue().count('\x1b[2J'), 1)


    def test_header_keeps_animating_in_active_picker(self):
        with patch.dict(os.environ, {'TERM': 'xterm', 'COLORTERM': 'truecolor'}, clear=True), patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg.shutil, 'get_terminal_size', return_value=os.terminal_size((80, 24))), patch.object(cfg.time, 'monotonic', side_effect=[0, 2.5]), patch.object(cfg, 'read_key', side_effect=['', 'enter']) as read, patch.object(cfg, 'draw_screen', wraps=cfg.draw_screen) as draw, contextlib.redirect_stderr(io.StringIO()):
            cfg.choose('Choose harnesses', ['Codex'], [0])
        frames = ['\n'.join(call.args[0]) for call in draw.call_args_list]
        self.assertEqual(len(frames), 2)
        self.assertNotEqual(frames[0], frames[1])
        self.assertTrue(all(cfg.SUBTITLE in frame for frame in frames))
        self.assertTrue(all(call.kwargs['timeout'] <= .1 for call in read.call_args_list))

    def test_harness_colors_are_distinct_and_consistent_throughout(self):
        item = cfg.Item('skill', 'orchestrate', self.repo / 'skills/orchestrate', 'Delegate tasks')
        plan = {name: [item] for name in cfg.LABELS}
        with patch.dict(os.environ, {'TERM': 'xterm', 'MINIONS_NO_ANIMATION': '1'}, clear=True), patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg, 'read_key', return_value='enter'), patch.object(cfg, 'ensure_link'), contextlib.redirect_stderr(io.StringIO()) as picker, contextlib.redirect_stdout(io.StringIO()) as installed:
            with patch.object(sys.stdout, 'isatty', return_value=True):
                cfg.choose('Choose harnesses', list(cfg.LABELS.values()))
                for label in cfg.LABELS.values():
                    cfg.choose(f'2 / 3  {label}: choose content', ['orchestrate'])
                cfg.summarize(plan, 'web', colored=True, stream=sys.stderr)
                cfg.install(plan, 'web')
        self.assertEqual(len(set(cfg.HARNESS_COLORS.values())), 4)
        for harness, label in cfg.LABELS.items():
            colored = f'\x1b[1;{cfg.HARNESS_COLORS[harness]}m{label}\x1b[0m'
            self.assertEqual(picker.getvalue().count(colored), 3)
            self.assertIn(colored, installed.getvalue())
        for env in ({'NO_COLOR': '1'}, {'TERM': 'dumb'}):
            with patch.dict(os.environ, env):
                self.assertEqual(cfg.harness_titles('Claude Code'), 'Claude Code')

    def test_animation_redraws_only_changed_rows_without_clearing(self):
        with patch.dict(os.environ, {'TERM': 'xterm'}, clear=True), contextlib.redirect_stderr(io.StringIO()) as output:
            previous = cfg.draw_screen(['title', 'dim crew', 'controls'])
            output.seek(0)
            output.truncate()
            cfg.draw_screen(['title', 'lit crew', 'controls'], previous)
        self.assertIn('\x1b[2;1Hlit crew', output.getvalue())
        self.assertNotIn('title', output.getvalue())
        self.assertNotIn('controls', output.getvalue())
        self.assertNotIn('\x1b[J', output.getvalue())

    def test_all_four_harnesses_fit_with_header_in_80_by_24(self):
        with patch.dict(os.environ, {'TERM': 'xterm', 'NO_COLOR': '1'}), patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg.shutil, 'get_terminal_size', return_value=os.terminal_size((80, 24))), patch.object(cfg, 'read_key', return_value='enter'), patch.object(cfg, 'draw_screen', wraps=cfg.draw_screen) as draw, contextlib.redirect_stderr(io.StringIO()):
            cfg.choose('Choose harnesses', ['Claude', 'Codex', 'dsh', 'ZCode'], [0, 1, 2, 3])
        lines = draw.call_args.args[0]
        text = '\n'.join(lines)
        self.assertTrue(all(name in text for name in ('Claude', 'Codex', 'dsh', 'ZCode')))
        self.assertIn(cfg.SUBTITLE, text)
        self.assertLess(len(lines), 24)

    def test_back_from_picker_preserves_unconfirmed_edits(self):
        with patch.dict(os.environ, self.env), patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg, 'read_key', side_effect=['toggle', 'back']), contextlib.redirect_stderr(io.StringIO()):
            selected, back = cfg.choose('Content', ['persona', 'skill'], [0, 1], allow_back=True)
        self.assertEqual(selected, [1])
        self.assertTrue(back)

    def test_harness_changes_update_route_and_preserve_content(self):
        args = cfg.argparse.Namespace(profile='web', dry_run=False, plugin=None, preset=None,
                                      persona=None, no_persona=False, skill=None, no_skills=False, default=None)
        skill_index = next(i for i, item in enumerate(cfg.catalog("codex")) if item.kind == "skill")
        choices = [[1, 3], ([skill_index], False), ([0], True), ([skill_index], True), [1], ([skill_index], False)]
        with patch.dict(os.environ, self.env), patch.object(cfg, 'choose', side_effect=choices) as choose, patch.object(cfg, 'review', return_value=True) as review:
            plan, defaults = cfg.configure(['codex'], args)
        self.assertEqual(list(plan), ['codex'])
        self.assertEqual([item.kind for item in plan['codex']], ['skill'])
        self.assertEqual(choose.call_args_list[-1].args[2], [skill_index])
        self.assertEqual(review.call_args.kwargs['navigation'], (['Harnesses', 'Codex', 'Review', 'Install'], 2))

    def test_back_navigation_clears_a_deselected_default(self):
        args = cfg.argparse.Namespace(profile='web', dry_run=False, plugin=None, preset=None,
                                      persona=['bob', 'kevin'], no_persona=False, skill=None,
                                      no_skills=True, default=None)
        items = cfg.catalog('codex')
        bob = next(i for i, item in enumerate(items) if item.name == 'bob')
        kevin = next(i for i, item in enumerate(items) if item.name == 'kevin')
        choices = [[1], ([bob, kevin], False), ([1], False),
                   ([kevin], False), ([0], False)]
        with patch.dict(os.environ, self.env), patch.object(cfg, 'choose', side_effect=choices) as choose, patch.object(cfg, 'review', side_effect=['back', True]):
            plan, defaults = cfg.configure(['codex'], args)
        self.assertEqual([item.name for item in plan['codex']], ['kevin'])
        self.assertIsNone(defaults['codex'])
        self.assertEqual(choose.call_args_list[-1].args[2], [0])

    def test_all_harnesses_fit_with_navigation_chain(self):
        with patch.dict(os.environ, self.env), patch.object(cfg, 'terminal_input', contextlib.nullcontext), patch.object(cfg.shutil, 'get_terminal_size', return_value=os.terminal_size((80, 24))), patch.object(cfg, 'read_key', return_value='enter'), patch.object(cfg, 'draw_screen', wraps=cfg.draw_screen) as draw, contextlib.redirect_stderr(io.StringIO()):
            cfg.choose('Choose harnesses', list(cfg.LABELS.values()), [0, 1, 2, 3], navigation=(['Harnesses', 'Content', 'Review', 'Install'], 0))
        lines = draw.call_args.args[0]
        self.assertLess(len(lines), 24)
        self.assertTrue(all(name in '\n'.join(lines) for name in cfg.LABELS.values()))
        self.assertIn('[Harnesses] > Content > Review > Install', '\n'.join(lines))

    def drive_terminal(self, steps):
        master, slave = pty.openpty()
        original = termios.tcgetattr(slave)
        process = subprocess.Popen([sys.executable, str(self.repo / 'assemble.py'), 'codex'],
                                   env=self.env, stdin=slave, stdout=slave, stderr=slave)
        transcript = b''
        deadline = time.monotonic() + 10
        consumed = 0
        try:
            for expected, keys in steps:
                while expected not in transcript[consumed:]:
                    if time.monotonic() > deadline:
                        self.fail(f'Terminal did not reach {expected!r}: {transcript!r}')
                    if select.select([master], [], [], 0.1)[0]:
                        transcript += os.read(master, 65536)
                consumed = transcript.index(expected, consumed) + len(expected)
                os.write(master, keys)
            while process.poll() is None:
                if time.monotonic() > deadline:
                    self.fail(f'Terminal did not finish: {transcript!r}')
                if select.select([master], [], [], 0.1)[0]:
                    transcript += os.read(master, 65536)
            restored = termios.tcgetattr(slave)
            # macOS may mark pending input while restoring canonical mode.
            restored[3] &= ~getattr(termios, 'PENDIN', 0)
            original[3] &= ~getattr(termios, 'PENDIN', 0)
            self.assertEqual(restored, original)
            return process.returncode, transcript.decode()
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            os.close(master)
            os.close(slave)

    def test_real_terminal_multiple_personas_and_default(self):
        status, transcript = self.drive_terminal([
            (b'Choose harnesses', b'\r'),
            (b'choose content', b'\r'),
            (b'choose default', b'jjj \r'),
            (b'Install this selection?', b'\r'),
        ])
        self.assertEqual(status, 0, transcript)
        for name in ('occam', 'bob', 'kevin', 'stuart'):
            self.assertTrue((self.root / 'codex/personas' / (name + '.md')).is_symlink())
        self.assertIn((self.repo / 'personas/kevin.md').read_text().strip(), (self.root / 'codex/AGENTS.md').read_text())

    def test_real_terminal_skill_only_flow(self):
        status, transcript = self.drive_terminal([
            (b'Choose harnesses', b'\r'),
            (b'choose content', b' j j j \r'),
            (b'Install this selection?', b'y\n'),
        ])
        self.assertEqual(status, 0, transcript)
        self.assertFalse((self.root / 'codex/AGENTS.md').exists())
        self.assertTrue((self.root / 'codex/skills/orchestrate').is_symlink())
        screens = transcript.split('\x1b[2J\x1b[H')[1:]
        self.assertEqual(len(screens), 4)
        self.assertIn('[Harnesses]', screens[0])
        self.assertIn('[Codex]', screens[1])
        self.assertIn('[Review]', screens[2])
        self.assertIn('[Install]', screens[3])
        self.assertNotIn('Choose harnesses', screens[1])
        self.assertNotIn('choose content', screens[2])
        self.assertLess(transcript.index('Choose harnesses'), transcript.index('choose content'))
        self.assertLess(transcript.index('choose content'), transcript.index('Install this selection?'))

    def test_real_terminal_forward_and_back_preserve_selections(self):
        status, transcript = self.drive_terminal([
            (b'Choose harnesses', b'\x1b[C'),
            (b'choose content', b' j j j \x1b[D'),
            (b'Choose harnesses', b'\r'),
            (b'choose content', b'\r'),
            (b'Install this selection?', b'b'),
            (b'choose content', b'\r'),
            (b'Install this selection?', b'y'),
        ])
        self.assertEqual(status, 0, transcript)
        self.assertFalse((self.root / 'codex/AGENTS.md').exists())
        self.assertTrue((self.root / 'codex/skills/orchestrate').is_symlink())
        self.assertEqual(transcript.count('[Harnesses]'), 2)
        self.assertEqual(transcript.count('[Review]'), 2)

    def test_real_terminal_declining_review_changes_nothing(self):
        status, transcript = self.drive_terminal([
            (b'Choose harnesses', b'\r'),
            (b'choose content', b'\r'),
            (b'choose default', b'\r'),
            (b'Install this selection?', b'n'),
        ])
        self.assertEqual(status, 0, transcript)
        self.assertIn('No changes made.', transcript)
        self.assertFalse((self.root / 'codex').exists())

    def test_real_terminal_cancel_in_animated_picker_restores_terminal(self):
        self.env.pop('NO_COLOR')
        status, transcript = self.drive_terminal([(cfg.SUBTITLE.encode(), b'q')])
        self.assertEqual(status, 130, transcript)
        self.assertIn('Choose harnesses', transcript)
        self.assertFalse((self.root / 'codex').exists())

    def test_real_terminal_cancel_restores_terminal_and_changes_nothing(self):
        status, transcript = self.drive_terminal([(b'Choose harnesses', b'q')])
        self.assertEqual(status, 130, transcript)
        self.assertFalse((self.root / 'codex').exists())


if __name__ == '__main__':
    unittest.main()
