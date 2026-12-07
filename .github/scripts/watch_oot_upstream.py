"""Classify upstream first-parent changes and persist the last completed scan."""

import ast
from dataclasses import dataclass, field
from datetime import datetime
from fnmatch import fnmatchcase
import html
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import time
from zoneinfo import ZoneInfo


ISSUE_TITLE = '上游《时之笛》更新 · '
STATE_REF = 'refs/heads/automation/oot-upstream-cursor'
STATE_FILE = 'upstream-tip'
GFX = 'games/totk/third_party/d2r_gfx/'
COLLECTOR = 'games/totk/scripts/collect_shaders.py'
SOURCE_EXTENSIONS = ('.c', '.m', '.S')
OOT_PIPELINE_HEADERS = {
    GFX + 'gfx/nvn/nvn_pso4.h',
    GFX + 'gfx/nvn/nvn_pso4_build.h',
}

WATCHED_DIRS = (
    'games/oot/', 'shared/', GFX, 'tools/deps/', 'tools/builder/', 'tools/builder_jobs/',
)
WATCHED_FILES = {
    COLLECTOR, 'build_app.py', 'update_runtime.py', 'shader_update.py',
    'tools/prebuilt.py', 'tools/launcher_source.py', 'tools/c1_bounds.py',
    'tools/macho_minos.py', 'tools/nup_title.py', 'tools/port_app/make_path.py',
}
EXCLUDED = (
    'games/oot/ios/*', 'games/oot/prebuilt/ios-arm64/*', 'games/oot/zeldaVR/*',
    'games/oot/runtime/oot_vr*', 'games/oot/scripts/make_vr_rig.py',
    'games/oot/tests/oot_vr_*', GFX + 'gfx/nvn/oot_vr_*.inc',
    'tests/test_oot_vr_*', 'tests/test_oot_bfres.*', 'tests/test_oot_gamedata.*',
    GFX + 'gfx/nvn/botw_finish.h', GFX + 'gfx/nvn/totk_fxaa_quality.h',
    GFX + 'gfx/nvn/totk_smaa.h',
)

# These entry points or helpers run on the fork's Ocarina build/update paths.
OOT_FUNCTIONS = {
    'build_app.py': {'build_oot'},
    'update_runtime.py': {'update_ocarina', 'oot_update_blocker'},
    'shader_update.py': {'update_ocarina', 'seed_variants'},
}


def watched(path):
    return (path.startswith(WATCHED_DIRS) or path in WATCHED_FILES
            or fnmatchcase(path, 'tests/test_oot_*')) and not any(
        fnmatchcase(path, pattern) for pattern in EXCLUDED
    )


def runtime_sources(root):
    """Use the desktop Makefile's translation units and its shared graphics tree."""
    oot = root / 'games/oot'
    makefile = (oot / 'Makefile').read_text()
    unit = re.compile(r'\bruntime/[\w.-]+\.(?:c|m|S)\b')
    return {
        (oot / path).resolve().relative_to(root).as_posix()
        for path in unit.findall(makefile)
    }


def gfx_unit(path):
    # GFX_SRC in games/oot/Makefile expands these directories through its d2r_gfx symlink.
    parent = str(PurePosixPath(path).parent)
    return ((parent == GFX + 'gfx/nvn' and path.endswith(SOURCE_EXTENSIONS))
            or (parent == GFX + 'gfx/tex' and path.endswith(('.c', '.m'))))


MAC_MACROS = {'TARGET_OS_IPHONE': 0, 'TARGET_OS_OSX': 1, 'GAME_OOT': 1, 'GAME_NS2': 1}
CPP_BRANCH = re.compile(r'^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b\s*(.*)')
C_COMMENTS_AND_LITERALS = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|/\*.*?\*/|//[^\n]*''', re.S)


def condition(directive, expression):
    if directive in ('ifdef', 'ifndef'):
        return directive == 'ifdef' if expression in MAC_MACROS else None
    if expression in ('0', '1'):
        return expression == '1'
    simple = re.fullmatch(r'(!)?\s*(?:defined\s*\(\s*(\w+)\s*\)|(\w+))', expression)
    if simple:
        negated, defined, value = simple.groups()
        if (name := defined or value) in MAC_MACROS:
            result = bool(defined or MAC_MACROS[name])
            return not result if negated else result
    return None


