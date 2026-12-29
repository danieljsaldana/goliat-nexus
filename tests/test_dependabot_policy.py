import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('policy', ROOT / '.github/actions/dependabot-policy/policy.py')
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)
BASE, HEAD = 'a' * 40, 'b' * 40
BRANCH = 'dependabot/npm_and_yarn/apps/certificates/npm-security-example'
LOCK = 'apps/certificates/package-lock.json'


def dependency(name='axios', version='1.23.0', kind=None):
    fields = [f'- dependency-name: {name}', f'  dependency-version: {version}', '  dependency-type: indirect']
    if kind is not None:
        fields.append(f'  update-type: {kind}')
    return '\n'.join(fields)


def commit(*updates, paths=(LOCK,)):
    block = '\n'.join(updates or [dependency()])
    return {
        'sha': HEAD, 'parents': [{'sha': BASE}], 'author': {'login': policy.BOT},
        'commit': {'verification': {'verified': True},
                   'message': f'Bump dependency\n\n---\nupdated-dependencies:\n{block}\n...\n\nSigned-off-by: bot'},
        'files': [{'status': 'modified', 'filename': path} for path in paths],
    }


def npm(version, **others):
    packages = {'': {'name': 'demo'}, 'node_modules/axios': {'version': version}}
    packages.update({'node_modules/' + k: {'version': v} for k, v in others.items()})
    return {'lockfileVersion': 3, 'packages': packages}


