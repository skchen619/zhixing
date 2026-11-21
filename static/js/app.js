/* 全站共用：API 调用、toast、确认弹窗、小工具。
   刻意不引任何前端框架——这个项目的重点是把「AI 产出 → 人工确认」的流程跑通，
   不是做一套前端工程化示范。 */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function toast(message, type = "info", ms = 2600) {
  const wrap = $("#toastWrap");
  if (!wrap) return;
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), ms);
}

/** 统一 API 调用：把后端的 {code,message} 错误结构翻成人话。 */
async function api(path, { method = "GET", body, headers = {}, raw = false } = {}) {
  const opts = { method, headers: { ...headers } };
  if (body instanceof FormData) {
    opts.body = body;
  } else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  if (!resp.ok) {
    let detail = `${resp.status} ${resp.statusText}`;
    try {
      const data = await resp.json();
      if (data && data.detail) {
        detail = typeof data.detail === "string" ? data.detail : (data.detail.message || JSON.stringify(data.detail));
      }
    } catch (e) { /* 非 JSON 错误体，保留状态码 */ }
    throw new Error(detail);
  }
  if (raw) return resp;
  if (resp.status === 204) return null;
  return resp.json();
}

/** 确认弹窗（替代 window.confirm，样式统一、也方便以后加审计字段）。 */
function confirmDialog({ title = "确认操作", message = "", okText = "确认", danger = false } = {}) {
  return new Promise((resolve) => {
    const mask = document.createElement("div");
    mask.className = "modal-mask";
    mask.innerHTML = `
      <div class="modal">
        <h3>${title}</h3>
        <p>${message}</p>
        <div class="modal-actions">
          <button class="btn" data-act="cancel">取消</button>
          <button class="btn ${danger ? "danger" : "primary"}" data-act="ok">${okText}</button>
        </div>
      </div>`;
    const close = (value) => { mask.remove(); resolve(value); };
    mask.addEventListener("click", (event) => {
      if (event.target === mask) close(false);
      const act = event.target.closest("[data-act]");
      if (!act) return;
      close(act.dataset.act === "ok");
    });
    document.body.appendChild(mask);
  });
}

/** 按钮 loading 态：防重复提交（门禁类操作最怕连点两次）。 */
function withLoading(button, fn) {
  return async (...args) => {
    if (button.dataset.loading === "1") return;
    const original = button.innerHTML;
    button.dataset.loading = "1";
    button.disabled = true;
    button.textContent = "处理中…";
    try {
      return await fn(...args);
    } finally {
      button.dataset.loading = "0";
      button.disabled = false;
      button.innerHTML = original;
    }
  };
}

window.zhixing = { $, $$, api, toast, confirmDialog, withLoading };
