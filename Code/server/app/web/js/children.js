import { h, clear, toast } from "./dom.js";
import { get, post, ApiError } from "./api.js";

export async function childrenView(root) {
  clear(root);
  root.append(h("h1", {}, "Các con"));
  const list = h("div", {});
  root.append(list);
  const err = h("p", { class: "err", role: "alert" });

  const name = h("input", { type: "text", required: true, maxlength: "100", placeholder: "Tên" });
  const year = h("input", { type: "number", required: true, min: "2000", max: String(new Date().getFullYear()), placeholder: "Năm sinh" });
  const add = h("form", { class: "card", on: { submit: async (e) => {
    e.preventDefault();
    err.textContent = "";
    try {
      await post("/children", { name: name.value, birth_year: Number(year.value) });
      name.value = "";
      year.value = "";
      toast("Đã thêm");
      load();
    } catch (ex) {
      err.textContent = ex instanceof ApiError ? ex.message : "Có lỗi xảy ra";
    }
  } } }, h("h2", {}, "Thêm con"), h("div", { class: "row" }, name, year, h("button", { class: "pri", type: "submit" }, "Thêm")), err);
  root.append(add);

  async function load() {
    clear(list);
    let kids;
    try {
      kids = await get("/children");
    } catch (ex) {
      list.append(h("p", { class: "err" }, ex instanceof ApiError ? ex.message : "Có lỗi xảy ra"));
      return;
    }
    if (!kids.length) list.append(h("p", { class: "mut" }, "Chưa có con nào. Hãy thêm bên dưới."));
    for (const k of kids) {
      list.append(h("div", { class: "card row" },
        h("strong", {}, k.name), h("span", { class: "mut" }, `sinh năm ${k.birth_year}`),
        h("a", { class: "btn pri", href: `#/child/${k.id}/overview` }, "Mở")));
    }
  }
  await load();
}