def mac_source(source):
    """Return code in branches known to be active for the macOS Ocarina build."""
    source = source.replace('\\\n', '')
    source = C_COMMENTS_AND_LITERALS.sub(
        lambda m: ' ' + '\n' * m[0].count('\n') if m[0].startswith('/') else m[0], source
    )
    branches, lines = [], []
    for line in source.splitlines():
        if match := CPP_BRANCH.match(line):
            directive, expression = match.groups()
            value = condition(directive, expression.strip())
            if directive in ('if', 'ifdef', 'ifndef'):
                branches.append((value is True, value is False))
            elif not branches:
                return None
            elif directive == 'endif':
                branches.pop()
            else:
                _, can_reach = branches[-1]
                branches[-1] = (can_reach, False) if directive == 'else' else (
                    can_reach and value is True, can_reach and value is False
                )
        elif line.strip() and all(active for active, _ in branches):
            lines.append(line.strip())
    return lines if not branches else None


def functions(source, names):
    return {node.name: ast.dump(node) for node in ast.parse(source).body
            if isinstance(node, ast.FunctionDef) and node.name in names}


def collector_logic(source):
    """Remove other games' entries from the collector's two registration tables."""
    tree = ast.parse(source)
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in ('TITLES', 'OWN_SCRIPT') and isinstance(node.value, ast.Dict)):
            entries = [(key, value) for key, value in zip(node.value.keys, node.value.values)
                       if not (isinstance(key, ast.Constant) and isinstance(key.value, str)
                               and key.value != 'oot')]
            node.value.keys = [key for key, _ in entries]
            node.value.values = [value for _, value in entries]
    return ast.dump(tree)


@dataclass
class Finding:
    sha: str
    alerts: dict[str, str] = field(default_factory=dict)
    review: dict[str, str] = field(default_factory=dict)


def classify(repo, sha, desktop_sources):
    result = Finding(sha)
    for status, path in repo.changed_paths(sha):
        if not watched(path):
            continue
        if path.startswith(('tests/', 'games/oot/tests/')):
            result.review[path] = '测试变更，未证明桌面实现发生变化'
        elif path.startswith('games/oot/') and not path.startswith('games/oot/docs/'):
            result.alerts[path] = '《时之笛》桌面源码或构建输入'
        elif path in OOT_PIPELINE_HEADERS:
            result.alerts[path] = '《时之笛》桌面版使用的 Metal 4 管线归档依赖'
        elif path in desktop_sources or gfx_unit(path):
            before, after = map(mac_source, repo.versions(sha, status, path))
            if before is not None and after is not None and before != after:
                result.alerts[path] = '桌面运行时编译单元中可确认启用的代码有变化'
            else:
                result.review[path] = '共享运行时，未确认变化位于桌面编译分支'
        elif path in OOT_FUNCTIONS or path == COLLECTOR:
            before, after = repo.versions(sha, status, path)
            try:
                if path == COLLECTOR and collector_logic(before) == collector_logic(after):
                    result.review[path] = '《时之笛》登记和收集逻辑一致'
                    continue
                if path in OOT_FUNCTIONS:
                    old, new = (functions(text, OOT_FUNCTIONS[path]) for text in (before, after))
                    changed = sorted(name for name in old.keys() | new.keys() if old.get(name) != new.get(name))
                    if changed:
                        result.alerts[path] = '《时之笛》构建或更新路径有变化（' + '、'.join(changed) + '）'
                        continue
            except SyntaxError:
                pass
            result.review[path] = '共享构建或着色器工具，未确认《时之笛》调用路径受影响'
        else:
            result.review[path] = '文档或共享候选路径，未确认桌面运行时或构建行为受影响'
    return result


def command(*args, cwd=None, data=None):
    return subprocess.run(args, cwd=cwd, input=data, capture_output=True,
                          text=True, encoding='utf-8', errors='replace', check=True).stdout


def retry_read(read, *args):
    for attempt in range(3):
        try:
            return read(*args)
        except subprocess.CalledProcessError:
            if attempt == 2:
                raise
            print(f'Read failed (attempt {attempt + 1} of 3); retrying.', file=sys.stderr)
            time.sleep(5 * (attempt + 1))


