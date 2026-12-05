# YouTube MP4 Downloader (Miniapp)

Miniapp web local em Python (Flask + `yt-dlp` + `ffmpeg`) para baixar vídeos do YouTube em formato **MP4** escolhendo a resolução desejada.

## Como executar

No PowerShell, dentro da pasta `miniapps/youtube-downloader`:

```powershell
.\.venv\Scripts\python.exe app.py
```

Ou execute o script:

```powershell
.\start.ps1
```

Depois acesse `http://127.0.0.1:5055` no navegador.

## Recursos

- Análise prévia do vídeo (miniatura, título, canal, duração e resoluções disponíveis).
- Seleção de resolução (`Melhor disponível`, `2160p`, `1440p`, `1080p`, `720p`, `480p`, `360p`, `240p`, `144p`).
- Conversão e mesclagem automática de vídeo + áudio em **MP4** com `ffmpeg`.
- Barra de progresso em tempo real e botão para salvar o arquivo diretamente pelo navegador (além de ficar salvo em `downloads/`).
