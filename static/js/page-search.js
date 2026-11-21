/* 检索调试台：一次请求把四路分数摊开，并把「回答准入」的两道闸门可视化。
   这是面试演示最有用的一页：能当场解释「为什么这条排第一」「为什么这个 query 被拒答」。 */
(() => {
  const { $, $$, api, toast } = window.zhixing;
  const queryInput = document.getElementById("queryInput");
  const topKInput = document.getElementById("topKInput");
  const searchBtn = document.getElementById("searchBtn");
  const answerBtn = document.getElementById("answerabilityBtn");
  const resultCard = document.getElementById("resultCard");
  const verdictCard = document.getElementById("verdictCard");
  if (!queryInput || !searchBtn) return;

  const threshold = Number(document.body.dataset.threshold || 0);

  function scoreBar(value) {
    const pct = Math.max(0, Math.min(1, Number(value) || 0)) * 100;
    const hot = Number(value) >= threshold ? "hot" : "";
    return `<div class="score-bar"><span class="${hot}" style="width:${pct}%"></span></div>
            <div class="small">${(Number(value) || 0).toFixed(3)}</div>`;
  }

  function renderHits(data) {
    const tbody = $("#hitTable tbody");
    tbody.innerHTML = "";
    if (!data.hits || !data.hits.length) {
      tbody.innerHTML = `<tr><td colspan="8"><div class="empty">没有召回任何片段——知识库为空或 query 太偏，方案侧会因此拒答</div></td></tr>`;
      return;
    }
    data.hits.forEach((hit, index) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td class="num">${index + 1}</td>
        <td><span class="clause-tag">第 ${hit.clause_no || "-"} 条</span></td>
        <td class="small">${hit.heading_path || "-"}</td>
        <td style="max-width:520px">${hit.text}</td>
        <td style="min-width:96px">${scoreBar(hit.score_vector)}</td>
        <td style="min-width:96px">${scoreBar(hit.score_bm25)}</td>
        <td style="min-width:96px">${scoreBar(hit.score_fused)}</td>
        <td style="min-width:96px">${scoreBar(hit.score_rerank)}</td>`;
      tbody.appendChild(tr);
    });
  }

  async function doSearch() {
    const query = queryInput.value.trim();
    if (!query) { toast("先输入问题", "err"); return; }
    try {
      const data = await api("/api/v1/kb/search", {
        method: "POST",
        body: { query, top_k: Number(topKInput.value) || 5 },
      });
      resultCard.style.display = "";
      renderHits(data);
      const top = Number(data.top_score || 0);
      const below = top < threshold;
      verdictCard.innerHTML = `
        <div class="card">
          <div class="card-body">
            <div class="alert ${below ? "warn" : "ok"}">
              <div>
                <strong>检索最高分 ${top.toFixed(3)} / 门槛 ${threshold.toFixed(2)}
                  → ${below ? "证据不足：生成阶段会拒答" : "足以生成建议（仍需逐条引用校验）"}</strong><br>
                <span class="small">
                  召回 ${data.hits ? data.hits.length : 0} 条，重排 ${data.used_rerank ? "已启用" : "未启用"}。
                  注意：过了检索门槛不等于每条建议都对——每条 claim 还要过服务端引用校验。
                </span>
              </div>
            </div>
          </div>
        </div>`;
    } catch (error) {
      toast(`检索失败：${error.message}`, "err", 4200);
    }
  }

  async function doAnswerability() {
    const query = queryInput.value.trim();
    if (!query) { toast("先输入问题", "err"); return; }
    try {
      const data = await api(`/api/v1/plans/answerability?query=${encodeURIComponent(query)}`);
      const badge = data.allowed
        ? `<span class="badge ok">允许回答</span>`
        : `<span class="badge danger">拒答（${data.gate === "policy" ? "政策闸门" : "证据闸门"}）</span>`;
      const hitList = (data.hits || []).slice(0, 3).map((hit) =>
        `<li><span class="clause-tag">第 ${hit.clause_no || "-"} 条</span> ${hit.text}</li>`).join("");
      verdictCard.innerHTML = `
        <div class="card">
          <div class="card-head">
            <h2>回答准入判定</h2>
            <span class="hint">两道闸门：政策规则（越权医疗行为）→ 证据分数（知识库是否有依据）</span>
          </div>
          <div class="card-body">
            <p>${badge} ${data.refusal_reason ? `<span class="small">${data.refusal_reason}</span>` : ""}</p>
            <dl class="kv">
              <dt>闸门</dt><dd>${data.gate}</dd>
              <dt>最高分</dt><dd>${Number(data.top_score || 0).toFixed(3)}（门槛 ${Number(data.threshold || 0).toFixed(2)}）</dd>
            </dl>
            ${hitList ? `<div class="section-title">支撑条款</div><ul class="small">${hitList}</ul>` : ""}
          </div>
        </div>`;
    } catch (error) {
      toast(`准入检查失败：${error.message}`, "err", 4200);
    }
  }

  searchBtn.addEventListener("click", doSearch);
  answerBtn.addEventListener("click", doAnswerability);
  queryInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") doSearch();
  });
  $$(".quick-q").forEach((button) => {
    button.addEventListener("click", () => {
      queryInput.value = button.textContent.trim();
      doSearch();
    });
  });
})();
