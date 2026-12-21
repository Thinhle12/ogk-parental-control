import { h, clear, toast } from "./dom.js";
import { get, post, ApiError } from "./api.js";

// One listener for the whole page life, not one per render.
let stopPaint = () => {};
window.addEventListener("mouseup", () => stopPaint());

const CATS = ["education", "entertainment", "social", "game", "restricted", "uncategorized"];
const CAT_VI = { education: "Giáo dục", entertainment: "Giải trí", social: "Mạng xã hội", game: "Trò chơi", restricted: "Không phù hợp lứa tuổi", uncategorized: "Chưa phân loại" };
const DAYS = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"];

function defaults() {
  return {
    daily_quota: { weekday_minutes: 120, weekend_minutes: 180 },
    weekly_schedule: Array.from({ length: 7 }, () => Array.from({ length: 48 }, (_, s) => s >= 14 && s < 42)),
    app_rules: [], domain_rules: [], safe_search_enforced: true, blocked_categories: ["restricted", "social"],
    offline_fallback: "fail_open", offline_fallback_after_days: 3,
  };
}

function select(options, value, labels) {
  const el = h("select", {}, options.map((o) => h("option", { value: o }, labels ? labels[o] : o)));
  el.value = value;
  return el;
}

export async function policyView(box, childId) {
  clear(box);
  const err = h("p", { class: "err", role: "alert" });
  let history;
  try {
    history = await get(`/policy/history?child_id=${childId}`);
  } catch (ex) {
    box.append(h("p", { class: "err" }, ex instanceof ApiError ? ex.message : "Có lỗi xảy ra"));
    return;
  }
  const cur = history.find((x) => x.is_active);
  const rules = cur ? JSON.parse(cur.rules_json) : defaults();

  const wd = h("input", { type: "number", min: "0", max: "1440", value: rules.daily_quota.weekday_minutes });
  const we = h("input", { type: "number", min: "0", max: "1440", value: rules.daily_quota.weekend_minutes });
  const safe = h("input", { type: "checkbox", checked: rules.safe_search_enforced });
  const blocked = new Set(rules.blocked_categories ?? ["restricted", "social"]);
  const groupList = h("div", { class: "grouplist" });
  let groupsCache = null;
  async function showGroup(c, btn) {
    if (groupList.dataset.open === c) { clear(groupList); delete groupList.dataset.open; return; }
    try { groupsCache ??= await get("/policy/categories"); } catch { toast("Không tải được danh sách", true); return; }
    clear(groupList);
    groupList.dataset.open = c;
    const names = groupsCache[c] ?? [];
    groupList.append(h("p", {}, h("b", {}, `${CAT_VI[c]}: ${names.length} trang`), " (chặn cả tên miền con). Muốn mở lại một trang, thêm luật \"Cho phép\"."),
      h("p", { class: "domains" }, names.join(", ")));
  }
  const blockedBox = h("div", { class: "row groups" }, ["social", "game", "entertainment", "restricted"].map((c) =>
    h("div", { class: "group" },
      h("label", {}, CAT_VI[c], h("input", { type: "checkbox", checked: blocked.has(c), on: { change: (e) => { if (e.target.checked) blocked.add(c); else blocked.delete(c); } } })),
      h("button", { type: "button", class: "linkbtn", on: { click: (e) => showGroup(c, e.target) } }, "Xem danh sách"))));
  const fb = select(["fail_open", "fail_closed"], rules.offline_fallback, { fail_open: "Mở khi mất mạng (fail-open)", fail_closed: "Khóa khi mất mạng (fail-closed)" });
  const fbDays = h("input", { type: "number", min: "1", max: "30", value: rules.offline_fallback_after_days });

  // 7 x 48 grid; click or drag to paint.
  const sched = rules.weekly_schedule.map((r) => r.slice());
  let paint = null;
  const cells = [];
  stopPaint = () => { paint = null; };
  const hh = (si) => `${String(Math.floor(si / 2)).padStart(2, "0")}:${si % 2 ? "30" : "00"}`;
  const hover = h("p", { class: "schedhover" }, "Rê chuột vào một ô để xem giờ.");
  const grid = h("table", { class: "sched", on: { mouseleave: () => { paint = null; hover.textContent = "Rê chuột vào một ô để xem giờ."; } } },
    h("thead", {}, h("tr", {}, h("th", {}), Array.from({ length: 24 }, (_, hr) => h("th", { colspan: "2", class: "hr" }, String(hr))))),
    h("tbody", {}, DAYS.map((d, di) => h("tr", {}, h("th", {}, d), sched[di].map((on, si) => {
      const edge = si % 2 === 0 ? " h" : "";  // each hour starts with a darker line
      const td = h("td", { class: (on ? "on" : "") + edge, title: `${d} ${hh(si)}–${hh((si + 1) % 48)}` });
      const set = (v) => { sched[di][si] = v; td.className = (v ? "on" : "") + edge; };
      td.addEventListener("mousedown", (e) => { e.preventDefault(); paint = !sched[di][si]; set(paint); });
      td.addEventListener("mouseenter", () => {
        hover.textContent = `${d}, ${hh(si)}–${hh((si + 1) % 48)}: ${sched[di][si] ? "được dùng máy" : "không được dùng"}`;
        if (paint !== null) set(paint);
      });
      cells.push(td);
      return td;
    })))));

  const appRows = rules.app_rules.map((r) => ({ ...r }));
  const domRows = rules.domain_rules.map((r) => ({ ...r }));
  const appBox = h("div", {});
  const domBox = h("div", {});

  function ruleTable(rows, box, cols, blank) {
    clear(box);
    const head = h("tr", {}, [...cols.map((c) => h("th", {}, c.label)), h("th", {})]);
    const body = rows.map((row, i) => h("tr", {}, [...cols.map((c) => h("td", {}, c.input(row))),
      h("td", {}, h("button", { type: "button", on: { click: () => { rows.splice(i, 1); ruleTable(rows, box, cols, blank); } } }, "Xóa"))]));
    box.append(h("table", {}, h("thead", {}, head), h("tbody", {}, body)),
      h("button", { type: "button", on: { click: () => { rows.push(blank()); ruleTable(rows, box, cols, blank); } } }, "+ Thêm luật"));
  }
  const text = (key, ph) => (row) => h("input", { type: "text", value: row[key] ?? "", placeholder: ph, maxlength: "260", on: { input: (e) => { row[key] = e.target.value; } } });
  const pick = (key, opts, labels) => (row) => { const s = select(opts, row[key], labels); s.addEventListener("change", () => { row[key] = s.value; }); return s; };
  const act = pick("action", ["block", "allow"], { block: "Chặn", allow: "Cho phép" });
  ruleTable(appRows, appBox, [
    { label: "Tên tiến trình", input: text("process_name", "vd: game.exe") },
    { label: "SHA-256 (tùy chọn)", input: (row) => h("input", { type: "text", value: row.sha256 ?? "", placeholder: "64 ký tự hex", maxlength: "64", on: { input: (e) => { row.sha256 = e.target.value.trim() || null; } } }) },
    { label: "Hành động", input: act }, { label: "Nhóm", input: pick("category", CATS, CAT_VI) }],
  () => ({ process_name: "", sha256: null, action: "block", category: "game" }));
  ruleTable(domRows, domBox, [
    { label: "Tên miền", input: text("domain", "vd: example.com") },
    { label: "Hành động", input: act }, { label: "Nhóm", input: pick("category", CATS, CAT_VI) }],
  () => ({ domain: "", action: "block", category: "uncategorized" }));

  const save = h("button", { class: "pri", type: "button", on: { click: async () => {
    err.textContent = "";
    const quotas = [wd, we].map((i) => (i.value.trim() === "" ? NaN : Number(i.value)));
    if (quotas.some((q) => !Number.isInteger(q) || q < 0 || q > 1440)) { err.textContent = "Giờ tối đa phải là số phút từ 0 đến 1440"; return; }
    if (quotas.includes(0) && !confirm("Một trong hai giá trị là 0 phút: con sẽ không được dùng máy vào những ngày đó. Tiếp tục?")) return;
    save.disabled = true;
    const next = {
      daily_quota: { weekday_minutes: quotas[0], weekend_minutes: quotas[1] },
      weekly_schedule: sched, app_rules: appRows, domain_rules: domRows,
      safe_search_enforced: safe.checked, blocked_categories: [...blocked], offline_fallback: fb.value, offline_fallback_after_days: Number(fbDays.value),
    };
    try {
      const r = await post("/policy", { child_id: Number(childId), rules: next });
      toast(`Đã lưu chính sách, phiên bản ${r.version}`);
      policyView(box, childId);
    } catch (ex) {
      err.textContent = ex instanceof ApiError ? ex.message : "Có lỗi xảy ra";
      save.disabled = false;
    }
  } } }, "Lưu chính sách mới");

  box.append(
    h("div", { class: "card" }, h("h2", {}, "Giờ sử dụng tối đa mỗi ngày"), h("div", { class: "row" },
      h("label", {}, "Ngày thường (phút)", wd), h("label", {}, "Cuối tuần (phút)", we))),
    h("div", { class: "card" }, h("h2", {}, "Khung giờ được dùng"), h("p", { class: "mut" }, "Ô xanh là được dùng máy. Bấm hoặc kéo chuột để đổi. Mỗi ô 30 phút, vạch đậm đánh dấu đầu mỗi giờ."), hover, h("div", { class: "schedwrap" }, grid)),
    h("div", { class: "card" }, h("h2", {}, "Nhóm trang web chặn sẵn"), h("p", { class: "mut" }, "Chặn các tên miền đã biết thuộc nhóm được chọn, không cần thêm luật. Muốn mở lại một trang, thêm luật tên miền \"Cho phép\"."), blockedBox, groupList),
    h("div", { class: "card" }, h("h2", {}, "Luật ứng dụng"), appBox),
    h("div", { class: "card" }, h("h2", {}, "Luật tên miền"), domBox),
    h("div", { class: "card" }, h("h2", {}, "Khác"), h("div", { class: "row" },
      h("label", {}, "Ép SafeSearch", safe), h("label", {}, "Khi mất kết nối với máy chủ", fb), h("label", {}, "Sau (ngày)", fbDays))),
    err, save,
    h("div", { class: "card" }, h("h2", {}, "Lịch sử phiên bản"), h("table", {}, h("tbody", {}, history.map((x) => h("tr", {}, h("td", {}, `Phiên bản ${x.version}`), h("td", {}, new Date(x.created_at).toLocaleString("vi-VN")), h("td", {}, x.is_active ? "đang dùng" : "")))))),
  );
}
