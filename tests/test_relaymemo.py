from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from relaymemo import adapters, skills
from relaymemo.cli import main
from relaymemo.core import DIR, RelayError


class LocalFlow(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.git('init', '-q')
        self.git('config', 'user.name', 'RelayMemo Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        (self.root / 'feature.txt').write_text('original\n', encoding='utf-8')
        self.git('add', 'feature.txt')
        self.git('commit', '-qm', 'fixture baseline')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args], stderr=subprocess.STDOUT).decode()

    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(['--project', str(self.root), *args])
        return code, out.getvalue(), err.getvalue()

    def ok(self, *args):
        rc, out, err = self.invoke(*args)
        self.assertEqual(rc, 0, err)
        return out

    def fail(self, *args):
        rc, out, err = self.invoke(*args)
        self.assertNotEqual(rc, 0, (out, err))
        return err

    def save(self, task='my-task', summary='改了边界条件'):
        return self.ok('save', task, '--summary', summary, '--next', '补回归测试', '--ref', 'feature.txt')

    def read(self, task='my-task'):
        return json.loads(self.ok('resume', task, '--json'))

    def verify(self, code, label='unit'):
        return self.invoke('verify', 'my-task', '--label', label, '--', sys.executable, '-c', code)

    def test_basic_flow_history_and_task_isolation(self):
        self.ok('init')
        self.save()
        self.save('other', '独立任务')
        self.save(summary='新版本')
        self.assertEqual(self.read()['summary'], '新版本')
        self.assertEqual(self.read('other')['summary'], '独立任务')
        self.assertEqual(len(self.ok('history', 'my-task').splitlines()), 2)
        self.assertEqual(json.loads(self.ok('show', 'my-task', '1'))['summary'], '改了边界条件')
        self.assertEqual(len(json.loads(self.ok('list', '--json'))), 2)
        self.assertIn('补回归测试', self.ok('resume'))
        self.assertEqual(self.git('status', '--porcelain'), '')

    def test_untracked_content_change_with_same_status_triggers_drift(self):
        self.ok('init')
        f = self.root / 'untracked.txt'
        f.write_text('aaa')
        self.save()
        f.write_text('bbb')
        self.assertTrue(self.read()['drift']['workspace'])

    def test_staged_content_change_with_same_status_triggers_drift(self):
        self.ok('init')
        f = self.root / 'feature.txt'
        f.write_text('aaa')
        self.git('add', 'feature.txt')
        self.save()
        f.write_text('bbb')
        self.git('add', 'feature.txt')
        self.assertTrue(self.read()['drift']['workspace'])
        self.assertEqual(self.read()['drift']['refs'], {'feature.txt': 'changed'})

    def test_missing_reference_is_visible(self):
        self.ok('init')
        self.save()
        (self.root / 'feature.txt').unlink()
        self.assertEqual(self.read()['drift']['refs'], {'feature.txt': 'missing'})

    def test_branch_switch_and_old_check(self):
        self.ok('init')
        self.save()
        self.assertEqual(self.verify('pass')[0], 0)
        self.git('checkout', '-qb', 'other-branch')
        result = self.read()
        self.assertTrue(result['drift']['branch'])
        self.assertEqual(result['receipts'][0]['state'], 'stale')

    def test_checkout_inside_child_discovers_root(self):
        self.ok('init')
        self.save()
        child = self.root / 'deep'
        child.mkdir()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(['--project', str(child), 'resume', 'my-task']), 0)
        self.assertIn('补回归测试', out.getvalue())

    def test_pass_fails_and_no_self_claim_is_verified(self):
        self.ok('init')
        self.save(summary='我手写测试已经通过')
        self.assertEqual(self.read()['receipts'], [])
        self.assertEqual(self.verify('pass')[0], 0)
        self.assertEqual(self.read()['receipts'][0]['state'], 'passed')
        self.assertEqual(self.verify('raise SystemExit(7)')[0], 7)
        self.assertEqual(self.read()['receipts'][0]['state'], 'failed')
        self.assertEqual(self.read()['receipts'][0]['exit_code'], 7)
        self.assertEqual(len(self.read()['receipts']), 1)

    def test_new_revision_has_no_inherited_receipts(self):
        self.ok('init')
        self.save()
        self.verify('pass')
        self.save(summary='下一次交接')
        self.assertEqual(self.read()['receipts'], [])
        self.assertEqual(json.loads(self.ok('show', 'my-task', '1'))['receipts'][0]['state'], 'passed')

    def test_verify_does_not_save_command_args(self):
        self.ok('init')
        self.save()
        self.assertEqual(self.verify('# never-store-this-string')[0], 0)
        with sqlite3.connect(self.root / DIR / 'state.sqlite3') as conn:
            value, = conn.execute('SELECT data FROM receipts').fetchone()
        self.assertNotIn('never-store-this-string', value)

    def test_check_that_mutates_worktree_is_unverified(self):
        self.ok('init')
        self.save()
        self.assertEqual(self.verify("from pathlib import Path; Path('feature.txt').write_text('mutation')")[0], 0)
        self.assertEqual(self.read()['receipts'][0]['state'], 'unverified')

    def test_large_untracked_file_cannot_claim_verified(self):
        self.ok('init')
        f = self.root / 'huge.bin'
        with f.open('wb') as i:
            i.truncate(9 * 1024 * 1024)
        self.save()
        self.assertEqual(self.verify('pass')[0], 0)
        self.assertTrue(self.read()['drift']['limited'])
        self.assertEqual(self.read()['receipts'][0]['state'], 'unverified')

    def test_no_missing_check_receipt(self):
        self.ok('init')
        self.save()
        self.fail('verify', 'my-task')
        self.fail('verify', 'my-task', '--', 'non-existent-relaymemo-fixture-command')
        self.assertEqual(self.read()['receipts'], [])

    def test_credentials_are_not_saved_or_echoed(self):
        self.ok('init')
        sample = 'sk-' + '12345678901234567890'
        err = self.fail('save', 'sensitive', '--summary', sample, '--next', '不应写入')
        self.assertIn('疑似包含凭据', err)
        self.assertNotIn(sample, err)
        self.assertEqual(json.loads(self.ok('list', '--json')), [])
        self.fail('save', 'sensitive', '--summary', 'ok', '--next', '读文档', '--ref', '.env.development')
        self.fail('save', 'sensitive', '--summary', 'ok', '--next', '读文档', '--ref', '../elsewhere.txt')

    def test_symlink_references_and_state_are_not_followed(self):
        f = self.root / 'link.txt'
        try:
            f.symlink_to(self.root / 'feature.txt')
        except (OSError, NotImplementedError):
            self.skipTest('symlinks unavailable')
        self.ok('init')
        self.fail('save', 'sensitive', '--summary', 'ok', '--next', '读文档', '--ref', 'link.txt')
        state = self.root / DIR / 'state.sqlite3'
        state.unlink()
        state.symlink_to(self.root / 'feature.txt')
        self.fail('init')
        self.assertEqual((self.root / 'feature.txt').read_text(), 'original\n')

    def test_all_rule_targets_append_and_are_idempotent(self):
        original = b'# My existing work rules\r\n\r\nRun checked scripts first.\r\n'
        common = self.root / 'AGENTS.md'
        common.write_bytes(original)
        self.ok('init', '--agents', 'all')
        changed = common.read_bytes()
        self.assertTrue(changed.startswith(original))
        self.assertEqual(changed.count(adapters.START.encode()), 1)
        self.assertIn(b'\x60relaymemo list\x60', changed)
        self.assertIn('alwaysApply: true', (self.root / '.cursor/rules/relaymemo.mdc').read_text())
        self.assertIn('inclusion: always', (self.root / '.kiro/steering/relaymemo.md').read_text())
        states = json.loads(self.ok('doctor', '--json'))['agents']
        self.assertEqual(set(states), set(adapters.ADAPTERS))
        self.assertTrue(all(x['state'] == 'installed' for x in states.values()))
        self.ok('integrate', 'all')
        self.assertEqual(common.read_bytes(), changed)

    def test_dry_run_and_file_collision_do_not_write(self):
        self.assertIn('AGENTS.md', self.ok('integrate', 'codex,claude', '--dry-run'))
        self.assertFalse((self.root / 'AGENTS.md').exists())
        own = self.root / '.cursor/rules/relaymemo.mdc'
        own.parent.mkdir(parents=True)
        own.write_text('my rule')
        self.fail('integrate', 'codex,cursor')
        self.assertFalse((self.root / 'AGENTS.md').exists())
        self.assertEqual(own.read_text(), 'my rule')

    def test_copy_only_on_request(self):
        self.ok('init')
        self.save()
        with mock.patch('relaymemo.cli.copy_to_clipboard') as clipboard:
            self.ok('resume', 'my-task')
            clipboard.assert_not_called()
            self.ok('resume', 'my-task', '--copy')
            self.assertIn('补回归测试', clipboard.call_args.args[0])

    def test_non_git_project_reports_limited_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            self.root = Path(directory).resolve()
            (self.root / 'feature.txt').write_text('example')
            self.ok('init')
            self.save()
            self.assertEqual(self.verify('pass')[0], 0)
            self.assertTrue(self.read()['drift']['limited'])
            self.assertEqual(self.read()['receipts'][0]['state'], 'unverified')

    def test_project_skill_install_uses_native_paths_without_touching_rules_or_state(self):
        self.ok('skills', 'add', 'all')
        result = json.loads(self.ok('skills', 'status', '--json'))
        self.assertEqual(result['scope'], 'project')
        self.assertEqual(set(result['agents']), set(skills.ROOTS))
        self.assertTrue(all(x['state'] == 'installed' for x in result['agents'].values()))
        paths = {p.relative_to(self.root).as_posix() for p in self.root.rglob('SKILL.md')}
        self.assertEqual(paths, {f'{locations[0]}/{k}/SKILL.md' for locations in skills.ROOTS.values() for k in skills.SKILLS})
        self.assertFalse((self.root / 'AGENTS.md').exists())
        self.assertFalse((self.root / 'CLAUDE.md').exists())
        self.assertFalse((self.root / DIR).exists())
        before = {x: (self.root / x).stat().st_mtime_ns for x in paths}
        self.ok('skills', 'add', 'all')
        self.assertEqual(before, {x: (self.root / x).stat().st_mtime_ns for x in paths})

    def test_user_skill_install_preview_and_project_isolation(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pathlib.Path.home', return_value=Path(directory)):
            home = Path(directory)
            preview = self.ok('skills', 'add', 'codex,claude,antigravity', '--global', '--dry-run')
            self.assertIn('relaymemo-resume', preview)
            self.assertEqual(list(home.iterdir()), [])
            self.ok('skills', 'add', 'codex,claude,antigravity', '--global')
            for n in ('codex', 'claude', 'antigravity'):
                self.assertTrue(all((home / skills.ROOTS[n][1] / k / 'SKILL.md').is_file() for k in skills.SKILLS))
            project = json.loads(self.ok('skills', 'status', 'codex', '--json'))
            self.assertEqual(project['agents']['codex']['state'], 'missing')
            self.assertEqual(self.git('status', '--porcelain'), '')

    def test_skill_conflict_keeps_user_file_and_does_not_write_other_client(self):
        own = self.root / '.claude/skills/relaymemo-resume/SKILL.md'
        own.parent.mkdir(parents=True)
        own.write_text('my local notes')
        self.fail('skills', 'add', 'codex,claude')
        self.assertEqual(own.read_text(), 'my local notes')
        self.assertFalse((self.root / '.agents').exists())

    def test_resume_before_first_save_never_creates_state(self):
        self.fail('resume', 'my-task')
        self.fail('list')
        self.ok('skills', 'status')
        self.assertFalse((self.root / DIR).exists())

    def test_first_save_from_stdin_with_goal_acceptance_is_resumable(self):
        payload = {'summary': '初版已完成\r\n尚未自测', 'goal': '流式文本稳定',
                   'acceptance': '拆分事件不丢字符', 'next': ['添加回归测试'], 'refs': ['feature.txt']}
        with mock.patch('sys.stdin', io.StringIO(json.dumps(payload, ensure_ascii=False))):
            self.ok('save', 'my-task', '--from', '-')
        saved = self.read()
        self.assertEqual(saved['schema_version'], 1)
        self.assertEqual(saved['summary'], '初版已完成\n尚未自测')
        self.assertEqual(saved['goal'], payload['goal'])
        self.assertEqual(saved['acceptance'], payload['acceptance'])
        self.assertEqual(list(saved['at_save']['refs']), ['feature.txt'])
        card = self.ok('resume', 'my-task')
        self.assertIn(payload['goal'], card)
        self.assertIn(payload['acceptance'], card)
        self.assertEqual(self.git('status', '--porcelain'), '')

    def test_json_file_import_keeps_prior_versions_and_cannot_use_conflicting_flags(self):
        self.save()
        incoming = self.root / 'input.json'
        incoming.write_text(json.dumps({'summary': '新状态', 'next': ['验证']}), encoding='utf-8-sig')
        self.fail('save', 'my-task', '--from', str(incoming), '--next', '重复')
        self.ok('save', 'my-task', '--from', str(incoming))
        self.assertEqual(self.read()['summary'], '新状态')
        self.assertEqual(json.loads(self.ok('show', 'my-task', '1'))['summary'], '改了边界条件')

    def test_failed_first_save_does_not_create_state(self):
        for payload in ('{', '{"summary":"ok","next":[42]}', ' ' * (32 * 1024 + 1)):
            with self.subTest(size=len(payload)), mock.patch('sys.stdin', io.StringIO(payload)):
                self.fail('save', 'my-task', '--from', '-')
            self.assertFalse((self.root / DIR).exists())
        self.fail('save', 'my-task', '--summary', 'API_KEY=1234567890abcdef', '--next', '不要保存')
        self.assertFalse((self.root / DIR).exists())

    def test_incomplete_state_is_not_modified_by_first_save(self):
        folder = self.root / DIR
        folder.mkdir()
        data = folder / 'state.sqlite3'
        data.write_bytes(b'not-a-database')
        self.fail('save', 'my-task', '--summary', 'summary', '--next', 'next')
        self.assertEqual(data.read_bytes(), b'not-a-database')
        self.assertEqual([p.name for p in folder.iterdir()], ['state.sqlite3'])

    def test_reads_do_not_modify_existing_database_or_create_sidecars(self):
        self.save()
        self.verify('pass')
        folder = self.root / DIR
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()}
        self.read()
        self.ok('list')
        self.ok('history', 'my-task')
        self.ok('show', 'my-task', '1')
        self.ok('doctor')
        self.assertEqual(before, {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir()})

    def test_v01_payload_without_goal_or_acceptance_still_resumes(self):
        self.save()
        with sqlite3.connect(self.root / DIR / 'state.sqlite3') as conn:
            raw, = conn.execute('SELECT data FROM notes').fetchone()
            old = {k: v for k, v in json.loads(raw).items() if k not in ('goal', 'acceptance')}
            conn.execute('UPDATE notes SET data=?', (json.dumps(old),))
        self.assertEqual(self.read()['goal'], '')
        self.assertIn('补回归测试', self.ok('resume', 'my-task'))

    def scripted(self, replies, *args):
        with mock.patch('relaymemo.quick.interactive', return_value=True), mock.patch('builtins.input', side_effect=replies):
            return self.ok(*args)

    def test_setup_can_cancel_after_path_preview(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pathlib.Path.home', return_value=Path(directory)):
            home = Path(directory)
            self.assertIn('.claude', self.scripted(['1 2', ''], 'setup'))
            self.assertEqual(list(home.iterdir()), [])
            self.assertFalse((self.root / DIR).exists())

    def test_setup_installs_only_selected_clients_after_confirmation(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pathlib.Path.home', return_value=Path(directory)):
            home = Path(directory)
            result = self.scripted(['99', '2，3,2', 'y'], 'setup')
            self.assertIn('请输入列表里的编号', result)
            self.assertIn('用 RelayMemo 保存这次进度', result)
            self.assertEqual({p.relative_to(home).as_posix() for p in home.rglob('SKILL.md')}, {
                f'{skills.ROOTS[name][1]}/{skill}/SKILL.md' for name in ('codex', 'cursor') for skill in skills.SKILLS
            })
            self.assertEqual(self.git('status', '--porcelain'), '')
            self.assertFalse((self.root / DIR).exists())

    def test_bare_noninteractive_is_nonmutating_and_setup_gives_usage(self):
        with mock.patch('relaymemo.quick.interactive', return_value=False):
            self.assertIn('relaymemo setup', self.ok())
            self.assertIn('请在终端', self.fail('setup'))
        self.assertFalse((self.root / DIR).exists())

    def test_menu_first_save_needs_only_progress_and_next_step(self):
        self.assertIn('还没有交接', self.scripted(['1']))
        self.assertFalse((self.root / DIR).exists())
        self.assertIn('未保存', self.scripted(['2', '第一步已改', '']))
        self.assertFalse((self.root / DIR).exists())
        self.assertIn('已保存为 task-1', self.scripted(['2', '第一步已改', '补测试']))
        self.assertIn('补测试', self.scripted(['1']))
        self.assertEqual(self.read('task-1')['summary'], '第一步已改')
        self.assertEqual(self.git('status', '--porcelain'), '')

    def test_menu_can_select_task_and_copy_without_resaving(self):
        self.save()
        self.save('other', '另一个任务进展')
        with mock.patch('relaymemo.cli.copy_to_clipboard') as clipboard:
            self.scripted(['3', '2'])
            self.assertIn('改了边界条件', clipboard.call_args.args[0])
            self.assertNotIn('另一个任务进展', clipboard.call_args.args[0])
        self.assertEqual(self.read()['revision'], 1)
        self.assertEqual(self.read('other')['revision'], 2)

    def test_menu_clipboard_failure_prints_card(self):
        self.save()
        with mock.patch('relaymemo.cli.copy_to_clipboard', side_effect=RelayError('clipboard unavailable')):
            result = self.scripted(['3'])
            self.assertIn('手动复制', result)
            self.assertIn('补回归测试', result)

    def test_quick_save_preserves_explicit_fields_and_starts_new_revision(self):
        self.ok('save', 'my-task', '--summary', '原进度', '--next', '原下一步', '--goal', '原目标',
                '--acceptance', '原验收条件', '--notes', '保持公开接口', '--ref', 'feature.txt')
        self.verify('pass')
        self.scripted(['2', '', '新的进展', '新的下一步'])
        saved = self.read()
        self.assertEqual(saved['goal'], '原目标')
        self.assertEqual(saved['acceptance'], '原验收条件')
        self.assertEqual(saved['notes'], '保持公开接口')
        self.assertEqual(list(saved['at_save']['refs']), ['feature.txt'])
        self.assertEqual(saved['receipts'], [])
        self.scripted(['2', 'n', '独立探索', '读文件'])
        self.assertEqual(self.read('task-1')['notes'], '')


if __name__ == '__main__':
    unittest.main()
