"use strict";
const $ = (id) => document.getElementById(id),
  esc = (v) =>
    String(v ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
const labels = {
  automatic: "自动匹配",
  confirmed: "已确认",
  review: "待核",
  unmatched: "未匹配",
  stale: "需重核",
  queued: "等待中",
  running: "套车烘焙中",
  rendering: "生成六视图",
  done: "完成",
  failed: "失败",
  cancelled: "已取消",
};
const option = (v, s) =>
  '<option value="' + esc(v) + '">' + esc(s) + "</option>";
const picked = new Set(),
  trials = new Set();
let data = { models: [], patterns: [] },
  patterns = {},
  jobs = [],
  page = 0,
  jpage = 0,
  filtered = [],
  tab = "setup",
  busy = false,
  notice,
  focusRow;
async function api(url, body) {
  const res = await fetch(
    "/" + url,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
  const result = await res.json();
  if (!res.ok) throw Error(result.error);
  return result;
}
function toast(s) {
  clearTimeout(notice);
  $("toast").textContent = s;
  $("toast").hidden = false;
  notice = setTimeout(() => ($("toast").hidden = true), 6000);
}
window.addEventListener("unhandledrejection", (e) => toast(e.reason.message));
function show(t) {
  tab = t;
  for (const k of ["setup", "tasks", "library"]) {
    $(k).hidden = k !== t;
    $(k + "Tab").classList.toggle("active", k === t);
  }
  window.scrollTo(0, 0);
  if (t === "library") assetRows();
}
for (const [k, v] of Object.entries({
  tasks: "套车任务",
  setup: "3D 模型管理",
  library: "版型图管理",
})) {
  const b = document.createElement("button");
  b.id = k + "Tab";
  b.textContent = v;
  b.onclick = () => show(k);
  $("tabs").append(b);
}
function match(v, id) {
  return $(id)
    .value.trim()
    .toLowerCase()
    .split(/\s+/)
    .every((s) => JSON.stringify(v).toLowerCase().includes(s));
}
const ready = (m) =>
  m.pattern_id && ["automatic", "confirmed"].includes(m.pattern_status);
const label = (s) =>
  '<span class="' +
  (["automatic", "confirmed", "done"].includes(s)
    ? "good"
    : s === "failed"
      ? "bad"
      : "warn") +
  '">' +
  esc(labels[s] || s) +
  "</span>";
function select(set, id, on) {
  if (on) set.add(id);
  else set.delete(id);
}
function pages(id, n, p, go, limit = 20) {
  $(id).innerHTML =
    "<button " +
    (p ? "" : "disabled") +
    ">上一页</button> " +
    (p + 1) +
    " / " +
    Math.max(1, Math.ceil(n / limit)) +
    " · " +
    n +
    " 条 <button " +
    ((p + 1) * limit >= n ? "disabled" : "") +
    ">下一页</button>";
  $(id).firstChild.onclick = () => go(p - 1);
  $(id).lastChild.onclick = () => go(p + 1);
}
function summary() {
  $("count").textContent =
    "已选 " +
    picked.size +
    " 辆 · " +
    (trials.size
      ? picked.size * trials.size
      : data.models
          .filter((m) => picked.has(m.id))
          .reduce((n, m) => n + (m.pattern_ids?.length || 0), 0)) +
    " 个任务";
  $("summary").textContent = trials.size
    ? "手动试套 · " + [...trials].map((id) => patterns[id].name).join("、")
    : "按各车关联版型运行 · 未确定时暂停提交";
  $("run").disabled = !picked.size || busy;
  $("auto").classList.toggle("active", !trials.size);
}
function drawPatterns() {
  const list = data.patterns.filter(
    (p) => (!p.archive || $("archive").checked) && match(p, "pq"),
  );
  $("pc").textContent = list.length + " / " + data.patterns.length;
  $("patterns").innerHTML = list
    .map(
      (p) =>
        '<label class="pat"><input type="checkbox" value="' +
        esc(p.id) +
        '" ' +
        (trials.has(p.id) ? "checked " : "") +
        (p.valid ? "" : "disabled") +
        "><span>" +
        esc(p.name) +
        "<br><small>" +
        esc(p.category) +
        " · " +
        esc(p.size || "未识别尺码") +
        (p.archive ? " · 历史" : "") +
        (p.draft ? " · 试版" : "") +
        (p.conflict ? " · 多版本" : "") +
        (p.valid ? "" : " · 预检失败") +
        "</small></span></label>",
    )
    .join("");
  $("patterns")
    .querySelectorAll("input")
    .forEach((i) => {
      i.parentElement.title = [
        patterns[i.value].file,
        patterns[i.value].error || "",
        ...(patterns[i.value].warnings || []),
      ].join("\n");
      i.onchange = () => {
        select(trials, i.value, i.checked);
        summary();
      };
    });
  summary();
}
function rowActions(row, open) {
  row.tabIndex = 0;
  row.onclick = (e) => {
    if (!e.target.closest("input,button,a")) open();
  };
  row.onkeydown = (e) => {
    if (e.target === row && ["Enter", " "].includes(e.key)) {
      e.preventDefault();
      open();
    }
  };
}
function needsSpec(m) {
  return (
    m.vehicle_status !== "confirmed" &&
    (!m.vehicle_id || m.warnings?.length || m.vehicle?.cab)
  );
}
function modelFolder(m) {
  return m.asset_id
    ? '<button type="button" class="modelFolder" data-model-folder="' +
        esc(m.asset_id) +
        '" title="打开 ' +
        esc(m.name) +
        ' 的 Blender 文件夹">打开所在目录</button>'
    : "";
}
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-model-folder]");
  if (!button || button.disabled) return;
  button.disabled = true;
  try {
    await api("model-folder", { model: button.dataset.modelFolder });
    toast("已打开单车文件夹");
  } catch (err) {
    toast("打开失败 · " + err.message);
  } finally {
    button.disabled = false;
    button.focus({ preventScroll: true });
  }
});
function cars() {
  filtered = data.models.filter(
    (m) =>
      match(m, "q") &&
      (!$("category").value || m.category === $("category").value) &&
      needs(m),
  );
  const list = filtered.slice(page * 20, page * 20 + 20);
  $("cars").innerHTML = list
    .map(
      (m) =>
        '<tr><td><input aria-label="选择车辆" type="checkbox" ' +
        (picked.has(m.id) ? "checked" : "") +
        "></td><td>" +
        (m.preview
          ? '<img class="thumb" loading="lazy" alt="" src="/vehicle/' +
            esc(m.id) +
            '/side.webp">'
          : "") +
        esc(m.name) +
        "<br><small>" +
        esc(m.category) +
        (m.warnings?.length ? " · 需检查" : "") +
        "</small>" +
        modelFolder(m) +
        "</td><td>" +
        [m.length_mm, m.width_mm, m.height_mm].join(" × ") +
        "</td><td>" +
        label(m.vehicle_status) +
        (m.vehicle?.cab
          ? "<br><small>" +
            esc(m.vehicle.cab + " " + m.vehicle.bed + " ft") +
            "</small>"
          : "") +
        "</td><td>" +
        (m.custom_sizes?.length ? "<strong>" + m.custom_sizes.map(esc).join("<br>") + "</strong><br>自动 " : "") +
        esc(m.size || "—") +
        "</td><td>" +
        esc(m.drawing_ids?.join(" · ") || "—") +
        "</td><td>" +
        esc(bindings(m)) +
        " " +
        label(m.pattern_status) +
        "</td></tr>",
    )
    .join("");
  [...$("cars").rows].forEach((r, i) => {
    let m = list[i];
    rowActions(r, () => vehicle(m, r));
    r.querySelector("input").onchange = (e) => {
      select(picked, m.id, e.target.checked);
      summary();
    };
  });
  pages("pages", filtered.length, page, (n) => {
    page = n;
    cars();
  });
  summary();
}
function drawer(row, html) {
  focusRow = row;
  $("inside").innerHTML =
    '<button style="float:right" id="close">关闭</button>' + html;
  $("close").onclick = () => $("drawer").close();
  $("drawer").showModal();
  $("drawer").scrollTop = 0;
}
$("drawer").onclick = (e) => {
  if (
    e.target === $("drawer") &&
    e.clientX < $("drawer").getBoundingClientRect().left
  )
    $("drawer").close();
};
$("drawer").onclose = () => focusRow?.focus();
const summaryTask = (j) => link(j, j.atlas301 ? "301.svg" : "six.png");
const bindings = (m) =>
  (m.pattern_ids || []).map((id) => patterns[id]?.name).join("、");
