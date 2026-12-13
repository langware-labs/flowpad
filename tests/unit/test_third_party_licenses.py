"""The release licence generator (scripts/third-party-licenses.js) is tested by its node test file."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_third_party_licenses_generator():
    result = subprocess.run(
        ["node", "--test", "scripts/third-party-licenses.test.js"], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
