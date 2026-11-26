"""指南跨机构同名同版本：必须是两份独立指南，不能复用/串写别家分片。"""
from __future__ import annotations

from factories import make_guideline, make_org
from sqlalchemy import select

from app.models.kb import GuidelineChunk


def test_two_orgs_can_import_same_title_and_version(db, org_id):
    first = make_guideline(db, org_id=org_id, title="国家代谢指南", version="v1")
    org_b = make_org(db)
    second = make_guideline(db, org_id=org_b.id, title="国家代谢指南", version="v1")

    assert first.id != second.id, "不同机构导入同名同版本指南必须各建一份"
    assert first.org_id == org_id
    assert second.org_id == org_b.id


def test_failed_half_built_guideline_is_not_cross_written_by_other_org(db, org_id):
    """机构 A 的 index 失败（chunk_count=0）后，机构 B 导入同名指南不能写进 A 的分片。"""
    half = make_guideline(db, org_id=org_id, title="半成品指南", version="v1")
    for chunk in db.scalars(
        select(GuidelineChunk).where(GuidelineChunk.guideline_id == half.id)
    ).all():
        db.delete(chunk)
    half.chunk_count = 0
    db.commit()

    org_b = make_org(db)
    other = make_guideline(db, org_id=org_b.id, title="半成品指南", version="v1")

    assert other.id != half.id, "B 不能复用 A 的半成品指南行"
    assert other.chunk_count > 0
    db.refresh(half)
    assert half.chunk_count == 0, "A 的半成品不能被 B 的分片写满"
