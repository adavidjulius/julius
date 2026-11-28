export type Token = {
  text: string;
  color?: string;
  bg?: string;
  bold?: boolean;
};

export type Line = Token[];
export type Frame = Line[];

export const SETUP_FRAME_WIDTH = 36;
export const SETUP_FRAME_HEIGHT = 11;
export const SETUP_FRAME_INTERVAL_MS = 220;
export const FRAMES_PER_STAGE = 24;

// Half-block pixel canvas: 36 cols x 22 true gapless pixels inside 36x11 terminal rows
const PX_W = SETUP_FRAME_WIDTH;
const PX_H = SETUP_FRAME_HEIGHT * 2;

export type SetupStage =
  | "welcome"
  | "provider"
  | "installing"
  | "verifying"
  | "ready";

export type KeyCheckStatus = "idle" | "verifying" | "valid" | "invalid";

export interface SetupRenderOptions {
  /** Install progress percentage (0..100), drives live download packets & laptop fill bar */
  progress?: number;
  /** Currently highlighted provider row index (0..7), shifts the coder's eye gaze toward the menu */
  selectedIndex?: number;
  /** Live API key probe status during the 'provider' stage */
  keyStatus?: KeyCheckStatus;
  /** Current sub-step label (e.g. "Step 4/7: Provisioning Chromium...") */
  stepLabel?: string;
  /** Elapsed install seconds for telemetry display */
  elapsedSec?: number;
  /** Terminal width for responsive compact (<70 cols) vs wide (>=70 cols) ANSI rendering */
  columns?: number;
}

export interface SetupStageMeta {
  stage: SetupStage;
  stepNumber: number;
  title: string;
  dialogues: readonly string[];
  accentColor: string;
}

// Brand & Character Palette (Julius Gold, Electric Green, AI Cyan, Muted Slate)
export const SETUP_BRAND = {
  gold: "#C8B896",
  green: "#7ED321",
  cyan: "#38BDF8",
  slate: "#64748B",
  text: "#E2E8F0",
  amber: "#F59E0B",
  red: "#EF4444",
} as const;

export const SETUP_STAGES: Record<SetupStage, SetupStageMeta> = {
  welcome: {
    stage: "welcome",
    stepNumber: 1,
    title: "Welcome to Julius",
    accentColor: SETUP_BRAND.gold,
    dialogues: [
      "Hey! I'm Julius — let's get your terminal copilot ready in under a minute.",
      "Detecting system architecture, Python 3.10+ runtime, and shell paths...",
      "Grab a coffee — I'll guide you cleanly through each step.",
    ],
  },
  provider: {
    stage: "provider",
    stepNumber: 2,
    title: "Choose Your AI Engine",
    accentColor: SETUP_BRAND.cyan,
    dialogues: [
      "Use ↑/↓ or 1–8 to pick your model provider (NVIDIA Nemotron is free to start).",
      "Testing your API key with a quick 5s live handshake before saving...",
      "Keys stay strictly local inside .env and ~/.config/julius/config.toml.",
    ],
  },
  installing: {
    stage: "installing",
    stepNumber: 3,
    title: "Building Your Workspace",
    accentColor: SETUP_BRAND.cyan,
    dialogues: [
      "Spinning up an isolated .venv and installing core orchestration packages...",
      "Provisioning local Chromium sandbox and compiling the React Ink TUI...",
      "Almost there — keeping logs clean inside .install.log while I build.",
    ],
  },
  verifying: {
    stage: "verifying",
    stepNumber: 4,
    title: "Linking & Health Check",
    accentColor: SETUP_BRAND.green,
    dialogues: [
      "Installing JetBrainsMono & Julius fonts into system font library...",
      "Linking the `julius` command into system PATH (/opt/homebrew/bin or ~/.local/bin)...",
      "Running final import and runtime diagnostics — checking every green light.",
    ],
  },
  ready: {
    stage: "ready",
    stepNumber: 5,
    title: "All Systems Go",
    accentColor: SETUP_BRAND.green,
    dialogues: [
      "Setup complete! Type `julius` in any project folder to launch.",
      "Press F2 anytime to switch models, or Shift+Tab to cycle agent modes.",
      "Ready when you are — let's build something great.",
    ],
  },
};

export const JULIUS_BLOCK_WORDMARK = [
  "  ▄ █  █ █   █ █ █ ▄▄▄",
  "▄▄█ █▄▄█ █▄▄ █ █▄█ ▄▄█",
] as const;

export const BRAILLE_SPINNER = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"] as const;