def sha40(value):
    if not re.fullmatch(r'[0-9a-f]{40}', value):
        raise ValueError('Invalid upstream checkpoint SHA')
    return value


def notified_tip(pages):
    for issues in pages:
        for issue in issues:
            if ('pull_request' not in issue and issue['user']['login'] == 'github-actions[bot]'
                    and issue['title'].startswith(ISSUE_TITLE)):
                markers = re.findall(r'^<!-- oot-upstream-tip: ([0-9a-f]{40}) -->\r?$', issue.get('body') or '', re.M)
                if len(markers) != 1:
                    raise ValueError('The latest upstream issue has no unique checkpoint')
                return markers[0]
    return None


class Repository:
    def __init__(self, directory, upstream, fork, *, fork_url=None):
        self.directory = directory
        self.upstream = upstream
        self.fork = fork
        self.fork_url = fork_url or f'https://github.com/{fork}.git'

    def git(self, *args, data=None):
        return command('git', *args, cwd=self.directory, data=data)

    def init(self):
        self.git('init', '-q')
        self.git('remote', 'add', 'upstream', f'https://github.com/{self.upstream}.git')
        self.git('config', 'remote.upstream.promisor', 'true')
        self.git('config', 'remote.upstream.partialclonefilter', 'blob:none')

    def last_notification(self):
        raw = retry_read(command, 'gh', 'api', '--method', 'GET', '--paginate', '--slurp',
                         f'repos/{self.fork}/issues', '-f', 'state=all', '-f', 'sort=created',
                         '-f', 'direction=desc', '-F', 'per_page=100')
        return notified_tip(json.loads(raw))

    def read_cursor(self):
        ref = retry_read(self.git, 'ls-remote', '--refs', self.fork_url, STATE_REF)
        if not ref:
            return None, None
        retry_read(self.git, 'fetch', '--no-tags', self.fork_url, STATE_REF)
        state_commit = self.git('rev-parse', 'FETCH_HEAD').strip()
        return state_commit, sha40(self.git('show', f'{state_commit}:{STATE_FILE}').strip())

    def scan_range(self, checkpoints):
        # Hold the first fetched tip fixed, even if upstream advances during a shallow-history retry.
        retry_read(self.git, 'fetch', '--no-tags', '--filter=blob:none', '--depth=128', 'upstream', 'refs/heads/main')
        tip = self.git('rev-parse', 'FETCH_HEAD').strip()
        selected = first_parent_range(self.git('rev-list', '--first-parent', tip).splitlines(), checkpoints)
        if selected is None and self.git('rev-parse', '--is-shallow-repository').strip() == 'true':
            retry_read(self.git, 'fetch', '--no-tags', '--filter=blob:none', '--unshallow', 'upstream', 'refs/heads/main')
            selected = first_parent_range(self.git('rev-list', '--first-parent', tip).splitlines(), checkpoints)
        if selected is None:
            raise ValueError(f'No checkpoint on the first-parent history of {tip}. Check for an upstream rewrite.')
        return *selected, tip

    def changed_paths(self, sha):
        entries = self.git('diff', '--name-status', '-z', '--no-renames', '--no-ext-diff',
                           '--no-textconv', f'{sha}^1', sha).split('\0')[:-1]
        return zip(entries[::2], entries[1::2])

    def versions(self, sha, status, path):
        return (
            '' if status == 'A' else retry_read(self.git, 'show', f'{sha}^1:{path}'),
            '' if status == 'D' else retry_read(self.git, 'show', f'{sha}:{path}'),
        )

    def publish(self, tip, owner, body):
        issue_body = self.directory / 'issue.md'
        issue_body.write_text(body, encoding='utf-8')
        return command('gh', 'issue', 'create', '--repo', self.fork, '--title', ISSUE_TITLE + tip[:12],
                       '--body-file', str(issue_body), '--assignee', owner).strip()

    def advance(self, state_commit, tip):
        # The state branch contains only the cursor. A concurrent update rejects a non-fast-forward push.
        blob = self.git('hash-object', '-w', '--stdin', data=tip + '\n').strip()
        tree = self.git('mktree', data=f'100644 blob {blob}\t{STATE_FILE}\n').strip()
        parents = ('-p', state_commit) if state_commit else ()
        commit = self.git('-c', 'user.name=github-actions[bot]',
                          '-c', 'user.email=41898282+github-actions[bot]@users.noreply.github.com',
                          'commit-tree', tree, *parents, '-m', 'Advance Ocarina upstream scan cursor').strip()
        self.git('-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential',
                 'push', self.fork_url, f'{commit}:{STATE_REF}')