const sourceTitle = (d) => d.type + " · " + d.id + " · " + d.source_label;
let libpage = 0;
function needs(m) {
  const f = $("filter").value;
  if (!f) return true;
  if (f === "ready") return !!ready(m);
  if (f === "check") return !ready(m);
  if (f === "audit") return needsSpec(m);
  if (f === "vehicle") return !m.vehicle_id;
  if (f === "decision") return m.todo.some((t) => t.startsWith("核对"));
  if (f === "missing") return m.todo.some((t) => t.startsWith("缺少"));
  if (f === "new") return m.change;
  return m.todo.includes(f);
}
function assetRows() {
  const type = $("assetKind").value,
    docs = type !== "svg";
  const rows = (docs ? data.drawings || [] : data.patterns).filter(
    (p) =>
      match(p, "aq") &&
      (docs
        ? type === "all" || p.type === type
        : $("oldFiles").checked || !p.archive) &&
      (!$("updatedOnly").checked || p.change),
  );
  $("showOld").hidden = docs;
  $("assetHead").innerHTML =
    "<tr><th>文件 / 登记编号</th><th>分类</th><th>版本依据</th><th>关联车辆</th><th>状态</th></tr>";
  const list = rows.slice(libpage * 20, libpage * 20 + 20);
  const owners = (p) =>
    data.models.filter((m) =>
      (docs ? m.drawing_ids : m.pattern_ids)?.includes(p.id),
    );
  $("assets").innerHTML = list
    .map(
      (p) =>
        "<tr><td>" +
        esc(docs ? p.source_label : p.name) +
        "<br><small>" +
        esc(docs ? p.id : p.category) +
        "</small></td><td>" +
        esc(
          docs
            ? p.type
            : p.kind === "hail"
              ? "防冰雹"
              : p.size
                ? "通用"
                : "专车 / 待核",
        ) +
        "</td><td>" +
        esc(
          docs ? p.pdf_file : (p.mtime || "").slice(0, 16).replace("T", " "),
        ) +
        "</td><td>" +
        owners(p).length +
        "</td><td>" +
        esc(
          [
            p.change,
            docs
              ? p.area
                ? p.fitment_status
                : "仅登记 · 无本地 PDF"
              : !p.valid
                ? "预检失败"
                : p.duplicate_of
                  ? "同内容副本"
                  : p.archive
                    ? "历史"
                    : p.draft
                      ? "试版"
                      : p.conflict
                        ? "多版待核"
                        : "可用",
          ]
            .filter(Boolean)
            .join(" · "),
        ) +
        "</td></tr>",
    )
    .join("");
  [...$("assets").rows].forEach((r, i) =>
    rowActions(r, () => {
      const p = list[i],
        url = "/asset/" + p.id;
      drawer(
        r,
        "<h2>" +
          esc(docs ? p.source_label : p.name) +
          "</h2><p>" +
          esc(p.file || p.relative || p.source_pdf) +
          "</p>" +
          (!docs || p.area
            ? '<a target="_blank" href="' +
              url +
              '">打开原图</a><a download href="' +
              url +
              '">下载</a>' +
              (docs
                ? '<iframe title="版型 PDF" src="' + url + '"></iframe>'
                : '<img class="patternPreview" src="' +
                  url +
                  '" alt="版型路径预览">')
            : "<p>登记的 PDF 暂未在指定目录找到相同哈希。</p>") +
          "<h3>关联车辆</h3>" +
          esc(
            owners(p)
              .map((m) => m.name)
              .join("、") || "暂无",
          ) +
          "<pre>" +
          esc(JSON.stringify(p, null, 2)) +
          "</pre>",
      );
    }),
  );
  pages("assetPages", rows.length, libpage, (n) => {
    libpage = n;
    assetRows();
  });
}
for (const id of ["assetKind", "aq", "oldFiles", "updatedOnly"])
  $(id).oninput = () => {
    libpage = 0;
    assetRows();
  };
