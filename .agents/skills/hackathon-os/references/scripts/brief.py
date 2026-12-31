"""Extract one numbered task and its global constraints from a bounded ATX plan."""
import re
import sys
from pathlib import Path

def brief(text, number):
    if not re.fullmatch(r'[1-9][0-9]*', number):
        raise ValueError('positive integer required')
    blocks = {}
    active = None
    fence = ''
    for line in text.splitlines(keepends=True):
        raw = line.rstrip('\r\n')
        if fence:
            end = r' {0,3}' + re.escape(fence[0]) + '{' + str(len(fence)) + r',}[ \t]*'
            if re.fullmatch(end, raw):
                fence = ''
        elif m := re.match(r' {0,3}(`{3,}|~{3,})', raw):
            fence = m[1]
        elif m := re.fullmatch(r' {0,3}(#{1,3})(?:[ \t]+(.*))?', raw):
            level = len(m[1])
            title = re.sub(r'[ \t]+#+[ \t]*$', '', m[2] or '').strip()
            start = None
            if re.fullmatch(r'global[ \t]+constraints', title, re.I):
                if level != 2:
                    raise ValueError('expected ## Global Constraints')
                start = 'global'
            elif re.match(r'Task\b', title, re.I):
                task = re.fullmatch(r'Task[ \t]+([1-9][0-9]*):[ \t]+\S.*', title)
                if level != 3 or not task:
                    raise ValueError('expected ### Task N: Title')
                start = task[1]
            if start:
                if start in blocks:
                    raise ValueError('duplicate heading')
                active = start
                blocks[start] = []
            elif level <= 2 or active != 'global':
                active = None
        if active:
            blocks[active].append(line)
    if fence or number not in blocks:
        raise ValueError('unclosed fence or unknown task')
    for key in ('global', number):
        if key in blocks and not any(x.strip() and not re.match(r'^ {0,3}#{1,6}(?:\s|$)', x)
                                     for x in blocks[key][1:]):
            raise ValueError('empty constraints or task')
    return '\n'.join(''.join(blocks[k]).rstrip() for k in ('global', number) if k in blocks) + '\n'

if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit('usage: brief.py PLAN_FILE N')
    try:
        print(brief(Path(sys.argv[1]).read_text(encoding='utf-8'), sys.argv[2]), end='')
    except (ValueError, OSError) as e:
        sys.exit(str(e))
