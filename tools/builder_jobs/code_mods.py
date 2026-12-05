"""Pass the enabled code mods to a full build and record them only after it succeeds."""
from functools import partial
from pathlib import Path

from tools.builder_jobs import repo


def _library(plan, home):
    from tools.builder import controller_mods, mod_code, mod_tools
    from tools.builder.games import PAGE_GAMES
    game = plan.get('game')
    if not mod_code.supports_build(game, plan.get('update')):
        return None
    spec, version = PAGE_GAMES[game], controller_mods.LATEST[game]
    if not mod_tools.supported(repo.REPO, spec, version):
        return None
    return controller_mods._library(repo.REPO, spec, version, Path(home) / 'Library/Application Support/MacNativeGames')


def pending(plan, home, app):
    from tools.builder import mod_code

    library = _library(plan, home)
    return library is not None and mod_code.pending(library, app)


def compose(plan, home):
    from tools.builder import mod_code

    library = _library(plan, home)
    if library is None:
        return [], None
    folder, record = mod_code.compose(library, mod_code.included(library))
    return (['--mod', str(folder)] if folder else []), partial(mod_code.write_record, library.root, record)
