#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────
# Julius Agent — Zero-Prerequisite One-Command Installer
#
# Bootstraps Julius on any clean macOS (Apple Silicon / Intel) or Linux machine
# with ZERO pre-installed prerequisites (no Python, no Git, no Node, no Homebrew,
# no Xcode CLT, no sudo).
#
# Isolated runtimes are placed strictly inside ~/.julius/runtime/
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/adavidjulius/julius/main/install.sh | bash
#   ./install.sh                # local run
#   ./install.sh --skip-wizard  # skip interactive setup wizard
#   ./install.sh --no-verify    # skip post-install verification
# ──────────────────────────────────────────────────────────────────────────────

set -euo pipefail

# ─── Colors & Styling ─────────────────────────────────────────────────────────

if [ -t 1 ] && command -v tput >/dev/null 2>&1 && [ "$(tput colors 2>/dev/null || echo 0)" -ge 8 ]; then
    COLOR_RESET="$(tput sgr0)"
    COLOR_BOLD="$(tput bold)"
    COLOR_DIM="$(tput dim)"
    COLOR_RED="$(tput setaf 1)"
    COLOR_GREEN="$(tput setaf 2)"
    COLOR_YELLOW="$(tput setaf 3)"
    COLOR_CYAN="$(tput setaf 6)"
    COLOR_JULIUS=$'\033[38;2;200;184;150m' # Brand Gold #C8B896
else
    COLOR_RESET=""
    COLOR_BOLD=""
    COLOR_DIM=""
    COLOR_RED=""
    COLOR_GREEN=""
    COLOR_YELLOW=""
    COLOR_CYAN=""
    COLOR_JULIUS=$'\033[38;2;200;184;150m'
fi

# Cursor hygiene: always restore cursor and normal arrow pointer on exit/int/term
cleanup_cursor() {
    printf '\033[?25h\033[0m\033]22;default\007' 2>/dev/null || true
    tput cnorm 2>/dev/null || true
}
trap cleanup_cursor EXIT INT TERM

# Environment & TTY detection helpers
is_ci() {
    [ -n "${CI:-}" ] && [ "${CI}" != "0" ] && [ "${CI}" != "false" ] || [ -n "${GITHUB_ACTIONS:-}" ]
}

is_tty_openable() {
    (exec 3< /dev/tty) 2>/dev/null
}

# ─── Julius ASCII Banner ───────────────────────────────────────────────────────

print_julius_banner() {
    local subtitle="${1:-Autonomous AI Copilot — Installer}"
    local cols="${COLUMNS:-}"
    if [ -z "${cols}" ] || [ "${cols}" -le 0 ] 2>/dev/null; then
        cols="$(stty size 2>/dev/null | awk '{print $2}')"
    fi
    if [ -z "${cols}" ] || [ "${cols}" -le 0 ] 2>/dev/null; then
        cols="$(tput cols 2>/dev/null || echo 80)"
    fi
    if [ -z "${cols}" ] || [ "${cols}" -le 0 ] 2>/dev/null; then
        cols=80
    fi

    printf '%s\n' "${COLOR_BOLD}${COLOR_JULIUS}"
    if [ "${cols}" -lt 52 ]; then
        printf '  ━━━  J U L I U S  ━━━\n'
    else
        cat <<'EOF'
  ╔═════╗ ╔╗   ╔╗ ╔╗      ╔═════╗ ╔╗   ╔╗ ╔═════╗
  ╚══╗  ║ ║║   ║║ ║║      ╚═╗ ╔═╝ ║║   ║║ ║ ╔═══╝
     ║  ║ ║║   ║║ ║║        ║ ║   ║║   ║║ ║ ╚═══╗
     ║  ║ ║║   ║║ ║║        ║ ║   ║║   ║║ ╚═══╗ ║
  ╔══╝  ║ ║╚═══╝║ ║╚════╗ ╔═╝ ╚═╗ ║╚═══╝║ ╔═══╝ ║
  ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝
EOF
    fi
    printf '%s' "${COLOR_RESET}"
    if [ -n "${subtitle}" ]; then
        printf '%s  %s%s\n\n' "${COLOR_JULIUS}" "${subtitle}" "${COLOR_RESET}"
    else
        printf '\n'
    fi
}

