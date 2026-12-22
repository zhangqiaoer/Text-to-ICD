"""后台单并发异步任务管理器（用于 Excel 导入与向量索引重建）。"""

import contextvars
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from app.core.errors import ServiceError
from app.core.logging import event, request_id


class TaskManager:
    """管理单并发后台任务生命周期、状态持久化与 request_id 上下文传递。"""

    def __init__(self, metadata):
        """初始化任务管理器并恢复异常中断的遗留任务状态。

        Args:
            metadata: 元数据仓储对象（需提供 recover_tasks / save_task 方法）。
        """
        self.repo = metadata
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='data-task')
        # 仅允许同时执行一个导入或重建任务，避免写锁竞争与索引不一致
        self.busy = threading.BoundedSemaphore(1)
        metadata.recover_tasks()

    def submit(self, kind, fn):
        """提交一个新的后台任务。

        Args:
            kind: 任务类型标识（如 'import'、'rebuild'）。
            fn: 无参可调用对象，执行实际任务逻辑并返回结果字典。

        Returns:
            包含 task_id 与初始状态 'queued' 的字典。

        Raises:
            ServiceError: 已有后台任务执行中时抛出 409 task_busy。
        """
        if not self.busy.acquire(blocking=False):
            raise ServiceError('task_busy', '已有导入或构建任务执行中', 409)

        task_id = str(uuid.uuid4())
        try:
            self.repo.save_task(task_id, kind, 'queued')
        except BaseException:
            # 持久化入队记录失败时立即释放信号量，防止任务永久卡死
            self.busy.release()
            raise

        context = contextvars.copy_context()

        def run():
            """在后台线程中执行任务并同步更新 running/completed/failed 状态。"""
            token = request_id.set(task_id)
            try:
                self.repo.save_task(task_id, kind, 'running')
                result = fn()
                status = 'failed' if isinstance(result, dict) and result.get('committed') is False else 'completed'
                self.repo.save_task(task_id, kind, status, result)
            except Exception as exc:
                self.repo.save_task(
                    task_id,
                    kind,
                    'failed',
                    {
                        'code': exc.code if isinstance(exc, ServiceError) else 'task_error',
                        'message': exc.message if isinstance(exc, ServiceError) else '后台任务失败，检查输入、模型和数据库配置',
                    },
                )
                event('task_failed', kind=kind, error_type=type(exc).__name__)
            finally:
                request_id.reset(token)
                self.busy.release()

        self.pool.submit(context.run, run)
        return {'task_id': task_id, 'status': 'queued'}

    def close(self):
        """优雅关闭后台线程池并等待当前任务结束。"""
        self.pool.shutdown(wait=True)
