"""Print the git archive pathspecs for MNG Launcher's bundled source.

    python3 tools/launcher_source.py pathspecs <commit>   git pathspecs of what goes in, one per line (git archive)

Follow the Launcher's game dependencies in tools/builder_jobs/repo.py so shared source is included.
Keep this script compatible with Python 3.9."""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LEFT_OUT = ('tests', 'windows_games')
GAME_EXCLUSIONS = ('games/*/ios/**', 'games/*/prebuilt/ios-arm64/**', 'games/*/tests/**')


def kept_games():
    """The games/ folders the Launcher's games read."""
    sys.path.insert(0, str(REPO))
    from tools.builder_jobs.repo import GAME_FOLDERS, GAMES
    return sorted({folder for game in GAMES for folder in GAME_FOLDERS[game]})


def game_folders(commit='HEAD'):
    out = subprocess.run(['git', '-C', str(REPO), 'ls-tree', '--name-only', f'{commit}:games'], capture_output=True,
                         text=True, check=True).stdout
    return sorted(out.split())


def left_out_games(commit='HEAD'):
    kept = set(kept_games())
    return [name for name in game_folders(commit) if name not in kept]


def pathspecs(commit='HEAD'):
    """For git archive <commit> -- <pathspecs>: everything but what is left out."""
    return (['.'] + [f':(exclude)games/{name}' for name in left_out_games(commit)]
            + [f':(exclude){name}' for name in LEFT_OUT]
            + [f':(exclude,glob){pattern}' for pattern in GAME_EXCLUSIONS])


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'pathspecs':
        print('\n'.join(pathspecs(sys.argv[2])))
    else:
        sys.exit(__doc__)