class DependabotPolicyTests(unittest.TestCase):
    def check(self, data, before, after, expected, branch=BRANCH):
        read = Mock(side_effect=lambda path, sha: json.dumps(before if sha == BASE else after))
        allowed, reason = policy.classify(data, branch, BASE, read)
        self.assertEqual(allowed, expected, reason)
        return read

    def test_46_indirect_minor_drops_a_transitive_package(self):
        previous = npm('1.21.0', **{'proxy-from-env': '2.1.0'})
        previous['packages']['node_modules/axios']['dependencies'] = {'proxy-from-env': '^2.1.0'}
        read = self.check(commit(), previous, npm('1.23.0'), True)
        self.assertEqual([c.args for c in read.call_args_list], [(LOCK, BASE), (LOCK, HEAD)])

    def test_group_across_directories_counts_each_target(self):
        data = commit(dependency(), dependency(), paths=('package-lock.json', LOCK))
        self.check(data, npm('1.22.9'), npm('1.23.0'), True)
        data['files'].pop()
        self.check(data, npm('1.22.9'), npm('1.23.0'), False)

    def test_mixed_group_checks_explicit_and_inferred_versions_together(self):
        data = commit(dependency(), dependency('lib', '4.0.2', policy.PATCH))
        self.check(data, npm('1.22.0', lib='4.0.1'), npm('1.23.0', lib='4.0.2'), True)
        self.check(data, npm('1.22.0', lib='3.9.9'), npm('1.23.0', lib='4.0.2'), False)
        self.check(data, npm('1.22.0'), npm('1.23.0'), False)

    def test_every_nested_installation_must_be_compatible(self):
        name = 'lib/node_modules/axios'
        before, after = npm('1.22.0', **{name: '0.27.0'}), npm('1.23.0', **{name: '1.23.0'})
        self.check(commit(), before, after, False)
        self.check(commit(), npm('1.22.0', **{name: '1.21.0'}), after, True)

    def test_bun_scoped_package_and_trailing_commas(self):
        data = commit(dependency('"@scope/lib"', '3.2.1'), paths=('bun.lock',))
        lock = r'{"lockfileVersion":2,"packages":{"parent/@scope/lib":["@scope/lib@3.2.1","x,]",{},],},}'
        read = lambda path, sha: lock.replace('3.2.1', '3.2.0') if sha == BASE else lock
        self.assertTrue(policy.classify(data, 'dependabot/bun/security', BASE, read)[0])
        self.assertEqual(policy.lockfile(lock, True)[1]['parent/@scope/lib'][1], 'x,]')
        self.assertFalse(policy.classify(data, BRANCH, BASE, read)[0])
        major = lambda path, sha: lock.replace('3.2.1', '2.9.9') if sha == BASE else lock
        self.assertFalse(policy.classify(data, 'dependabot/bun/security', BASE, major)[0])

    def test_bun_minor_can_drop_a_transitive_package(self):
        data = commit(paths=('bun.lock',))
        before = {'lockfileVersion': 2, 'packages': {
            'axios': ['axios@1.21.0', '', {'dependencies': {'proxy-from-env': '^2.1.0'}}, 'checksum'],
            'proxy-from-env': ['proxy-from-env@2.1.0', '', {}, 'checksum'],
        }}
        after = {'lockfileVersion': 2, 'packages': {'axios': ['axios@1.23.0', '', {}, 'checksum']}}
        self.check(data, before, after, True, 'dependabot/bun/security')

    def test_explicit_types_preserve_other_ecosystems_without_file_reads(self):
        for kind, allowed in ((policy.MINOR, True), (policy.PATCH, True),
                              ('version-update:semver-major', False), ('unknown', False), ('', False)):
            with self.subTest(kind=kind):
                data = commit(dependency('actions/checkout', '7.0.2', kind), dependency(kind=policy.PATCH))
                read = self.check(data, {}, {}, allowed, 'dependabot/github_actions/compatible')
                read.assert_not_called()
        self.check(commit(), {}, {}, False, 'dependabot/terraform/provider').assert_not_called()

    def test_major_explicitly_declared_never_falls_back(self):
        data = commit(dependency(), dependency('lib', '1.5.0', 'version-update:semver-major'))
        self.check(data, npm('1.22.0', lib='1.4.0'), npm('1.23.0', lib='1.5.0'), False).assert_not_called()

    def test_reject_major_downgrade_prerelease_and_target_mismatch(self):
        for previous, version in [('0.9.9', '1.23.0'), ('1.24.0', '1.23.0'), ('1.23.0', '1.23.0'),
                                  ('1.21.0', '1.22.0'), ('1.22.0-beta.2', '1.23.0'), ('1.2', '1.23.0')]:
            with self.subTest(previous=previous, version=version):
                self.check(commit(), npm(previous), npm(version), False)
        self.check(commit(dependency(version='1.23.0-rc.1')), npm('1.0.0'), npm('1.23.0-rc.1'), False)

    def test_extra_changes_and_ambiguous_lockfiles_are_manual(self):
        for before, after in [
            (npm('1.22.0', lib='4.0.1'), npm('1.23.0', lib='4.0.2')),
            (npm('1.22.0', lib='1.0.0'), npm('1.23.0')),
            (npm('1.22.0'), npm('1.23.0', lib='4.0.1')),
            (npm('1.22.0'), dict(npm('1.23.0'), extra=True)),
            ({'lockfileVersion': 1}, npm('1.23.0')),
        ]:
            self.check(commit(), before, after, False)
        for text in ['x', '{}', '{"packages": {}, "packages": {}}']:
            self.assertFalse(policy.classify(commit(), BRANCH, BASE, lambda *args: text)[0])

    def test_no_out_of_scope_reads(self):
        for paths in [(), ('package.json', LOCK), ('../package-lock.json',), ('bun.lock',),
                      ('tools/script.py', LOCK), ('package-lock.json?ref=other',), (LOCK,) * 21]:
            self.check(commit(paths=paths), {}, {}, False).assert_not_called()
        for field in ['added', 'removed', 'renamed']:
            data = commit()
            data['files'][0]['status'] = field
            self.check(data, {}, {}, False).assert_not_called()
        data = commit()
        data['parents'][0]['sha'] = 'f' * 40
        self.check(data, {}, {}, False).assert_not_called()

    def test_unsigned_wrong_author_or_malformed_metadata(self):
        for change in ['author', 'unsigned', 'duplicate', 'missing', 'incomplete', 'unknown-field', 'second-block']:
            data = commit(dependency(kind=policy.MINOR))
            c = data['commit']
            if change == 'author':
                data['author'] = None
            elif change == 'unsigned':
                c['verification']['verified'] = False
            elif change == 'duplicate':
                c['message'] = c['message'].replace('\n...', '\n  update-type: version-update:semver-patch\n...')
            elif change == 'missing':
                c['message'] = dependency(kind=policy.PATCH)
            elif change == 'incomplete':
                c['message'] = c['message'].replace('\n...', '')
            elif change == 'unknown-field':
                c['message'] = c['message'].replace('update-type:', 'update-types:')
            else:
                c['message'] += '\n' + c['message']
            self.check(data, {}, {}, False).assert_not_called()

    def test_scheduled_review_uses_only_same_repository_bot_heads_and_cannot_enable_single_merge(self):
        repo = 'example/site'
        pr = {'user': {'login': policy.BOT}, 'draft': False,
              'head': {'sha': HEAD, 'ref': BRANCH, 'repo': {'full_name': repo}}}
        pulls = [pr, dict(pr, draft=True), dict(pr, user={'login': 'someone'}),
                 dict(pr, head=dict(pr['head'], repo=None))]
        with tempfile.TemporaryDirectory() as folder:
            out, summary = Path(folder, 'out'), Path(folder, 'summary')
            with patch.dict(os.environ, SCAN_OPEN='true', GITHUB_SHA=BASE, GITHUB_REPOSITORY=repo,
                            GITHUB_OUTPUT=str(out), GITHUB_STEP_SUMMARY=str(summary)), \
                    patch.object(policy, 'api', side_effect=[pulls, commit(dependency(kind=policy.PATCH))]):
                policy.main()
            self.assertEqual(out.read_text().splitlines(), ['eligible=false', f'eligible-shas=["{HEAD}"]'])
            self.assertIn('verified in signed metadata', summary.read_text())
