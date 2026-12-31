import json, subprocess, sys, tempfile, unittest
from pathlib import Path
CLI = Path(__file__).resolve().parents[1]/"scripts/figcraft-inventory.py"
class AppRouter(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d=Path(t.name)
        self.add("app/page.ts")
    def add(self, path):
        p=self.d/path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("export default function Page() {}")
    def call(self, manifest=None):
        args=[sys.executable, str(CLI), str(self.d)]
        if manifest is not None:
            (self.d/"manifest.json").write_text(json.dumps(manifest))
            args.extend(["--manifest",str(self.d/"manifest.json")])
        return subprocess.run(args,capture_output=True,text=True)
    def urls(self):
        r=self.call()
        self.assertEqual(r.returncode,0,r.stderr)
        return [x["route"] for x in json.loads(r.stdout)["routes"]]
    def test_private_dirs(self):
        self.add("app/browse/_private/work/page.ts")
        self.assertEqual(self.urls(),["/"])
    def test_literal_private_prefix(self):
        self.add("app/%5Fpublic/page.jsx")
        self.assertEqual(self.urls(),["/","/_public"])
    def test_precedence(self):
        self.add("src/app/wrong/page.tsx")
        self.assertEqual(self.urls(),["/"])
    def test_blank_id(self):
        self.assertEqual(self.call(dict(version=1,screens=[dict(id="  ",source="app/page.ts")],baseline={})).returncode,2)
    def test_boolean_version(self):
        self.assertEqual(self.call(dict(version=True,screens=[],baseline={})).returncode,2)
    def test_mixed_screen_paths(self):
        for path in ("app//page.ts","app/page.ts/","./app/page.ts"):
            with self.subTest(path=path):
                self.assertEqual(self.call(dict(version=1,screens=[dict(id="home",source=path)],baseline={})).returncode,2)
    def test_do_not_follow_linked_src(self):
        (self.d/"app/page.ts").unlink()
        (self.d/"app").rmdir()
        self.add("fake/app/page.ts")
        (self.d/"src").symlink_to(self.d/"fake",target_is_directory=True)
        self.assertEqual(self.call().returncode,2)
