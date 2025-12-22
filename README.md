# 🎬 AI Video Renamer

**A Smart, Web-Based Video Renamer for TrueNAS & Docker.**

This application scans your media "Limbo" folder, uses AI (Gemini/OpenAI via OpenRouter) to identify movies and clips, and automatically renames and moves them to your organized "Films" library.

![Dashboard Screenshot](https://via.placeholder.com/800x400?text=Dashboard+Preview)

## ✨ Features
-   **Web Interface**: Modern, Dark Mode UI (Vue 3) for easy management.
-   **Smart Detection**: Identifies Main Features vs. Extras/Deleted Scenes.
-   **Bulk Scanning**: Scans folders recursively, checks video duration.
-   **Review & Apply**: See AI suggestions and costs before applying changes.
-   **Separation of Duties**:
    -   **Limbo Folder**: Where you dump chaotic downloads.
    -   **Films Folder**: Where clean, organized features are moved.
-   **TrueNAS / Docker Ready**: Lightweight container (python-slim).

## 🚀 Deployment (TrueNAS Scale / Docker)

### 1. Build or Pull
Currently, you can build the image locally or use the GitHub Action if configured.
```bash
docker build -t ai-video-renamer .
```

### 2. Run Container
You need to map two volumes:
-   `/data`: The parent folder containing your media (Limbo and Films).
-   `/app/config.json`: (Optional) Persistence for settings.

```bash
docker run -d \
  -p 8000:8000 \
  -v /path/to/my/media:/data \
  --name ai-renamer \
  ai-video-renamer
```

#### Environment Variables
-   `OPENROUTER_API_KEY`: (Optional) Can be set in Web UI settings instead.

### 3. TrueNAS Custom App Configuration
-   **Image**: `ghcr.io/yourusername/ai_video_renamer:latest`
-   **Port Forwarding**: `8000` (Container) -> `9000` (Node Port or Traefik)
-   **Storage**:
    -   Mount your Media Dataset (e.g., `/mnt/pool/Media`) to `/data`.

### 4. Updating the App
If you are using the `latest` tag, TrueNAS won't automatically detect updates. To force an update:
1.  **Stop** the application.
2.  **Edit** the App details.
3.  Ensure **Image Pull Policy** is set to `Always`.
4.  **Save** (This triggers a fresh pull of the image).
5.  **Start** the application.

## ⚙️ Configuration
Access the Web UI at `http://your-ip:8000`. Go to **Settings**:

1.  **Limbo Folder**: The source folder to scan (e.g., `/data/Downloads/Completed`).
2.  **Films Folder**: The destination for Main Features (e.g., `/data/Movies`).
    -   *If left empty, files are renamed in-place.*
    -   *Extras/Clips are always renamed in a subfolder `extras/` relative to the file, unless logic changes.*
3.  **API Key**: Your OpenRouter API Key.
4.  **Workers**: Number of parallel threads for scanning.

## 🛠️ Development
To run locally without Docker:
```bash
pip install -r requirements.txt
python -m uvicorn server:app --reload
```
Open `http://localhost:8000`.

## 🤖 API Endpoints
The backend is a FastAPI app exposing:
-   `GET /api/scan/status`: Current progress.
-   `POST /api/scan/start`: Trigger background scan.
-   `POST /api/rename/apply`: Apply selected changes.