function multi(m, docs) {
  const field = docs ? "drawing" : "pattern",
    current = m[field + "_ids"] || [],
    candidates = m[field + "_candidates"] || [];
  const rank = (id) =>
    current.includes(id) ? 0 : candidates.includes(id) ? 1 : 2;
  const list = (
    docs
      ? [...(data.drawings || [])]
      : data.patterns.filter((p) => p.valid && !p.archive && !p.duplicate_of)
  ).sort((a, b) => rank(a.id) - rank(b.id));
  return (
    "<h3>" +
    (docs ? "图纸登记 · 通用与定制可同时选择" : "套车 SVG · 可多选") +
    '</h3><input class="narrow" type="search" placeholder="查找编号、尺码或路径" data-field="' +
    field +
    '"><div class="options" id="' +
    field +
    'Options">' +
    list
      .map(
        (p) =>
          '<label><input type="checkbox" value="' +
          p.id +
          '" ' +
          (current.includes(p.id) ? "checked" : "") +
          ">" +
          esc(
            (rank(p.id) === 1 ? "候选 · " : "") +
              (docs ? sourceTitle(p) : (p.draft ? "试版 · " : "") + p.file),
          ) +
          "</label>",
      )
      .join("") +
    "</div>"
  );
}
function vehicle(m, r) {
  const vs = m.vehicle_candidates || [];
  const j = jobs.find(
    (j) =>
      j.state === "done" &&
      ((j.model.id && [m.id, ...(m.alias_ids || [])].includes(j.model.id)) ||
        (m.origins || []).some(
          (o) => o.file === j.model.file && o.name === j.model.name,
        ) ||
        (j.model.file === m.file && j.model.name === m.name)),
  );
  drawer(
    r,
    "<h2>" +
      esc(m.name) +
      "</h2>" +
      (m.preview
        ? '<img class="vehicleView" alt="侧视图" src="/vehicle/' +
          esc(m.id) +
          '/side.webp">'
        : "") +
      (m.rear_preview
        ? '<details><summary>另一侧视图</summary><img class="vehicleView" alt="另一侧" src="/vehicle/' +
          esc(m.id) +
          '/rear.png"></details>'
        : "") +
      (m.asset_id
        ? "<p>永久 ID　<code>" +
          esc(m.id) +
          '</code>　<a download href="/vehicle/' +
          esc(m.id) +
          '/model.blend">下载单车 .blend</a>' +
          modelFolder(m) +
          "</p><p>原名　" +
          esc(m.original_name) +
          "</p>"
        : "") +
      (m.source
        ? '<p>来源　<a target="_blank" rel="noopener" href="' +
          esc(m.source.url) +
          '">' +
          esc(m.source.author + " · " + m.source.license) +
          "</a></p>"
        : "") +
      "<p>" +
      esc(m.file) +
      " · " +
      m.length_mm +
      ' mm</p><p class="warn">' +
      esc([...(m.warnings || []), ...m.todo].join(" · ")) +
      "</p>" +
      (j
        ? '<a href="' +
          summaryTask(j) +
          '" target="_blank"><img src="' +
          summaryTask(j) +
          '" alt="最近六视图"></a>'
        : "") +
      "<h3>" +
      esc(data.market) +
      " 车型关联</h3><p>" +
      esc(m.vehicle_reason) +
      (m.suggested_id && !m.vehicle_id
        ? "<br>建议核对　" + esc(m.suggested_id)
        : "") +
      (m.cross_market?.length
        ? "<details><summary>其他市场线索 · " +
          m.cross_market.length +
          "</summary>" +
          m.cross_market.map(esc).join("<br>") +
          "</details>"
        : "") +
      '</p><select id="vid">' +
      option("", "恢复自动匹配") +
      vs
        .map((v) =>
          option(
            v.id,
            [
              v.make,
              v.model,
              v.years,
              v.body,
              v.version,
              v.cab,
              v.bed,
              v.length_mm + " mm",
              v.size,
              v.id,
            ]
              .filter(Boolean)
              .join(" · "),
          ),
        )
        .join("") +
      '</select><input id="manualId" placeholder="或输入 DIMENSION-ID"> <button id="vsave">保存车型</button><p>' +
      esc(m.pattern_reason) +
      "</p>" +
      multi(m, true) +
      multi(m, false) +
      '<div class="sticky"><small id="selection"></small><br><button class="primary" id="saveLinks">保存勾选的关联</button> <button id="resetLinks">恢复自动关联</button><div class="bad" id="err"></div></div><details><summary>完整记录</summary><pre>' +
      esc(JSON.stringify(m, null, 2)) +
      "</pre></details>",
  );
  $("vid").value = m.vehicle_id || "";
  const checked = (k) =>
    [...$(k + "Options").querySelectorAll("input:checked")].map((i) => i.value);
  const dirty = new Set();
  function count() {
    $("selection").textContent =
      "图纸 " +
      checked("drawing").length +
      " 份 · 缝纫 SVG " +
      checked("pattern").length +
      " 份";
  }
  for (const k of ["pattern", "drawing"])
    $(k + "Options").onchange = () => {
      dirty.add(k);
      count();
    };
  count();
  document.querySelectorAll(".narrow").forEach(
    (i) =>
      (i.oninput = () => {
        for (const label of $(i.dataset.field + "Options").children)
          label.hidden = !label.textContent
            .toLowerCase()
            .includes(i.value.toLowerCase());
      }),
  );
  async function save(changes) {
    try {
      await api("confirm", { model: m.id, ...changes });
      await load();
      const idx = filtered.findIndex((v) => v.id === m.id);
      if (idx >= 0) {
        page = Math.floor(idx / 20);
        cars();
      }
      focusRow = idx >= 0 ? $("cars").rows[idx % 20] : $("q");
      $("drawer").close();
      toast("已保存 " + m.name);
    } catch (e) {
      $("err").textContent = e.message;
    }
  }
  $("vsave").onclick = () =>
    save({ vehicle_id: $("manualId").value.trim() || $("vid").value || null });
  $("saveLinks").onclick = () => {
    const changes = {};
    for (const k of dirty) changes[k + "_ids"] = checked(k);
    if ($("manualId").value.trim() || $("vid").value !== (m.vehicle_id || "")) {
      $("err").textContent = "请先保存车型变更，再登记版型。";
      return;
    }
    if (!dirty.size) {
      $("err").textContent = "请先勾选需要关联的图纸或 SVG。";
      return;
    }
    save(changes);
  };
  $("resetLinks").onclick = () =>
    save({ pattern_ids: null, drawing_ids: null });
}
function priority(m) {
  if (!m.vehicle_id) return m.vehicle_candidates.length ? 1 : 2;
  if (m.todo.includes("核对缝纫版")) return 3;
  if (m.todo.includes("核对图纸")) return 4;
  return 5;
}
function reviewCSV() {
  const rows = [
    [
      "优先处理",
      "模型",
      "来源",
      "车长 mm",
      "车型状态",
      "DIMENSION-ID",
      "尺码",
      "图纸",
      "缝纫 SVG",
      "待处理",
      "依据",
      "车型候选",
      "图纸候选",
      "缝纫候选",
      "模型提示",
    ],
  ];
  for (const m of data.models
    .filter((m) => m.todo.length)
    .sort((a, b) => priority(a) - priority(b)))
    rows.push([
      [
        "",
        "1 确认车型",
        "2 补车型资料",
        "3 选择缝纫版",
        "4 核对图纸",
        "5 资料缺口或提示",
      ][priority(m)],
      m.name,
      m.file,
      m.length_mm,
      labels[m.vehicle_status],
      m.vehicle_id,
      m.size,
      m.drawing_ids.join(" / "),
      bindings(m),
      m.todo.join(" / "),
      m.vehicle_reason,
      m.vehicle_candidates
        .map((v) =>
          [
            v.id,
            v.model,
            v.years,
            v.body,
            v.version,
            v.cab,
            v.bed,
            v.length_mm,
            v.size,
          ]
            .filter(Boolean)
            .join(" "),
        )
        .join(" | "),
      m.drawing_candidates
        .map((id) => sourceTitle(data.drawings.find((p) => p.id === id)))
        .join(" / "),
      m.pattern_candidates
        .filter((id) => !patterns[id].archive)
        .map((id) => patterns[id].file)
        .join(" / "),
      m.warnings.join(" / "),
    ]);
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob(
      [
        "\ufeff" +
          rows
            .map((row) =>
              row
                .map(
                  (v) =>
                    '"' +
                    String(v ?? "")
                      .replace(/^[=+@-]/, "'$&")
                      .replaceAll('"', '""') +
                    '"',
                )
                .join(","),
            )
            .join("\r\n"),
      ],
      { type: "text/csv" },
    ),
  );
  a.download = "套车待核.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
