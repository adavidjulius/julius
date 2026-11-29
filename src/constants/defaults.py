"""Centralized runtime defaults, ports, timeouts, and context fallbacks.

Single source of truth imported across CLI launchers, daemon, web server,
provider routers, and TUI state serialization.
"""
from __future__ import annotations

# Network & server bindings
DEFAULT_HOST: str = "127.0.0.1"
DEFAULT_WEB_PORT: int = 8080
DEFAULT_DAEMON_PORT: int = 8420
DEFAULT_OLLAMA_PORT: int = 11434
DEFAULT_OLLAMA_HOST: str = f"http://{DEFAULT_HOST}:{DEFAULT_OLLAMA_PORT}"

# Timeouts & limits
DEFAULT_RESPONSE_TIMEOUT_S: int = 300
DEFAULT_HTTP_TIMEOUT_S: float = 60.0
DEFAULT_CONNECT_TIMEOUT_S: float = 10.0
DEFAULT_STREAM_IDLE_TIMEOUT_S: float = 30.0
DEFAULT_BASH_TIMEOUT_S: int = 60
DEFAULT_CONNECTOR_TIMEOUT_S: float = 15.0
DEFAULT_HEALTH_PROBE_TIMEOUT_S: float = 0.5
DEFAULT_TOOL_GIT_TIMEOUT_S: float = 1.0
DEFAULT_RETRY_LIMIT: int = 2
DEFAULT_RETRY_BACKOFF_BASE: float = 2.0
DEFAULT_CLIENT_MAX_SIZE_BYTES: int = 100 * 1024 * 1024  # 100 MB
DEFAULT_SESSION_TTL_S: int = 2_592_000  # 30 days
DEFAULT_DAEMON_INTERVAL_S: int = 300

# Execution & context budgets
DEFAULT_PROVIDER: str = "nvidia"
DEFAULT_GUI_PROVIDER: str = "deepseek"
DEFAULT_TEMPERATURE: float = 0.7
DEFAULT_CLI_MAX_STEPS: int = 0  # 0 = unlimited CLI execution
DEFAULT_SETTINGS_MAX_STEPS: int = 50
DEFAULT_GUI_MAX_STEPS: int = 9999
DEFAULT_MAX_FILE_READ_LINES: int = 500
DEFAULT_MAX_BASH_OUTPUT_CHARS: int = 8000
DEFAULT_DOCKER_MEMORY_LIMIT: str = "512m"
DEFAULT_MAX_CONTEXT_TOKENS: int = 131_072  # Fallback when provider capability is unknown

# Voice & UI defaults
DEFAULT_THEME: str = "dark"
DEFAULT_AGENT_NAME: str = "Julius"
DEFAULT_AGENT_MODE: str = "Autonomous"
DEFAULT_VOICE_NAME: str = "Millie"
DEFAULT_VOICE_RATE: int = 172
DEFAULT_STT_LANGUAGE: str = "en-US"
DEFAULT_VOICE_MODEL: str = "Millie"
DEFAULT_MILLIE_PITCH_SHIFT: int = 0
DEFAULT_MILLIE_INDEX_RATIO: float = 0.75
DEFAULT_MILLIE_FILTER_RADIUS: int = 3

# Canonical built-in models (shared across ConnectorManager, IPC, Web UI, and TUI pickers)
BUILTIN_DEFAULT_MODELS: tuple[tuple[str, str, str], ...] = (
    ("moonshotai/kimi-k3.1-pro", "Kimi K3.1 Pro", "NVIDIA NIM · 1M Context VLM · SOTA coding, reasoning & tool execution"),
    ("google/gemma-4-31b-it", "Gemma 4 31B IT", "NVIDIA NIM · 31B Instruction-Tuned · Expressive writing, dialogue & speech"),
    ("minimaxai/minimax-m3.1-flash", "Minimax-M3.1-Flash", "NVIDIA NIM · High-Speed Reasoning & Fast Multi-Modal Tool Execution"),
    ("nvidia/nemotron-3-ultra-550b-a55b", "Nemotron 3 Ultra 550B", "NVIDIA NIM · 550B Flagship Reasoning & Tools (Free 1,000 Credits)"),
    ("nvidia/nemotron-3.5-lightning-30b-a3b", "Nemotron 3.5 Lightning 30B", "NVIDIA NIM · Fast 30B Tool Calling Specialist (Free)"),
    ("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "Nemotron 3 Nano Omni 30B", "NVIDIA NIM · High-Speed Reasoning & Tool Calling (Free)"),
    ("nvidia/nemotron-3.5-bolt-e4b", "Nemotron 3.5 Bolt", "NVIDIA NIM · Ultra-Low Latency Agent & Tool Calling (Free)"),
    ("nvidia/nemotron-3.5-super-vl-120b-a12b", "Nemotron 3.5 Super VL 120B", "NVIDIA NIM · Vision-Language 120B Flagship with Tools (Free)"),
    ("nvidia", "NVIDIA NIM Auto-Select", "NVIDIA NIM Free API · Dynamic Flagship Specialist Routing"),
)

BUILTIN_LEGACY_MODELS: tuple[tuple[str, str, str], ...] = (
    ("deepseek", "DeepSeek-R1", "Deep multi-stage reasoning & architecture"),
    ("chatgpt", "ChatGPT o3-mini", "High-accuracy code generation & synthesis"),
    ("grok", "Grok-3", "Fast real-time logic and shell operations"),
    ("gemini", "Google AI API", "Multimodal perception & long-context"),
    ("kimi", "Moonshot Kimi K3", "Long-context reasoning & math specialist"),
    ("perplexity", "Perplexity Sonar", "Live web search & grounded citations"),
    ("ollama", "Ollama Local", "Local inference & open models"),
)
