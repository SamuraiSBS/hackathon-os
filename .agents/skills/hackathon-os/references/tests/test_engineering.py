from pathlib import Path
import unittest,sys,subprocess,tempfile,json,os
S=Path(__file__).resolve().parents[1]/'scripts'
sys.path.insert(0,str(S))
from brief import brief
class BriefTests(unittest.TestCase):
    def setUp(self):
        self.data="## Global Constraints\nOFFLINE\n## Work\n### Task 1: Data\ntext\n### Task 10: UI\nscreen\n## Notes\nother\n"
    def test_context(self):
        self.assertEqual(brief(self.data,'1'),'## Global Constraints\nOFFLINE\n### Task 1: Data\ntext\n')
    def test_duplicate(self):
        with self.assertRaises(ValueError):brief(self.data+'### Task 1: Again\nextra','1')
    def test_bad_number(self):
        for n in ['','0','01','.*','-1','3']:
            with self.assertRaises(ValueError):brief(self.data,n)
    def test_fence(self):
        for f in ['~~~','```']:
            sample=self.data.replace('text',f+'\n### Task 2: Example\n'+f+'\ntext')
            self.assertIn('Example',brief(sample,'1'))
            with self.assertRaises(ValueError):brief(sample,'2')
    def test_no_truncation(self):
        with self.assertRaises(ValueError):brief(self.data+'~~~\n','10')
    def test_template(self):
        self.assertIn('Task 1:',brief((S.parent/'templates/IMPLEMENTATION-PLAN.md').read_text(),'1'))

class RangeTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d=Path(t.name)
        self.env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1',GIT_AUTHOR_NAME='QA',GIT_COMMITTER_NAME='QA',GIT_AUTHOR_EMAIL='qa@example.invalid',GIT_COMMITTER_EMAIL='qa@example.invalid')
        self.git('init','-q','-b','trial')
        for file in ['base','one','two words']:
            (self.d/file).write_text(file)
            self.git('add','--',file)
            self.git('commit','-qm','fixture')
        self.base=self.git('rev-parse','HEAD~2')
        self.tip=self.git('rev-parse','HEAD')
    def git(self,*args):
        return subprocess.check_output(['git',*args],cwd=self.d,env=self.env,text=True).strip()
    def probe(self,head=None,ref='refs/heads/trial',base=None):
        return subprocess.run([sys.executable,str(S/'review_range.py'),base or self.base,head or self.tip,ref],cwd=self.d,env=self.env,capture_output=True,text=True,timeout=15)
    def test_range(self):
        r=self.probe()
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout)['changed'],['one','two words'])
    def test_branch(self):
        for h in ['HEAD',self.tip[:9],self.git('rev-parse','HEAD~1')]:
            self.assertEqual(self.probe(h).returncode,2)
        for ref in ['trial','refs/heads/missing','refs/tags/trial']:
            self.assertEqual(self.probe(ref=ref).returncode,2)
    def test_empty(self):self.assertEqual(self.probe(base=self.tip).returncode,2)
    def test_local(self):
        for f in ('one','base','misc'): (self.d/f).write_text('x')
        self.git('add','base')
        r=self.probe();self.assertEqual(r.returncode,1)
        report=json.loads(r.stdout)
        for k,name in [('staged','base'),('unstaged','one'),('untracked','misc')]:
            self.assertEqual(report[k],[name])
    def test_other_tree(self):
        self.git('switch','-qc','separate')
        r=self.probe();self.assertEqual(r.returncode,1)
        self.assertFalse(json.loads(r.stdout)['same_checkout'])
