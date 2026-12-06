#!/usr/bin/env python3
"""Read-only first-parent source delta inventory; no test execution or preservation claim."""
import json
import re
import subprocess
import sys


def main():
    if len(sys.argv) != 5:
        raise ValueError('expected repository, first-parent base, live commit, released base')
    repo, base, live, released = sys.argv[1:]
    def git(*args):
        return subprocess.check_output(['git', '-C', repo, *args], stderr=subprocess.PIPE)
    for revision in (base, live, released):
        if not re.fullmatch(r'[0-9a-f]{40}', revision):
            raise ValueError('full lowercase SHA-1 commit IDs required')
        if git('rev-parse', '--verify', revision + '^{commit}').decode().strip() != revision:
            raise ValueError('invalid commit identity')
    chain = git('rev-list', '--first-parent', live).decode().splitlines()
    if base not in chain:
        raise ValueError('base is not in live first-parent history')
    selected = list(reversed(chain[:chain.index(base)]))
    patches = []
    for commit in selected:
        parent = git('rev-parse', commit + '^1').decode().strip()
        raw = git('diff', '--no-renames', '--name-only', '-z', parent, commit, '--')
        paths = [p.decode('utf-8', 'surrogateescape') for p in raw.split(b'\0') if p]
        tests = [p for p in paths if re.search(r'(^|/)(tests?|__tests__)/|(?:^|[._-])(test|spec)(?:[._-]|$)', p, re.I)]
        patches.append({'commit': commit, 'parent': parent,
                        'subject': git('show', '-s', '--format=%s', commit).decode('utf-8', 'replace').strip(),
                        'changed_paths': paths, 'changed_test_paths': tests})
    print(json.dumps({'first_parent_base': base, 'live': live, 'comparison_commit': released,
                      'verification': 'not-run', 'patches': patches}, indent=2, ensure_ascii=True))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, subprocess.CalledProcessError, OSError) as error:
        print('inventory refused: ' + type(error).__name__ + ': ' + str(error), file=sys.stderr)
        sys.exit(1)
