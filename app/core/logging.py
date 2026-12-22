"""结构化 JSONL 日志配置、request_id 上下文追踪与阶段耗时统计工具。"""

import contextvars
import json
import logging
import time
from contextlib import contextmanager
from logging.handlers import TimedRotatingFileHandler

request_id = contextvars.ContextVar('request_id', default='')
logger = logging.getLogger('icd')


class JSONFormatter(logging.Formatter):
    """将日志记录序列化为单行 JSON 字符串，并自动附加当前 request_id。"""

    def format(self, record):
        """格式化日志记录。"""
        return json.dumps(
            {
                'time': self.formatTime(record),
                'level': record.levelname,
                'request_id': request_id.get(),
                **record.msg,
            },
            ensure_ascii=False,
        )


def configure(settings):
    """初始化按天轮转的 JSONL 文件日志处理器（幂等）。

    Args:
        settings: 应用配置对象（需包含 logging.directory 与 logging.retention_days）。
    """
    if logger.handlers:
        return
    directory = settings.path(settings.logging['directory'])
    directory.mkdir(parents=True, exist_ok=True)
    handler = TimedRotatingFileHandler(
        directory / 'app.jsonl',
        when='midnight',
        backupCount=settings.logging['retention_days'],
        encoding='utf-8',
    )
    handler.setFormatter(JSONFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def event(stage, **fields):
    """记录一条结构化事件日志（调用方只传 ID、数量、状态与耗时，禁止传敏感文本或密钥）。"""
    logger.info({'stage': stage, **fields})


@contextmanager
def timed(stage, timings):
    """统计代码块的执行耗时（毫秒），写入 timings 字典并记录事件日志。"""
    start = time.perf_counter()
    try:
        yield
    finally:
        timings[stage + '_ms'] = round((time.perf_counter() - start) * 1000, 3)
        event(stage, elapsed_ms=timings[stage + '_ms'])


@contextmanager
def timed_lock(lock, stage, timings):
    """在获取锁的过程中统计等待耗时。"""
    with timed(stage, timings):
        lock.acquire()
    try:
        yield
    finally:
        lock.release()