// Detailed pixel palette matching CoderLifeStory.ts
const PAL = {
  chairFrame: "#3B4A66",
  chairDark: "#232D42",
  chairHi: "#5B6E91",
  chairMesh: "#2C3852",

  hpBand: "#475569",
  hpBandHi: "#64748B",
  hpCup: "#2A354D",
  hpCupDark: "#1B2336",
  hpLedCyan: "#38BDF8",
  hpLedBright: "#7DD3FC",
  hpLedGreen: "#7ED321",
  hpLedGold: "#FDE047",
  hpLedRed: "#F87171",

  hair: "#161E2E",
  hairHi: "#3B4B6B",
  skin: "#F0B99B",
  skinShade: "#CE9274",
  skinLit: "#FAD3BC",
  skinCyan: "#D8ECF2",
  skinGreen: "#D4F2E0",
  cheek: "#E89B82",
  eyeDark: "#0F172A",
  eyeWhite: "#F8FAFC",
  eyeGlint: "#7DD3FC",
  eyelid: "#6B4536",
  mouth: "#B5785E",
  mouthDark: "#7D4838",
  mouthSmile: "#9A5D46",

  hoodie: "#24707D",
  hoodieDark: "#174C56",
  hoodieHi: "#3596A6",
  hoodieLit: "#5BC0CF",
  hoodieGreen: "#34A88B",

  laptopRim: "#64748B",
  laptopGlowCyan: "#38BDF8",
  laptopGlowBright: "#7DD3FC",
  laptopGlowGreen: "#7ED321",
  laptopGlowGold: "#C8B896",
  laptopGlowRed: "#EF4444",
  laptopBody: "#273245",
  laptopBevel: "#3B4A63",
  laptopShadow: "#1A2232",
  laptopBase: "#475569",
  logoCyan: "#38BDF8",
  logoBright: "#BAE6FD",
  logoGreen: "#7ED321",
  logoGold: "#FDE047",

  deskWood: "#784F3A",
  deskCool: "#4A6680",
  deskGreen: "#3B6B5C",
  deskWarm: "#8F6044",
  deskEdge: "#4A3022",

  mugBody: "#D97736",
  mugShade: "#B45922",
  mugRim: "#F4A46A",
  steamBright: "#CBD5E1",
  steamDim: "#64748B",

  pot: "#C26D4A",
  potShade: "#964E32",
  plant: "#22C55E",
  plantDark: "#15803D",
  plantHi: "#4ADE80",

  // Setup props & accents
  keyGold: "#FDE047",
  keyShade: "#D97706",
  keyShine: "#FEF9C3",
  lensRim: "#94A3B8",
  lensGlass: "#BAE6FD",
  lensCore: "#38BDF8",
  lensHandle: "#784F3A",
  packetCyan: "#38BDF8",
  packetBright: "#7DD3FC",
  packetGold: "#C8B896",
  checkGreen: "#7ED321",
  checkBright: "#BEF264",
  warnAmber: "#F59E0B",
  errRed: "#EF4444",
  confettiGold: "#FDE047",
  confettiGreen: "#7ED321",
  confettiCyan: "#38BDF8",
  confettiPurple: "#C084FC",
} as const;

type Pt = [number, number];
type EyeMode =
  | "center"
  | "left"
  | "right"
  | "up_right"
  | "down_right"
  | "closed"
  | "happy"
  | "wink"
  | "wide";
type MouthMode = "neutral" | "smile" | "grin" | "sip" | "oh";
type ScreenGlow = "cyan" | "bright" | "green" | "gold" | "red";

// ---------------------------------------------------------------------------
// Half-Block Pixel Buffer (Zero Background Bleed, Run-Length Merged Tokens)
// ---------------------------------------------------------------------------

class PixelBuffer {
  private readonly px: (string | null)[][] = Array.from({ length: PX_H }, () =>
    Array.from({ length: PX_W }, () => null),
  );

  set(x: number, y: number, color: string | null): void {
    const xi = Math.round(x);
    const yi = Math.round(y);
    if (xi < 0 || xi >= PX_W || yi < 0 || yi >= PX_H) return;
    const row = this.px[yi];
    if (row) row[xi] = color;
  }

  rect(x0: number, y0: number, x1: number, y1: number, color: string): void {
    const lx = Math.max(0, Math.round(Math.min(x0, x1)));
    const rx = Math.min(PX_W - 1, Math.round(Math.max(x0, x1)));
    const ty = Math.max(0, Math.round(Math.min(y0, y1)));
    const by = Math.min(PX_H - 1, Math.round(Math.max(y0, y1)));
    for (let y = ty; y <= by; y++) {
      const row = this.px[y];
      if (!row) continue;
      for (let x = lx; x <= rx; x++) {
        row[x] = color;
      }
    }
  }

  line(x0: number, y0: number, x1: number, y1: number, color: string, thick = false): void {
    const dist = Math.hypot(x1 - x0, y1 - y0);
    const steps = Math.max(1, Math.ceil(dist * 2));
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      const px = x0 + (x1 - x0) * t;
      const py = y0 + (y1 - y0) * t;
      this.set(px, py, color);
      if (thick) {
        this.set(px + 0.55, py, color);
        this.set(px, py + 0.55, color);
      }
    }
  }

  toFrame(): Frame {
    const frame: Frame = [];
    for (let cy = 0; cy < SETUP_FRAME_HEIGHT; cy++) {
      const topRow = this.px[cy * 2] ?? [];
      const botRow = this.px[cy * 2 + 1] ?? [];
      const tokens: Line = [];

      let curText = "";
      let curColor: string | undefined = undefined;
      let curBg: string | undefined = undefined;

      const flush = () => {
        if (!curText) return;
        const tok: Token = { text: curText };
        if (curColor !== undefined) tok.color = curColor;
        if (curBg !== undefined) tok.bg = curBg;
        tokens.push(tok);
        curText = "";
      };

      for (let cx = 0; cx < SETUP_FRAME_WIDTH; cx++) {
        const top = topRow[cx] ?? null;
        const bot = botRow[cx] ?? null;

        let ch: string;
        let color: string | undefined;
        let bg: string | undefined;

        if (top === null && bot === null) {
          ch = " ";
          color = undefined;
          bg = undefined;
        } else if (top !== null && bot === null) {
          ch = "▀";
          color = top;
          bg = undefined;
        } else if (top === null && bot !== null) {
          ch = "▄";
          color = bot;
          bg = undefined;
        } else if (top !== null && bot !== null && top === bot) {
          ch = "█";
          color = top;
          bg = top;
        } else {
          ch = "▀";
          color = top ?? undefined;
          bg = bot ?? undefined;
        }

        if (curText && (color !== curColor || bg !== curBg)) {
          flush();
        }
        if (!curText) {
          curColor = color;
          curBg = bg;
        }
        curText += ch;
      }

      flush();
      frame.push(tokens);
    }
    return frame;
  }
}

// ---------------------------------------------------------------------------
// Shared Character Primitives (Matches CoderLifeStory.ts Proportions 1:1)
// ---------------------------------------------------------------------------

interface BaseVisual {
  headDx: number;
  headDy: number;
  eyeMode: EyeMode;
  mouthMode: MouthMode;
  screenGlow: ScreenGlow;
  hpLed: string;
  bounceL: number;
  bounceR: number;
  steamStep: number;
  showLaptopProgress: number | null; // 0..100 when installing
  mugOnDesk: boolean;
}

