import { h, clear } from "./dom.js";
import { post, ApiError } from "./api.js";

export function loginView(root, onDone) {
  clear(root);
  const err = h("p", { class: "err", role: "alert" });
  const email = h("input", { type: "email", required: true, autocomplete: "username" });
  const pw = h("input", { type: "password", required: true, autocomplete: "current-password", minlength: "10" });
  let registering = false;
  const title = h("h1", {}, "Đăng nhập phụ huynh");
  const submit = h("button", { class: "pri", type: "submit" }, "Đăng nhập");
  const switcher = h("button", { type: "button" }, "Chưa có tài khoản? Đăng ký");

  const form = h("form", { class: "card auth", on: { submit: async (e) => {
    e.preventDefault();
    err.textContent = "";
    submit.disabled = true;
    try {
      if (registering) await post("/auth/register", { email: email.value, password: pw.value });
      await post("/auth/login", { email: email.value, password: pw.value });
      onDone();
    } catch (ex) {
      err.textContent = ex instanceof ApiError ? ex.message : "Có lỗi xảy ra";
    } finally {
      submit.disabled = false;
    }
  } } },
  title,
  h("label", {}, "Email", email),
  h("label", {}, "Mật khẩu (ít nhất 10 ký tự)", pw),
  err,
  h("div", { class: "row" }, submit, switcher));

  switcher.addEventListener("click", () => {
    registering = !registering;
    title.textContent = registering ? "Đăng ký phụ huynh" : "Đăng nhập phụ huynh";
    submit.textContent = registering ? "Đăng ký" : "Đăng nhập";
    switcher.textContent = registering ? "Đã có tài khoản? Đăng nhập" : "Chưa có tài khoản? Đăng ký";
    pw.autocomplete = registering ? "new-password" : "current-password";
  });
  root.append(form);
}