def first_parent_range(chain, checkpoints):
    """The newest reachable checkpoint wins. The chain starts at the captured tip."""
    for index, commit in enumerate(chain):
        if commit in checkpoints:
            return commit, list(reversed(chain[:index]))
    return None


def commit_link(upstream, sha):
    return f'[`{sha[:12]}`](https://github.com/{upstream}/commit/{sha})'


def paths_for_summary(paths):
    return '、'.join(f'<code>{html.escape(path)}</code>（{reason}）' for path, reason in paths.items())


def watch(repo, owner, baseline, desktop_sources, log, dry_run):
    notified = repo.last_notification()
    state_commit, cursor = repo.read_cursor()
    base, commits, tip = repo.scan_range({sha for sha in (notified, cursor) if sha} or {sha40(baseline)})
    compare = f'<https://github.com/{repo.upstream}/compare/{base}...{tip}>'
    log(f'比较范围 {compare}。共扫描 {len(commits)} 个首父提交。')

    findings = [classify(repo, sha, desktop_sources) for sha in commits]
    alerts = [finding for finding in findings if finding.alerts]
    review = [finding for finding in findings if finding.review]
    for heading, findings, attribute in (
        ('确认影响桌面版的提交', alerts, 'alerts'),
        ('仅在摘要中列出的路径', review, 'review'),
    ):
        log(f'\n### {heading}\n')
        if not findings:
            log('无。')
        for finding in findings:
            log(f'- {commit_link(repo.upstream, finding.sha)} · {paths_for_summary(getattr(finding, attribute))}')

    if dry_run:
        log('\n试运行：未创建 Issue，未写入扫描游标。')
        return
    if alerts:
        body = [f'@{owner}，上游有 {len(alerts)} 项改动影响《时之笛》桌面版。', '', f'比较范围 {compare}', '']
        body.extend(f'- {commit_link(repo.upstream, finding.sha)}' for finding in alerts[:100])
        if len(alerts) > 100:
            body += ['', '其余提交见比较范围。']
        body += ['', f'<!-- oot-upstream-tip: {tip} -->', '']
        # Do not retry creation. If the response is lost, the next run recovers from the issue marker.
        url = repo.publish(tip, owner, '\n'.join(body))
        log(f'\n已创建 Issue <{url}>。')
    if cursor != tip:
        repo.advance(state_commit, tip)
        log(f'\n扫描游标已推进到 `{tip}`。')


def main():
    summary = Path(os.environ['GITHUB_STEP_SUMMARY'])

    def log(line):
        with summary.open('a', encoding='utf-8') as output:
            print(line, file=output)

    started = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%F %T')
    trigger = os.environ.get('SCHEDULE') or os.environ['GITHUB_EVENT_NAME']
    log(f'开始于 {started}（北京时间）。触发方式 `{trigger}`。\n')
    root = Path(__file__).resolve().parents[2]
    try:
        with tempfile.TemporaryDirectory(prefix='oot-upstream-', dir=os.environ['RUNNER_TEMP']) as directory:
            repo = Repository(Path(directory), os.environ['UPSTREAM'], os.environ['GITHUB_REPOSITORY'])
            repo.init()
            watch(repo, os.environ['GITHUB_REPOSITORY_OWNER'], os.environ['BASELINE'],
                  runtime_sources(root), log, dry_run=os.environ.get('DRY_RUN') == 'true')
    except subprocess.CalledProcessError as error:
        print(error.stderr, file=sys.stderr)
        sys.exit(f'Upstream monitor command failed (exit {error.returncode}).')
    except ValueError as error:
        sys.exit(str(error))


if __name__ == '__main__':
    main()
