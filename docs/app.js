"use strict";

const ids = [
  "selectors", "dataset", "version", "notice", "workspace", "count-all", "count-valid", "count-bad",
  "manifest", "filters", "episode-list", "recording", "episode-name", "episode-task", "episode-status",
  "camera-rate", "video", "media-message", "play", "scrub", "time", "rule-version", "max-skew",
  "tolerance", "frame-count", "episode-split", "validation-issues", "robot", "revision", "channel",
  "state-value", "action-value", "frame-counter", "chart",
  "showcase", "explorer", "site-nav", "architecture", "repository-link", "inspect-before", "inspect-after",
  "before-skew", "after-skew", "before-count", "after-count", "case-tolerance", "case-camera",
  "camera-checksum", "correction", "correction-reason", "inspect-parent",
  "changes", "compare", "changes-headline", "change-list",
];
const el = Object.fromEntries(ids.map((id) => [id, document.getElementById(id)]));
const pages = document.documentElement.dataset.mode === "pages";
const paths = {
  catalog: pages ? "data/catalog.json" : "/api/catalog",
  version: (id) => pages ? "data/versions/" + id + ".json" : "/api/versions/" + id,
  episode: (id) => pages ? "data/episodes/" + id + ".json" : "/api/episodes/" + id,
  media: (id) => pages ? "data/media/" + id + ".mp4" : "/media/" + id,
  diff: (from, to) => pages ? "data/diffs/" + from + "-" + to + ".json" : "/api/diff/" + from + "/" + to,
};
const state = {
  catalog: [], collection: null, caseStudy: null, episodes: [], splits: new Map(),
  filter: "all", selected: null, record: null, step: 0, versionRequest: 0, episodeRequest: 0, diffRequest: 0,
};
const video = el.video;
const publishedVideos = new Map();
let animation = 0;

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function getJson(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("Could not load data from the episode catalog.");
  return response.json();
}

function cameraSource(assetId) {
  const url = paths.media(assetId);
  if (!pages) return url;
  // The small published clips remain seekable on hosts that serve whole files.
  if (!publishedVideos.has(url)) {
    const pending = fetch(url).then(async (response) => {
      if (!response.ok) throw new Error("Could not load the camera asset.");
      return URL.createObjectURL(await response.blob());
    }).catch(() => {
      publishedVideos.delete(url);
      return null;
    });
    publishedVideos.set(url, pending);
  }
  return publishedVideos.get(url);
}

function setNotice(message) {
  el.notice.textContent = message;
  el.notice.hidden = !message;
}

function mediaNotice(message) {
  el["media-message"].textContent = message;
  el["media-message"].hidden = !message;
}

function versionLabel(version) {
  return version.label ?? version.id.slice(0, 12);
}

function episodeName(number) {
  return "Episode " + String(number).padStart(4, "0");
}

function statusText(status) {
  return status === "validated" ? "Validated" : "Quarantined";
}

function seconds(us) {
  return (us / 1_000_000).toFixed(2) + "s";
}

function milliseconds(us) {
  return us === null ? "—" : Number((us / 1000).toFixed(3)) + " ms";
}

async function chooseCollection() {
  state.collection = state.catalog.find((item) => item.id === el.dataset.value);
  state.filter = "all";
  updateFilters();
  const versions = state.collection.versions.map((item) => new Option(versionLabel(item), item.id));
  el.version.replaceChildren(...versions, new Option("All ingested", ""));
  if (state.caseStudy) el.version.value = state.caseStudy.before.version;
  await chooseVersion(state.caseStudy?.before.episode);
}

