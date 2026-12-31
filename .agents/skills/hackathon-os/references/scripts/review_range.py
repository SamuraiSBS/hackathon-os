"""Inspect a recorded Git range and flag local files outside it. Never writes a diff to disk."""
import argparse
import json
import os
import re
import subprocess
import sys

def git(*args):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GIT_NO_LAZY_FETCH='1')
    proc = subprocess.run(['git', '--no-pager', '-c', 'core.fsmonitor=false', *args],
                          capture_output=True, env=env, timeout=40)
    if proc.returncode:
        raise ValueError('Git refused ' + args[0] + ' (check repository, ref and range)')
    return proc.stdout

def oid(value):
    if not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', value):
        raise ValueError('Expected the full lowercase commit ID, not a branch name or abbreviation')
    if git('rev-parse','--verify','--end-of-options',value+'^{commit}').decode().strip() != value:
        raise ValueError('Expected a commit')
    return value

def inspect(base,head,ref):
    if not ref.startswith('refs/heads/'):
        raise ValueError('Expected full local branch ref')
    git('check-ref-format', ref)
    base,head=oid(base),oid(head)
    if base == head:
        raise ValueError('Empty commit range')
    def tip(): return git('show-ref','--verify','--hash',ref).decode().strip()
    if tip() != head:
        raise ValueError('Reported commit differs from task branch')
    git('merge-base','--is-ancestor',base,head)
    args=['diff','--no-ext-diff','--no-textconv','--no-renames','--name-only','-z']
    def paths(data): return [os.fsdecode(f) for f in data.split(b'\0') if f]
    report=dict(base=base, head=head, task_ref=ref,
        changed=paths(git(*args,base,head,'--')),
        staged=paths(git(*args,'--cached','--')),
        unstaged=paths(git(*args,'--')),
        untracked=paths(git('ls-files','--others','--exclude-standard','-z','--')))
    report['current_branch']=git('rev-parse','--abbrev-ref','HEAD').decode().strip()
    report['same_checkout']=('refs/heads/'+report['current_branch']==ref and
                             git('rev-parse','HEAD').decode().strip()==head)
    if tip()!=head:
        raise ValueError('Branch moved while checking')
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('base','head','ref'): p.add_argument(name)
    a=p.parse_args()
    try:
        os.chdir(os.fsdecode(git('rev-parse','--show-toplevel').rstrip(b'\n')))
        r=inspect(a.base,a.head,a.ref)
        print(json.dumps(r,ensure_ascii=True,indent=2))
        return int(not r['same_checkout'] or any(r[k] for k in ['staged','unstaged','untracked']))
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print(str(exc),file=sys.stderr)
        return 2
if __name__=='__main__':sys.exit(main())
