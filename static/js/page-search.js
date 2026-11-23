/* 检索调试台：一次请求把四路分数摊开，并把「回答准入」的两道闸门可视化。
   这是面试演示最有用的一页：能当场解释「为什么这条排第一」「为什么这个 query 被拒答」。

   安全注意：召回原文来自指南正文（用户可导入），**一律用 textContent 渲染**，
   不拼 HTML 字符串——旧写法等于给指南正文开了同源存储型 XSS 口子。 */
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

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  /** 分数条：数值只来自后端浮点，但仍按 DOM 构建，保持「本文件零 HTML 拼接」的约束。 */
  function scoreBar(value) {
    const numeric = Number(value) || 0;
    const pct = Math.max(0, Math.min(1, numeric)) * 100;
    const wrap = el("div");
    const bar = el("div", "score-bar");
    const fill = el("span", numeric >= threshold ? "hot" : "");
    fill.style.width = `${pct}%`;
    bar.appendChild(fill);
    wrap.appendChild(bar);
    wrap.appendChild(el("div", "small", numeric.toFixed(3)));
    return wrap;
  }

  function emptyRow() {
    const tr = document.createElement("tr");
    const td = el("td");
    td.colSpan = 8;
    const empty = el("div", "empty", "没有召回任何片段——知识库为空或 query 太偏，方案侧会因此拒答");
    td.appendChild(empty);
    tr.appendChild(td);
    return tr;
  }

  function renderHits(data) {
    const tbody = $("#hitTable tbody");
    tbody.replaceChildren();
    if (!data.hits || !data.hits.length) {
      tbody.appendChild(emptyRow());
      return;
    }
    data.hits.forEach((hit, index) => {
      const tr = document.createElement("tr");
      tr.appendChild(el("td", "num", index + 1));

      const clauseCell = el("td");
      clauseCell.appendChild(el("span", "clause-tag", `第 ${hit.clause_no || "-"} 条`));
      tr.appendChild(clauseCell);

      tr.appendChild(el("td", "small", hit.heading_path || "-"));

      const textCell = el("td", null, hit.text || "");
      textCell.style.maxWidth = "520px";
      tr.appendChild(textCell);

      for (const key of ["score_vector", "score_bm25", "score_fused", "score_rerank"]) {
        const cell = el("td", null, "");
        cell.style.minWidth = "96px";
        cell.appendChild(scoreBar(hit[key]));
        tr.appendChild(cell);
      }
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
      verdictCard.replaceChildren();
      const card = el("div", "card");
      const body = el("div", "card-body");
      const alert = el("div", `alert ${below ? "warn" : "ok"}`);
      const inner = el("div");
      inner.appendChild(el("strong", null,
        `检索最高分 ${top.toFixed(3)} / 门槛 ${threshold.toFixed(2)}` +
        ` → ${below ? "证据不足：生成阶段会拒答" : "足以生成建议（仍需逐条引用校验）"}`));
      inner.appendChild(document.createElement("br"));
      inner.appendChild(el("span", "small",
        `召回 ${data.hits ? data.hits.length : 0} 条，重排 ${data.used_rerank ? "已启用" : "未启用"}。` +
        "注意：过了检索门槛不等于每条建议都对——每条 claim 还要过服务端引用校验。"));
      alert.appendChild(inner);
      body.appendChild(alert);
      card.appendChild(body);
      verdictCard.appendChild(card);
    } catch (error) {
      toast(`检索失败：${error.message}`, "err", 4200);
    }
  }

  async function doAnswerability() {
    const query = queryInput.value.trim();
    if (!query) { toast("先输入问题", "err"); return; }
    try {
      const data = await api(`/api/v1/plans/answerability?query=${encodeURIComponent(query)}`);
      verdictCard.replaceChildren();
      const card = el("div", "card");
      const head = el("div", "card-head");
      head.appendChild(el("h2", null, "回答准入判定"));
      head.appendChild(el("span", "hint",
        "两道闸门：政策规则（越权医疗行为）→ 证据分数（知识库是否有依据）"));
      card.appendChild(head);

      const body = el("div", "card-body");
      const line = el("p");
      line.appendChild(el("span", `badge ${data.allowed ? "ok" : "danger"}`,
        data.allowed ? "允许回答" : `拒答（${data.gate === "policy" ? "政策闸门" : "证据闸门"}）`));
      if (data.refusal_reason) {
        line.appendChild(document.createTextNode(" "));
        line.appendChild(el("span", "small", data.refusal_reason));
      }
      body.appendChild(line);

      const dl = el("dl", "kv");
      dl.appendChild(el("dt", null, "闸门"));
      dl.appendChild(el("dd", null, data.gate));
      dl.appendChild(el("dt", null, "最高分"));
      dl.appendChild(el("dd", null,
        `${Number(data.top_score || 0).toFixed(3)}（门槛 ${Number(data.threshold || 0).toFixed(2)}）`));
      body.appendChild(dl);

      const hits = (data.hits || []).slice(0, 3);
      if (hits.length) {
        body.appendChild(el("div", "section-title", "支撑条款"));
        const ul = el("ul", "small");
        for (const hit of hits) {
          const li = document.createElement("li");
          li.appendChild(el("span", "clause-tag", `第 ${hit.clause_no || "-"} 条`));
          li.appendChild(document.createTextNode(` ${hit.text || ""}`));
          ul.appendChild(li);
        }
        body.appendChild(ul);
      }
      card.appendChild(body);
      verdictCard.appendChild(card);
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
