# Python verification

Run from the MergeSource root:

```sh
python3 tools/scripts/check_python_lsp.py libs/echo/python libs/faustus/python \
    --report /tmp/echo-binding-lsp.json
```

The checker reads live Sublime session initialization and per-file settings, then
starts independent language-server processes. It does not open or modify editor
tabs. Missing active configuration is a check failure. Never replace this check
with a reduced CLI rule list.

The migration was checked on 2026-12-02 with Ruff 0.17.3 and basedpyright 1.40.2:
14 Python files, zero diagnostics, zero check failures. These are recorded
versions, not requirements or pins; the next check uses the active servers.

The checker ran under `/usr/bin/python3` (Python 3.14.8). The editor's project
interpreter was `libs/faustus/python/.venv/bin/python`, resolving to uv's CPython
3.12.16 installation. Runtime tests used that same project interpreter.

Configuration sources inspected were `MergeSource.sublime-project`, root
`pyrightconfig.json`, `libs/echo/python/pyproject.toml`,
`libs/faustus/python/pyproject.toml`, and Sublime's User
`LSP-ruff.sublime-settings` / `LSP-basedpyright.sublime-settings`. The root
configuration adds the Echo binding's source path for import resolution; no
diagnostic severities, exclusions, or type-checking modes were weakened.

Native and Python tests:

```sh
cmake --build build/Debug --target echo_tests echo_python_probe --parallel 2
ctest --test-dir build/Debug -R '^echo_tests$' --output-on-failure
PYTHONPATH=libs/echo/python/src libs/faustus/python/.venv/bin/python \
    -m unittest discover -s libs/echo/python/tests -v
```

These passed Echo's native suite and all eight binding tests, including shared
native/Python producers and sinks, GIL-safe bounded admission, callback failure
containment, and shutdown waiting for a borrowed native handle.
