(() => {
  const module = document.getElementById("freqtrade-download-module");
  const form = document.getElementById("freqtrade-download-form");
  const status = document.getElementById("freqtrade-download-status");
  const log = document.getElementById("freqtrade-download-log");
  const button = form.querySelector("button[type=submit]");
  let lastCompleted = null;
  let timer = null;
  async function refresh() {
    if (!module.open) return;
    try {
      const response = await fetch("/api/freqtrade/download", {cache:"no-store"});
      const data = await response.json();
      const job = data.job;
      button.disabled = data.external_busy || ["starting", "running"].includes(job?.state);
      if (data.external_busy) status.textContent = "检测到外部 Freqtrade 下载任务；暂不启动新任务。";
      else if (!job) status.textContent = "尚无喵喵下载任务。";
      else status.textContent = `任务 ${job.state} · ${job.request.pair} ${job.request.timeframe} · ${job.progress || ""}${job.error ? " · " + job.error : ""}`;
      log.textContent = job?.logs?.join("\n") || "";
      if (job?.state === "completed" && lastCompleted !== job.id) {
        lastCompleted = job.id;
        document.getElementById("freqtrade-check").click();
      }
    } catch (error) { status.textContent = `任务状态读取失败：${error.message}`; }
  }
  form.addEventListener("submit", async event => {
    event.preventDefault();
    button.disabled = true;
    try {
      const request = Object.fromEntries(new FormData(form));
      const response = await fetch("/api/freqtrade/download", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(request)});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "启动失败");
      await refresh();
    } catch (error) { status.textContent = error.message; }
    finally { await refresh(); }
  });
  module.addEventListener("toggle", () => {
    if (timer) { clearInterval(timer); timer = null; }
    if (module.open) { refresh(); timer = setInterval(refresh, 2000); }
  });
})();