$("review").onclick = reviewCSV;
async function load() {
  data = await api("catalog");
  patterns = Object.fromEntries(data.patterns.map((p) => [p.id, p]));
  $("overview").textContent =
    (data.library ? "单车库 · " : "原集合 · ") +
    data.models.length +
    " 辆　" +
    data.models.filter((m) => m.vehicle_id).length +
    " 已关联车型　" +
    data.models.filter(ready).length +
    " 可按关联套车　" +
    data.models.filter((m) => m.todo?.some((t) => t.startsWith("核对")))
      .length +
    " 需选择";
  $("sources").textContent =
    "同步目录 PDF、SVG/缝纫版型 及 F0 登记 · " +
    (data.scanned_at || "").slice(0, 19).replace("T", " ") +
    "　" +
    (data.drawings?.length || 0) +
    " 份图纸记录 · " +
    data.patterns.length +
    " 份缝纫 SVG";
  if (tab === "library") assetRows();
  $("overview").innerHTML +=
    '<button data-f="audit">车型与规格待核 ' +
    data.models.filter(needsSpec).length +
    '</button><button data-f="vehicle">未关联车型 ' +
    data.models.filter((m) => !m.vehicle_id).length +
    '</button><button data-f="核对缝纫版">缝纫候选</button><button data-f="核对图纸">图纸候选</button>';
  $("overview")
    .querySelectorAll("button")
    .forEach(
      (b) =>
        (b.onclick = () => {
          $("filter").value = b.dataset.f;
          $("q").value = "";
          $("category").value = "";
          page = 0;
          cars();
        }),
    );
  const old = $("category").value;
  $("category").innerHTML =
    option("", "全部车型库") +
    [...new Set(data.models.map((m) => m.category))]
      .map((v) => option(v, v))
      .join("");
  $("category").value = old;
  page = 0;
  for (const id of picked)
    if (!data.models.some((m) => m.id === id)) picked.delete(id);
  for (const id of trials) if (!patterns[id]?.valid) trials.delete(id);
  $("issueCount").textContent = "索引检查 · " + data.issues.length + " 项";
  $("issues").textContent = data.issues.join("\n");
  drawPatterns();
  cars();
}
for (const id of ["category", "filter", "q"])
  $(id).oninput = () => {
    page = 0;
    cars();
  };