async function chooseVersion(episodeId = state.selected) {
  const request = ++state.versionRequest;
  const collection = state.collection;
  const id = el.version.value;
  const manifest = id ? await getJson(paths.version(id)) : null;
  if (request !== state.versionRequest) return;
  const entries = manifest ? [...manifest.episodes, ...manifest.quarantined] : [];
  const membership = new Set(entries.map((entry) => entry.id));
  state.episodes = collection.episodes.filter((episode) => !manifest || membership.has(episode.id));
  state.splits = new Map((manifest?.episodes ?? []).map((entry) => [entry.id, entry.split]));

  const validated = state.episodes.filter((episode) => episode.status === "validated").length;
  el["count-all"].textContent = state.episodes.length;
  el["count-valid"].textContent = validated;
  el["count-bad"].textContent = state.episodes.length - validated;
  if (id) {
    el.manifest.href = paths.version(id);
    el.manifest.download = "robolake-" + id.slice(0, 12) + ".json";
    el.manifest.removeAttribute("aria-disabled");
  } else {
    el.manifest.removeAttribute("href");
    el.manifest.removeAttribute("download");
    el.manifest.setAttribute("aria-disabled", "true");
  }
  await Promise.all([selectVisibleEpisode(episodeId), renderChanges(id)]);
}

async function renderChanges(versionId) {
  const versions = state.collection.versions;
  const others = versions.filter((item) => item.id !== versionId);
  el.changes.hidden = !versionId || !others.length;
  if (el.changes.hidden) {
    state.diffRequest++;
    return;
  }
  // Versions are listed newest first, so the default comparison is the next older one.
  const older = versions[versions.findIndex((item) => item.id === versionId) + 1];
  el.compare.replaceChildren(new Option("None", ""), ...others.map((item) => new Option(versionLabel(item), item.id)));
  el.compare.value = older?.id ?? "";
  await loadChanges(older ? "" : "This is the earliest version. Choose another version to compare with.");
}

async function loadChanges(emptyMessage = "") {
  const request = ++state.diffRequest;
  el["change-list"].replaceChildren();
  if (!el.compare.value) {
    el["changes-headline"].textContent = emptyMessage || "Choose a version to compare with.";
    return;
  }
  el["changes-headline"].textContent = "Comparing versions…";
  let diff;
  try {
    diff = await getJson(paths.diff(el.compare.value, el.version.value));
  } catch {
    if (request === state.diffRequest) el["changes-headline"].textContent = "Could not load this comparison.";
    return;
  }
  if (request !== state.diffRequest) return;
  const rules = diff.from.rules_version === diff.to.rules_version
    ? "" : " · rules v" + diff.from.rules_version + " → v" + diff.to.rules_version;
  el["changes-headline"].textContent = diff.headline + rules;
  const rows = diff.changes.map((change) => {
    const episodeId = change.after?.id;
    const row = element(episodeId ? "button" : "div", "", "change-row");
    if (episodeId) {
      row.type = "button";
      row.addEventListener("click", () => {
        state.filter = "all";
        updateFilters();
        selectEpisode(episodeId).catch(reportError);
      });
    }
    row.append(element("span", episodeName(change.episode), "change-episode"),
      element("span", change.description, "change-detail"));
    const item = document.createElement("li");
    item.append(row);
    return item;
  });
  if (!rows.length) rows.push(element("li", "No episode changed.", "no-changes"));
  el["change-list"].replaceChildren(...rows);
}

function visibleEpisodes() {
  return state.episodes.filter((episode) => state.filter === "all" || state.filter === episode.status);
}

function renderList() {
  const focusId = document.activeElement?.dataset.episodeId;
  const episodes = visibleEpisodes();
  const rows = episodes.map((episode) => {
    const row = document.createElement("li");
    const button = element("button", "", "episode-button");
    button.type = "button";
    button.dataset.episodeId = episode.id;
    if (episode.id === state.selected) button.setAttribute("aria-current", "true");
    const top = element("span", "", "episode-top");
    top.append(element("span", episodeName(episode.number), "episode-id"),
      element("span", seconds(episode.duration_us), "episode-duration"));
    const meta = element("span", "", "episode-meta");
    const status = episode.corrected && episode.status === "validated"
      ? "Corrected · validated" : statusText(episode.status);
    meta.append(element("span", "", "dot " + episode.status), status);
    button.append(top, meta);
    button.addEventListener("click", () => selectEpisode(episode.id).catch(reportError));
    row.append(button);
    return row;
  });
  if (!rows.length) rows.push(element("li", "No episodes match this filter.", "no-episodes"));
  el["episode-list"].replaceChildren(...rows);
  if (focusId) {
    rows.find((row) => row.firstElementChild?.dataset.episodeId === focusId)
      ?.firstElementChild.focus({ preventScroll: true });
  }
}

