# Buddy AI — Native Windows Deployment & Testing Guide

This guide provides step-by-step instructions, environment configurations, exact command-line scripts, and a real Windows acceptance test checklist to deploy and test Buddy AI natively on a Windows 10 / Windows 11 PC.

---

### 1. Prerequisites & System Requirements
- **Operating System**: Windows 10 or Windows 11 (64-bit).
- **Node.js**: Node.js v18.x or v20.x LTS ([Download Node.js](https://nodejs.org/)).
- **Python**: Python 3.10, 3.11, or 3.12 (Make sure to check **"Add Python to PATH"** during installation) ([Download Python](https://www.python.org/)).
- **Microphone & Speakers**: A functioning default microphone and audio output device.
- **API Key**: A Google Gemini API Key from Google AI Studio.

---

### 2. Automatic & Manual Installation (Windows CMD / PowerShell)

Open **Command Prompt (cmd.exe)** or **PowerShell** as a standard user in the Buddy AI project directory.

#### Option A: Quick Setup Script (`setup_windows.bat`)
Create a file named `setup_windows.bat` in the project root with the following contents:
```cmd
@echo off
echo [Buddy AI] Setting up native Windows environment...
node -v
python --version

if not exist backend\.venv (
    echo [Buddy AI] Creating Python virtual environment...
    python -m venv backend\.venv
)

echo [Buddy AI] Upgrading pip and installing backend dependencies...
call backend\.venv\Scripts\python -m pip install --upgrade pip
call backend\.venv\Scripts\python -m pip install -r backend\requirements.txt

echo [Buddy AI] Installing Playwright browsers...
call backend\.venv\Scripts\python -m playwright install chromium

echo [Buddy AI] Installing Node.js frontend dependencies...
call npm install

echo [Buddy AI] Setup complete! You can now run start_windows.bat
pause
```

#### Option B: Manual Commands
```cmd
:: 1. Install Node modules
npm install

:: 2. Create Python virtual environment
python -m venv backend\.venv

:: 3. Install Python dependencies (includes win32 packages: pywinauto, pycaw, pyautogui, etc.)
backend\.venv\Scripts\python -m pip install --upgrade pip
backend\.venv\Scripts\python -m pip install -r backend\requirements.txt

:: 4. Install Playwright browser binaries for browser automation
backend\.venv\Scripts\python -m playwright install chromium
```

---

### 3. Environment Configuration (`.env`)

Create a `.env` file in the project root directory (copy from `.env.example`):
```env
GEMINI_API_KEY="your_actual_gemini_api_key_here"
PORT=3000
BUDDY_HOST=127.0.0.1
BUDDY_PORT=8001
BUDDY_ALLOW_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
```
*Note: API keys are securely handled on the backend and saved securely in the OS Credential Manager / encrypted local vault, never exposed to frontend browser storage.*

---

### 4. Launching Buddy AI (`start_windows.bat`)

Create a file named `start_windows.bat` in the project root:
```cmd
@echo off
echo [Buddy AI] Starting Buddy AI desktop assistant server...
echo [Buddy AI] Express frontend/backend proxy will start on http://localhost:3000
echo [Buddy AI] FastAPI backend will start on http://127.0.0.1:8001
call npm run dev
pause
```

To launch, simply double-click `start_windows.bat` or run:
```cmd
npm run dev
```

Open your browser and navigate to **`http://localhost:3000`**.

---

### 5. Real Windows Acceptance Test Checklist

Execute the following checks on your Windows PC to verify full system functionality:

| # | Test Category | Test Action | Expected Result | Pass / Fail |
|:--|:--|:--|:--|:--|
| 1 | **Application Startup** | Run `npm run dev` and open `http://localhost:3000`. | Dashboard loads instantly; connection status indicator turns green ("Connected"). | [ ] |
| 2 | **Gemini AI Brain** | Type a prompt ("Hello Buddy, what can you do?") in the chat panel. | Buddy responds with intelligent, context-aware text generated via Gemini API. | [ ] |
| 3 | **Microphone & Speech** | Click the microphone button and speak a command ("Open Notepad"). | Voice audio is captured, transcribed via Vosk, and routed to the AI Brain. | [ ] |
| 4 | **Wake-Word Detection** | Say the wake-word ("Hey Buddy") while listening is active. | Buddy activates listening mode automatically and plays recognition cue. | [ ] |
| 5 | **TTS Audio Output** | Receive an AI response or test voice output in Settings. | Buddy generates natural audio and speaks the response through speakers. | [ ] |
| 6 | **Windows System Controls** | Ask Buddy to adjust volume or screen brightness. | Windows system volume / brightness changes accordingly. | [ ] |
| 7 | **Active Window & Vision** | Click "Screen Analyze" or ask Buddy to inspect the active window. | MSS captures screenshot and Gemini multimodal vision analyzes the screen. | [ ] |
| 8 | **UI Automation** | Ask Buddy to launch an application (e.g., Notepad) or click a button. | Application launches and window focus shifts correctly via pywinauto. | [ ] |
| 9 | **Browser Automation** | Request a browser task (e.g., search Wikipedia for AI). | Playwright opens a secure browser session, navigates, and extracts results. | [ ] |
| 10 | **File Management** | Ask Buddy to list files in a test folder or create a test note. | File operations execute successfully within bounded security rules. | [ ] |
| 11 | **Persistent Memory** | Share a user preference ("Remember I prefer dark themes"). Restart app. | Memory persists across application restarts and is retrieved correctly. | [ ] |
| 12 | **Autonomous Planning** | Give a multi-step task ("Search files and summarize"). | Agent generates structured task plan, executes steps sequentially, and verifies results. | [ ] |
| 13 | **Permission Gating** | Trigger a high-risk operation (e.g., file deletion or process termination). | Security confirmation dialog appears requiring explicit user authorization. | [ ] |
| 14 | **Emergency Stop** | Trigger Emergency Stop (ESC key or Dashboard button) during action/speech. | All active listening, speech output, queued tasks, and automation stop instantly. | [ ] |
| 15 | **Graceful Shutdown** | Close terminal or press Ctrl+C. | Backend and frontend processes terminate cleanly without lingering background zombies. | [ ] |

---

### 6. Troubleshooting & Diagnostics
- **Microphone Errors**: Ensure Windows Privacy Settings allow apps to access the microphone.
- **Python Path Error**: Ensure Python 3.10+ is installed and added to the Windows System PATH.
- **Playwright Errors**: Run `backend\.venv\Scripts\python -m playwright install` if browser automation fails.
- **Logs**: Check console logs in the terminal window for detailed diagnostic messages.
