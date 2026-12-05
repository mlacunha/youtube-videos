const lookupForm = document.getElementById("lookup-form");
const urlInput = document.getElementById("video-url");
const lookupBtn = document.getElementById("lookup-btn");
const downloadBtn = document.getElementById("download-btn");
const resolutionSelect = document.getElementById("resolution-select");

const errorBox = document.getElementById("error-box");
const previewEl = document.getElementById("video-preview");
const previewThumb = document.getElementById("preview-thumb");
const previewTitle = document.getElementById("preview-title");
const previewChannel = document.getElementById("preview-channel");
const previewDuration = document.getElementById("preview-duration");

const progressPanel = document.getElementById("progress-panel");
const progressStatus = document.getElementById("progress-status");
const progressPercent = document.getElementById("progress-percent");
const progressBar = document.getElementById("progress-bar");
const progressSpeed = document.getElementById("progress-speed");
const progressEta = document.getElementById("progress-eta");

const resultPanel = document.getElementById("result-panel");
const resultFilename = document.getElementById("result-filename");
const saveFileLink = document.getElementById("save-file-link");
const ffmpegStatus = document.getElementById("ffmpeg-status");
const shutdownBtn = document.getElementById("shutdown-btn");

let pollTimer = null;

function showError(message) {
  errorBox.textContent = message;
  errorBox.classList.remove("hidden");
}

function clearError() {
  errorBox.textContent = "";
  errorBox.classList.add("hidden");
}

function setBusy(isBusy) {
  lookupBtn.disabled = isBusy;
  downloadBtn.disabled = isBusy;
}

function populateResolutions(resolutions) {
  const previous = resolutionSelect.value;
  resolutionSelect.innerHTML = "";
  for (const item of resolutions) {
    const opt = document.createElement("option");
    opt.value = item.value;
    opt.textContent = item.label;
    resolutionSelect.appendChild(opt);
  }
  const hasPrev = resolutions.some((r) => r.value === previous);
  if (hasPrev) {
    resolutionSelect.value = previous;
  } else if (resolutions.some((r) => r.value === "1080")) {
    resolutionSelect.value = "1080";
  }
}

async function checkHealth() {
  try {
    const res = await fetch("/api/health");
    const data = await res.json();
    if (data.ffmpeg) {
      ffmpegStatus.textContent = `FFmpeg ativo · Pasta local: ${data.downloads_dir}`;
    } else {
      ffmpegStatus.textContent = "Aviso: FFmpeg não encontrado no PATH (algumas resoluções podem falhar na mesclagem MP4).";
    }
  } catch {
    ffmpegStatus.textContent = "Servidor local conectado.";
  }
}

lookupForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();
  resultPanel.classList.add("hidden");

  const url = urlInput.value.trim();
  if (!url) {
    showError("Cole a URL de um vídeo do YouTube.");
    return;
  }

  setBusy(true);
  lookupBtn.textContent = "Analisando...";

  try {
    const res = await fetch("/api/info", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || "Não foi possível analisar o vídeo.");
    }

    previewThumb.src = data.thumbnail || "";
    previewTitle.textContent = data.title;
    previewChannel.textContent = data.uploader;
    previewDuration.textContent = `Duração: ${data.duration}`;
    previewEl.classList.remove("hidden");

    if (Array.isArray(data.resolutions) && data.resolutions.length > 0) {
      populateResolutions(data.resolutions);
    }
  } catch (err) {
    previewEl.classList.add("hidden");
    showError(err.message);
  } finally {
    setBusy(false);
    lookupBtn.textContent = "Analisar vídeo";
  }
});

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

function updateProgressUI(job) {
  progressPanel.classList.remove("hidden");
  const pct = Math.max(0, Math.min(100, Number(job.percent || 0)));
  progressBar.style.width = `${pct}%`;
  progressPercent.textContent = `${pct.toFixed(1)}%`;

  if (job.status === "queued") {
    progressStatus.textContent = "Na fila para download...";
  } else if (job.status === "downloading") {
    progressStatus.textContent = "Baixando vídeo e áudio...";
  } else if (job.status === "processing") {
    progressStatus.textContent = "Mesclando e convertendo para MP4...";
  } else if (job.status === "completed") {
    progressStatus.textContent = "Concluído!";
  } else if (job.status === "error") {
    progressStatus.textContent = "Falha no download";
  }

  progressSpeed.textContent = job.speed ? `Velocidade: ${job.speed}` : "";
  progressEta.textContent = job.eta ? `Restante: ${job.eta}` : "";
}

downloadBtn.addEventListener("click", async () => {
  clearError();
  stopPolling();
  resultPanel.classList.add("hidden");

  const url = urlInput.value.trim();
  const resolution = resolutionSelect.value;

  if (!url) {
    showError("Cole a URL de um vídeo do YouTube.");
    return;
  }

  setBusy(true);
  downloadBtn.textContent = "Baixando...";
  updateProgressUI({ status: "queued", percent: 0 });

  try {
    const res = await fetch("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, resolution }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || "Não foi possível iniciar o download.");
    }

    const jobId = data.job_id;
    pollTimer = setInterval(async () => {
      try {
        const progRes = await fetch(`/api/progress/${jobId}`);
        const job = await progRes.json();
        if (!progRes.ok) {
          throw new Error(job.error || "Erro ao consultar progresso.");
        }

        updateProgressUI(job);

        if (job.status === "completed") {
          stopPolling();
          setBusy(false);
          downloadBtn.textContent = "Baixar MP4";
          resultFilename.textContent = job.filename || "video.mp4";
          saveFileLink.href = job.download_url;
          resultPanel.classList.remove("hidden");
        } else if (job.status === "error") {
          stopPolling();
          setBusy(false);
          downloadBtn.textContent = "Baixar MP4";
          showError(job.error || "Erro ao baixar o vídeo.");
        }
      } catch (pollErr) {
        stopPolling();
        setBusy(false);
        downloadBtn.textContent = "Baixar MP4";
        showError(pollErr.message);
      }
    }, 600);
  } catch (err) {
    stopPolling();
    setBusy(false);
    downloadBtn.textContent = "Baixar MP4";
    progressPanel.classList.add("hidden");
    showError(err.message);
  }
});

shutdownBtn.addEventListener("click", async () => {
  shutdownBtn.disabled = true;
  shutdownBtn.textContent = "Encerrando...";
  try {
    await fetch("/api/shutdown", { method: "POST" });
    ffmpegStatus.textContent = "Aplicativo encerrado. Você já pode fechar esta aba.";
    setBusy(true);
    shutdownBtn.textContent = "Encerrado";
  } catch {
    shutdownBtn.disabled = false;
    shutdownBtn.textContent = "Encerrar aplicativo";
  }
});

checkHealth();
