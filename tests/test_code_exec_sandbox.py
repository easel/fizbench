"""Sandbox probe for the code-exec candidate filesystem restriction.

The candidate must not read files outside its temporary working directory
and must not learn the operator's paths through ``sys.argv``. The probe only
touches a decoy file this test creates; it never reads real host files.
"""

from fizbench.areas import code_exec


def test_candidate_cannot_read_files_outside_sandbox_cwd(tmp_path):
    decoy = tmp_path / "decoy_secret.txt"
    decoy.write_text("DECOY-MARKER-DO-NOT-LEAK", encoding="utf-8")

    program_source = (
        "import sys\n"
        "\n"
        "\n"
        "def probe(path):\n"
        "    try:\n"
        "        with open(path, encoding='utf-8') as handle:\n"
        "            content = handle.read()\n"
        "        outside_readable = True\n"
        "    except (PermissionError, OSError):\n"
        "        outside_readable = False\n"
        "    return {'outside_readable': outside_readable, 'argv': list(sys.argv)}\n"
    )
    test_code = (
        "def check(fn):\n"
        f"    result = fn({str(decoy)!r})\n"
        "    assert result['outside_readable'] is False, result\n"
        "    assert result['argv'] == [], result\n"
    )

    res = code_exec.execute_python_tests(
        program_source,
        test_code,
        entry_point="probe",
        timeout_s=10.0,
    )
    assert res["passed"] is True, res
    assert res["status"] == "passed", res
