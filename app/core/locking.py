"""写者优先的读写锁实现，保证并发编码请求读取稳定快照，数据导入独占执行。"""

import threading
from contextlib import contextmanager


class ReadWriteLock:
    """线程级读写锁：允许多个读操作并发，写操作（如数据导入/重建）独占。"""

    def __init__(self):
        """初始化锁与等待队列计数。"""
        self.condition = threading.Condition()
        self.readers = 0
        self.writer = False
        self.waiting_writers = 0

    @contextmanager
    def read(self):
        """获取共享读锁的上下文管理器；有写者活跃或等待时阻塞以防止写饥饿。"""
        with self.condition:
            while self.writer or self.waiting_writers:
                self.condition.wait()
            self.readers += 1
        try:
            yield
        finally:
            with self.condition:
                self.readers -= 1
                self.condition.notify_all()

    def __enter__(self):
        """获取独占写锁。"""
        with self.condition:
            self.waiting_writers += 1
            try:
                while self.writer or self.readers:
                    self.condition.wait()
                self.writer = True
            finally:
                self.waiting_writers -= 1
        return self

    def __exit__(self, *args):
        """释放独占写锁并唤醒等待线程。"""
        with self.condition:
            self.writer = False
            self.condition.notify_all()
