"""Compile the existing Python/PySide6 project and persist all regression results."""
import hashlib
import json
import os
from pathlib import Path
import py_compile
import re
import subprocess
import sys
from datetime import datetime

ROOT = Path(__file__).resolve().parent
report = {'time': datetime.now().astimezone().isoformat(), 'runtime': sys.executable,
          'build_kind': 'Python bytecode validation; existing PySide6 launcher, no new packaging dependency',
          'compiled': [], 'tests': []}
for path in [*sorted((ROOT / 'engine').glob('*.py')), ROOT / 'run.py', ROOT / 'release_entry.py']:
    py_compile.compile(str(path), doraise=True)
    report['compiled'].append(str(path.relative_to(ROOT)))
env = dict(os.environ, PYTHONIOENCODING='utf-8', QT_QPA_PLATFORM='offscreen')
for filename in ('test_phase1.py', 'test_phase2.py', 'test_skills.py', 'test_air.py', 'test_combo.py', 'test_smoke.py', 'test_ai.py', 'test_ai_final.py', 'test_minimal_chat.py'):
    result = subprocess.run([sys.executable, str(ROOT / filename)], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', timeout=90)
    (ROOT / (filename + '.log')).write_text(result.stdout, encoding='utf-8')
    count = re.search(r'Ran (\d+) tests?', result.stdout)
    item = {'file': filename, 'exit_code': result.returncode, 'count': int(count[1]) if count else None,
            'passed': result.returncode == 0 and bool(count)}
    report['tests'].append(item)
    print(json.dumps(item), flush=True)
    if not item['passed']:
        (ROOT / 'BUILD_REPORT.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        raise SystemExit('Check ' + filename + '.log')
report['total_tests'] = sum(item['count'] for item in report['tests'])
report['passed'] = True
paths = [*sorted((ROOT / 'engine').glob('*.py')), *sorted((ROOT/'engine').glob('*.json')), *sorted(ROOT.glob('*.py')),
         *sorted((ROOT / 'pets/jett').glob('*.png')),ROOT/'pets/jett/spritesheet.webp',ROOT/'pets/jett/pet.json']
report['release_hashes'] = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
(ROOT / 'BUILD_REPORT.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
print('BUILD_OK', report['total_tests'], 'tests', len(report['compiled']), 'compiled files', flush=True)