$("pq").oninput = $("archive").onchange = drawPatterns;
$("auto").onclick = () => {
  trials.clear();
  drawPatterns();
};
$("choose").onclick = () => {
  filtered.forEach((m) => picked.add(m.id));
  cars();
};
$("clear").onclick = () => {
  picked.clear();
  cars();
};
$("run").onclick = async () => {
  $("run").disabled = true;
  try {
    const j = await api("run", {
      models: [...picked],
      patterns: [...trials],
      reverse: $("flip").checked,
    });
    toast(j.count + " 个任务已提交");
    jpage = 0;
    $("jq").value = "";
    $("stateFilter").value = "";
    activeId = null;
    await poll(true);
    show("tasks");
  } finally {
    summary();
  }
};
$("scan").onclick = async () => {
  await api("scan", {});
  busy = true;
  await poll(true);
};
$("download").onclick = () => {
  let a = document.createElement("a");
  a.href = "/catalog";
  a.download = "catalog.json";
  a.click();
};
const link = (j, f) => "/files/" + j.id + "/" + f;
const files = (j) =>
  '<a href="' +
  link(j, "run.log") +
  '" target="_blank">日志</a>' +
  (j.state === "done"
    ? '<a href="' +
      link(j, "result.blend") +
      '" download>下载工程</a><a href="' +
      summaryTask(j) +
      '" download>下载六视图</a>'
    : "");
