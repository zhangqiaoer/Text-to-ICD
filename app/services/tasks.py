import contextvars
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from app.core.errors import ServiceError
from app.core.logging import event,request_id

class TaskManager:
    def __init__(self,metadata):
        self.repo=metadata
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='data-task')
        self.busy=threading.BoundedSemaphore(1)
        metadata.recover_tasks()

    def submit(self,kind,fn):
        if not self.busy.acquire(blocking=False): raise ServiceError('task_busy','已有导入或构建任务执行中',409)
        task_id=str(uuid.uuid4())
        try: self.repo.save_task(task_id,kind,'queued')
        except BaseException:
            self.busy.release()
            raise
        context=contextvars.copy_context()
        def run():
            token=request_id.set(task_id)
            try:
                self.repo.save_task(task_id,kind,'running')
                result=fn()
                self.repo.save_task(task_id,kind,'failed' if isinstance(result,dict) and result.get('committed') is False else 'completed',result)
            except Exception as e:
                self.repo.save_task(task_id,kind,'failed',{'code':e.code if isinstance(e,ServiceError) else 'task_error',
                    'message':e.message if isinstance(e,ServiceError) else '后台任务失败，检查输入、模型和数据库配置'})
                event('task_failed',kind=kind,error_type=type(e).__name__)
            finally:
                request_id.reset(token)
                self.busy.release()
        self.pool.submit(context.run,run)
        return {'task_id':task_id,'status':'queued'}

    def close(self): self.pool.shutdown(wait=True)
