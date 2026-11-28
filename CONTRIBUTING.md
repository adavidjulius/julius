# Contributing to Julius

Thank you for your interest in contributing to **Julius**! 🚀

Julius is an open-source, multi-modal autonomous agent platform combining an intelligent Terminal User Interface (TUI), web dashboard, direct streaming API integrations (NVIDIA Build 550B, Ollama, Anthropic, OpenAI), and specialized integrations.

Whether you are fixing a bug, adding new agent tools, enhancing the TypeScript TUI, or writing documentation, we welcome and celebrate your contributions!

---

## 🗺️ How to Get Involved

The project is currently a **Work in Progress (WIP)** with plenty of exciting areas where your help will make a huge impact:
- **Architecture & Roadmap Items**: Pick up open engineering tasks across the modules listed in [README.md](README.md#architecture--code-layout).
- **TypeScript TUI Expansion**: Implement new interactive widgets, status indicators, and screen layouts in `src/tui_ts/`.
- **LLM Provider Connectors**: Add or benchmark streaming providers in `src/providers/`.
- **Cross-Platform Target Testing**: Expand support across Linux, macOS, and Windows.
- **Documentation & Examples**: Write quick tutorials, cookbooks, and tool extension examples.

---

## 🛠️ Development Setup

### Prerequisites
- **Python**: 3.10, 3.11, or 3.12+ (tested with Python 3.10–3.14)
- **Node.js**: v18.0.0+ and `npm`
- **Git**

### Step-by-Step Setup
1. **Fork the repository** on GitHub: [github.com/adavidjulius/julius](https://github.com/adavidjulius/julius)
2. **Clone your fork**:
   ```bash
   git clone https://github.com/<your-username>/julius.git
   cd julius
   ```
3. **Set up a Python virtual environment**:

   On **macOS / Linux**:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

   On **Windows (PowerShell)**:
   ```powershell
   py -3 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

   On **Windows (CMD)**:
   ```cmd
   py -3 -m venv .venv
   .venv\Scripts\activate.bat
   ```
4. **Install Python dependencies**:
   ```bash
   pip install -r requirements.txt
   ```
5. **Install Node/TypeScript dependencies**:
   ```bash
   cd src/tui_ts
   npm install
   npm run build
   cd ../..
   ```
6. **Configure environment variables**:

   On **macOS / Linux**:
   ```bash
   cp .env.example .env
   ```

   On **Windows (PowerShell / CMD)**:
   ```cmd
   copy .env.example .env
   ```
   Add your free NVIDIA API key from [build.nvidia.com](https://build.nvidia.com/explore/discover) or configure your local Ollama instance.

---

## 🧪 Testing & Quality Gates

Before opening a Pull Request, verify that your changes pass all tests and linting gates:

```bash
# Run core Python unit and integration tests
pytest tests/

# Run TypeScript TUI tests
(cd src/tui_ts && npm run typecheck && npm run build && npm test)

# Run CI security and release-readiness gates
python scripts/assert_no_web_scraping_imports.py
python scripts/assert_no_private_ips.py
python .github/scripts/check_doc_source_of_truth.py
python .github/scripts/check_release_readiness.py
```

> [!NOTE]
> Core unit/integration tests reside in `tests/`, while experimental verification scripts and end-to-end harnesses reside in `Julius_Test/` per `AGENTS.md`. Production code (`src/`) must never import from `tests/` or `Julius_Test/`.

---

## 🌿 Git & Pull Request Workflow

1. **Create a topic branch**:
   ```bash
   git checkout -b feature/your-feature-name
   # or
   git checkout -b fix/issue-description
   ```
2. **Make your changes** following the language hierarchy and design tokens.
3. **Commit with clean, descriptive commit messages**:
   ```bash
   git commit -m "feat(tui): add streaming token indicator"
   # or
   git commit -m "fix(providers): handle connection timeout gracefully"
   ```
4. **Push to your fork**:
   ```bash
   git push origin feature/your-feature-name
   ```
5. **Open a Pull Request**:
   - Navigate to the original Julius repository on GitHub.
   - Click **New Pull Request** and select your branch.
   - Fill out the PR description with:
     - Clear explanation of the changes made
     - Screenshots or screen recordings for any visual/UI/TUI changes
     - Confirmation that `pytest tests/` passed locally.

---

## 💬 Community & Code of Conduct

We are committed to providing a friendly, safe, and welcoming environment for all contributors regardless of experience level, gender identity, race, or background. Please treat fellow maintainers and contributors with kindness and respect.

Thank you for helping build Julius! 🎉
