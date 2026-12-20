import { h, clear, toast, fmtMinutes, fmtTime } from "./dom.js";
import { get, post, ApiError } from "./api.js";
import { barChart, hBars } from "./charts.js";

const REQ_VI = { extend_time: "Xin thêm giờ", unblock_mistake: "Chặn nhầm" };

export async function overviewView(box, childId) {
  clear(box);
  let range = "day";
  const body = h("div", {});
  const err = h("p", { class: "err", role: "alert" });
  const rangeBtns = ["day", "week"].map((r) => h("button", { type: "button", on: { click: () => { range = r; render(); } } }, r === "day" ? "Hôm nay" : "7 ngày"));
  box.append(h("div", { class: "row card" }, rangeBtns, h("span", { class: "mut" }, "Chọn khoảng thời gian")), err, body);

  const devices = await get(`/children/${childId}/devices`).catch(() => []);
  const active = devices.filter((d) => !d.revoked_at);

  async function command(type, payload) {
    err.textContent = "";
    if (!active.length) { err.textContent = "Chưa có thiết bị nào được ghép"; return; }
    try {
      const results = await Promise.allSettled(active.map((d) => post("/commands", { device_id: d.id, type, payload })));
      const ok = results.filter((r) => r.status === "fulfilled").length;
      const first = results.find((r) => r.status === "rejected");
      if (first) err.textContent = `Gửi được ${ok}/${active.length} thiết bị. ${first.reason instanceof ApiError ? first.reason.message : "Có lỗi xảy ra"}`;
      else toast(`Đã gửi lệnh tới ${ok} thiết bị`);
    } catch (ex) {
      err.textContent = ex instanceof ApiError ? ex.message : "Có lỗi xảy ra";
    }
  }

  async function resolve(req, decision, minutes, msgInput) {
    err.textContent = "";
    const response_message = msgInput.value.trim() || (decision === "approved" ? "Đồng ý" : "Không đồng ý");
    try {
      await post(`/requests/${req.id}/resolve`, { decision, response_message, minutes });
      toast("Đã trả lời");
      render();
    } catch (ex) {
      err.textContent = ex instanceof ApiError ? ex.message : "Có lỗi xảy ra";
    }
  }

  async function render() {
    clear(body);
    let s, pending;
    try {
      [s, pending] = await Promise.all([get(`/reports/summary?child_id=${childId}&range=${range}`), get(`/requests?child_id=${childId}&status=pending`)]);
    } catch (ex) {
      body.append(h("p", { class: "err" }, ex instanceof ApiError ? ex.message : "Có lỗi xảy ra"));
      return;
    }
    const total = s.buckets.reduce((a, b) => a + b.total_sec, 0);
    const minutes = h("input", { type: "number", min: "1", max: "240", value: 15 });
    body.append(
      h("div", { class: "card" }, h("h2", {}, "Điều khiển nhanh"), h("div", { class: "row" },
        h("button", { class: "bad", type: "button", on: { click: () => command("lock_now") } }, "Khóa ngay"),
        h("button", { type: "button", on: { click: () => command("unlock") } }, "Mở khóa"),
        h("button", { type: "button", title: "Bỏ chế độ mở khóa và số phút đã cộng hôm nay: máy chạy lại theo hạn mức và giờ đã đặt", on: { click: () => command("cancel_unlock") } }, "Hủy mở khóa"),
        h("label", {}, "Cộng thêm (phút)", minutes),
        h("button", { class: "pri", type: "button", on: { click: () => command("extend_minutes", { minutes: Number(minutes.value) }) } }, "Cộng giờ"))),
      h("div", { class: "card" }, h("h2", {}, `Thời gian sử dụng (${range === "day" ? "hôm nay" : "7 ngày"})`),
        h("p", { class: "mut" }, `Tổng: ${fmtMinutes(total)}`), barChart(s.buckets)),
      h("div", { class: "grid2" },
        h("div", { class: "card" }, h("h2", {}, "Top 10 ứng dụng"), hBars(s.top_apps, (a) => a.total_sec, fmtMinutes, "Chưa có dữ liệu")),
        h("div", { class: "card" }, h("h2", {}, "Top 10 tên miền"), hBars(s.top_domains, (d) => d.count, (n) => `${n} lần`, "Chưa có dữ liệu"))),
      h("div", { class: "card" }, h("h2", {}, "Số lần bị chặn"), h("p", {}, h("strong", {}, String(s.blocked_count)), " lần ứng dụng hoặc tên miền bị chặn")),
      h("div", { class: "card" }, h("h2", {}, "Yêu cầu của trẻ đang chờ"),
        pending.length ? pending.map((r) => {
          const msg = h("input", { type: "text", maxlength: "500", placeholder: "Lời nhắn cho con" });
          const mins = h("input", { type: "number", min: "1", max: "240", value: 15 });
          return h("div", { class: "row", style: "margin-bottom:8px" },
            h("span", { class: "tag" }, REQ_VI[r.type] || r.type), h("span", {}, r.message || "(không có lời nhắn)"), h("span", { class: "mut" }, fmtTime(r.created_at)),
            msg, r.type === "extend_time" ? mins : null,
            h("button", { class: "pri", type: "button", on: { click: () => resolve(r, "approved", Number(mins.value) || 15, msg) } }, "Đồng ý"),
            h("button", { type: "button", on: { click: () => resolve(r, "denied", 15, msg) } }, "Từ chối"));
        }) : h("p", { class: "mut" }, "Không có yêu cầu nào")),
      h("div", { class: "card" }, h("h2", {}, "Yêu cầu gần đây"),
        s.recent_requests.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Loại", "Trạng thái", "Lời nhắn", "Trả lời", "Lúc"].map((t) => h("th", {}, t)))),
          h("tbody", {}, s.recent_requests.map((r) => h("tr", {}, h("td", {}, REQ_VI[r.type] || r.type), h("td", {}, r.status), h("td", {}, r.message || ""), h("td", {}, r.response_message || ""), h("td", {}, fmtTime(r.created_at))))))
          : h("p", { class: "mut" }, "Chưa có")),
    );
  }
  await render();
}
