# 🐳 TrueNAS & n8n Integration Guide

This guide explains how to deploy the AI Video Renamer as a service on TrueNAS Scale and connect it to n8n and Jellyfin.

## 1. Deploying the Renamer Service

Since TrueNAS Scale uses Kubernetes (or Docker via Jailmaker/ElectricEel), the easiest way is to build this image and run it as a "Custom App".

### Option A: Automatic Updates (GitHub Actions)
1. Commit and push the `.github/workflows/docker-publish.yml` file to your GitHub repository.
2. GitHub will automatically build the image and publish it to `ghcr.io/yourusername/reponame:latest`.
3. In TrueNAS Scale:
   - **Image Repository**: `ghcr.io/yourusername/ai_video_renamer`
   - **Image Tag**: `latest`
   - **Image Pull Policy**: `Always`
4. To update: Just click the "Pull Image" or "Update" button in TrueNAS Apps when you push new code!

### Option B: Manual Build
1. Build the image on your computer:
   ```bash
   docker build -t ai-renamer:latest .
   ```

### Option B: Run on TrueNAS (Custom App)
1. Go to **Apps** -> **Discover Apps** -> **Custom App**.
2. **Application Name**: `ai-renamer`
3. **Image Repository**: `yourusername/ai-renamer` (or build locally if you know how).
4. **Environment Variables**:
   - `OPENROUTER_API_KEY`: `your_key_here`
5. **Storage**:
   - **Host Path Config**:
     - **Host Path**: `/mnt/Pool/Media` (The root where 'Limbo' and 'Films' live).
     - **Mount Path**: `/data`
6. **Network**:
   - Port Forwarding: Container Port `8000` -> Node Port `9000` (or usage choice).

## 2. Setting up n8n Workflow

We will create a specific workflow in n8n.

### Trigger: Local File Trigger (Poll)
*Note: Since n8n is also a container, it needs access to the "Limbo" folder to detect files.*
- **Node**: **Local File Trigger**
- **Trigger**: On all events (or added).
- **Path to Watch**: `/data/Limbo/**` (Ensure n8n has `/data` mapped to `/mnt/Pool/Media`)
- **Options**: Ignore dotfiles.

### Action: HTTP Request (Call Renamer)
- **Method**: POST
- **URL**: `http://192.168.x.x:9000/process` (IP of TrueNAS and port of Renamer)
- **Body Content**: JSON
- **JSON**:
  ```json
  {
    "path": "{{ $json.path.replace('/data/', '/data/') }}",
    "destination": "/data/Films",
    "api_key": "YOUR_OPENROUTER_KEY_FROM_N8N"
  }
  ```
  *(Note: Adjust path replacement if n8n mount path differs from Renamer mount path. Ideally both mount `/mnt/Pool/Media` to `/data`)*

### Action: Jellyfin Scan (Optional)
- **Node**: HTTP Request
- **Method**: POST
- **URL**: `http://jellyfin-ip:8096/Library/Refresh`
- **Headers**:
  - `X-MediaBrowser-Token`: `YOUR_JELLYFIN_API_KEY`

## 3. Testing
1. Upload a movie folder to `Limbo`.
2. Watch n8n executions.
3. Check `Films` folder for the result.
