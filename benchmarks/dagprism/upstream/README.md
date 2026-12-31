# Upstream Prefect source fixtures

These are unmodified UTF-8 source snapshots with a `.txt` suffix. Read them as
text only. Never import or run them. Some examples contact services or delete
data. The [manifest](manifest.json) pins the source URLs and SHA-256 digests.
Its expectations describe the static analyzer's current output. The notes
record what the source does, including dependencies the analyzer misses.

- [PrefectHQ/prefect 3.9.9](https://github.com/PrefectHQ/prefect/tree/fcb26ef4c0e029b7f374c0099aa056c663e56e50/examples)
  supplied six examples. Copyright 2019- Prefect Technologies, Inc.
  [Apache License 2.0](LICENSE.txt).
- [PrefectHQ/examples](https://github.com/PrefectHQ/examples/tree/a2dfd007d56747e732a645a738315a567b2720aa)
  supplied `01_introduction.py.txt`, `03_tasks.py.txt` and `local_concurrency_with_task_runner.py.txt`.
  [Apache License 2.0](examples-LICENSE.txt).
