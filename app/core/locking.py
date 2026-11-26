import threading
from contextlib import contextmanager

class ReadWriteLock:
    """Concurrent coding requests see a stable snapshot; imports are exclusive."""
    def __init__(self):
        self.condition=threading.Condition()
        self.readers=0
        self.writer=False
        self.waiting_writers=0

    @contextmanager
    def read(self):
        with self.condition:
            while self.writer or self.waiting_writers: self.condition.wait()
            self.readers+=1
        try: yield
        finally:
            with self.condition:
                self.readers-=1
                self.condition.notify_all()

    def __enter__(self):
        with self.condition:
            self.waiting_writers+=1
            try:
                while self.writer or self.readers: self.condition.wait()
                self.writer=True
            finally: self.waiting_writers-=1
        return self

    def __exit__(self,*args):
        with self.condition:
            self.writer=False
            self.condition.notify_all()
