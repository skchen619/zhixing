"""统一业务错误码。

接口层只抛 AppError：前端按 code 分支，日志记 code 不记供应商原文（不泄密）。
"""
from __future__ import annotations

from fastapi import HTTPException, status


class AppError(HTTPException):
    """业务错误：统一 {code, message, detail} 结构。"""

    def __init__(self, code: str, message: str, http_status: int = status.HTTP_400_BAD_REQUEST,
                 detail: dict | None = None) -> None:
        super().__init__(status_code=http_status,
                         detail={"code": code, "message": message, "detail": detail or {}})
        self.code = code
        self.message = message


class ErrorCode:
    # 通用
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    INVALID_STATE = "INVALID_STATE"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    # 抽取
    PARSE_FAILED = "PARSE_FAILED"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    # 检索 / 生成
    NO_EVIDENCE = "NO_EVIDENCE"
    CITATION_INVALID = "CITATION_INVALID"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    # 任务
    JOB_FAILED = "JOB_FAILED"
    JOB_DUPLICATE = "JOB_DUPLICATE"
