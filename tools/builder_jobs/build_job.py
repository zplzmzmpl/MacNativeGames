"""Run Launcher builds and updates, streaming progress events and saving subprocess output."""
import json
import os
import plistlib
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time

from tools.builder import progress as parse
from tools.builder_jobs import history, repo, shared
from tools.builder_jobs.events import Emitter
from tools.builder_jobs.text import t

LOGS = Path.home() / 'Library/Logs/MacNativeGames'   # tests replace it with a temporary folder
_FAILURE_LOG = re.compile(r'(?:full output: |(?:the reason is in |see )(?=/|~/))', re.IGNORECASE)
_LOG_END = re.compile(r'\.log(?=$|[\s);,]|\.(?=\s|$))', re.IGNORECASE)
_COUNT = re.compile(r'(?<![\d/.])(\d{1,9}) ?/ ?(\d{1,9})(?![\d/.])')   # 'prepared 16590/25787' in a step's log


def failure_log(line):
    """Find the log named in an error, including paths with spaces or '.log' in a folder name."""
    for marker in _FAILURE_LOG.finditer(line):
        for ending in reversed(list(_LOG_END.finditer(line, marker.end()))):
            try:
                path = repo.REPO / Path(line[marker.end():ending.end()]).expanduser()
                if path.is_file():
                    return str(path)
            except (OSError, RuntimeError, ValueError):
                continue
    return None


class Refused(Exception):
    pass


def express_plan(app, python=sys.executable, work=None, quick=False, *, check_current=False):
    """A quick update can rebuild the title shaders without a full build when the shader chain changes."""
    from tools.builder_jobs.installed import plan
    if quick:
        return plan(app, python, work, env={**os.environ, 'OOT_SHADERS': 'title'})
    return plan(app, python, work, check_current=check_current)


def command(request, python=sys.executable):
    """Return (script, arguments, work folder, app path, kind, game) for a build or an update."""
    if update := request.get('update'):
        from tools.builder_jobs.installed import OOT_BUNDLE
        app = Path(update).expanduser()
        try:
            info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
        except (OSError, ValueError):
            info = {}
        if info.get('CFBundleIdentifier') != OOT_BUNDLE:
            raise Refused(t('this fork updates only Ocarina of Time', '本仓库只更新时之笛'))
        if request.get('shaders'):
            plan = express_plan(app, python)
            if not plan.get('work'):
                raise Refused(plan.get('reason') or t('the app records no work folder', '这个 App 没有记录工作文件夹'))
            return repo.SHADER_UPDATE, [str(app)], Path(plan['work']), app, 'shaders', plan.get('game')
        work_override = request.get('work')
        plan = express_plan(app, python, work_override, quick=bool(request.get('quick')), check_current=not work_override)
        kind = plan['kind']
        if kind == 'full':
            raise Refused(t(f'This app needs a full build. {plan["reason"]}. Import the game files on the Build page.',
                            f'需要完整打包。{plan["reason"]}。请在打包页导入游戏文件。'))
        if kind not in ('express', 'fast'):
            raise Refused(plan['reason'])
        argv = [str(app)]
        if kind == 'fast':
            argv.append('--seed')
        if work_override:
            argv.extend(['--work', str(work_override)])
        return repo.UPDATE_RUNTIME, argv, Path(plan['work']), app, kind, plan.get('game')

    b = repo.build_app()
    plan = request['plan']
    if plan.get('blocks'):
        raise Refused(plan['blocks'][0])
    if plan.get('game') not in repo.GAMES or not plan.get('base'):
        raise Refused(t('no game to build', '没有要打包的游戏'))
    platform = request.get('platform', 'macos')
    if platform != 'macos':
        raise Refused(t('this builder makes Mac apps so far', '这个打包器目前只打 Mac 包'))
    out = Path(request['app']).expanduser() if request.get('app') else \
        Path(request['output_dir']).expanduser() / f'{repo.GAMES[plan["game"]]}.app'
    work_root = (request.get('work_root') or '').strip()
    try:
        work = b.default_work(out, plan['game'])[0] if out.is_dir() or not work_root else Path(work_root).expanduser() / plan['game']
    except b.BuildError as error:
        raise Refused(str(error)) from None
    from tools.builder_jobs import code_mods
    home = Path(os.environ.get('MNG_HOME') or Path.home())
    if out.is_dir() and not code_mods.pending(plan, home, out):
        up = express_plan(out, python, quick=bool(request.get('quick')))
        if up['kind'] in ('express', 'fast') and up.get('game') == plan['game']:
            return (repo.UPDATE_RUNTIME, [str(out)] + (['--seed'] if up['kind'] == 'fast' else []), Path(up['work']), out,
                    up['kind'], plan['game'])
    argv = [plan['base']]
    if plan.get('update'):
        argv += ['--update', plan['update']]
    for dlc in plan.get('dlc') or []:
        argv += ['--dlc', dlc]
    if plan.get('fonts'):
        argv += ['--shared-fonts', plan['fonts']]
    argv += ['--work', str(work), '-o', str(out)]
    return repo.BUILD_APP, argv, work, out, 'full', plan['game']


