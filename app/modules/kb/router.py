"""kb 模块路由：指南入库 / 列表 / 详情 / 检索调试台。

检索调试台是给面试演示用的：一次请求把向量分、BM25 分、RRF 融合分、rerank 分全返回，
能现场解释「为什么这条排第一、为什么这个 query 会拒答」。
"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_org_id, require_role
from app.core.errors import AppError, ErrorCode
from app.core.roles import ROLE_ADMIN
from app.models.domain import User
from app.modules.kb import service
from app.modules.kb.retriever import retrieve

router = APIRouter()


class GuidelineIngestIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    text: str = Field(..., min_length=1)
    publisher: str = ""
    version: str = "v1"
    effective_date: dt.date | None = None
    # 不传 = 挂到当前机构；导入平台公共指南时显式传 org_id（服务层允许为空）
    org_id: str | None = None


class SearchIn(BaseModel):
    query: str = Field(..., min_length=1)
    top_k: int | None = Field(default=None, ge=1, le=50)
    guideline_ids: list[str] | None = None


@router.post("/guidelines", status_code=201, summary="导入指南文本（条款切分 → 向量化 → 建索引）")
def create_guideline(
    payload: GuidelineIngestIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_role(ROLE_ADMIN)),
) -> dict:
    # 机构归属只能落在自己机构：演示身份虽然可切用户，但服务端不能接受「把指南写进别人机构」
    # （否则任何能调这个接口的人都能往别的机构知识库里塞内容，检索时还会被召回）。
    if payload.org_id is not None and payload.org_id != user.org_id:
        raise AppError(
            ErrorCode.PERMISSION_DENIED,
            "不能把指南导入到其他机构；平台公共指南请由平台管理员单独维护",
            403,
        )
    guideline = service.ingest_guideline(
        db,
        org_id=user.org_id,
        title=payload.title,
        publisher=payload.publisher,
        version=payload.version,
        text=payload.text,
        effective_date=payload.effective_date,
    )
    return service.get_guideline_detail(db, guideline.id, org_id=user.org_id)


@router.get("/guidelines", summary="指南列表（含版本与分片数）")
def list_guidelines(db: Session = Depends(get_db), org_id: str = Depends(get_org_id)) -> list[dict]:
    return service.list_guidelines(db, org_id=org_id)


@router.get("/guidelines/{guideline_id}", summary="指南详情与分片（含原文区间）")
def get_guideline(guideline_id: str, db: Session = Depends(get_db),
                  org_id: str = Depends(get_org_id)) -> dict:
    return service.get_guideline_detail(db, guideline_id, org_id=org_id)


@router.post("/search", summary="检索调试台：top-k 命中 + 四路分数")
def search(
    payload: SearchIn,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_org_id),
) -> dict:
    result = retrieve(
        db,
        org_id=org_id,
        query=payload.query,
        top_k=payload.top_k,
        guideline_ids=payload.guideline_ids,
    )
    return result.model_dump()
