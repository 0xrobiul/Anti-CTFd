import contextlib
import fcntl
import os
import tempfile
import time


@contextlib.contextmanager
def file_lock(name, error):
    """Only one at a time, also across gunicorn workers. Raises the error after waiting 10 seconds"""
    with open(os.path.join(tempfile.gettempdir(), f"anti-ctfd-{name}.lock"), "w") as f:
        for _ in range(100):
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(0.1)  # A blocking lock would freeze the whole gevent worker
        else:
            raise error
        yield