function drawChairAndTorso(pb: PixelBuffer, v: BaseVisual): void {
  // Chair side wing bolsters
  pb.rect(7, 11, 8, 19, PAL.chairDark);
  pb.set(8, 10, PAL.chairFrame);
  pb.rect(7, 12, 7, 18, PAL.chairFrame);
  pb.set(7, 11, PAL.chairHi);

  pb.rect(25, 11, 26, 19, PAL.chairDark);
  pb.set(25, 10, PAL.chairFrame);
  pb.rect(26, 12, 26, 18, PAL.chairFrame);
  pb.set(26, 11, PAL.chairHi);

  // Teal hoodie torso
  pb.rect(11, 11, 22, 15, PAL.hoodie);
  pb.rect(12, 11, 13, 11, PAL.hoodieDark);
  pb.rect(20, 11, 21, 11, PAL.hoodieDark);

  // Left & right shoulders
  pb.rect(9, 12 + v.bounceL, 11, 19, PAL.hoodie);
  pb.rect(8, 13 + v.bounceL, 8, 19, PAL.hoodieDark);
  pb.set(9, 12 + v.bounceL, PAL.hoodieHi);

  pb.rect(22, 12 + v.bounceR, 24, 19, PAL.hoodie);
  pb.rect(25, 13 + v.bounceR, 25, 19, PAL.hoodieDark);
  pb.set(24, 12 + v.bounceR, PAL.hoodieHi);

  // Screen bounce glow on upper chest
  const chestGlow =
    v.screenGlow === "green"
      ? PAL.hoodieGreen
      : v.screenGlow === "bright" || v.screenGlow === "gold"
        ? PAL.hoodieLit
        : PAL.hoodieHi;
  pb.rect(13, 12, 20, 12, chestGlow);

  // Neck
  pb.rect(15 + v.headDx, 10 + v.headDy, 18 + v.headDx, 11, PAL.skinShade);
}

function drawHead(pb: PixelBuffer, v: BaseVisual): void {
  const ox = v.headDx;
  const oy = v.headDy;

  let chinCol: string = PAL.skinLit;
  if (v.screenGlow === "green") chinCol = PAL.skinGreen;
  else if (v.screenGlow === "bright" || v.screenGlow === "cyan") chinCol = PAL.skinCyan;

  // Headphone band arch
  pb.rect(14 + ox, 1 + oy, 19 + ox, 1 + oy, PAL.hpBand);
  pb.rect(15 + ox, 1 + oy, 18 + ox, 1 + oy, PAL.hpBandHi);
  pb.rect(12 + ox, 2 + oy, 13 + ox, 2 + oy, PAL.hpBand);
  pb.rect(20 + ox, 2 + oy, 21 + ox, 2 + oy, PAL.hpBand);
  pb.rect(11 + ox, 3 + oy, 11 + ox, 4 + oy, PAL.hpBand);
  pb.rect(22 + ox, 3 + oy, 22 + ox, 4 + oy, PAL.hpBand);

  // Textured dark hair
  pb.rect(14 + ox, 2 + oy, 19 + ox, 2 + oy, PAL.hair);
  pb.rect(12 + ox, 3 + oy, 21 + ox, 4 + oy, PAL.hair);
  pb.rect(15 + ox, 2 + oy, 17 + ox, 2 + oy, PAL.hairHi);
  pb.rect(14 + ox, 3 + oy, 16 + ox, 3 + oy, PAL.hairHi);

  // Face base
  pb.rect(13 + ox, 5 + oy, 20 + ox, 8 + oy, PAL.skin);
  pb.rect(14 + ox, 9 + oy, 19 + ox, 9 + oy, PAL.skin);
  pb.rect(15 + ox, 10 + oy, 18 + ox, 10 + oy, chinCol);

  // Temples & hair bangs
  pb.rect(12 + ox, 5 + oy, 12 + ox, 6 + oy, PAL.hair);
  pb.rect(21 + ox, 5 + oy, 21 + ox, 6 + oy, PAL.hair);
  pb.set(12 + ox, 7 + oy, PAL.skinShade);
  pb.set(21 + ox, 7 + oy, PAL.skinShade);
  pb.set(13 + ox, 5 + oy, PAL.hair);
  pb.set(16 + ox, 5 + oy, PAL.hair);
  pb.set(20 + ox, 5 + oy, PAL.hair);

  // Warm cheeks
  pb.set(13 + ox, 8 + oy, PAL.cheek);
  pb.set(20 + ox, 8 + oy, PAL.cheek);

  // Over-ear headphone cups + glowing LED strips
  pb.rect(10 + ox, 5 + oy, 11 + ox, 8 + oy, PAL.hpCup);
  pb.rect(22 + ox, 5 + oy, 23 + ox, 8 + oy, PAL.hpCup);
  pb.set(11 + ox, 5 + oy, PAL.hpCupDark);
  pb.set(22 + ox, 5 + oy, PAL.hpCupDark);
  pb.set(11 + ox, 8 + oy, PAL.hpCupDark);
  pb.set(22 + ox, 8 + oy, PAL.hpCupDark);
  pb.rect(10 + ox, 6 + oy, 10 + ox, 7 + oy, v.hpLed);
  pb.rect(23 + ox, 6 + oy, 23 + ox, 7 + oy, v.hpLed);

  // 2x2 expressive eyes
  const ey = 6 + oy;
  const drawEye = (ex: number, isRightEye: boolean) => {
    const mode = v.eyeMode;
    if (mode === "closed" || mode === "happy" || (mode === "wink" && isRightEye)) {
      pb.rect(ex, ey + 1, ex + 1, ey + 1, PAL.eyelid);
    } else if (mode === "wide") {
      pb.rect(ex, ey, ex + 1, ey + 1, PAL.eyeWhite);
      pb.set(ex + 1, ey + 1, PAL.eyeDark);
    } else if (mode === "left") {
      pb.set(ex, ey, PAL.eyeDark);
      pb.set(ex + 1, ey, PAL.eyeWhite);
      pb.set(ex, ey + 1, PAL.eyeDark);
      pb.set(ex + 1, ey + 1, PAL.eyeWhite);
    } else if (mode === "right") {
      pb.set(ex, ey, PAL.eyeWhite);
      pb.set(ex + 1, ey, PAL.eyeDark);
      pb.set(ex, ey + 1, PAL.eyeWhite);
      pb.set(ex + 1, ey + 1, PAL.eyeDark);
    } else if (mode === "up_right") {
      pb.set(ex, ey, PAL.eyeWhite);
      pb.set(ex + 1, ey, PAL.eyeDark);
      pb.set(ex, ey + 1, PAL.eyeWhite);
      pb.set(ex + 1, ey + 1, PAL.eyeWhite);
    } else if (mode === "down_right") {
      pb.set(ex, ey, PAL.eyeWhite);
      pb.set(ex + 1, ey, PAL.eyeWhite);
      pb.set(ex, ey + 1, PAL.eyeWhite);
      pb.set(ex + 1, ey + 1, PAL.eyeDark);
    } else {
      const glint = v.screenGlow === "bright" || v.screenGlow === "green" ? PAL.eyeGlint : PAL.eyeWhite;
      pb.set(ex, ey, glint);
      pb.set(ex + 1, ey, PAL.eyeDark);
      pb.set(ex, ey + 1, PAL.eyeDark);
      pb.set(ex + 1, ey + 1, PAL.eyeDark);
    }
  };
  drawEye(14 + ox, false);
  drawEye(18 + ox, true);

  // Mouth
  const my = 9 + oy;
  const mx = 16 + ox;
  if (v.mouthMode === "grin") {
    pb.rect(mx - 1, my, mx + 2, my, PAL.eyeWhite);
    pb.set(mx - 1, my - 1, PAL.cheek);
    pb.set(mx + 2, my - 1, PAL.cheek);
  } else if (v.mouthMode === "smile") {
    pb.rect(mx, my, mx + 1, my, PAL.mouthSmile);
    pb.set(mx - 1, my - 1, PAL.cheek);
    pb.set(mx + 2, my - 1, PAL.cheek);
  } else if (v.mouthMode === "oh") {
    pb.set(mx, my, PAL.mouthDark);
    pb.set(mx + 1, my, PAL.mouthSmile);
  } else if (v.mouthMode === "sip") {
    pb.rect(mx, my, mx + 1, my, PAL.mouthSmile);
  } else {
    pb.rect(mx, my, mx + 1, my, PAL.mouth);
  }
}

