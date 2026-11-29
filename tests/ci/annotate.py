"""One GitHub annotation per failed run: its FAIL lines and the end of its output, readable without signing in.

GitHub keeps only 10 annotations per step, so everything goes into one multi-line message.
Run: python tests/ci/annotate.py TITLE OUTPUT_FILE
"""

import sys

HEAD = 30  # first lines of the output, where an early failure starts
TAIL = 40  # last lines of the output, where a crash shows its traceback


def main():
    title, path = sys.argv[1], sys.argv[2]
    try:
        lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
    except OSError as exc:
        lines = [f"(no output file: {exc})"]
    failed = [line for line in lines if line.startswith("FAIL ")][:40]
    head = lines[:HEAD] if len(lines) > HEAD + TAIL else []
    tail = lines[-TAIL:]
    text = "\n".join([*failed, "--- start of output ---", *head, "--- end of output ---", *tail])
    escaped = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")[:60000]
    print(f"::error title={title}::{escaped}")


if __name__ == "__main__":
    main()
