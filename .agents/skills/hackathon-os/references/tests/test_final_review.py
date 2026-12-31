from pathlib import Path
import subprocess, sys, tempfile, unittest
S=Path(__file__).resolve().parents[1]/'scripts'
sys.path.insert(0,str(S))
from brief import brief

class BoundaryTest(unittest.TestCase):
    work="### Task 1: One\nStep 1\n### Task 2: Two\nStep 2\n"
    def test_nested_constraints(self):
        source="## Global Constraints\n### Storage\nNo writes\n### Quality\nTest\n"+self.work
        text=brief(source,'2')
        self.assertIn('No writes',text)
        self.assertIn('Test',text)
        self.assertNotIn('Step 1',text)
    def test_closing_hashes(self):
        text=brief("## Global Constraints ##\nNo writes\n"+self.work,'1')
        self.assertIn('No writes',text)
    def test_blank_constraints(self):
        for part in ('','### Scope\n','  \n'):
            with self.assertRaises(ValueError):brief('## Global Constraints\n'+part+self.work,'2')
    def test_duplicate_cli_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'plan.md'
            p.write_text(self.work+self.work)
            result=subprocess.run([sys.executable,str(S/'brief.py'),str(p),'1'],capture_output=True)
            self.assertNotEqual(result.returncode,0)
            self.assertFalse(result.stdout)
            self.assertEqual(list(Path(d).iterdir()),[p])
    def test_nested_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            (d/'app').mkdir()
            (d/'outside').mkdir()
            (d/'outside/page.tsx').write_text('example')
            (d/'app/sub').symlink_to(d/'outside',target_is_directory=True)
            r=subprocess.run([sys.executable,str(S/'figcraft-inventory.py'),tmp],capture_output=True)
            self.assertEqual(r.returncode,2,r.stdout)
            self.assertIn(b'Symlink',r.stderr)
