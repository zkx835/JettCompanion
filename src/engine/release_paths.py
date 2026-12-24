"""Standalone distribution paths; never import developer data or credentials."""
import os
import shutil
from pathlib import Path

APP_VERSION = '1.0.0'

def data_root():
    return Path(os.environ.get('LOCALAPPDATA', Path.home()/'AppData/Local'))/'JettCompanion'/'Data'

def seed_pet(assets, folder):
    folder.mkdir(parents=True,exist_ok=True)
    # Only public defaults. Never migrate an existing user's records implicitly.
    for name in ('pet.json','spritesheet.webp'):
        dest=folder/name
        if not dest.exists():
            with dest.open('xb') as out,(assets/name).open('rb') as source:
                shutil.copyfileobj(source,out)