function updateFilters() {
  for (const button of el.filters.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.status === state.filter));
  }
}

async function selectVisibleEpisode(episodeId = state.selected) {
  const episodes = visibleEpisodes();
  const preferred = episodes.find((episode) => episode.id === episodeId) ?? episodes[0];
  await selectEpisode(preferred?.id ?? null);
}

async function selectEpisode(id) {
  const request = ++state.episodeRequest;
  state.selected = id;
  video.pause();
  renderList();
  if (!id) {
    state.record = null;
    el.recording.hidden = true;
    return;
  }
  const record = await getJson(paths.episode(id));
  if (request !== state.episodeRequest) return;
  const source = record.camera ? await cameraSource(record.camera.asset.sha256) : null;
  if (request !== state.episodeRequest) return;
  state.record = record;
  state.step = 0;
  renderEpisode(source);
}

function renderEpisode(source) {
  const record = state.record;
  const report = record.validation;
  const camera = record.camera;
  el.recording.hidden = false;
  el["episode-name"].textContent = episodeName(record.source.episode);
  el["episode-task"].textContent = record.task;
  el["episode-status"].textContent = statusText(report.status);
  el["episode-status"].className = "status-label " + report.status;
  el["camera-rate"].textContent = record.fps + " fps";
  el["rule-version"].textContent = "Rules v" + report.rules_version;
  el["max-skew"].textContent = milliseconds(report.max_skew_us);
  el["max-skew"].className = report.max_skew_us > report.tolerance_us ? "mono caution" : "mono";
  el.tolerance.textContent = milliseconds(report.tolerance_us);
  el["frame-count"].textContent = (camera?.frame_pts_us.length ?? 0) + " / " + record.step_count;
  el["episode-split"].textContent = state.splits.get(record.id) ?? "—";
  el.robot.textContent = record.robot;
  el.revision.textContent = record.source.revision.slice(0, 12);
  el.revision.title = record.source.revision;
  el["camera-checksum"].textContent = camera?.asset.sha256.slice(0, 12) ?? "—";
  el["camera-checksum"].title = camera?.asset.sha256 ?? "";
  el.correction.hidden = !record.correction;
  el["correction-reason"].textContent = record.correction?.reason ?? "";
  el["validation-issues"].replaceChildren(...report.issues.map((issue) => element("li", issue.message)));
  el["validation-issues"].hidden = !report.issues.length;
  el.channel.replaceChildren(...record.channels.map((name, index) => new Option(name.replaceAll("_", " "), index)));

  video.hidden = !source;
  el.play.disabled = !source || !camera.frame_pts_us.length;
  if (source && video.getAttribute("src") !== source) video.src = source;
  if (!source) {
    video.removeAttribute("src");
    video.load();
  }
  if (source) mediaNotice("");
  else mediaNotice(camera ? "Could not load the camera asset." : "This episode has no camera footage.");
  el.scrub.max = Math.max(0, record.steps.length - 1);
  el.scrub.disabled = record.steps.length < 2;
  setStep(0);
  seekSelectedFrame();
}

function setStep(index) {
  if (!state.record) return;
  state.step = Math.max(0, Math.min(index, state.record.steps.length - 1));
  el.scrub.value = state.step;
  const sample = state.record.steps[state.step];
  const channel = Number(el.channel.value);
  const format = (value) => Number.isFinite(value) ? value.toFixed(3) : "—";
  const time = sample?.time_us ?? 0;
  el.time.textContent = seconds(time) + " / " + seconds(state.record.duration_us);
  el.scrub.setAttribute("aria-valuetext", seconds(time));
  el["state-value"].textContent = format(sample?.state[channel]);
  el["action-value"].textContent = format(sample?.action[channel]);
  el["frame-counter"].textContent = sample ? "Step " + (state.step + 1) + " / " + state.record.step_count : "—";
  drawChart();
}

