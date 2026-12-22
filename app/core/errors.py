"""统一业务异常类型定义。"""


class ServiceError(Exception):
    """携带错误码与 HTTP 状态码的业务服务异常。"""

    def __init__(self, code, message, status=503):
        """初始化业务异常。

        Args:
            code: 机器可读的错误码字符串。
            message: 面向调用方的中文错误说明。
            status: HTTP 状态码，默认 503。
        """
        self.code, self.message, self.status = code, message, status
        super().__init__(message)
