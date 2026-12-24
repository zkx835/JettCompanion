"""Console-free independent Windows entry; Python/Qt are bundled with this EXE."""
import sys
from pathlib import Path
from engine.release_paths import data_root

def main():
    if '--self-test' in sys.argv:
        try:
            from release_verify import main as verify
            return verify()
        except Exception:
            import traceback
            if '--diagnostics-dir' in sys.argv:
                folder=Path(sys.argv[sys.argv.index('--diagnostics-dir')+1]);folder.mkdir(parents=True,exist_ok=True)
                (folder/'bootstrap-error.txt').write_text(traceback.format_exc(),encoding='utf8')
            return 1
    log_dir=data_root()/'logs';log_dir.mkdir(parents=True,exist_ok=True)
    log=log_dir/'JettCompanion.log'
    if log.exists() and log.stat().st_size>2_000_000:
        log.replace(log.with_suffix('.previous.log'))
    stream=log.open('a',encoding='utf8',buffering=1)
    sys.stdout=sys.stderr=stream
    try:
        from run import main as run
        return run()
    finally:
        stream.flush()

if __name__=='__main__':
    raise SystemExit(main())
