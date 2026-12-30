import json
import os
import subprocess
import sys

import pytest
from test_cli import REEL


@pytest.mark.skipif(sys.platform != "win32", reason="Windows CMD argument handling")
def test_real_cmd_preserves_input(tmp_path):
    program = tmp_path / "arguments.py"
    program.write_text("import json, sys; print(json.dumps(sys.argv[1:]))\n", encoding="ascii")
    signed = "https://example.org/x?media=a%2Fb%2Bc&g=1&g=two==&bang=!X!#fragment"
    wrapped = f"[Different label]({REEL.replace('&', r'\&')})"
    commands = f'"{sys.executable}" "{program}" "{REEL}" "{wrapped}" "{signed}"\r\nexit\r\n'
    result = subprocess.run(
        [os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe"), "/d", "/v:off", "/k"],
        input=commands.encode("ascii"),
        capture_output=True,
        timeout=12,
    )
    assert result.returncode == 0
    actual = next(
        json.loads(line)
        for line in result.stdout.decode("ascii", errors="replace").splitlines()
        if line.startswith('["')
    )
    assert actual == [REEL, wrapped, signed]