function drawDeskAndProps(pb: PixelBuffer, v: BaseVisual): void {
  // Walnut desk surface & apron
  pb.rect(2, 20, 33, 20, PAL.deskWood);
  const bounce =
    v.screenGlow === "green"
      ? PAL.deskGreen
      : v.screenGlow === "bright" || v.screenGlow === "cyan"
        ? PAL.deskCool
        : PAL.deskWood;
  pb.rect(10, 20, 23, 20, bounce);
  pb.rect(26, 20, 32, 20, PAL.deskWarm);
  pb.rect(3, 21, 32, 21, PAL.deskEdge);

  // Potted succulent on left desk edge
  pb.rect(4, 18, 6, 19, PAL.pot);
  pb.set(6, 19, PAL.potShade);
  pb.set(4, 17, PAL.plant);
  pb.set(5, 17, PAL.plantDark);
  pb.set(6, 17, PAL.plant);
  pb.set(5, 16, PAL.plantHi);

  // Steaming tea mug on right desk edge (when not held)
  if (v.mugOnDesk) {
    drawMug(pb, 27, 17, false, v.steamStep);
  }
}

function drawMug(pb: PixelBuffer, mx: number, my: number, tilted: boolean, steamStep: number): void {
  pb.rect(mx, my, mx + 2, my + 2, PAL.mugBody);
  pb.rect(mx, my, mx + 2, my, PAL.mugRim);
  pb.rect(mx + 2, my + 1, mx + 2, my + 2, PAL.mugShade);
  pb.set(mx + 3, my + 1, PAL.mugRim);
  if (tilted) {
    pb.set(mx - 1, my, PAL.mugRim);
    pb.set(mx + 2, my + 2, null);
  }
  const sx1 = steamStep % 2 === 0 ? mx : mx + 1;
  const sx2 = steamStep % 2 === 0 ? mx + 2 : mx + 1;
  pb.set(sx1, my - 1, PAL.steamBright);
  pb.set(sx2, my - 2, steamStep < 2 ? PAL.steamDim : PAL.steamBright);
}

function drawLaptop(pb: PixelBuffer, v: BaseVisual): void {
  let rimCol: string = PAL.laptopGlowCyan;
  let logoCol: string = PAL.logoCyan;
  if (v.screenGlow === "bright") {
    rimCol = PAL.laptopGlowBright;
    logoCol = PAL.logoBright;
  } else if (v.screenGlow === "green") {
    rimCol = PAL.laptopGlowGreen;
    logoCol = PAL.logoGreen;
  } else if (v.screenGlow === "gold") {
    rimCol = PAL.laptopGlowGold;
    logoCol = PAL.logoGold;
  } else if (v.screenGlow === "red") {
    rimCol = PAL.laptopGlowRed;
    logoCol = PAL.errRed;
  }

  pb.rect(11, 13, 22, 13, PAL.laptopRim);
  pb.rect(13, 13, 20, 13, rimCol);
  pb.rect(10, 14, 23, 18, PAL.laptopBody);
  pb.rect(10, 14, 10, 18, PAL.laptopBevel);
  pb.rect(11, 14, 22, 14, PAL.laptopBevel);
  pb.rect(23, 14, 23, 18, PAL.laptopShadow);

  if (v.showLaptopProgress !== null) {
    // Live mini progress bar right across the aluminum lid during install!
    const pct = Math.max(0, Math.min(100, v.showLaptopProgress));
    const filled = Math.round((pct / 100) * 10);
    pb.rect(12, 16, 21, 16, PAL.laptopShadow);
    if (filled > 0) {
      pb.rect(12, 16, 11 + filled, 16, pct >= 95 ? PAL.logoGreen : PAL.laptopGlowBright);
    }
    // Tiny glowing J dot above the bar
    pb.rect(16, 15, 17, 15, logoCol);
  } else {
    // Signature glowing Julius "J" emblem
    pb.rect(16, 15, 18, 15, logoCol);
    pb.set(18, 16, logoCol);
    pb.set(15, 17, logoCol);
    pb.set(18, 17, logoCol);
    pb.rect(16, 18, 17, 18, logoCol);
  }

  pb.rect(9, 19, 24, 19, PAL.laptopBase);
  pb.rect(15, 19, 18, 19, PAL.laptopRim);
}

