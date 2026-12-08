import { h, svg, fmtMinutes } from "./dom.js";

// Vertical bar chart of {date,total_sec}; SVG so no external library is needed.
export function barChart(buckets) {
  const W = 560, H = 190, padL = 36, padB = 24, padT = 8;
  const max = Math.max(60, ...buckets.map((b) => b.total_sec));
  const n = Math.max(1, buckets.length);
  const bw = (W - padL - 8) / n;
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: "100%", role: "img", "aria-label": "Thời gian sử dụng theo ngày" });
  root.append(svg("line", { x1: padL, y1: H - padB, x2: W - 4, y2: H - padB, stroke: "#d9dde5" }));
  root.append(svg("text", { x: 2, y: padT + 8 }, fmtMinutes(max)));
  root.append(svg("text", { x: 2, y: H - padB }, "0"));
  buckets.forEach((b, i) => {
    const bh = ((H - padB - padT) * b.total_sec) / max;
    const x = padL + i * bw + 3;
    const rect = svg("rect", { class: "bar", x, y: H - padB - bh, width: Math.max(2, bw - 6), height: Math.max(0, bh) });
    rect.append(svg("title", {}, `${b.date}: ${fmtMinutes(b.total_sec)}`));
    root.append(rect);
    root.append(svg("text", { x: x + (bw - 6) / 2, y: H - 8, "text-anchor": "middle" }, b.date.slice(5)));
  });
  return root;
}

// Horizontal bars for a top-N list; `fmt` formats the value.
export function hBars(items, valueOf, fmt, emptyText) {
  if (!items.length) return h("p", { class: "mut" }, emptyText);
  const max = Math.max(1, ...items.map(valueOf));
  return h("div", { class: "bars" }, items.map((it) =>
    h("div", { class: "hbar" },
      h("span", { class: "name", title: it.subject }, it.subject),
      h("div", { class: "track" }, h("div", { class: "fill", style: `width:${Math.round((100 * valueOf(it)) / max)}%` })),
      h("span", { class: "val" }, fmt(valueOf(it))),
    )));
}
