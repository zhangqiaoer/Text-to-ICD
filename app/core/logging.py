import contextvars
import json
import logging
import time
from contextlib import contextmanager
from logging.handlers import TimedRotatingFileHandler

request_id = contextvars.ContextVar('request_id', default='')
logger = logging.getLogger('icd')

class JSONFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps({'time': self.formatTime(record), 'level': record.levelname,
                           'request_id': request_id.get(), **record.msg}, ensure_ascii=False)

def configure(settings):
    if logger.handlers: return
    directory = settings.path(settings.logging['directory'])
    directory.mkdir(parents=True, exist_ok=True)
    handler = TimedRotatingFileHandler(directory / 'app.jsonl', when='midnight',
                                      backupCount=settings.logging['retention_days'], encoding='utf-8')
    handler.setFormatter(JSONFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

def event(stage, **fields):
    # Callers supply only IDs, counts, status and timing; never text, keys or model bodies.
    logger.info({'stage': stage, **fields})

@contextmanager
def timed(stage, timings):
    start = time.perf_counter()
    try: yield
    finally:
        timings[stage + '_ms'] = round((time.perf_counter() - start) * 1000, 3)
        event(stage, elapsed_ms=timings[stage + '_ms'])

@contextmanager
def timed_lock(lock, stage, timings):
    with timed(stage,timings): lock.acquire()
    try: yield
    finally: lock.release()