function drawArm(pb: PixelBuffer, shoulder: Pt, elbow: Pt, hand: Pt, fist = false): void {
  pb.line(shoulder[0], shoulder[1], elbow[0], elbow[1], PAL.hoodie, true);
  pb.line(elbow[0], elbow[1], hand[0], hand[1], PAL.hoodie, true);
  pb.set(shoulder[0], shoulder[1], PAL.hoodieHi);
  if (fist) {
    pb.rect(hand[0] - 1, hand[1] - 1, hand[0] + 1, hand[1], PAL.skin);
    pb.set(hand[0] + 1, hand[1], PAL.skinShade);
  } else {
    pb.rect(hand[0] - 1, hand[1], hand[0], hand[1] + 1, PAL.skin);
    pb.set(hand[0], hand[1] + 1, PAL.skinShade);
  }
}

// ---------------------------------------------------------------------------
// 5 Distinct Interactive Onboarding Scene Renderers
// ---------------------------------------------------------------------------

function renderWelcomeScene(pb: PixelBuffer, tick: number): void {
  const f = tick % FRAMES_PER_STAGE;
  const waveShift = f % 4 === 0 ? -1 : f % 4 === 2 ? 1 : 0;
  const isWink = f === 10 || f === 11;
  const isBlink = f === 20;

  const vis: BaseVisual = {
    headDx: 0,
    headDy: f % 8 === 4 ? 1 : 0,
    eyeMode: isBlink ? "closed" : isWink ? "wink" : "center",
    mouthMode: f < 16 ? "grin" : "smile",
    screenGlow: f % 6 < 3 ? "gold" : "bright",
    hpLed: f % 4 < 2 ? PAL.hpLedGold : PAL.hpLedBright,
    bounceL: 0,
    bounceR: 0,
    steamStep: Math.floor((f / 3) % 4),
    showLaptopProgress: null,
    mugOnDesk: true,
  };

  drawChairAndTorso(pb, vis);
  drawHead(pb, vis);
  drawDeskAndProps(pb, vis);
  drawLaptop(pb, vis);

  // Enthusiastic friendly right-hand wave!
  const handX = 28 + waveShift;
  const handY = 7;
  drawArm(pb, [24, 13], [27, 12], [handX, handY], false);
  // Open waving palm & fingers
  pb.rect(handX - 1, handY - 1, handX + 1, handY, PAL.skin);
  pb.set(handX - 1, handY - 2, PAL.skinLit);
  pb.set(handX + 1, handY - 2, PAL.skinLit);

  // Subtle gold welcome sparkles around the waving hand
  if (f % 4 < 2) {
    pb.set(31, 4, PAL.confettiGold);
    pb.set(5, 6, PAL.hpLedBright);
  } else {
    pb.set(32, 5, PAL.keyShine);
    pb.set(6, 5, PAL.confettiGold);
  }
}

function renderProviderScene(
  pb: PixelBuffer,
  tick: number,
  options: SetupRenderOptions,
): void {
  const f = tick % FRAMES_PER_STAGE;
  const status: KeyCheckStatus = options.keyStatus ?? "idle";
  const idx = options.selectedIndex ?? 0;

  // Eye gaze follows which provider row the user has highlighted
  let gaze: EyeMode = idx <= 2 ? "up_right" : idx >= 5 ? "down_right" : "right";
  if (f === 14) gaze = "closed";
  if (status === "valid") gaze = "happy";

  const glow: ScreenGlow =
    status === "valid"
      ? "green"
      : status === "invalid"
        ? "red"
        : status === "verifying"
          ? f % 2 === 0
            ? "bright"
            : "cyan"
          : "gold";

  const vis: BaseVisual = {
    headDx: status === "verifying" ? 0 : 1,
    headDy: status === "valid" && f % 6 < 3 ? -1 : 0,
    eyeMode: gaze,
    mouthMode:
      status === "valid"
        ? "grin"
        : status === "invalid"
          ? "oh"
          : "smile",
    screenGlow: glow,
    hpLed:
      status === "valid"
        ? PAL.hpLedGreen
        : status === "invalid"
          ? PAL.hpLedRed
          : f % 2 === 0
            ? PAL.hpLedBright
            : PAL.hpLedCyan,
    bounceL: 0,
    bounceR: 0,
    steamStep: Math.floor((f / 3) % 4),
    showLaptopProgress: null,
    mugOnDesk: true,
  };

  drawChairAndTorso(pb, vis);
  drawHead(pb, vis);
  drawDeskAndProps(pb, vis);
  drawLaptop(pb, vis);

  // Right arm holding up a gleaming Golden API Key toward the provider wizard!
  const keyBob = f % 6 < 3 ? 0 : -1;
  const kx = 28;
  const ky = 10 + keyBob;
  drawArm(pb, [24, 13], [26, 14], [kx - 1, ky + 1], true);

  // Golden API key bow (ring) + teeth
  pb.rect(kx, ky - 1, kx + 2, ky + 1, PAL.keyGold);
  pb.set(kx + 1, ky, null); // hollow ring center
  pb.set(kx, ky - 1, f % 4 === 0 ? PAL.keyShine : PAL.keyGold);
  pb.rect(kx + 3, ky, kx + 5, ky, PAL.keyGold);
  pb.set(kx + 4, ky + 1, PAL.keyShade);
  pb.set(kx + 5, ky + 1, PAL.keyGold);

  // Live verification badge above the key
  if (status === "verifying") {
    const orbit = f % 4;
    const pts: Pt[] = [
      [30, 4],
      [32, 5],
      [30, 6],
      [28, 5],
    ];
    const targetPt = pts[orbit] ?? [30, 4];
    pb.set(targetPt[0], targetPt[1], PAL.hpLedBright);
    const oppPt = pts[(orbit + 2) % 4] ?? [30, 6];
    pb.set(oppPt[0], oppPt[1], PAL.hpLedCyan);
  } else if (status === "valid") {
    // Crisp emerald verified checkmark
    pb.set(28, 5, PAL.checkGreen);
    pb.set(29, 6, PAL.checkGreen);
    pb.set(30, 5, PAL.checkBright);
    pb.set(31, 4, PAL.checkBright);
  } else if (status === "invalid") {
    // Amber/red retry badge
    pb.set(30, 3, PAL.errRed);
    pb.set(30, 4, PAL.errRed);
    pb.set(30, 6, PAL.warnAmber);
  }
}

