const lookupForm = document.getElementById("lookup-form");
const urlInput = document.getElementById("video-url");
const lookupBtn = document.getElementById("lookup-btn");
const downloadBtn = document.getElementById("download-btn");
const resolutionSelect = document.getElementById("resolution-select");
const audioLangSelect = document.getElementById("audio-lang-select");
const subtitleLangSelect = document.getElementById("subtitle-lang-select");
const outputDirInput = document.getElementById("output-dir");
const browseDirBtn = document.getElementById("browse-dir-btn");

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

function populateSelect(selectEl, items, fallbackValue) {
  const previous = selectEl.value;
  selectEl.innerHTML = "";
  for (const item of items) {
    const opt = document.createElement("option");
    opt.value = item.value;
    opt.textContent = item.label;
    selectEl.appendChild(opt);
  }
  if (items.some((i) => i.value === previous)) {
    selectEl.value = previous;
  } else if (fallbackValue && items.some((i) => i.value === fallbackValue)) {
    selectEl.value = fallbackValue;
  }
}

function populateResolutions(resolutions) {
  populateSelect(resolutionSelect, resolutions, "1080");
}

const STORAGE_DIR_KEY = "yt_downloader_output_dir";

async function checkHealth() {
  try {
    const res = await fetch("/api/health");
    const data = await res.json();
    const savedDir = localStorage.getItem(STORAGE_DIR_KEY);
    if (!outputDirInput.value.trim()) {
      outputDirInput.value = savedDir || data.downloads_dir || "";
    }
    if (data.ffmpeg) {
      ffmpegStatus.textContent = `FFmpeg ativo · Padrão: ${data.downloads_dir}`;
    } else {
      ffmpegStatus.textContent = "Aviso: FFmpeg não encontrado no PATH (algumas resoluções podem falhar na mesclagem MP4).";
    }
  } catch {
    ffmpegStatus.textContent = "Servidor local conectado.";
  }
}

outputDirInput.addEventListener("change", () => {
  const val = outputDirInput.value.trim();
  if (val) {
    localStorage.setItem(STORAGE_DIR_KEY, val);
  } else {
    localStorage.removeItem(STORAGE_DIR_KEY);
  }
});

browseDirBtn.addEventListener("click", async () => {
  clearError();
  browseDirBtn.disabled = true;
  browseDirBtn.textContent = "Abrindo...";
  try {
    const res = await fetch("/api/select-folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ initial_dir: outputDirInput.value.trim() }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || "Não foi possível selecionar a pasta.");
    }
    if (data.path) {
      outputDirInput.value = data.path;
      localStorage.setItem(STORAGE_DIR_KEY, data.path);
    }
  } catch (err) {
    showError(err.message);
  } finally {
    browseDirBtn.disabled = false;
    browseDirBtn.textContent = "Procurar...";
  }
});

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
    if (Array.isArray(data.audio_languages) && data.audio_languages.length > 0) {
      populateSelect(audioLangSelect, data.audio_languages, "default");
    }
    if (Array.isArray(data.subtitles) && data.subtitles.length > 0) {
      populateSelect(subtitleLangSelect, data.subtitles, "none");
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
  const audioLang = audioLangSelect.value;
  const subtitleLang = subtitleLangSelect.value;
  const outputDir = outputDirInput.value.trim();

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
      body: JSON.stringify({
        url,
        resolution,
        audio_lang: audioLang,
        subtitle_lang: subtitleLang,
        output_dir: outputDir,
      }),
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
          resultFilename.textContent = job.filepath || job.filename || "video.mp4";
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
