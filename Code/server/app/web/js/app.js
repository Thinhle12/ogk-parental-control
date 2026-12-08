import { h, clear } from "./dom.js";
import { get, post, setUnauthorizedHandler } from "./api.js";
import { loginView } from "./auth.js";
import { childrenView } from "./children.js";
import { overviewView } from "./overview.js";
import { policyView } from "./policy.js";
import { devicesView } from "./devices.js";
import { auditView } from "./audit.js";

const root = document.getElementById("view");
const nav = document.getElementById("nav");
let loggedIn = false;

function setNav() {
  clear(nav);
  if (!loggedIn) return;
  nav.append(
    h("a", { class: "btn", href: "#/children" }, "Các con"),
    h("button", { type: "button", on: { click: async () => { try { await post("/auth/logout"); } catch { /* already out */ } showLogin(); } } }, "Đăng xuất"));
}

function showLogin() {
  loggedIn = false;
  setNav();
  loginView(root, () => { loggedIn = true; setNav(); location.hash = "#/children"; route(); });
}

setUnauthorizedHandler(() => { if (loggedIn) showLogin(); });

const TABS = [["overview", "Tổng quan"], ["policy", "Chính sách"], ["devices", "Thiết bị & dữ liệu"], ["audit", "Nhật ký"]];

let renderSeq = 0;

async function childPage(id, tab, seq) {
  clear(root);
  let kids;
  try {
    kids = await get("/children");
  } catch {
    return;
  }
  if (seq !== renderSeq) return; // a newer navigation started while we waited
  const child = kids.find((k) => String(k.id) === id);
  if (!child) {
    root.append(h("p", { class: "err" }, "Không tìm thấy con này"), h("a", { href: "#/children" }, "Quay lại"));
    return;
  }
  const box = h("div", {});
  root.append(h("h1", {}, child.name),
    h("div", { class: "tabs" }, TABS.map(([k, label]) => h("a", { href: `#/child/${id}/${k}`, class: k === tab ? "on" : "" }, label))), box);
  if (tab === "policy") await policyView(box, id);
  else if (tab === "devices") await devicesView(box, id, child.name, () => {});
  else if (tab === "audit") await auditView(box, id);
  else await overviewView(box, id);
}

async function route() {
  const seq = ++renderSeq;
  const m = location.hash.match(/^#\/child\/(\d+)\/(overview|policy|devices|audit)$/);
  if (!loggedIn) {
    try {
      await get("/children");
      loggedIn = true;
      setNav();
    } catch {
      showLogin();
      return;
    }
  }
  if (seq !== renderSeq) return;
  if (m) await childPage(m[1], m[2], seq);
  else await childrenView(root);
}

window.addEventListener("hashchange", route);
route();
