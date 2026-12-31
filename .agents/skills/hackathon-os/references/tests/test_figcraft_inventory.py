import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / 'scripts/figcraft-inventory.py'

class InventoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.add('src/app/(account)/users/[id]/page.tsx', 'profile')
        self.add('src/app/page.tsx', 'home')
        self.add('src/components/shared.tsx', 'shared')
        self.add('src/app/globals.css', 'styles')

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, path, value):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(CLI), str(self.root), *args], capture_output=True, text=True)

    def manifest(self, value):
        path = self.root / 'manifest.json'
        path.write_text(json.dumps(value))
        return path

    def test_discovers_group_and_dynamic_routes_without_writing(self):
        before = sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*'))
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual([(x['route'], x['source']) for x in report['routes']], [('/', 'src/app/page.tsx'), ('/users/[id]', 'src/app/(account)/users/[id]/page.tsx')])
        self.assertIn('не', report['limitation'].lower())
        self.assertEqual(before, sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*')))

    def test_exact_page_filenames_only(self):
        for name in ('page.test.tsx', 'page.stories.tsx', 'page.d.ts', 'page.mdx'):
            self.add('src/app/' + name, 'other')
        (self.root / 'src/app/page.js').mkdir()
        expected = {'src/app/page.tsx', 'src/app/(account)/users/[id]/page.tsx'}
        for ext in ('js', 'jsx', 'ts'):
            source = f'src/app/{ext}/page.{ext}'
            self.add(source, 'route')
            expected.add(source)
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertCountEqual([r['source'] for r in json.loads(result.stdout)['routes']], expected)

    def test_reports_missing_unknown_and_changed_shared_sources(self):
        digest = hashlib.sha256(b'shared').hexdigest()
        path = self.manifest({'version': 1, 'screens': [{'id': 'home', 'source': 'src/app/page.tsx'}, {'id': 'old', 'source': 'src/app/gone/page.tsx'}], 'baseline': {'src/components/shared.tsx': digest, 'src/app/globals.css': '0' * 64}})
        result = self.run_cli('--manifest', str(path))
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['unmapped_routes'], ['src/app/(account)/users/[id]/page.tsx'])
        self.assertEqual(report['unknown_screen_sources'], ['src/app/gone/page.tsx'])
        self.assertEqual(report['changed_sources'], ['src/app/globals.css'])
        self.assertEqual(report['unchanged_sources'], ['src/components/shared.tsx'])

    def test_rejects_escaping_and_symlink_paths_without_reading_them(self):
        (self.root / 'outside').symlink_to('/etc/passwd')
        for source in ('../outside', 'outside', '/etc/passwd', 'src/../outside'):
            with self.subTest(source=source):
                path = self.manifest({'version': 1, 'screens': [], 'baseline': {source: '0' * 64}})
                result = self.run_cli('--manifest', str(path))
                self.assertEqual(result.returncode, 2)
                self.assertIn('path', result.stderr.lower())

    def test_reports_unsupported_project(self):
        with tempfile.TemporaryDirectory() as root:
            result = subprocess.run([sys.executable, str(CLI), root], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn('не поддерж', result.stderr.lower())

    def test_multiple_states_can_share_one_route(self):
        digest = hashlib.sha256(b'home').hexdigest()
        profile = hashlib.sha256(b'profile').hexdigest()
        path = self.manifest({'version': 1, 'screens': [
            {'id': 'home-ready', 'source': 'src/app/page.tsx'},
            {'id': 'home-empty', 'source': 'src/app/page.tsx'},
            {'id': 'profile', 'source': 'src/app/(account)/users/[id]/page.tsx'}],
            'baseline': {'src/app/page.tsx': digest, 'src/app/(account)/users/[id]/page.tsx': profile}})
        result = self.run_cli('--manifest', str(path))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_component_screen_can_map_to_route_without_false_unknown(self):
        home = 'src/app/page.tsx'
        modal = 'src/components/shared.tsx'
        profile = 'src/app/(account)/users/[id]/page.tsx'
        path = self.manifest({'version': 1, 'screens': [
            {'id': 'modal', 'source': modal, 'route_source': home},
            {'id': 'profile', 'source': profile}],
            'baseline': {home: hashlib.sha256(b'home').hexdigest(),
                         modal: hashlib.sha256(b'shared').hexdigest(),
                         profile: hashlib.sha256(b'profile').hexdigest()}})
        result = self.run_cli('--manifest', str(path))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['unknown_screen_sources'], [])
        self.assertEqual(report['unmapped_routes'], [])

    def test_missing_baseline_source_is_reported(self):
        path = self.manifest({'version': 1, 'screens': [], 'baseline': {'src/deleted.css': '0' * 64}})
        result = self.run_cli('--manifest', str(path))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)['missing_sources'], ['src/deleted.css'])

if __name__ == '__main__':
    unittest.main()
