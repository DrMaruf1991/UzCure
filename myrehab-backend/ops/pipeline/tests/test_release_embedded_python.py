"""Compile each Python command as quoted in the production orchestration script."""
import re
import shlex
from pathlib import Path


def test_embedded_python_commands_compile():
    script = Path(__file__).resolve().parents[1] / "release-prod-orchestrate.sh"
    source = script.read_text(encoding="utf-8")
    commands = list(re.finditer(r"""\bpython -c (['"])""", source))
    assert any("verify_legacy_job_read_compat() {" in source[:m.start()]
               and source[m.end():].startswith("\n") for m in commands)
    for match in commands:
        lexer = shlex.shlex(source[match.end() - 1:], posix=True)
        command = lexer.get_token()
        line = source.count("\n", 0, match.start()) + 1
        compile(command, f"{script.name}:{line}", "exec")
    for snippet in re.finditer(r"\bpython - <<'(?P<tag>\w+)'\n(?P<code>.*?)^(?P=tag)$", source, re.M | re.S):
        compile(snippet["code"], script.name, "exec")