let activeId,
  folderApi = false;
const stamp = (j) => j.created.replace("T", " ").slice(0, 16);
function jobTable() {
  const state = $("stateFilter").value;
  const items = jobs.filter(
    (j) =>
      match(j, "jq") &&
      (!state ||
        (state === "active"
          ? ["queued", "running", "rendering"].includes(j.state)
          : j.state === state)),
  );
  const limit = 12;
  jpage = Math.min(jpage, Math.max(0, Math.ceil(items.length / limit) - 1));
  const list = items.slice(jpage * limit, (jpage + 1) * limit);
  if (!list.some((j) => j.id === activeId))
    activeId = (list.find((j) => j.state === "done") || list[0])?.id;
  $("taskTotal").textContent = items.length;
  $("taskCount").textContent =
    items.filter((j) => j.state === "done").length +
    " 项完成 · " +
    items.filter((j) => ["queued", "running", "rendering"].includes(j.state))
      .length +
    " 项待完成";
  $("jobs").innerHTML =
    list
      .map(
        (j) =>
          '<button class="task" aria-pressed="' +
          (activeId === j.id) +
          '"><strong>' +
          esc(j.model.name) +
          "</strong><span>" +
          esc(j.pattern.name) +
          "</span><small>" +
          esc(stamp(j)) +
          " " +
          label(j.state) +
          "</small></button>",
      )
      .join("") || '<p class="empty">没有匹配的任务</p>';
  Array.from($("jobs").children).forEach(
    (el, i) =>
      (el.onclick = () => {
        if (!list[i]) return;
        activeId = list[i].id;
        for (const b of $("jobs").children)
          b.setAttribute("aria-pressed", String(b === el));
        displayJob(list[i]);
        if (innerWidth <= 760) $("viewer").scrollIntoView({ block: "start" });
      }),
  );
  $("jobPages").hidden = items.length <= limit;
  pages(
    "jobPages",
    items.length,
    jpage,
    (n) => {
      jpage = n;
      activeId = null;
      jobTable();
      $("jobs").scrollTop = 0;
    },
    limit,
  );
  displayJob(list.find((j) => j.id === activeId));
}
function displayJob(j) {
  const plate = $("plate");
  if (!j) {
    $("jobInfo").textContent = "";
    plate.innerHTML = '<p class="empty">请选择任务，或新建套车。</p>';
    delete plate.dataset.key;
    return;
  }
  const done = j.state === "done";
  const h = j.metrics?.hem || {};
  const nums = [
    ["车头", "TOP_FRONT"],
    ["车尾", "TOP_REAR"],
    ["左侧", "LEFT"],
    ["右侧", "RIGHT"],
  ]
    .map(
      ([label, k]) => "<span>" + label + " <b>" + (h[k] ?? "—") + "</b></span>",
    )
    .join("");
  $("jobInfo").innerHTML =
    '<div class="jobhead"><div><h2>' +
    esc(j.model.name) +
    "</h2><small>" +
    esc(j.pattern.name) +
    "　" +
    esc(stamp(j)) +
    '</small></div><div class="links">' +
    (j.state === "queued"
      ? '<button id="cancelJob">取消排队</button>'
      : files(j)) +
    '<button id="jobDetails">任务详情</button></div></div>' +
    (done
      ? '<div class="metrics"><span>' +
        (j.atlas301 ? "301 六视图" : "网格预览") +
        "</span><small>下摆离地中位数 / mm</small>" +
        nums +
        '<button id="enlarge">放大查看 ↗</button></div>'
      : "");
  $("jobDetails").onclick = () =>
    drawer(
      $("jobDetails"),
      "<h2>" +
        esc(j.model.name) +
        "</h2><p>" +
        esc(j.pattern.file) +
        "</p>" +
        label(j.state) +
        "<pre>" +
        esc(JSON.stringify(j, null, 2)) +
        "</pre>",
    );
  if ($("cancelJob"))
    $("cancelJob").onclick = async () => {
      await api("cancel", { id: j.id });
      await poll(true);
    };
  const key = j.id + j.state + j.atlas301;
  if (plate.dataset.key !== key) {
    plate.dataset.key = key;
    plate.innerHTML = done
      ? '<button class="plateButton" title="放大六视图"><img src="' +
        summaryTask(j) +
        '" alt="' +
        esc(j.model.name) +
        ' 套车六视图"></button>'
      : '<div class="empty">' +
        label(j.state) +
        "<p>" +
        esc(j.error || "") +
        "</p></div>";
    if (done)
      plate.querySelector("img").onerror = (ev) => {
        if (ev.target.src.endsWith(".svg")) {
          ev.target.src = link(j, "six.png");
          toast("301 图集无法载入，已切换至网格预览");
        }
      };
  }
  if (done) {
    const zoom = () => {
      $("full").src = plate.querySelector("img").src;
      $("zoom").showModal();
      $("zoom").scrollTop = 0;
    };
    $("enlarge").onclick = plate.querySelector("button").onclick = zoom;
  }
}
$("zoomClose").onclick = () => $("zoom").close();
$("zoom").onclick = (e) => {
  if (e.target === $("zoom")) $("zoom").close();
};
$("zoom").onclose = () => $("full").removeAttribute("src");
$("jq").oninput = $("stateFilter").onchange = () => {
  activeId = null;
  jpage = 0;
  jobTable();
};
$("newJob").onclick = () => show("setup");
const more = $("more");
document.addEventListener("click", (e) => {
  if (!more.contains(e.target) || e.target.closest("button")) more.open = false;
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") more.open = false;
});
const html = document.documentElement;
html.dataset.theme = localStorage.getItem("sim-theme") || "light";
$("theme").onclick = () => {
  html.dataset.theme = html.dataset.theme === "light" ? "dark" : "light";
  localStorage.setItem("sim-theme", html.dataset.theme);
};
for (const button of document.querySelectorAll("[data-folder]")) {
  button.onclick = async () => {
    button.disabled = true;
    try {
      const body = { key: button.dataset.folder };
      const out = folderApi
        ? await api("folder", body)
        : await fetch("http://127.0.0.1:8766/folder", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          }).then((r) => r.json());
      if (!out.opened) throw Error(out.error || "未能打开文件夹");
      toast("已打开 " + out.opened);
    } catch (e) {
      toast("打开失败 · " + e.message);
    } finally {
      button.disabled = false;
    }
  };
}