function renderInstallingScene(
  pb: PixelBuffer,
  tick: number,
  options: SetupRenderOptions,
): void {
  const f = tick % FRAMES_PER_STAGE;
  const progress =
    options.progress !== undefined
      ? Math.max(0, Math.min(100, options.progress))
      : Math.round(((f + 1) / FRAMES_PER_STAGE) * 100);

  // Cozy sip of tea briefly during long downloads (frames 16..20), actively typing otherwise
  const isSipping = f >= 16 && f <= 20;
  const isBlink = f === 8;

  const vis: BaseVisual = {
    headDx: 0,
    headDy: isSipping ? 0 : f % 6 === 3 ? 1 : 0,
    eyeMode: isSipping
      ? "happy"
      : isBlink
        ? "closed"
        : f % 10 < 4
          ? "left"
          : f % 10 < 7
            ? "center"
            : "right",
    mouthMode: isSipping ? "sip" : "neutral",
    screenGlow: f % 2 === 0 ? "bright" : "cyan",
    hpLed: f % 3 === 0 ? PAL.hpLedBright : PAL.hpLedCyan,
    bounceL: !isSipping && f % 2 === 0 ? -1 : 0,
    bounceR: !isSipping && f % 2 === 1 ? -1 : 0,
    steamStep: Math.floor((f / 2) % 4),
    showLaptopProgress: progress,
    mugOnDesk: !isSipping,
  };

  drawChairAndTorso(pb, vis);
  drawHead(pb, vis);
  drawDeskAndProps(pb, vis);
  drawLaptop(pb, vis);

  if (isSipping) {
    drawArm(pb, [24, 13], [25, 14], [20, 10], false);
    drawMug(pb, 17, 9, true, vis.steamStep);
  }

  // Smooth streaming download data packets falling cleanly along left & right margins
  const dropA = (f % 8) + 2;
  const dropB = ((f + 4) % 8) + 2;
  const dropC = ((f + 2) % 8) + 2;

  pb.set(4, dropA, PAL.packetBright);
  pb.set(4, Math.max(1, dropA - 1), PAL.packetCyan);
  pb.set(6, dropB, PAL.packetGold);
  pb.set(6, Math.max(1, dropB - 1), PAL.packetCyan);

  pb.set(30, dropC, PAL.packetBright);
  pb.set(30, Math.max(1, dropC - 1), PAL.packetCyan);
  pb.set(32, dropA, PAL.packetGold);
}

function renderVerifyingScene(pb: PixelBuffer, tick: number): void {
  const f = tick % FRAMES_PER_STAGE;
  const sweep = f % 12 < 6 ? Math.floor((f % 6) / 2) : 2 - Math.floor(((f % 6)) / 2);

  const vis: BaseVisual = {
    headDx: sweep === 2 ? 1 : 0,
    headDy: 0,
    eyeMode: f === 15 ? "closed" : sweep === 0 ? "center" : "right",
    mouthMode: f >= 16 ? "smile" : "neutral",
    screenGlow: f >= 14 ? "green" : "bright",
    hpLed: f >= 14 ? PAL.hpLedGreen : PAL.hpLedBright,
    bounceL: 0,
    bounceR: 0,
    steamStep: Math.floor((f / 3) % 4),
    showLaptopProgress: null,
    mugOnDesk: true,
  };

  drawChairAndTorso(pb, vis);
  drawHead(pb, vis);
  drawDeskAndProps(pb, vis);
  drawLaptop(pb, vis);

  // Right arm holding a gleaming diagnostic Magnifying Glass sweeping across the right flank
  const lx = 27 + sweep;
  const ly = 7 + (sweep === 1 ? -1 : 0);
  drawArm(pb, [24, 13], [26, 13], [lx - 1, ly + 3], true);

  // Magnifying glass handle + crisp circular cyan lens
  pb.line(lx - 1, ly + 3, lx, ly + 2, PAL.lensHandle, false);
  pb.rect(lx, ly - 1, lx + 3, ly + 2, PAL.lensRim);
  pb.rect(lx + 1, ly, lx + 2, ly + 1, PAL.lensCore);
  pb.set(lx + 1, ly, PAL.lensGlass); // bright glass specular glint

  // Progressive emerald checkmarks popping in on the left as system checks pass
  if (f >= 6) {
    pb.set(3, 6, PAL.checkGreen);
    pb.set(4, 7, PAL.checkGreen);
    pb.set(5, 6, PAL.checkBright);
    pb.set(6, 5, PAL.checkBright);
  }
  if (f >= 14) {
    pb.set(3, 10, PAL.checkGreen);
    pb.set(4, 11, PAL.checkGreen);
    pb.set(5, 10, PAL.checkBright);
    pb.set(6, 9, PAL.checkBright);
  }
}