# ─── Argument Parsing ─────────────────────────────────────────────────────────

SKIP_VERIFY="${JULIUS_SKIP_VERIFY:-0}"
SKIP_WIZARD="${JULIUS_SKIP_WIZARD:-0}"

print_usage() {
    cat <<EOF
${COLOR_BOLD}${COLOR_JULIUS}Usage:${COLOR_RESET} ./install.sh [options]

${COLOR_BOLD}${COLOR_JULIUS}Options:${COLOR_RESET}
  --skip-wizard, -y Skip the interactive AI provider setup wizard.
  --no-verify       Skip post-install verification check.
  -h, --help        Show this help text and exit.

${COLOR_BOLD}${COLOR_JULIUS}Environment overrides:${COLOR_RESET}
  JULIUS_HOME       Target install directory (default: ~/.julius/app)
  JULIUS_REPO_URL   Git/tarball repository URL (default: https://github.com/adavidjulius/julius)
  JULIUS_SKIP_WIZARD=1
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --no-verify)
            SKIP_VERIFY="1"
            ;;
        --skip-wizard|-y)
            SKIP_WIZARD="1"
            ;;
        -h|--help)
            print_usage
            exit 0
            ;;
        *)
            printf '%sUnknown argument: %s%s\n' "${COLOR_RED}" "$1" "${COLOR_RESET}" >&2
            print_usage
            exit 2
            ;;
    esac
    shift
done

# ─── Platform & Architecture Detection ───────────────────────────────────────

UNAME_S="$(uname -s 2>/dev/null || echo unknown)"
UNAME_M="$(uname -m 2>/dev/null || echo unknown)"
OS_FAMILY="unknown"

case "${UNAME_S}" in
    Darwin*)
        OS_FAMILY="macos"
        ;;
    Linux*)
        OS_FAMILY="linux"
        ;;
    MINGW*|MSYS*|CYGWIN*)
        OS_FAMILY="windows-shell"
        ;;
esac

if [ "${OS_FAMILY}" = "windows-shell" ]; then
    printf '%sWindows shell detected. Please run install.ps1 in PowerShell or WSL.%s\n' "${COLOR_RED}" "${COLOR_RESET}" >&2
    exit 1
fi

# Detect architecture for Node.js prebuilt binaries
NODE_ARCH=""
if [ "${OS_FAMILY}" = "macos" ]; then
    case "${UNAME_M}" in
        arm64|aarch64)
            NODE_ARCH="darwin-arm64"
            ;;
        x86_64|amd64)
            NODE_ARCH="darwin-x64"
            ;;
        *)
            NODE_ARCH="darwin-arm64"
            ;;
    esac
elif [ "${OS_FAMILY}" = "linux" ]; then
    case "${UNAME_M}" in
        x86_64|amd64)
            NODE_ARCH="linux-x64"
            ;;
        aarch64|arm64)
            NODE_ARCH="linux-arm64"
            ;;
        *)
            NODE_ARCH="linux-x64"
            ;;
    esac
fi

# ─── Define Paths & Isolated Runtime ──────────────────────────────────────────

RUNTIME_DIR="${HOME}/.julius/runtime"
RUNTIME_BIN="${RUNTIME_DIR}/bin"
RUNTIME_NODE="${RUNTIME_DIR}/node"
mkdir -p "${RUNTIME_BIN}" "${RUNTIME_NODE}" 2>/dev/null || true

# Prepend isolated runtime directories and local bin to PATH
export PATH="${RUNTIME_BIN}:${RUNTIME_NODE}/bin:${HOME}/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:${PATH}"

# ─── Auto-Acquire Repository (Zero Git Requirement) ───────────────────────────

SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    POSSIBLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd 2>/dev/null || echo "")"
    if [ -f "${POSSIBLE_DIR}/run_agent.py" ] && [ -d "${POSSIBLE_DIR}/src/tui_ts" ]; then
        SCRIPT_DIR="${POSSIBLE_DIR}"
    fi
fi

REPO_URL="${JULIUS_REPO_URL:-https://github.com/adavidjulius/julius}"

if [ -z "${SCRIPT_DIR}" ]; then
    INSTALL_DIR="${JULIUS_HOME:-${HOME}/.julius/app}"
    mkdir -p "${INSTALL_DIR}"

    # Check if git is available and not blocked by macOS Xcode CLT stub
    HAS_GIT=0
    if command -v git >/dev/null 2>&1; then
        if [ "${OS_FAMILY}" = "macos" ]; then
            if xcode-select -p >/dev/null 2>&1; then
                HAS_GIT=1
            fi
        else
            HAS_GIT=1
        fi
    fi

    AUTH_TOKEN="${GITHUB_TOKEN:-${GH_TOKEN:-}}"

    if [ "${HAS_GIT}" -eq 1 ]; then
        if [ -d "${INSTALL_DIR}/.git" ]; then
            (cd "${INSTALL_DIR}" && git pull --quiet 2>/dev/null || true)
        elif [ -n "${AUTH_TOKEN}" ]; then
            # Private repo clone using GITHUB_TOKEN
            git clone --depth 1 "https://x-access-token:${AUTH_TOKEN}@github.com/adavidjulius/julius.git" "${INSTALL_DIR}" 2>/dev/null || true
            if [ -d "${INSTALL_DIR}/.git" ]; then
                (cd "${INSTALL_DIR}" && git remote set-url origin https://github.com/adavidjulius/julius.git 2>/dev/null || true)
            fi
        else
            # Try unauthenticated git clone
            git clone --depth 1 "${REPO_URL}" "${INSTALL_DIR}" 2>/dev/null || true
            # If clone failed, attempt SSH fallback
            if [ ! -f "${INSTALL_DIR}/run_agent.py" ]; then
                git clone --depth 1 "git@github.com:adavidjulius/julius.git" "${INSTALL_DIR}" 2>/dev/null || true
            fi
            # If still failed and interactive, prompt for token
            if [ ! -f "${INSTALL_DIR}/run_agent.py" ] && ! is_ci && { [ -t 0 ] || is_tty_openable; }; then
                printf '%s[!] Private repository authentication required.%s\n' "${COLOR_YELLOW}" "${COLOR_RESET}"
                printf 'Enter GitHub Personal Access Token (or press Enter to skip): '
                PROMPTED_TOKEN=""
                if is_tty_openable; then
                    read -r PROMPTED_TOKEN < /dev/tty || true
                elif [ -t 0 ]; then
                    read -r PROMPTED_TOKEN || true
                fi
                if [ -n "${PROMPTED_TOKEN}" ]; then
                    AUTH_TOKEN="${PROMPTED_TOKEN}"
                    git clone --depth 1 "https://x-access-token:${AUTH_TOKEN}@github.com/adavidjulius/julius.git" "${INSTALL_DIR}" 2>/dev/null || true
                    if [ -d "${INSTALL_DIR}/.git" ]; then
                        (cd "${INSTALL_DIR}" && git remote set-url origin https://github.com/adavidjulius/julius.git 2>/dev/null || true)
                    fi
                fi
            fi
        fi
    fi

    # Fallback to direct tarball if git is missing or clone failed
    if [ ! -f "${INSTALL_DIR}/run_agent.py" ]; then
        if [ -n "${AUTH_TOKEN}" ]; then
            printf '  %sDownloading Julius repository tarball via GitHub API...%s\n' "${COLOR_DIM}" "${COLOR_RESET}"
            curl -fsSL -H "Authorization: Bearer ${AUTH_TOKEN}" -H "Accept: application/vnd.github+json" \
                "https://api.github.com/repos/adavidjulius/julius/tarball/main" 2>/dev/null | tar -xz --strip-components=1 -C "${INSTALL_DIR}" 2>/dev/null || true
        else
            printf '  %sDownloading Julius repository tarball...%s\n' "${COLOR_DIM}" "${COLOR_RESET}"
            curl -fsSL "${REPO_URL}/archive/refs/heads/main.tar.gz" 2>/dev/null | tar -xz --strip-components=1 -C "${INSTALL_DIR}" 2>/dev/null || true
        fi
    fi

    if [ ! -f "${INSTALL_DIR}/run_agent.py" ]; then
        printf '%s[X] Failed to clone or download Julius repository from %s%s\n' "${COLOR_RED}" "${REPO_URL}" "${COLOR_RESET}" >&2
        printf 'Please set GITHUB_TOKEN=<your_token> or verify repository access.\n' >&2
        exit 1
    fi

    SCRIPT_DIR="${INSTALL_DIR}"
fi

cd "${SCRIPT_DIR}"
INSTALL_DIR="${SCRIPT_DIR}"

# ─── Print Banner ─────────────────────────────────────────────────────────────

if [ -t 1 ]; then
    print_julius_banner "Autonomous AI Copilot — Installer"
fi

# ─── Progress Bar Engine ──────────────────────────────────────────────────────

INSTALL_LOG="${SCRIPT_DIR}/.install.log"
: > "${INSTALL_LOG}"

SPINNERS=("⠋" "⠙" "⠹" "⠸" "⠼" "⠴" "⠦" "⠧" "⠇" "⠏")
BAR_FILLED="████████████████████████████████████████"
BAR_EMPTY="░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░"
BAR_WIDTH=28
CURRENT_PCT=0
SPIN_CNT=0

render_progress_bar() {
    local pct="$1"
    local desc="$2"
    local spin_idx="${3:-0}"

    if [ "$pct" -gt 100 ]; then pct=100; fi
    if [ "$pct" -lt 0 ]; then pct=0; fi

    local filled=$(( (pct * BAR_WIDTH) / 100 ))
    local empty=$(( BAR_WIDTH - filled ))
    local spin="${SPINNERS[$(( spin_idx % ${#SPINNERS[@]} ))]}"
    local f_str="${BAR_FILLED:0:filled}"
    local e_str="${BAR_EMPTY:0:empty}"

    if [ -t 1 ]; then
        printf "\r  %s%s%s [%s%s%s%s%s] %s%3d%%%s  %-42s\033[K" \
            "${COLOR_JULIUS}" "${spin}" "${COLOR_RESET}" \
            "${COLOR_JULIUS}" "${f_str}" "${COLOR_DIM}" "${e_str}" "${COLOR_RESET}" \
            "${COLOR_JULIUS}" "${pct}" "${COLOR_RESET}" \
            "${desc}"
    fi
}

run_step() {
    local start_pct="$1"
    local end_pct="$2"
    local desc="$3"
    local timeout_sec="$4"
    shift 4

    local cur_pct=$start_pct
    local start_time
    start_time="$(date +%s 2>/dev/null || echo 0)"
    local timed_out=0

    # Hide cursor while running progress
    printf '\033[?25l' 2>/dev/null || true

    ( "$@" ) >> "${INSTALL_LOG}" 2>&1 &
    local cmd_pid=$!

    while kill -0 "$cmd_pid" 2>/dev/null; do
        local now
        now="$(date +%s 2>/dev/null || echo 0)"
        local elapsed=$(( now - start_time ))
        if [ "$timeout_sec" -gt 0 ] && [ "$elapsed" -ge "$timeout_sec" ]; then
            timed_out=1
            pkill -P "$cmd_pid" 2>/dev/null || true
            kill -9 "$cmd_pid" 2>/dev/null || true
            break
        fi

        if [ "$cur_pct" -lt $(( end_pct - 1 )) ]; then
            cur_pct=$(( cur_pct + 1 ))
        fi
        SPIN_CNT=$(( SPIN_CNT + 1 ))
        render_progress_bar "$cur_pct" "$desc" "$SPIN_CNT"
        sleep 0.05
    done

    wait "$cmd_pid" 2>/dev/null || true
    local rc=$?

    if [ "$timed_out" -eq 1 ] || [ "$rc" -ne 0 ]; then
        cleanup_cursor
        printf '\n\n%s[X] Failed during step: %s (status: %d)%s\n' "${COLOR_RED}${COLOR_BOLD}" "${desc}" "${rc}" "${COLOR_RESET}" >&2
        printf '%sLast 25 lines of installation log (%s):%s\n' "${COLOR_YELLOW}" "${INSTALL_LOG}" "${COLOR_RESET}" >&2
        tail -n 25 "${INSTALL_LOG}" >&2 2>/dev/null || true
        printf '\n%sInstaller aborted. Please check errors above.%s\n\n' "${COLOR_RED}" "${COLOR_RESET}" >&2
        exit 1
    fi

    while [ "$cur_pct" -lt "$end_pct" ]; do
        cur_pct=$(( cur_pct + 1 ))
        SPIN_CNT=$(( SPIN_CNT + 1 ))
        render_progress_bar "$cur_pct" "$desc" "$SPIN_CNT"
        sleep 0.01
    done

    CURRENT_PCT=$end_pct
    return 0
}

# ─── Individual Core Step Implementations ─────────────────────────────────────

VENV_DIR="${SCRIPT_DIR}/.venv"
VENV_PY="${VENV_DIR}/bin/python"
UV_BIN=""

_step_provision_uv_and_python() {
    # 1. Discover or auto-download standalone uv
    if command -v uv >/dev/null 2>&1; then
        UV_BIN="$(command -v uv)"
    elif [ -x "${RUNTIME_BIN}/uv" ]; then
        UV_BIN="${RUNTIME_BIN}/uv"
    else
        # Download standalone uv into isolated runtime bin
        curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="${RUNTIME_BIN}" UV_NO_MODIFY_PATH=1 sh
        if [ -x "${RUNTIME_BIN}/uv" ]; then
            UV_BIN="${RUNTIME_BIN}/uv"
        fi
    fi

    # 2. Repair incomplete venv (missing pyvenv.cfg) before creating
    if [ -d "${VENV_DIR}" ] && { [ ! -x "${VENV_PY}" ] || [ ! -f "${VENV_DIR}/pyvenv.cfg" ]; }; then
        rm -rf "${VENV_DIR}"
    fi

    # 3. Provision Python 3.12 virtual environment
    if [ ! -x "${VENV_PY}" ] || [ ! -f "${VENV_DIR}/pyvenv.cfg" ]; then
        if [ -n "${UV_BIN}" ]; then
            # uv downloads portable Python 3.12 standalone if missing (seed pip, setuptools, wheel)
            "${UV_BIN}" venv --seed --python 3.12 "${VENV_DIR}"
        else
            # Fallback to local python3 discovery if uv download failed
            local py_cand=""
            for p in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
                if command -v "$p" >/dev/null 2>&1; then
                    if "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
                        py_cand="$(command -v "$p")"
                        break
                    fi
                fi
            done
            if [ -z "${py_cand}" ]; then
                printf 'Error: Unable to provision uv or locate Python 3.10+ on the machine.\n' >&2
                return 1
            fi
            "${py_cand}" -m venv "${VENV_DIR}"
        fi
    fi

    # Ensure venv python & pyvenv.cfg are functional
    if [ ! -x "${VENV_PY}" ] || [ ! -f "${VENV_DIR}/pyvenv.cfg" ] || ! "${VENV_PY}" -c 'import sys' >/dev/null 2>&1; then
        printf 'Error: Virtual environment python binary or pyvenv.cfg missing/invalid at %s\n' "${VENV_DIR}" >&2
        return 1
    fi
}

_step_requirements_core() {
    local req_file="${SCRIPT_DIR}/requirements-core.txt"
    if [ ! -f "${req_file}" ]; then
        req_file="${SCRIPT_DIR}/requirements.txt"
    fi

    if [ -n "${UV_BIN}" ] && [ -x "${UV_BIN}" ]; then
        "${UV_BIN}" pip install --python "${VENV_PY}" -r "${req_file}"
    else
        "${VENV_PY}" -m pip install --upgrade pip
        "${VENV_PY}" -m pip install -r "${req_file}"
    fi
}

_is_node_v20_plus() {
    local bin="$1"
    [ -x "$bin" ] || return 1
    local v
    v="$("$bin" -v 2>/dev/null || echo "")"
    local major="${v#v}"
    major="${major%%.*}"
    [ -n "$major" ] && [ "$major" -ge 20 ] 2>/dev/null
}

_step_provision_node_and_build_tui() {
    local active_node=""
    if _is_node_v20_plus "${RUNTIME_NODE}/bin/node"; then
        active_node="${RUNTIME_NODE}/bin/node"
    elif command -v node >/dev/null 2>&1 && _is_node_v20_plus "$(command -v node)"; then
        active_node="$(command -v node)"
    fi

    # If Node 20+ is missing, auto-download official Node.js 22 LTS
    if [ -z "${active_node}" ]; then
        if [ -n "${NODE_ARCH}" ]; then
            local node_dist="node-v22.14.0-${NODE_ARCH}"
            local node_url="https://nodejs.org/dist/v22.14.0/${node_dist}.tar.gz"
            curl -fsSL "${node_url}" | tar -xz --strip-components=1 -C "${RUNTIME_NODE}"
            if _is_node_v20_plus "${RUNTIME_NODE}/bin/node"; then
                active_node="${RUNTIME_NODE}/bin/node"
            fi
        fi
    fi

    if [ -z "${active_node}" ]; then
        printf 'Error: Unable to provision Node.js 20+ for TypeScript TUI.\n' >&2
        return 1
    fi

    local node_bin_dir="$(dirname "${active_node}")"
    export PATH="${node_bin_dir}:${PATH}"

    # Build src/tui_ts
    if [ -d "${SCRIPT_DIR}/src/tui_ts" ]; then
        cd "${SCRIPT_DIR}/src/tui_ts"
        npm install --no-audit --no-fund
        npm run build
        cd "${SCRIPT_DIR}"
    fi

    if [ ! -f "${SCRIPT_DIR}/src/tui_ts/dist/index.js" ]; then
        printf 'Error: TypeScript TUI compilation failed (dist/index.js not found).\n' >&2
        return 1
    fi
}

_step_symlinks_fonts_and_path() {
    # 1. Chmod julius launcher
    if [ -f "${SCRIPT_DIR}/julius" ]; then
        chmod +x "${SCRIPT_DIR}/julius"
    fi

    # 2. Symlink julius CLI into system / user bin
    mkdir -p "${HOME}/.local/bin" 2>/dev/null || true
    ln -sf "${SCRIPT_DIR}/julius" "${HOME}/.local/bin/julius" 2>/dev/null || true
    ln -sf "${SCRIPT_DIR}/julius" "${HOME}/.local/bin/Julius" 2>/dev/null || true

    if [ -d "/opt/homebrew/bin" ] && [ -w "/opt/homebrew/bin" ]; then
        ln -sf "${SCRIPT_DIR}/julius" "/opt/homebrew/bin/julius" 2>/dev/null || true
        ln -sf "${SCRIPT_DIR}/julius" "/opt/homebrew/bin/Julius" 2>/dev/null || true
    fi

    # 3. Install brand & code fonts
    local font_src=""
    if [ -d "${SCRIPT_DIR}/assets/fonts" ]; then
        font_src="${SCRIPT_DIR}/assets/fonts"
    elif [ -d "${SCRIPT_DIR}/docs/fonts" ]; then
        font_src="${SCRIPT_DIR}/docs/fonts"
    elif [ -d "${SCRIPT_DIR}/Julius_Fonts" ]; then
        font_src="${SCRIPT_DIR}/Julius_Fonts"
    fi

    if [ "${OS_FAMILY}" = "macos" ] && [ -n "${font_src}" ]; then
        local font_dir="${HOME}/Library/Fonts"
        mkdir -p "${font_dir}" 2>/dev/null || true
        cp -f "${font_src}"/Julius-*.ttf "${font_dir}/" 2>/dev/null || true
        cp -f "${font_src}"/Julius-*.otf "${font_dir}/" 2>/dev/null || true
        if [ -d "${font_src}/code" ]; then
            cp -f "${font_src}/code"/JetBrainsMono-*.ttf "${font_dir}/" 2>/dev/null || true
        fi
    elif [ "${OS_FAMILY}" = "linux" ] && [ -n "${font_src}" ]; then
        local font_dir="${HOME}/.local/share/fonts"
        mkdir -p "${font_dir}" 2>/dev/null || true
        cp -f "${font_src}"/Julius-*.ttf "${font_dir}/" 2>/dev/null || true
        cp -f "${font_src}"/Julius-*.otf "${font_dir}/" 2>/dev/null || true
        if [ -d "${font_src}/code" ]; then
            cp -f "${font_src}/code"/JetBrainsMono-*.ttf "${font_dir}/" 2>/dev/null || true
        fi
        if command -v fc-cache >/dev/null 2>&1; then
            fc-cache -f "${font_dir}" 2>/dev/null || true
        fi
    fi

    # 4. Automatically & idempotently persist PATH in user shell rc files
    local target_rc=""
    if [ "${OS_FAMILY}" = "macos" ]; then
        target_rc="${HOME}/.zshrc"
    else
        target_rc="${HOME}/.bashrc"
    fi

    # Create target rc if it does not exist yet on a brand-new machine
    if [ ! -f "${target_rc}" ]; then
        touch "${target_rc}" 2>/dev/null || true
    fi

    local path_line='export PATH="$HOME/.local/bin:$HOME/.julius/runtime/node/bin:$HOME/.julius/runtime/bin:$PATH"'
    for rc in "${target_rc}" "${HOME}/.zshrc" "${HOME}/.bashrc" "${HOME}/.profile"; do
        if [ -f "$rc" ]; then
            if ! grep -Fq '.julius/runtime' "$rc" 2>/dev/null; then
                printf '\n# Julius AI Copilot Runtime\n%s\n' "${path_line}" >> "$rc"
            fi
        fi
    done
}

_step_core_verify() {
    if [ "${SKIP_VERIFY:-0}" = "1" ]; then
        return 0
    fi

    export PYTHONPATH="${SCRIPT_DIR}"
    "${VENV_PY}" -c "
import sys
import src.agent_config
import src.web_agent
import src.providers.router
"
    if [ ! -f "${SCRIPT_DIR}/src/tui_ts/dist/index.js" ]; then
        return 1
    fi
}

# ─── Execute Deterministic Pipeline ──────────────────────────────────────────

run_step 0  20 "Provisioning Python 3.12 runtime..."   120 _step_provision_uv_and_python
run_step 20 55 "Installing core dependencies..."        180 _step_requirements_core
run_step 55 80 "Provisioning Node 22 & compiling TUI..." 180 _step_provision_node_and_build_tui
run_step 80 92 "Configuring CLI commands & fonts..."     30  _step_symlinks_fonts_and_path
run_step 92 100 "Running core health verification..."     30  _step_core_verify

# Complete progress bar display
render_progress_bar 100 "Core installation complete" "$SPIN_CNT"
cleanup_cursor
if [ -t 1 ]; then
    printf '\n\n'
fi

# ─── Direct Handoff Into Interactive Setup Wizard ─────────────────────────────

if [ "${SKIP_WIZARD:-0}" != "1" ] && ! is_ci; then
    if [ -t 0 ]; then
        exec "${SCRIPT_DIR}/julius" --setup --from-installer
    elif is_tty_openable; then
        exec "${SCRIPT_DIR}/julius" --setup --from-installer < /dev/tty
    fi
fi

exit 0
