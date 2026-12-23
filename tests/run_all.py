"""Unified runner for all local-memory V0.5 regression test suites."""
import subprocess
import sys
from pathlib import Path

TEST_DIR = Path(__file__).resolve().parent
ROOT = TEST_DIR.parent


def main() -> None:
    for suite in sorted(TEST_DIR.glob('test_*.py')):
        print(suite.name, flush=True)
        subprocess.run([sys.executable, '-B', '-X', 'utf8', str(suite)], cwd=str(ROOT), check=True)


if __name__ == '__main__':
    main()