function renderReadyScene(pb: PixelBuffer, tick: number): void {
  const f = tick % FRAMES_PER_STAGE;
  const pump = f % 4 < 2 ? -1 : 0;

  const vis: BaseVisual = {
    headDx: 0,
    headDy: pump === -1 ? -1 : 0,
    eyeMode: f % 8 < 5 ? "happy" : "wide",
    mouthMode: "grin",
    screenGlow: "green",
    hpLed: f % 2 === 0 ? PAL.hpLedGreen : PAL.hpLedGold,
    bounceL: 0,
    bounceR: 0,
    steamStep: Math.floor((f / 3) % 4),
    showLaptopProgress: null,
    mugOnDesk: true,
  };

  drawChairAndTorso(pb, vis);
  drawHead(pb, vis);
  drawDeskAndProps(pb, vis);
  drawLaptop(pb, vis);

  // Both arms raised high in a joyful double fist-pump celebration!
  drawArm(pb, [10, 13], [7, 11], [6, 6 + pump], true);
  drawArm(pb, [24, 13], [27, 11], [29, 6 + pump], true);

  // Floating celebration confetti & emerald/gold sparkles
  const shift = f % 4;
  pb.set(4, 3 + shift, PAL.confettiGold);
  pb.set(9, 2 + ((shift + 2) % 3), PAL.confettiGreen);
  pb.set(26, 2 + ((shift + 1) % 3), PAL.confettiCyan);
  pb.set(32, 3 + shift, PAL.confettiGold);
  pb.set(31, 9 - (shift % 2), PAL.confettiPurple);
  pb.set(3, 11 - (shift % 2), PAL.confettiGreen);
}

// ---------------------------------------------------------------------------
// Public Frame Generators (Drop-In Compatible with React Ink & CityscapeHeader)
// ---------------------------------------------------------------------------

/** Render a single live frame for any of the 5 setup stages with real-time state reactivity. */
export function renderSetupFrame(
  stage: SetupStage,
  tick: number,
  options: SetupRenderOptions = {},
): Frame {
  const pb = new PixelBuffer();
  switch (stage) {
    case "welcome":
      renderWelcomeScene(pb, tick);
      break;
    case "provider":
      renderProviderScene(pb, tick, options);
      break;
    case "installing":
      renderInstallingScene(pb, tick, options);
      break;
    case "verifying":
      renderVerifyingScene(pb, tick);
      break;
    case "ready":
      renderReadyScene(pb, tick);
      break;
  }
  return pb.toFrame();
}

/** Generate a seamless looping Frame[] array for a specific setup stage. */
export function generateStageFrames(
  stage: SetupStage,
  options: SetupRenderOptions = {},
  count = FRAMES_PER_STAGE,
): Frame[] {
  const frames: Frame[] = [];
  for (let i = 0; i < count; i++) {
    frames.push(renderSetupFrame(stage, i, options));
  }
  return frames;
}

/** Prebuilt seamless loops for all 5 onboarding scenes (ready for immediate React Ink usage). */
export const SETUP_FRAMES: Record<SetupStage, Frame[]> = {
  welcome: generateStageFrames("welcome"),
  provider: generateStageFrames("provider"),
  installing: generateStageFrames("installing"),
  verifying: generateStageFrames("verifying"),
  ready: generateStageFrames("ready"),
};

// ---------------------------------------------------------------------------
// TrueColor ANSI Exporter (For install.sh / Standalone Cross-Platform Setup)
// ---------------------------------------------------------------------------

function hexToAnsiFg(hex: string): string {
  const h = hex.replace("#", "");
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  return `\x1b[38;2;${r};${g};${b}m`;
}

function hexToAnsiBg(hex: string): string {
  const h = hex.replace("#", "");
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  return `\x1b[48;2;${r};${g};${b}m`;
}

const ANSI_RESET = "\x1b[0m";
const ANSI_BOLD = "\x1b[1m";
export const ANSI_HIDE_CURSOR = "\x1b[?25l";
export const ANSI_SHOW_CURSOR = "\x1b[?25h";

/** Convert a half-block Frame into zero-bleed 24-bit TrueColor ANSI strings. */
export function frameToAnsiLines(frame: Frame): string[] {
  return frame.map((line) =>
    line
      .map((tok) => {
        if (!tok.color && !tok.bg && !tok.bold) return tok.text;
        let esc = "";
        if (tok.bold) esc += ANSI_BOLD;
        if (tok.color) esc += hexToAnsiFg(tok.color);
        if (tok.bg) esc += hexToAnsiBg(tok.bg);
        return `${esc}${tok.text}${ANSI_RESET}`;
      })
      .join(""),
  );
}

/** Build a smooth gradient block progress bar string. */
export function buildProgressBarAnsi(progress: number, width = 26): string {
  const pct = Math.max(0, Math.min(100, Math.round(progress)));
  const safeWidth = Math.max(4, width);
  const filled = Math.round((pct / 100) * safeWidth);
  const empty = Math.max(0, safeWidth - filled);
  const fillCol = pct >= 100 ? SETUP_BRAND.green : SETUP_BRAND.cyan;
  return (
    `${hexToAnsiFg(fillCol)}${"█".repeat(filled)}${ANSI_RESET}` +
    `${hexToAnsiFg(SETUP_BRAND.slate)}${"░".repeat(empty)}${ANSI_RESET} ` +
    `${ANSI_BOLD}${hexToAnsiFg(SETUP_BRAND.gold)}${String(pct).padStart(3, " ")}%${ANSI_RESET}`
  );
}

/**
 * Renders the complete side-by-side AI Setup Console (Pixel Coder on left +
 * Julius Gold Wordmark, AI Guidance Dialogue Box, Braille Spinner & Progress Bar on right)
 * with automatic responsive compact mode for narrow terminals (< 70 columns).
 */