async function poll(force = false) {
  const state = await api("jobs");
  folderApi = !!state.folders;
  const changed = busy && !state.busy;
  busy = state.busy;
  $("scan").disabled = busy;
  $("importVehicle").disabled = busy;
  $("scan").textContent = busy ? "正在同步…" : "一键同步资料库";
  if (changed && !state.error) toast("同步完成，已按当前文件重建索引");
  if (changed || (!busy && !data.models.length && !state.error)) {
    if (state.error) toast(state.error);
    await load();
    if (changed && state.imported && !state.error) {
      $("q").value = state.imported;
      $("category").value = $("filter").value = "";
      page = 0;
      cars();
      show("setup");
      toast("新模型已入库，打开记录核对车型和方向");
    }
  }
  $("status").textContent = busy
    ? "正在扫描模型和版型…"
    : state.error
      ? "索引刷新失败 · " + state.error
      : (data.market || "US") +
        " · " +
        data.models.length +
        " 辆车 · " +
        data.patterns.length +
        " 份版型 · " +
        state.jobs.filter((j) =>
          ["queued", "running", "rendering"].includes(j.state),
        ).length +
        " 项待完成";
  if (force || JSON.stringify(state.jobs) !== JSON.stringify(jobs)) {
    jobs = state.jobs;
    jobTable();
  }
  summary();
}
$("modelReview").onclick = () => {
  const rows = [
    [
      "永久 ID",
      "标准名称",
      "关联 ID",
      "建议 ID",
      "核对说明",
      "候选",
      "其他市场",
      "单车路径",
    ],
  ];
  for (const m of data.models.filter(needsSpec)) {
    rows.push([
      m.id,
      m.name,
      m.vehicle_id,
      m.suggested_id,
      [m.vehicle_reason, ...m.warnings].join(" · "),
      m.vehicle_candidates.map((v) => v.id).join(" / "),
      m.cross_market?.join(" / "),
      m.file,
    ]);
  }
  const value = rows
    .map((r) =>
      r
        .map(
          (x) =>
            '"' +
            String(x ?? "")
              .replace(/^[=+@-]/, "'$&")
              .replaceAll('"', '""') +
            '"',
        )
        .join(","),
    )
    .join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob(["\ufeff", value], { type: "text/csv;charset=utf-8" }),
  );
  a.download = "车型与规格待核.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
};
$("importVehicle").onclick = async () => {
  const btn = $("importVehicle");
  drawer(
    btn,
    "<h2>从 Sketchfab 导入</h2><p>使用本机 Blender 插件的登录状态。仅导入可下载的自包含 GLB，来源和署名随模型保存。导入前核对许可与车型版本。</p>" +
      '<form id="sfForm"><label>模型网址<input type="url" required id="sfUrl" placeholder="https://sketchfab.com/3d-models/…"></label>' +
      '<label>车型年<input id="sfYear" type="number" min="1900" max="2099" required placeholder="2022"></label>' +
      '<label>搜索美国 A0 车型<input type="search" id="sfFind" placeholder="品牌、车型、驾驶室、货箱"></label>' +
      '<label>目标规格<select id="sfCar" required size="7"></select></label>' +
      '<label><input id="sfFlip" type="checkbox"> 反转车头方向</label>' +
      "<p>程序按所选规格等比缩放，未确认前仅作候选。已有 UID 或同一几何会阻止重复导入。</p>" +
      '<button class="primary" id="sfSend" disabled>下载并生成单车文件</button><p id="sfError" class="bad"></p></form>',
  );
  const form = $("sfForm");
  const all = await api("specs");
  if (!form.isConnected) return;
  const update = () => {
    const q = $("sfFind").value.toLowerCase().split(/\s+/).filter(Boolean);
    const year = Number($("sfYear").value);
    const items = all.filter(
      (id) =>
        q.every((k) => id.toLowerCase().includes(k)) &&
        (!year ||
          [...id.matchAll(/\b((?:19|20)\d{2})(?:-((?:19|20)\d{2}))?\b/g)].some(
            (m) => +m[1] <= year && year <= +(m[2] || m[1]),
          )),
    );
    $("sfCar").innerHTML = items
      .slice(0, 120)
      .map((v) => option(v, v))
      .join("");
    $("sfCar").selectedIndex = -1;
    $("sfSend").disabled = true;
    $("sfError").textContent =
      items.length > 120
        ? "仅展示前 120 条，请继续输入车名筛选。"
        : items.length
          ? ""
          : "未找到匹配项";
  };
  $("sfFind").oninput = update;
  $("sfYear").oninput = update;
  update();
  $("sfCar").onchange = () => {
    $("sfSend").disabled = !$("sfCar").value;
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    $("sfSend").disabled = true;
    try {
      await api("import", {
        url: $("sfUrl").value,
        year: $("sfYear").value,
        vehicle_id: $("sfCar").value,
        reverse: $("sfFlip").checked,
      });
      busy = true;
      if (form.isConnected) $("drawer").close();
      toast("正在下载并生成模型，完成后会定位到新车");
      await poll();
    } catch (err) {
      if (form.isConnected) {
        $("sfSend").disabled = false;
        $("sfError").textContent = err.message;
      } else toast(err.message);
    }
  };
};
function navigateModel() {
  const hash = location.hash.slice(1);
  if (
    !["models", "review", "pending"].includes(hash) &&
    !/^m-[a-f0-9]{20,32}$/.test(hash)
  )
    return;
  show("setup");
  $("category").value = "";
  $("filter").value =
    hash === "review" ? "audit" : hash === "pending" ? "vehicle" : "";
  $("q").value = hash.startsWith("m-") ? hash : "";
  page = 0;
  cars();
}
window.addEventListener("hashchange", navigateModel);
show("tasks");
load()
  .then(navigateModel)
  .finally(() => {
    poll(true);
    setInterval(
      () => poll().catch(() => ($("status").textContent = "本地服务未连接")),
      4000,
    );
  });
