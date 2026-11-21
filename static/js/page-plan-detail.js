/* 方案详情页：门禁 4（签发 / 退回）。
   签发是不可逆动作，弹窗里把「不可逆」写清楚，并且签发意见会进快照。 */
(() => {
  const { $, api, toast, confirmDialog, withLoading } = window.zhixing;
  const page = document.getElementById("planPage");
  if (!page) return;

  const planId = page.dataset.planId;

  const approveBtn = $("#approveBtn");
  if (approveBtn) {
    approveBtn.addEventListener("click", withLoading(approveBtn, async () => {
      const note = ($("#approveNote") || {}).value || "";
      const ok = await confirmDialog({
        title: "确认签发并冻结快照",
        message: `签发后本方案对客户可见，且<b>内容冻结不可修改</b>；<br>
                  签发人会记入审计（演示环境为演示健康管理师）。<br><br>
                  审核意见：${note ? `<b>${note}</b>` : "（未填写）"}`,
        okText: "确认签发",
        danger: true,
      });
      if (!ok) return;
      try {
        await api(`/api/v1/plans/${planId}/approve`, { method: "POST", body: { note } });
        toast("已签发，快照已冻结", "ok");
        setTimeout(() => window.location.reload(), 350);
      } catch (error) {
        toast(`签发失败：${error.message}`, "err", 4600);
      }
    }));
  }

  const rejectBtn = $("#rejectBtn");
  if (rejectBtn) {
    rejectBtn.addEventListener("click", withLoading(rejectBtn, async () => {
      const reason = window.prompt("退回原因（会记录在审计里，便于复盘）", "指南依据不足，请补充后重新生成");
      if (!reason) return;
      try {
        await api(`/api/v1/plans/${planId}/reject`, { method: "POST", body: { reason } });
        toast("已退回", "info");
        setTimeout(() => window.location.reload(), 350);
      } catch (error) {
        toast(`退回失败：${error.message}`, "err", 4600);
      }
    }));
  }
})();
