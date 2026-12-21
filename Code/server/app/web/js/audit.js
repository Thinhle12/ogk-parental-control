import { h, clear, fmtTime } from "./dom.js";
import { get, ApiError } from "./api.js";

const PAGE = 20;

function short(v) {
  if (v === null || v === undefined) return "";
  const s = JSON.stringify(v);
  return s.length > 160 ? s.slice(0, 157) + "..." : s;
}

export async function auditView(box, childId, offset = 0) {
  clear(box);
  let r;
  try {
    r = await get(`/audit?child_id=${childId}&limit=${PAGE}&offset=${offset}`);
  } catch (ex) {
    box.append(h("p", { class: "err" }, ex instanceof ApiError ? ex.message : "Có lỗi xảy ra"));
    return;
  }
  box.append(h("div", { class: "card" }, h("h2", {}, "Nhật ký thay đổi"),
    h("p", { class: "mut" }, "Ai đã thay đổi gì, lúc nào, từ địa chỉ IP nào, giá trị cũ và mới. Con của bạn cũng có quyền xem nhật ký này."),
    r.items.length ? h("table", { class: "audit" }, h("thead", {}, h("tr", {}, ["Lúc", "Ai", "Việc", "Đối tượng", "IP", "Cũ", "Mới"].map((t) => h("th", {}, t)))),
      h("tbody", {}, r.items.map((a) => h("tr", {}, h("td", {}, fmtTime(a.created_at)), h("td", {}, `${a.actor_type} ${a.actor_id ?? ""}`), h("td", {}, a.action),
        h("td", {}, `${a.target_type} ${a.target_id ?? ""}`), h("td", {}, a.ip_address || ""), h("td", { class: "json" }, short(a.old_value)), h("td", { class: "json" }, short(a.new_value))))))
      : h("p", { class: "mut" }, "Chưa có bản ghi."),
    h("div", { class: "row" },
      h("button", { type: "button", disabled: offset === 0, on: { click: () => auditView(box, childId, Math.max(0, offset - PAGE)) } }, "Trước"),
      h("span", { class: "mut" }, `${Math.min(r.total, offset + 1)}-${Math.min(r.total, offset + PAGE)} / ${r.total}`),
      h("button", { type: "button", disabled: offset + PAGE >= r.total, on: { click: () => auditView(box, childId, offset + PAGE) } }, "Sau"))));
}