class Steps:
    """The logs build_app.py starts in <work>/logs after `since`, in the order they start."""

    def __init__(self, logs, since):
        self.logs, self.since, self.seen, self.counted = Path(logs), since, {}, {}

    def poll(self, now):
        try:
            entries = list(os.scandir(self.logs))
        except OSError:
            return self.ordered()
        for e in entries:
            if e.name.endswith('.log') and e.name not in self.seen:
                try:
                    if e.stat().st_mtime >= self.since:
                        self.seen[e.name] = now
                except OSError:
                    pass
        return self.ordered()

    def ordered(self):
        return [(n[:-4], t) for n, t in sorted(self.seen.items(), key=lambda kv: kv[1])]

    def count(self, name):
        """Keep the last progress counter even when later log lines push it out of the tail."""
        try:
            with open(self.logs / f'{name}.log', 'rb') as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 4096))
                tail = f.read().decode(errors='replace')
        except OSError:
            return self.counted.get(name)
        for m in reversed(list(_COUNT.finditer(tail))):
            done, total = int(m.group(1)), int(m.group(2))
            if 2 <= total and done <= total:
                self.counted[name] = done, total
                break
        return self.counted.get(name)


def stay_awake(pid):
    """Tie the idle sleep assertion to the build process so it expires even if the Launcher exits."""
    try:
        return subprocess.Popen(['/usr/bin/caffeinate', '-i', '-w', str(pid)], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return None


QUICK_GAMES = {'oot'}


def job_env(request, game):
    env = dict(os.environ)
    if request.get('quick'):
        if game not in QUICK_GAMES:
            raise Refused(t('a quick start is only for Ocarina of Time so far', '快速启动目前只支持时之笛'))
        env['OOT_SHADERS'] = 'title'
    return env


def with_open_fonts(argv, emit, make=None):
    """Supply the cached Noto fonts only when the request has no explicit font source."""
    if '--firmware' in argv or '--shared-fonts' in argv:
        return argv
    if make is None:
        from tools.deps.open_fonts import open_fonts as make
    emit('log', text=t('making the system fonts from open-source Noto fonts (downloaded once for this Mac)',
                       '正在用开源 Noto 字体制作系统字体（这台 Mac 只下载一次）'))
    try:
        folder = Path(make())
    except Exception as e:   # tools/deps DepsError (a download or fontTools step), or an OSError
        raise Refused(t(f'the open-source fonts could not be made: {e}', f'开源字体没做成：{e}')) from None
    at = argv.index('--work')
    return argv[:at] + ['--shared-fonts', str(folder)] + argv[at:]


def run(request, emit, history_dir, python=sys.executable, script=None, record=None):
    chosen, argv, work, out, kind, game = command(request, python)
    env = job_env(request, game)
    if record is not None:   # the shared record names the job for a window that did not start it (shared.py)
        shared.describe(record, game=game, app=str(out), kind=kind)
    home = Path(os.environ.get('MNG_HOME') or Path.home())
    record_mods = None
    if kind == 'full' and script is None:   # a real build (tests pass a script of their own): the Mods page's code patches
        from tools.builder_jobs import code_mods
        extra, record_mods = code_mods.compose(request.get('plan') or {}, home)
        if extra:
            at = argv.index('--work')
            argv = argv[:at] + extra + argv[at:]
    # each kind of update has its own measured history: an express update takes minutes, a full build much longer
    record = history.record_path(history_dir, game, ('macos-quick' if request.get('quick') else
                                                      'macos' if kind == 'full' else f'macos-{kind}'))
    estimator = history.Estimator(history.load(record))
    start = time.time()
    LOGS.mkdir(parents=True, exist_ok=True)
    keep = LOGS / f'builder-app-{game}-{time.strftime("%Y%m%d-%H%M%S")}.log'
    real_build = script is None   # tests pass a script of their own: nothing of theirs goes into the Launcher's list
    script = script or chosen
    if kind == 'full' and (request.get('plan') or {}).get('open_fonts'):
        argv = with_open_fonts(argv, emit)
    emit('plan', game=game, app=str(out), work=str(work), log=str(keep), measured=estimator.last is not None,
         command=[str(script), *argv], kind=kind, steps_last=len(estimator.last) if estimator.last else None)
    proc = subprocess.Popen([python, '-u', str(script), *argv], cwd=repo.REPO, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors='replace', start_new_session=True, env=env)
    awake = stay_awake(proc.pid)
    cancelled = threading.Event()

    def cancel(*_):
        if cancelled.is_set() or proc.poll() is not None:
            return
        cancelled.set()
        emit('cancelling')
        try:
            os.killpg(proc.pid, signal.SIGINT)
        except ProcessLookupError:
            return
        def kill():
            try:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:   # it ended between the poll and the signal
                pass
        threading.Timer(10, kill).start()
    previous = {s: signal.signal(s, cancel) for s in (signal.SIGINT, signal.SIGTERM)}
    steps = Steps(work / 'logs', start - 1)
    state = {'stage': 1, 'step': None, 'reported': 0, 'done': False}

    def new_steps(now):
        """Report every step started since the last call, in order; the steps of one poll can be several."""
        seen = steps.poll(now)
        for i in range(state['reported'], len(seen)):
            emit('step', name=seen[i][0], index=i + 1)
        state['reported'] = len(seen)
        state['step'] = seen[-1][0] if seen else None
        return seen

    def tick():
        last = 0
        while not state['done']:
            now = time.time()
            seen = new_steps(now)
            if now - last >= 1:
                last = now
                since = now - seen[-1][1] if seen else 0
                counted = steps.count(state['step']) if state['step'] else None
                fraction, left, measured, step_left = estimator.update(state['step'], since, state['stage'], counted)
                emit('progress', fraction=round(fraction, 4), left=None if left is None else round(left),
                     elapsed=round(now - start), measured=measured,
                     step_done=counted and counted[0], step_total=counted and counted[1],
                     step_left=None if step_left is None else round(step_left))
            time.sleep(0.25)
    ticker = threading.Thread(target=tick, daemon=True)
    ticker.start()
    error, failed_log = [], None
    try:
        with keep.open('w') as log:
            for line in proc.stdout:
                log.write(line)
                log.flush()
                event = parse.parse_line(line)
                if isinstance(event, parse.Stage):
                    state['stage'] = event.index
                    emit('stage', index=event.index, total=event.total, name=event.name, text=event.text)
                elif isinstance(event, parse.Failure) or error:
                    error.append(event.text if isinstance(event, parse.Failure) else line.rstrip('\n'))
                    if not failed_log:
                        failed_log = failure_log(line)
                else:
                    emit('log', text=getattr(event, 'text', line.rstrip('\n')))
        code = proc.wait()
    finally:
        state['done'] = True
        if awake:   # it has left with the build, or leaves now
            awake.terminate()
            awake.wait()
        ticker.join(timeout=3)
        new_steps(time.time())   # a step that started after the ticker's last look
        for s, h in previous.items():
            signal.signal(s, h)
    end = time.time()
    if code == 0:
        history.record(record, steps.poll(end), end)
        if record_mods:
            record_mods(out)
        if real_build:   # the app goes into the Launcher's own list (installed.py known-apps.json)
            from tools.builder_jobs.installed import remember
            remember([str(out)])
        emit('progress', fraction=1.0, left=0, elapsed=round(end - start), measured=True)
        emit('done', ok=True, app=str(out), elapsed=round(end - start), note=mods_note(game, out, True, ''))
        return 0
    message = error[0] if error else (t(f'the build was cancelled (exit {code})', f'打包已停止（退出码 {code}）')
                                      if cancelled.is_set() else
                                      t(f'{Path(script).name} stopped (exit {code})', f'{Path(script).name} 停下了（退出码 {code}）'))
    emit('done', ok=False, cancelled=cancelled.is_set(), message=message, detail='\n'.join(error[1:])[-6000:],
         step_log=failed_log, log=str(keep), elapsed=round(end - start),
         note=mods_note(game, out, False, '\n'.join(error)) if kind == 'full' else '')
    return code or 1


def mods_note(game, app, ok, error):
    """The Mods page's line after a build of this app (tab_mods.after_build): a code patch for another build stopped it,
    or the applied mods no longer fit the new app; '' for other games or when there is nothing to say."""
    if game not in ('oot', 'totk', 'botw') or not Path(app).is_dir():
        return ''
    from tools.builder_jobs.tabs import call
    answer = call('mods', 'after_build', app, {'ok': ok, 'error': error}, os.environ.get('MNG_HOME'))
    return (answer.get('result') or {}).get('note', '') if answer.get('ok') else ''


def start(request, stream, history_dir, source=None):
    """Run one request as the Mac's one job (shared.claim), its events into stream and current.ndjson; the exit code.
    source says who started it, for whoever else looks (MNG_JOB_SOURCE: the window sets launcher:<pid>)."""
    source = source or os.environ.get('MNG_JOB_SOURCE') or 'the command line'
    try:
        with shared.claim(stream, source) as (tee, record):
            try:
                return run(request, Emitter(tee), history_dir, record=record)
            except (Refused, OSError, ValueError, KeyError) as e:
                Emitter(tee)('done', ok=False, cancelled=False, message=str(e), detail='', step_log=None, log=None, elapsed=0)
                return 2
    except shared.Busy as e:
        Emitter(stream)('done', ok=False, cancelled=False, message=str(e), detail='', step_log=None, log=None, elapsed=0, busy=True)
        return 3


def main(request_path, history_dir):
    try:
        request = json.loads(Path(request_path).read_text())
    except (OSError, ValueError) as e:
        Emitter(sys.stdout)('done', ok=False, cancelled=False, message=str(e), detail='', step_log=None, log=None, elapsed=0)
        return 2
    return start(request, sys.stdout, history_dir)
