"""统一业务错误码。

接口层只抛 AppError：前端按 code 分支，日志记 code 不记供应商原文（不泄密）。
"""
from __future__ import annotations

from fastapi import HTTPException, status


class AppError(HTTPException):
    """业务错误：统一 {code, message, detail} 结构。"""

    def __init__(self, code: str, message: str, http_status: int = status.HTTP_400_BAD_REQUEST,
                 detail: dict | None = None, headers: dict[str, str] | None = None) -> None:
        super().__init__(status_code=http_status,
                         detail={"code": code, "message": message, "detail": detail or {}},
                         headers=headers)
        self.code = code
        self.message = message


class ErrorCode:
    # 通用
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    INVALID_STATE = "INVALID_STATE"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    PERMISSION_DENIED = "PERMISSION_DENIED"  # 角色不足 / 账号停用（403）
    UNAUTHORIZED = "UNAUTHORIZED"            # 未登录/会话无效（401）
    RATE_LIMITED = "RATE_LIMITED"            # 频率超限（429，带 Retry-After）
    # 抽取
    PARSE_FAILED = "PARSE_FAILED"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    # 扫描件 OCR
    OCR_UNAVAILABLE = "OCR_UNAVAILABLE"   # 未启用/没 Key，扫描件无法识别
    OCR_FAILED = "OCR_FAILED"             # 调用失败（网络/供应商/渲染）
    OCR_EMPTY = "OCR_EMPTY"               # 识别成功但一个字都没有
    OCR_PAGE_LIMIT = "OCR_PAGE_LIMIT"     # 页数超过自动识别上限
    # 检索 / 生成
    NO_EVIDENCE = "NO_EVIDENCE"
    CITATION_INVALID = "CITATION_INVALID"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    # 任务
    STORAGE_UNAVAILABLE = "STORAGE_UNAVAILABLE"  # 对象存储不可用（网络/权限），不是"原件丢失"
    JOB_FAILED = "JOB_FAILED"
    JOB_DUPLICATE = "JOB_DUPLICATE"
    JOB_QUEUE_UNAVAILABLE = "JOB_QUEUE_UNAVAILABLE"  # 任务队列/broker 不可用（503）
