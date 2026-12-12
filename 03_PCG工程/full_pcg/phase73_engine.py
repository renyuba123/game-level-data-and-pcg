"""Resolve the registered executable without replacing a Steam installation."""
import os
from pathlib import Path
from .multiscale_audit import WORKSPACE, sha

FROZEN = '12310c74bdda7dcd43f28e971f33047dcecadd436b68169d61ce41009006df38'
BINARY = 'godot.windows.opt.tools.64.exe'


def find_engine(default):
    paths = [Path(os.environ['PHASE73_GODOT'])] if 'PHASE73_GODOT' in os.environ else [
        WORKSPACE/'dependencies'/'phase73_godot'/BINARY,
        WORKSPACE/'dependencies'/'phase73_steamcmd'/'steamapps/content/app_404790/depot_404797'/BINARY,
        default.parent.parent.parent/'content/app_404790/depot_404797'/BINARY,
        default]
    for p in paths:
        if p.is_file() and sha(p) == FROZEN:
            return p.resolve()
    raise ValueError('Registered Godot 4.7.2 Steam required. Set PHASE73_GODOT to the executable with SHA256 '+FROZEN)

