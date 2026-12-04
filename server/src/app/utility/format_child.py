"""The formatter for one upload, run as a child process of the web app (models/tools.py: format_upload).

usage: python -I format_child.py <line length>     code on stdin; on stdout {"formatted": ...} or {"error": ...}

On some input black runs for minutes, takes memory without bound or ends its whole process (deeply nested or
very long expressions do all three). A child can be stopped at a time limit and takes only itself down. It is
run by path, not as a module of `app`, so it imports black and nothing of the app.
"""

import json
import sys

# address space of the child: a file of the largest accepted size (256 KB) needs about 150 MB
MEMORY_BYTES = 512 * 1024 * 1024


def limit_memory() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    except (ImportError, ValueError, OSError):  # not on this platform, or the limit is already lower
        pass


def main() -> int:
    limit_memory()
    import black

    source = sys.stdin.buffer.read().decode("utf-8")
    try:
        reply = {"formatted": black.format_str(source, mode=black.Mode(line_length=int(sys.argv[1])))}
    except black.InvalidInput as e:
        reply = {"error": str(e)}
    except RecursionError:
        reply = {"error": "the code is nested too deeply to format"}
    sys.stdout.buffer.write(json.dumps(reply).encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
