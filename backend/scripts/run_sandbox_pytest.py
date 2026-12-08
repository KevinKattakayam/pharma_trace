"""Run pytest where socketpair writes are denied but anonymous pipes work.

Use only for constrained local validation. Normally run pytest directly.
"""

import asyncio
import os
import socket
import sys
from pathlib import Path


class PipeLoop(asyncio.SelectorEventLoop):
    def _make_self_pipe(self):
        self.read_fd, self.write_fd = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        self._internal_fds += 1
        self._add_reader(self.read_fd, self._read_from_self)

    def _read_from_self(self):
        try:
            while os.read(self.read_fd, 4096):
                pass
        except BlockingIOError:
            pass

    def _write_to_self(self):
        try:
            os.write(self.write_fd, b"\0")
        except OSError:
            pass

    def _close_self_pipe(self):
        self._remove_reader(self.read_fd)
        os.close(self.read_fd)
        os.close(self.write_fd)
        self._internal_fds -= 1


class PipePolicy(asyncio.DefaultEventLoopPolicy):
    _loop_factory = PipeLoop


def main():
    left, right = socket.socketpair()
    with left, right:
        try:
            left.send(b"x")
        except PermissionError:
            asyncio.set_event_loop_policy(PipePolicy())

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import pytest

    return pytest.main(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
