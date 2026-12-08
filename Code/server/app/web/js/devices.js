import { h, clear, toast, fmtTime } from "./dom.js";
import { get, post, ApiError } from "./api.js";

export async function devicesView(box, childId, childName, onErased) {
  clear(box);
  const err = h("p", { class: "err", role: "alert" });
  let devices;
  try {
    devices = await get(`/children/${childId}/devices`);
  } catch (ex) {
    box.append(h("p", { class: "err" }, ex instanceof ApiError ? ex.message : "Có lỗi xảy ra"));
    return;
  }
  const code = h("p", {});
  const pair = h("button", { class: "pri", type: "button", on: { click: async () => {
    err.textContent = "";
    try {
      const r = await post("/enroll/pairing-codes", { child_id: Number(childId) });
      clear(code);
      code.append("Mã ghép đôi: ", h("strong", {}, r.code), h("span", { class: "mut" }, ` (hết hạn lúc ${fmtTime(r.expires_at)})`));
    } catch (ex) {
      err.textContent = ex instanceof ApiError ? ex.message : "Có lỗi xảy ra";
    }
  } } }, "Tạo mã ghép đôi");

  const revoke = async (d) => {
    err.textContent = "";
    try {
      await post(`/devices/${d.id}/revoke`);
      toast("Đã thu hồi thiết bị");
      devicesView(box, childId, childName, onErased);
    } catch (ex) {
      err.textContent = ex instanceof ApiError ? ex.message : "Có lỗi xảy ra";
    }
  };

  const confirmInput = h("input", { type: "text", placeholder: `Gõ lại: ${childName}`, autocomplete: "off" });
  const erase = h("button", { class: "bad", type: "button", disabled: true, on: { click: async () => {
    err.textContent = "";
    try {
      const r = await post(`/children/${childId}/erase-data`);
      toast(`Đã xóa ${r.deleted_events} bản ghi`);
      confirmInput.value = "";
      erase.disabled = true;
      if (onErased) onErased();
    } catch (ex) {
      err.textContent = ex instanceof ApiError ? ex.message : "Có lỗi xảy ra";
    }
  } } }, "Xóa toàn bộ dữ liệu hoạt động");
  confirmInput.addEventListener("input", () => { erase.disabled = confirmInput.value !== childName; });

  box.append(
    h("div", { class: "card" }, h("h2", {}, "Thiết bị đã ghép"),
      devices.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Tên", "Ghép lúc", "Thấy lần cuối", "Trạng thái", ""].map((t) => h("th", {}, t)))),
        h("tbody", {}, devices.map((d) => h("tr", {}, h("td", {}, d.name), h("td", {}, fmtTime(d.enrolled_at)), h("td", {}, d.last_seen_at ? fmtTime(d.last_seen_at) : "chưa"),
          h("td", {}, d.revoked_at ? h("span", { class: "bad" }, "đã thu hồi") : h("span", { class: "ok" }, "đang hoạt động")),
          h("td", {}, d.revoked_at ? null : h("button", { type: "button", on: { click: () => revoke(d) } }, "Thu hồi"))))))
        : h("p", { class: "mut" }, "Chưa có thiết bị nào."),
      h("div", { class: "row" }, pair), code),
    h("div", { class: "card" }, h("h2", {}, "Xóa dữ liệu"),
      h("p", { class: "mut" }, "Xóa mọi sự kiện hoạt động đã ghi của con trên máy chủ và bộ đệm trên thiết bị. Không thể hoàn tác."),
      h("div", { class: "row" }, confirmInput, erase)),
    err);
}