export function renderGuidedSetupAnsi(
  stage: SetupStage,
  tick: number,
  options: SetupRenderOptions = {},
): string {
  const cols = options.columns ?? (process.stdout?.columns || 88);
  const meta = SETUP_STAGES[stage] ?? SETUP_STAGES.welcome;
  const spinner = BRAILLE_SPINNER[tick % BRAILLE_SPINNER.length] ?? "⠋";
  const dialogue = meta.dialogues[Math.floor(tick / 10) % meta.dialogues.length] ?? meta.dialogues[0] ?? "";
  const stepLabel = options.stepLabel ?? `Step ${meta.stepNumber}/5 · ${meta.title}`;
  const elapsed = options.elapsedSec !== undefined ? ` · ${options.elapsedSec}s` : "";

  const osLabel =
    typeof process !== "undefined" && process.platform === "darwin"
      ? "macOS"
      : typeof process !== "undefined" && process.platform === "win32"
        ? "Windows"
        : "Linux";

  const gold = hexToAnsiFg(SETUP_BRAND.gold);
  const green = hexToAnsiFg(SETUP_BRAND.green);
  const cyan = hexToAnsiFg(SETUP_BRAND.cyan);
  const slate = hexToAnsiFg(SETUP_BRAND.slate);
  const text = hexToAnsiFg(SETUP_BRAND.text);

  // Compact layout for narrow terminals (< 70 columns) — uses signature 2-line block wordmark
  if (cols < 70) {
    const lines = [
      `  ${ANSI_BOLD}${green}${JULIUS_BLOCK_WORDMARK[0]}${ANSI_RESET}`,
      `  ${ANSI_BOLD}${green}${JULIUS_BLOCK_WORDMARK[1]}${ANSI_RESET}`,
      `  ${cyan}${spinner}${ANSI_RESET} ${text}${stepLabel}${elapsed}${ANSI_RESET}`,
      `  ${slate}▸ ${dialogue}${ANSI_RESET}`,
    ];
    if (options.progress !== undefined) {
      lines.push(`  ${buildProgressBarAnsi(options.progress, 22)}`);
    }
    return lines.join("\n");
  }

  // Full Wide Layout (>= 70 cols): 36x11 Pixel Coder on left + Branded AI Guide Panel on right
  const avatarLines = frameToAnsiLines(renderSetupFrame(stage, tick, options));
  const boxInner = Math.min(48, Math.max(34, cols - SETUP_FRAME_WIDTH - 8));
  const padText = (s: string, w: number) =>
    s.length > w ? s.slice(0, Math.max(1, w - 1)) + "…" : s.padEnd(w, " ");

  const barWidth = Math.min(22, Math.max(10, boxInner - 12));
  const progressAnsi =
    options.progress !== undefined
      ? buildProgressBarAnsi(options.progress, barWidth)
      : `${green}●${ANSI_RESET} ${slate}Interactive ${osLabel} Setup Guide${ANSI_RESET}`;

  const progressVisLen =
    options.progress !== undefined
      ? barWidth + 5
      : 14 + osLabel.length + 12;

  const progressPadding = " ".repeat(Math.max(0, boxInner - 3 - progressVisLen));

  const rightPanel: string[] = [
    "",
    `${ANSI_BOLD}${green}  ▄ █  █ █   █ █ █ ▄▄▄${ANSI_RESET}   ${gold}Setup Wizard${ANSI_RESET}`,
    `${ANSI_BOLD}${green}▄▄█ █▄▄█ █▄▄ █ █▄█ ▄▄█${ANSI_RESET}   ${slate}Step ${meta.stepNumber} of 5${ANSI_RESET}`,
    "",
    `${gold}╭── Julius AI Setup Assistant ${"─".repeat(Math.max(1, boxInner - 28))}╮${ANSI_RESET}`,
    `${gold}│${ANSI_RESET} ${cyan}${spinner}${ANSI_RESET} ${ANSI_BOLD}${text}${padText(stepLabel + elapsed, boxInner - 3)}${ANSI_RESET} ${gold}│${ANSI_RESET}`,
    `${gold}│${ANSI_RESET} ${slate}▸${ANSI_RESET} ${text}${padText(dialogue, boxInner - 3)}${ANSI_RESET} ${gold}│${ANSI_RESET}`,
    `${gold}│${ANSI_RESET}   ${progressAnsi}${progressPadding} ${gold}│${ANSI_RESET}`,
    `${gold}╰${"─".repeat(boxInner + 1)}╯${ANSI_RESET}`,
    "",
    `${slate}  ${osLabel} · Transparent TrueColor · Press Ctrl+C to exit${ANSI_RESET}`,
  ];

  const merged: string[] = [];
  for (let i = 0; i < SETUP_FRAME_HEIGHT; i++) {
    const left = avatarLines[i] ?? " ".repeat(SETUP_FRAME_WIDTH);
    const right = rightPanel[i] ?? "";
    merged.push(`  ${left}  ${right}`);
  }
  return merged.join("\n");
}

// ---------------------------------------------------------------------------
// Standalone CLI Runner (For testing & direct shell script execution)
// ---------------------------------------------------------------------------

if (typeof process !== "undefined" && process.argv && process.argv[1]) {
  const isDirectRun =
    process.argv[1].endsWith("SetupCoderStory.ts") ||
    process.argv[1].endsWith("SetupCoderStory.js");
  if (isDirectRun) {
    const args = process.argv.slice(2);
    let stage: SetupStage = "welcome";
    let progress: number | undefined;
    let selectedIndex: number | undefined;
    let tick = 0;

    for (const arg of args) {
      if (arg.startsWith("--stage=")) stage = arg.slice(8) as SetupStage;
      if (arg.startsWith("--progress=")) progress = Number(arg.slice(11));
      if (arg.startsWith("--selected=")) selectedIndex = Number(arg.slice(11));
      if (arg.startsWith("--tick=")) tick = Number(arg.slice(7));
    }

    // Output rendered frame
    process.stdout.write(renderGuidedSetupAnsi(stage, tick, { progress, selectedIndex }) + "\n");
  }
}
