import os
from pathlib import Path
import subprocess
import sys


def test_build_help_works_with_cp1252_output():
    script = Path(__file__).resolve().parents[1] / 'build.py'
    result = subprocess.run(
        [sys.executable, str(script), '--help'],
        env={**os.environ, 'PYTHONIOENCODING': 'cp1252'},
        capture_output=True,
        check=True,
        timeout=10,
    )
    assert b'--clean' in result.stdout
    assert b'\\u4ec5' in result.stdout
