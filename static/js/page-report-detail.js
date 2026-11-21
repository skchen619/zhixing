/* 报告核对页：三道门禁 + 生成方案。
   核心交互原则：**每个不可逆动作都要一次显式确认**，并且按钮在状态不满足时是禁用的
   （前端禁用只是体验，真正的状态校验在服务端——两条都要有）。 */
(() => {
  const { $, $$, api, toast, confirmDialog, withLoading } = window.zhixing;
  const page = document.getElementById("reportPage");
  if (!page) return;

  const reportId = page.dataset.reportId;
  const revisionId = page.dataset.revisionId;
  const revisionStatus = page.dataset.revisionStatus;
  const rows = $$("#metricTable tbody tr");

  // ---------- 指标行：实时标记「采纳 / 纠偏」 ----------
  function refreshRowTag(row) {
    const input = row.querySelector(".metric-value");
    const tag = row.querySelector(".action-tag");
    if (!input || !tag) return;
    const changed = String(row.dataset.value) !== String(input.value.trim());
    tag.textContent = changed ? "（将按纠偏提交）" : "";
    tag.style.color = changed ? "var(--info)" : "";
  }

  rows.forEach((row) => {
    const input = row.querySelector(".metric-value");
    if (!input) return;
    input.addEventListener("input", () => refreshRowTag(row));
    refreshRowTag(row);
  });

  function collectItems() {
    return rows.map((row) => {
      const input = row.querySelector(".metric-value");
      const code = row.dataset.code;
      const original = String(row.dataset.value ?? "");
      const current = input ? input.value.trim() : original;
      const changed = current !== "" && current !== original;
      const item = {
        metric_code: code,
        action: changed ? "corrected" : "adopted",
        row_version: Number(row.dataset.rowVersion || 1),
      };
      if (changed) item.value_num = Number(current);
      return item;
    }).filter((item) => item.action === "adopted" || Number.isFinite(item.value_num));
  }

  // ---------- 门禁 1 ----------
  const confirmBasicBtn = $("#confirmBasicBtn");
  if (confirmBasicBtn) {
    confirmBasicBtn.addEventListener("click", withLoading(confirmBasicBtn, async () => {
      const patch = {
        name: $("#basicName").value.trim() || null,
        gender: $("#basicGender").value,
        birth_date: $("#basicBirth").value || null,
        report_date: $("#basicReportDate").value || null,
      };
      const ok = await confirmDialog({
        title: "确认基础信息",
        message: `确认后这份档案的姓名/性别/出生日期将作为全链主键（报告、方案、随访都引用它）。<br><br>
                  姓名：<b>${patch.name || "-"}</b>　性别：<b>${patch.gender}</b><br>
                  出生日期：<b>${patch.birth_date || "-"}</b>　体检日期：<b>${patch.report_date || "-"}</b>`,
        okText: "核对无误，确认",
      });
      if (!ok) return;
      try {
        await api(`/api/v1/intake/reports/${reportId}/confirm-basic`, { method: "POST", body: patch });
        toast("基础信息已确认", "ok");
        setTimeout(() => window.location.reload(), 350);
      } catch (error) {
        toast(`确认失败：${error.message}`, "err", 4200);
      }
    }));
  }

  // ---------- 门禁 2 ----------
  const adoptAllBtn = $("#adoptAllBtn");
  if (adoptAllBtn) {
    adoptAllBtn.addEventListener("click", () => {
      rows.forEach((row) => {
        const input = row.querySelector(".metric-value");
        if (input) { input.value = row.dataset.value ?? ""; refreshRowTag(row); }
      });
      toast("已全部恢复为 AI 值，点「保存指标审核」提交", "info");
    });
  }

  const saveBtn = $("#saveMetricsBtn");
  if (saveBtn) {
    saveBtn.addEventListener("click", withLoading(saveBtn, async () => {
      const items = collectItems();
      if (!items.length) { toast("没有可提交的指标", "err"); return; }
      const corrected = items.filter((item) => item.action === "corrected").length;
      const ok = await confirmDialog({
        title: "保存指标审核",
        message: `共 ${items.length} 项：采纳 ${items.length - corrected} 项、纠偏 ${corrected} 项。<br><br>
                  保存后系统会自动重算异常判定；<b>保存不等于生效</b>，还需要走门禁 3。`,
        okText: "保存",
      });
      if (!ok) return;
      try {
        await api(`/api/v1/intake/reports/${reportId}/metrics`, { method: "PUT", body: { items } });
        toast("指标审核已保存", "ok");
        setTimeout(() => window.location.reload(), 350);
      } catch (error) {
        toast(`保存失败：${error.message}`, "err", 4600);
      }
    }));
  }

  // ---------- 门禁 3 ----------
  const effectiveBtn = $("#confirmEffectiveBtn");
  if (effectiveBtn) {
    effectiveBtn.addEventListener("click", withLoading(effectiveBtn, async () => {
      const ok = await confirmDialog({
        title: "临床确认并生效",
        message: `确认后本修订（r）会对该客户生效，并冻结快照；<br>
                  <b>生效指针切换后，下游方案只能引用这一版，旧版本标记为已作废。</b>`,
        okText: "确认生效",
        danger: true,
      });
      if (!ok) return;
      try {
        await api(`/api/v1/intake/reports/${reportId}/confirm-effective`, { method: "POST" });
        toast("已生效，可以生成干预方案了", "ok");
        setTimeout(() => window.location.reload(), 350);
      } catch (error) {
        toast(`生效失败：${error.message}`, "err", 4600);
      }
    }));
  }

  // ---------- 生成方案 ----------
  const planBtn = $("#generatePlanBtn");
  if (planBtn) {
    planBtn.addEventListener("click", withLoading(planBtn, async () => {
      const ok = await confirmDialog({
        title: "生成干预方案草稿",
        message: `系统会按「生效修订的异常指标 + 指南条款」生成 28 天方案草稿。<br>
                  如果知识库里找不到依据，会<b>直接拒答</b>而不是编造建议。`,
        okText: "开始生成",
      });
      if (!ok) return;
      toast("正在按指南生成草稿…", "info");
      try {
        const plan = await api("/api/v1/plans/generate", {
          method: "POST",
          body: { revision_id: revisionId },
        });
        toast(plan.refusal_reason ? "生成完成：系统判定无依据，已拒答" : "草稿已生成，去签发", plan.refusal_reason ? "info" : "ok", 3200);
        window.location.href = `/plans/${plan.id}`;
      } catch (error) {
        toast(`生成失败：${error.message}`, "err", 4600);
      }
    }));
  }

  console.debug("report", reportId, "revision", revisionStatus);
})();