function seekSelectedFrame() {
  const stamp = state.record?.camera?.frame_pts_us[state.step];
  if (stamp === undefined || video.readyState < HTMLMediaElement.HAVE_METADATA) return;
  const target = stamp / 1_000_000 + 0.0005;
  if (Math.abs(video.currentTime - target) > 0.001) video.currentTime = target;
}

function frameAt(timestamps, time) {
  let low = 0;
  let high = timestamps.length;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (timestamps[middle] <= time) low = middle + 1;
    else high = middle;
  }
  return Math.max(0, low - 1);
}

function syncPlayback() {
  const camera = state.record?.camera;
  if (video.paused || !camera) return;
  const time = Math.round(video.currentTime * 1_000_000);
  if (time >= camera.end_us - 2_000) {
    video.pause();
    setStep(camera.frame_pts_us.length - 1);
    seekSelectedFrame();
    return;
  }
  const step = frameAt(camera.frame_pts_us, time);
  if (step !== state.step) setStep(step);
  animation = requestAnimationFrame(syncPlayback);
}

function drawChart() {
  const canvas = el.chart;
  const record = state.record;
  if (!record || !canvas.clientWidth) return;
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const pixelsWide = Math.round(width * ratio);
  const pixelsHigh = Math.round(height * ratio);
  if (canvas.width !== pixelsWide || canvas.height !== pixelsHigh) {
    canvas.width = pixelsWide;
    canvas.height = pixelsHigh;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const left = 48;
  const right = width - 15;
  const top = 9;
  const bottom = height - 23;
  const channel = Number(el.channel.value);
  const steps = record.steps;
  const values = steps.flatMap((step) => [step.state[channel], step.action[channel]]).filter(Number.isFinite);
  const min = values.length ? Math.min(...values) : 0;
  const max = values.length ? Math.max(...values) : 1;
  const pad = Math.max((max - min) * 0.07, 0.015);
  const toX = (time) => left + (right - left) * time / Math.max(1, record.duration_us);
  const toY = (value) => bottom - (bottom - top) * (value - min + pad) / (max - min + 2 * pad);

  ctx.strokeStyle = "#2b3a3d";
  ctx.fillStyle = "#a3b4b3";
  ctx.lineWidth = 1;
  ctx.font = "11px monospace";
  ctx.beginPath();
  ctx.textAlign = "right";
  for (let i = 0; i <= 3; i++) {
    const y = top + (bottom - top) * i / 3;
    ctx.moveTo(left, y);
    ctx.lineTo(right, y);
    ctx.fillText((max + pad - (max - min + 2 * pad) * i / 3).toFixed(2), left - 7, y + 3);
  }
  for (let i = 0; i <= 4; i++) {
    const x = left + (right - left) * i / 4;
    ctx.moveTo(x, top);
    ctx.lineTo(x, bottom);
    ctx.textAlign = i === 0 ? "left" : i === 4 ? "right" : "center";
    ctx.fillText(seconds(record.duration_us * i / 4), x, height - 6);
  }
  ctx.stroke();

  for (const [field, color] of [["state", "#86e5bd"], ["action", "#f0bc85"]]) {
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = field === "state" ? 2 : 1.4;
    if (field === "action") ctx.setLineDash([5, 3]);
    let connected = false;
    for (const sample of steps) {
      const value = sample[field][channel];
      if (!Number.isFinite(value)) {
        connected = false;
        continue;
      }
      if (connected) ctx.lineTo(toX(sample.time_us), toY(value));
      else ctx.moveTo(toX(sample.time_us), toY(value));
      connected = true;
    }
    ctx.stroke();
    ctx.setLineDash([]);
  }
  if (steps[state.step]) {
    const x = toX(steps[state.step].time_us);
    ctx.beginPath();
    ctx.strokeStyle = "#d7eee7";
    ctx.lineWidth = 1;
    ctx.moveTo(x, top);
    ctx.lineTo(x, bottom);
    ctx.stroke();
  }
}

function reportError(error) {
  setNotice(error.message);
}

async function inspectSnapshot(versionId, episodeId) {
  el.version.value = versionId;
  state.filter = "all";
  updateFilters();
  await chooseVersion(episodeId);
  el.explorer.focus({ preventScroll: true });
  el.explorer.scrollIntoView({ block: "start" });
}

function renderShowcase(caseStudy) {
  el.showcase.hidden = false;
  el["site-nav"].hidden = false;
  el.architecture.hidden = false;
  el["before-skew"].textContent = milliseconds(caseStudy.before.skew_us);
  el["after-skew"].textContent = milliseconds(caseStudy.after.skew_us);
  el["before-count"].textContent = caseStudy.before.validated + " validated episodes";
  el["after-count"].textContent = caseStudy.after.validated + " validated episodes";
  el["case-tolerance"].textContent = milliseconds(caseStudy.tolerance_us);
  el["case-camera"].textContent = caseStudy.camera_sha256.slice(0, 12);
  el["case-camera"].title = caseStudy.camera_sha256;
  if (caseStudy.repository_url) {
    el["repository-link"].href = caseStudy.repository_url;
    el["repository-link"].hidden = false;
  }
  for (const key of ["before", "after"]) {
    const snapshot = caseStudy[key];
    el["inspect-" + key].addEventListener("click", () => {
      inspectSnapshot(snapshot.version, snapshot.episode).catch(reportError);
    });
  }
}

el.dataset.addEventListener("change", () => chooseCollection().catch(reportError));
el.version.addEventListener("change", () => chooseVersion().catch(reportError));
el.compare.addEventListener("change", () => loadChanges().catch(reportError));
el["inspect-parent"].addEventListener("click", () => {
  inspectSnapshot(state.caseStudy?.before.version ?? "", state.record.correction.parent_id).catch(reportError);
});
el.filters.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-status]");
  if (!button) return;
  state.filter = button.dataset.status;
  updateFilters();
  selectVisibleEpisode().catch(reportError);
});
el.channel.addEventListener("change", () => setStep(state.step));
el.scrub.addEventListener("input", () => {
  video.pause();
  setStep(Number(el.scrub.value));
  seekSelectedFrame();
});
el.play.addEventListener("click", () => {
  if (!video.paused) {
    video.pause();
    return;
  }
  if (state.step >= state.record.steps.length - 1) setStep(0);
  seekSelectedFrame();
  video.play().catch(() => mediaNotice("Camera playback is unavailable in this browser."));
});
video.addEventListener("loadedmetadata", seekSelectedFrame);
video.addEventListener("error", () => {
  if (video.getAttribute("src")) mediaNotice("This browser could not decode the camera footage.");
});
video.addEventListener("play", () => {
  mediaNotice("");
  el.play.setAttribute("data-playing", "");
  el.play.setAttribute("aria-label", "Pause episode");
  el.play.title = "Pause episode";
  cancelAnimationFrame(animation);
  animation = requestAnimationFrame(syncPlayback);
});
video.addEventListener("pause", () => {
  el.play.removeAttribute("data-playing");
  el.play.setAttribute("aria-label", "Play episode");
  el.play.title = "Play episode";
  cancelAnimationFrame(animation);
});
video.addEventListener("ended", () => setStep(state.record?.steps.length - 1));
new ResizeObserver(drawChart).observe(el.chart);

async function start() {
  const [catalog, caseStudy] = await Promise.all([
    getJson(paths.catalog),
    pages ? getJson("data/case.json") : null,
  ]);
  state.catalog = catalog;
  state.caseStudy = caseStudy;
  if (caseStudy) renderShowcase(caseStudy);
  if (!state.catalog.length) {
    setNotice("Load a sample with python -m robolake demo, then refresh this page.");
    return;
  }
  el.selectors.hidden = false;
  el.workspace.hidden = false;
  el.dataset.replaceChildren(...state.catalog.map((collection) => new Option(collection.name, collection.id)));
  if (state.catalog.some((collection) => collection.id === "demo")) el.dataset.value = "demo";
  await chooseCollection();
}

start().catch(reportError);
