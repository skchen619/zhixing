/* 报告列表页：上传 PDF。
   上传后后端在 inline 模式同步跑完解析，直接跳到核对页——省掉轮询，
   也符合「演示时点一下就能看到结果」的目标。 */
(() => {
  const { api, toast, withLoading } = window.zhixing;
  const fileInput = document.getElementById("reportFile");
  const dateInput = document.getElementById("reportDate");
  const button = document.getElementById("uploadBtn");
  const hint = document.getElementById("uploadHint");
  if (!button) return;

  button.addEventListener("click", withLoading(button, async () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      toast("先选一份 PDF", "err");
      return;
    }
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      toast("目前只接受 PDF", "err");
      return;
    }
    hint.textContent = `正在上传 ${(file.size / 1024).toFixed(0)} KB 并解析…`;
    const form = new FormData();
    form.append("file", file);
    if (dateInput.value) form.append("report_date", dateInput.value);
    try {
      const result = await api("/api/v1/intake/reports", { method: "POST", body: form });
      toast(result.created ? "解析完成，进入核对" : "这份文件传过，已复用原报告", "ok");
      window.location.href = `/reports/${result.report_id}`;
    } catch (error) {
      hint.textContent = "";
      toast(`上传失败：${error.message}`, "err", 4200);
    }
  }));
})();
