export type Token = {
    text: string;
    color?: string;
    bg?: string;
    bold?: boolean;
};

export type Line = Token[];
export type Frame = Line[];

export const FRAME_WIDTH = 36;
export const FRAME_HEIGHT = 11;
export const FRAME_INTERVAL_MS = 235;
export const DEFAULT_STORY_FRAMES = 420;

// Half-block pixel canvas: 36x22 crisp solid pixels packed into 36x11 terminal cells
const PX_W = FRAME_WIDTH;
const PX_H = FRAME_HEIGHT * 2;

type Pt = [number, number];

export type EyeMode =
    | "center"
    | "left"
    | "right"
    | "far_left"
    | "up"
    | "up_right"
    | "up_left"
    | "down"
    | "down_right"
    | "down_left"
    | "closed"
    | "happy"
    | "sleepy"
    | "wide"
    | "squint";

export type MouthMode = "neutral" | "smile" | "grin" | "sip" | "blow" | "yawn" | "oh";
export type HeadTilt = "neutral" | "up" | "down" | "left" | "right";
export type ScreenTheme = "cyan" | "bright" | "green" | "gold" | "dim" | "alert" | "purple";

// Anatomical pixel-locked arm presets (zero detached sticks or jagged diagonals)
export type ArmPreset =
    | "rest"
    | "behind_head"
    | "stretch_mid"
    | "stretch_high"
    | "chin_rest"
    | "rub_eye_a"
    | "rub_eye_b"
    | "facepalm"
    | "hp_tap_a"
    | "hp_tap_b"
    | "wave_a"
    | "wave_b"
    | "fist_low"
    | "fist_high"
    | "salute"
    | "reach_mug"
    | "lift_mug"
    | "hold_mug_sip"
    | "hold_phone_low"
    | "hold_phone_read"
    | "hold_phone_scroll"
    | "hold_book_low"
    | "hold_book_read"
    | "poke_plant"
    | "mist_plant"
    | "pen_spin"
    | "stress_squeeze_a"
    | "stress_squeeze_b"
    | "snack_reach"
    | "snack_mouth"
    | "wrist_shake_a"
    | "wrist_shake_b"
    | "drum_up"
    | "drum_down"
    | "wipe_screen_a"
    | "wipe_screen_b";

export type ActName =
    // Core Coding & Engineering (28)
    | "CALM_TYPING"
    | "FAST_SPRINT"
    | "DEEP_FOCUS_CODING"
    | "REFACTORING_CLEANUP"
    | "WRITING_UNIT_TESTS"
    | "FIXING_MERGE_CONFLICT"
    | "DEBUGGING_BREAKPOINT"
    | "CODE_REVIEW_SCROLL"
    | "READING_DOCS"
    | "WRITING_REGEX"
    | "DATABASE_QUERY_TUNING"
    | "API_ENDPOINT_DESIGN"
    | "CSS_PIXEL_NUDGING"
    | "TYPE_ERROR_SQUINT"
    | "GIT_COMMIT_PUSH"
    | "DOCKER_BUILD_WAIT"
    | "CI_PIPELINE_WATCH"
    | "PRODUCTION_DEPLOY"
    | "HOTFIX_PANIC"
    | "STACKOVERFLOW_SCAN"
    | "PAIR_PROGRAMMING_NOD"
    | "SYSTEM_ARCHITECTURE_THINK"
    | "BENCHMARK_PROFILING"
    | "MEMORY_LEAK_HUNT"
    | "SHADER_MATH_PONDER"
    | "DEPENDENCY_UPGRADE_WAIT"
    | "LINTER_CLEANUP"
    | "TERMINAL_LOG_WATCH"
    // Meetings, Comms & Collaboration (16)
    | "SLACK_MESSAGE_CHECK"
    | "VIDEO_CALL_WAVE"
    | "VIDEO_CALL_NOD"
    | "VIDEO_CALL_MUTE_TALK"
    | "STANDUP_UPDATE"
    | "EMAIL_TRIAGE"
    | "PR_APPROVAL_SMILE"
    | "MENTOR_EXPLAIN_GESTURE"
    | "CALENDAR_CHECK"
    | "NOTIFICATION_GLANCE"
    | "DM_CHUCKLE"
    | "VOICE_NOTE_LISTEN"
    | "WHITEBOARD_AIR_DRAW"
    | "DEMO_PRESENTATION"
    | "CLIENT_FEEDBACK_SIGH"
    | "TEAM_HIGH_FIVE_WAVE"
    // Drinks, Snacks & Desk Props (22)
    | "TEA_BLOW_SIP"
    | "COFFEE_QUICK_SIP"
    | "MUG_REFILL_CHECK"
    | "WATER_HYDRATION_SIP"
    | "SNACK_MUNCH"
    | "CHIPS_CRUNCH"
    | "CHECK_PHONE"
    | "PHONE_SCROLL_LAUGH"
    | "PHONE_SELFIE_POSE"
    | "PHONE_CHARGE_PLUG"
    | "READ_NOTEBOOK"
    | "WRITE_NOTEBOOK_NOTES"
    | "SKETCH_DIAGRAM_BOOK"
    | "BOOK_PAGE_FLIP_FAST"
    | "ADMIRE_PLANT"
    | "WATER_PLANT_MIST"
    | "TALK_TO_PLANT"
    | "FIDGET_PEN_SPIN"
    | "STRESS_BALL_SQUEEZE"
    | "GLASSES_ADJUST"
    | "CLEAN_LAPTOP_SCREEN"
    | "DESK_TIDY_CHECK"
    // Posture, Breaks & Physicality (20)
    | "DEEP_RECLINE"
    | "OVERHEAD_STRETCH"
    | "NECK_ROLL_LEFT"
    | "NECK_ROLL_RIGHT"
    | "SHOULDER_SHRUG_RELAX"
    | "WRIST_SHAKE_OUT"
    | "FINGER_CRACK_READY"
    | "RUB_EYES"
    | "BLINK_EYE_REST"
    | "DEEP_BREATH_IN_OUT"
    | "YAWN_BIG"
    | "SLOUCH_LAP_CHILL"
    | "SLUMP_BEHIND_SCREEN"
    | "DUCK_UNDER_SCREEN"
    | "CABLE_TUG_UNDER_DESK"
    | "CHAIR_SWIVEL_WIGGLE"
    | "LEAN_IN_CLOSE"
    | "BACK_ARCH_STRETCH"
    | "MICRONAP_JOLT"
    | "DROWSE_HEAD_BOB"
    // Moods, Music & Micro-Moments (24)
    | "MUSIC_GROOVE"
    | "HEADPHONE_ADJUST"
    | "HEADPHONE_ONE_EAR_OFF"
    | "AIR_DRUM_SOLO"
    | "AIR_GUITAR_RIFF"
    | "HEAD_NOD_BEAT"
    | "LOOK_AROUND"
    | "LOOK_UP_THINK"
    | "LOOK_OUT_WINDOW"
    | "DAYDREAM_STARE"
    | "CHIN_REST_AHA"
    | "EUREKA_FINGER_SNAP"
    | "VICTORY_FIST_PUMP"
    | "DOUBLE_FIST_CELEBRATE"
    | "RELIEF_SIGH_SMILE"
    | "FACEPALM_BUG"
    | "HEAD_SHAKE_NOPE"
    | "CONFUSED_HEAD_TILT"
    | "SUSPICIOUS_SQUINT"
    | "EVIL_GENIUS_GRIN"
    | "WAITING_FOR_COMPILE"
    | "PROGRESS_BAR_STARE"
    | "LATE_NIGHT_ZONE_OUT"
    | "SHIP_IT_SALUTE";

// 256-color & TrueColor safe palette (prevents teal-hair shift on macOS Terminal
// and eliminates jarring white-chin / neon-yellow seam bleed)
const PAL = {
    // Ergonomic chair wings & headrest
    chairFrame: "#3D4C68",
    chairDark: "#242E42",
    chairHi: "#5A6D8F",
    chairMesh: "#2E3A52",

    // Over-ear headphones
    hpBand: "#4B5563",
    hpBandHi: "#6B7280",
    hpCup: "#2D3748",
    hpCupDark: "#1C2433",
    hpLedDim: "#38BDF8",
    hpLedBright: "#7DD3FC",
    hpLedPurple: "#C084FC",
    hpLedGreen: "#4ADE80",
    hpLedAmber: "#F59E0B",

    // Neutral dark espresso/charcoal hair (never shifts greenish in xterm-256)
    hair: "#1C1C22",
    hairHi: "#3A3B47",

    // Warm natural skin tones (subtle bounce tint, never glowing white chin)
    skin: "#F0B99B",
    skinShade: "#CE9274",
    skinLit: "#F5C8AE",
    skinCoolLit: "#E8C3B4",
    skinGreenLit: "#E2CBB5",
    skinPhoneLit: "#E6C7BE",
    skinAlertLit: "#F2BEB0",
    cheek: "#E6967E",
    eyeDark: "#12131A",
    eyeWhite: "#F8FAFC",
    eyeGlint: "#BAE6FD",
    eyelid: "#6E4738",
    mouth: "#B5785E",
    mouthDark: "#7D4838",
    mouthSmile: "#9A5D46",

    // Teal hoodie
    hoodie: "#24707D",
    hoodieDark: "#164A54",
    hoodieHi: "#328E9E",
    hoodieLit: "#45A9B8",
    hoodieGreen: "#2F967E",
    hoodieAlert: "#5A4E60",

    // Sleek clean aluminum laptop (no logo, refined subtle screen rim)
    laptopEdge: "#18202E",
    laptopRim: "#526075",
    laptopGlow: "#38BDF8",
    laptopGlowBright: "#67C8F5",
    laptopGlowGreen: "#4ADE80",
    laptopGlowGold: "#D6B25E",
    laptopGlowDim: "#3B4659",
    laptopGlowAlert: "#E06C75",
    laptopGlowPurple: "#A78BFA",
    laptopBody: "#2B3648",
    laptopBodyHi: "#354257",
    laptopBevel: "#475569",
    laptopShadow: "#1D2534",
    laptopBase: "#475569",
    laptopNotch: "#64748B",

    // Desk, terracotta tea mug & potted succulent
    deskWood: "#784F3A",
    deskCool: "#5A6578",
    deskGreen: "#47695E",
    deskWarm: "#8B5E44",
    deskAlert: "#69454E",
    deskEdge: "#4A3022",
    mugBody: "#D97736",
    mugShade: "#B45922",
    mugRim: "#F4A46A",
    steamSoft: "#94A3B8",
    steamFaint: "#526075",
    pot: "#C26D4A",
    potShade: "#964E32",
    plant: "#22C55E",
    plantDark: "#15803D",
    plantHi: "#4ADE80",

    // Interactive desk & handheld props
    phoneBody: "#1E293B",
    phoneScreen: "#BAE6FD",
    phoneGlow: "#7DD3FC",
    bookCover: "#9333EA",
    bookHi: "#C084FC",
    bookPage: "#FEF3C7",
    bookPageBright: "#FFFFFF",
    penBody: "#E2E8F0",
    penTip: "#38BDF8",
    stressBall: "#F59E0B",
    snackBit: "#F4C562",
    waterDrop: "#7DD3FC",

    // Floating story micro-accents
    sparkGold: "#FDE047",
    sparkWarm: "#F59E0B",
    noteCyan: "#7DD3FC",
    notePurple: "#C084FC",
    zzzDim: "#94A3B8",
    zzzBright: "#E2E8F0",
    puff: "#CBD5E1",
    checkGreen: "#4ADE80",
    checkGreenBright: "#86EFAC",
    alertRed: "#F87171",
} as const;

// ---------------------------------------------------------------------------
// Math, Easing & Optional Seeded RNG Helpers
// ---------------------------------------------------------------------------

function clamp(v: number, lo: number, hi: number): number {
    return v < lo ? lo : v > hi ? hi : v;
}

function lerp(a: number, b: number, t: number): number {
    return a + (b - a) * t;
}

function smootherstep(e0: number, e1: number, x: number): number {
    if (e1 === e0) return 0;
    const t = clamp((x - e0) / (e1 - e0), 0, 1);
    return t * t * t * (t * (t * 6 - 15) + 10);
}

function quadBezier(p0: Pt, p1: Pt, p2: Pt, t: number): Pt {
    const u = 1 - t;
    return [
        u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
        u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1],
    ];
}

function createRng(seed?: number): () => number {
    if (seed === undefined) {
        return () => Math.random();
    }
    let state = seed >>> 0;
    return () => {
        state = (state + 0x6d2b79f5) >>> 0;
        let t = Math.imul(state ^ (state >>> 15), 1 | state);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

function randInt(rng: () => number, min: number, max: number): number {
    return min + Math.floor(rng() * (max - min + 1));
}

// ---------------------------------------------------------------------------
// Run-Length-Optimized Half-Block Pixel Buffer (Zero Background Bleed)
// ---------------------------------------------------------------------------

class PixelBuffer {
    private readonly px: (string | null)[][] = Array.from({ length: PX_H }, () =>
        Array.from({ length: PX_W }, () => null),
    );

    set(x: number, y: number, color: string | null): void {
        const xi = Math.round(x);
        const yi = Math.round(y);
        if (xi < 0 || xi >= PX_W || yi < 0 || yi >= PX_H) return;
        this.px[yi][xi] = color;
    }

    rect(x0: number, y0: number, x1: number, y1: number, color: string): void {
        const lx = Math.max(0, Math.round(Math.min(x0, x1)));
        const rx = Math.min(PX_W - 1, Math.round(Math.max(x0, x1)));
        const ty = Math.max(0, Math.round(Math.min(y0, y1)));
        const by = Math.min(PX_H - 1, Math.round(Math.max(y0, y1)));
        for (let y = ty; y <= by; y++) {
            for (let x = lx; x <= rx; x++) {
                this.px[y][x] = color;
            }
        }
    }

    toFrame(): Frame {
        const frame: Frame = [];

        for (let cy = 0; cy < FRAME_HEIGHT; cy++) {
            const topRow = this.px[cy * 2];
            const botRow = this.px[cy * 2 + 1];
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

            for (let cx = 0; cx < FRAME_WIDTH; cx++) {
                const top = topRow[cx];
                const bot = botRow[cx];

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
                } else if (top === bot) {
                    ch = "█";
                    color = top ?? undefined;
                    bg = undefined;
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
// Complete Character & Scene Pose Model
// ---------------------------------------------------------------------------

interface Pose {
    headDx: number;
    headDy: number;          // 0 neutral, 1..2 slouch/nod, 3..6 duck/slump cleanly behind laptop
    torsoDy: number;
    recline: boolean;
    headTilt: HeadTilt;
    eyeMode: EyeMode;
    mouthMode: MouthMode;
    typingPulseL: boolean;
    typingPulseR: boolean;
    breathLift: boolean;
    screenTheme: ScreenTheme;
    rimPulse: boolean;
    hpLedColor: string;

    // Anatomical pixel-locked arm presets (never break or detach)
    leftArm: ArmPreset;
    rightArm: ArmPreset;

    // Interactive props
    mugHeld: boolean;
    mugPos: Pt;
    mugTilted: boolean;
    steamPhase: number;
    steamBlowOffset: number;

    phonePos: Pt | null;
    bookPos: Pt | null;
    bookOpen: boolean;
    bookFlip: number;
    plantSway: number;
    plantMistPhase: number;
    penSpinPhase: number;     // 0 = hidden, 1..4 = spinning above right hand
    stressBallPhase: number;  // 0 = hidden, 1..2 = squeezing in right hand
    snackPhase: number;       // 0 = hidden, 1..2 = raised near mouth

    // Story micro-accents
    sparkPhase: number;
    musicPhase: number;
    zzzPhase: number;
    puffPhase: number;
    checkPhase: number;
    alertPhase: number;
}

const MUG_DESK: Pt = [28, 17];

function createBasePose(tick: number): Pose {
    const beat = Math.sin(tick * 0.6);
    const breath = Math.sin(tick * 0.26);
    return {
        headDx: 0,
        headDy: 0,
        torsoDy: 0,
        recline: false,
        headTilt: "neutral",
        eyeMode: "center",
        mouthMode: "neutral",
        typingPulseL: false,
        typingPulseR: false,
        breathLift: breath > 0.58,
        screenTheme: "cyan",
        rimPulse: beat > 0.45,
        hpLedColor: beat > 0.25 ? PAL.hpLedBright : PAL.hpLedDim,
        leftArm: "rest",
        rightArm: "rest",
        mugHeld: false,
        mugPos: [MUG_DESK[0], MUG_DESK[1]],
        mugTilted: false,
        steamPhase: Math.floor((tick / 2) % 6),
        steamBlowOffset: 0,
        phonePos: null,
        bookPos: null,
        bookOpen: false,
        bookFlip: 0,
        plantSway: 0,
        plantMistPhase: 0,
        penSpinPhase: 0,
        stressBallPhase: 0,
        snackPhase: 0,
        sparkPhase: 0,
        musicPhase: 0,
        zzzPhase: 0,
        puffPhase: 0,
        checkPhase: 0,
        alertPhase: 0,
    };
}

// ---------------------------------------------------------------------------
// 110 Unhurried, Expressive Developer Jobs & Human Habits
// ---------------------------------------------------------------------------

interface ActiveAct {
    name: ActName;
    frame: number;
    duration: number;
    variant: number;
}

type Archetype =
    | "typing"
    | "sprint"
    | "scan"
    | "think_up"
    | "chin_aha"
    | "tea_sip"
    | "phone"
    | "notebook"
    | "plant"
    | "recline"
    | "stretch"
    | "nap"
    | "duck"
    | "slump"
    | "slouch"
    | "rub_eyes"
    | "hp_adjust"
    | "groove"
    | "victory"
    | "wave_call"
    | "talk_nod"
    | "panic_alert"
    | "pen_spin"
    | "stress_ball"
    | "snack"
    | "facepalm"
    | "salute"
    | "neck_roll"
    | "wrist_shake"
    | "air_drum"
    | "lean_close"
    | "swivel"
    | "wait_compile"
    | "wipe_screen";

interface ActConfig {
    minDur: number;
    maxDur: number;
    archetype: Archetype;
    theme?: ScreenTheme;
    led?: string;
    tilt?: HeadTilt;
    eye?: EyeMode;
    mouth?: MouthMode;
    accent?: "spark" | "check" | "music" | "zzz" | "puff" | "alert" | "mist" | "none";
    intensity?: number;
}

const ACT_CATALOG: Record<ActName, ActConfig> = {
    // Core Coding & Engineering (28)
    CALM_TYPING: { minDur: 20, maxDur: 30, archetype: "typing", theme: "cyan", intensity: 1 },
    FAST_SPRINT: { minDur: 18, maxDur: 26, archetype: "sprint", theme: "bright", intensity: 2 },
    DEEP_FOCUS_CODING: { minDur: 22, maxDur: 32, archetype: "lean_close", theme: "cyan", eye: "center" },
    REFACTORING_CLEANUP: { minDur: 20, maxDur: 28, archetype: "typing", theme: "bright", accent: "check" },
    WRITING_UNIT_TESTS: { minDur: 20, maxDur: 28, archetype: "typing", theme: "green", accent: "check" },
    FIXING_MERGE_CONFLICT: { minDur: 22, maxDur: 30, archetype: "panic_alert", theme: "alert", eye: "squint" },
    DEBUGGING_BREAKPOINT: { minDur: 20, maxDur: 28, archetype: "lean_close", theme: "gold", eye: "squint" },
    CODE_REVIEW_SCROLL: { minDur: 20, maxDur: 28, archetype: "scan", theme: "cyan", eye: "down" },
    READING_DOCS: { minDur: 22, maxDur: 30, archetype: "scan", theme: "bright", eye: "left" },
    WRITING_REGEX: { minDur: 20, maxDur: 28, archetype: "lean_close", theme: "purple", eye: "squint" },
    DATABASE_QUERY_TUNING: { minDur: 20, maxDur: 28, archetype: "typing", theme: "gold", intensity: 1 },
    API_ENDPOINT_DESIGN: { minDur: 22, maxDur: 30, archetype: "chin_aha", theme: "cyan" },
    CSS_PIXEL_NUDGING: { minDur: 18, maxDur: 26, archetype: "lean_close", theme: "bright", eye: "squint" },
    TYPE_ERROR_SQUINT: { minDur: 18, maxDur: 26, archetype: "panic_alert", theme: "alert", eye: "squint" },
    GIT_COMMIT_PUSH: { minDur: 18, maxDur: 24, archetype: "sprint", theme: "green", accent: "check" },
    DOCKER_BUILD_WAIT: { minDur: 22, maxDur: 32, archetype: "wait_compile", theme: "dim" },
    CI_PIPELINE_WATCH: { minDur: 22, maxDur: 30, archetype: "wait_compile", theme: "gold", accent: "check" },
    PRODUCTION_DEPLOY: { minDur: 20, maxDur: 28, archetype: "victory", theme: "green", accent: "check" },
    HOTFIX_PANIC: { minDur: 18, maxDur: 24, archetype: "panic_alert", theme: "alert", eye: "wide", intensity: 2 },
    STACKOVERFLOW_SCAN: { minDur: 18, maxDur: 26, archetype: "scan", theme: "bright" },
    PAIR_PROGRAMMING_NOD: { minDur: 18, maxDur: 26, archetype: "talk_nod", theme: "cyan", mouth: "smile" },
    SYSTEM_ARCHITECTURE_THINK: { minDur: 22, maxDur: 30, archetype: "think_up", theme: "purple" },
    BENCHMARK_PROFILING: { minDur: 20, maxDur: 28, archetype: "wait_compile", theme: "bright" },
    MEMORY_LEAK_HUNT: { minDur: 22, maxDur: 30, archetype: "lean_close", theme: "alert", eye: "squint" },
    SHADER_MATH_PONDER: { minDur: 22, maxDur: 30, archetype: "chin_aha", theme: "purple" },
    DEPENDENCY_UPGRADE_WAIT: { minDur: 22, maxDur: 30, archetype: "wait_compile", theme: "dim", accent: "check" },
    LINTER_CLEANUP: { minDur: 18, maxDur: 26, archetype: "typing", theme: "green", accent: "check" },
    TERMINAL_LOG_WATCH: { minDur: 20, maxDur: 28, archetype: "wait_compile", theme: "cyan" },

    // Meetings, Comms & Collaboration (16)
    SLACK_MESSAGE_CHECK: { minDur: 18, maxDur: 24, archetype: "scan", theme: "bright", mouth: "smile" },
    VIDEO_CALL_WAVE: { minDur: 18, maxDur: 24, archetype: "wave_call", theme: "bright", mouth: "smile" },
    VIDEO_CALL_NOD: { minDur: 18, maxDur: 26, archetype: "talk_nod", theme: "cyan", mouth: "smile" },
    VIDEO_CALL_MUTE_TALK: { minDur: 18, maxDur: 24, archetype: "talk_nod", theme: "alert", mouth: "oh" },
    STANDUP_UPDATE: { minDur: 20, maxDur: 28, archetype: "talk_nod", theme: "bright", mouth: "smile" },
    EMAIL_TRIAGE: { minDur: 18, maxDur: 26, archetype: "typing", theme: "dim", intensity: 1 },
    PR_APPROVAL_SMILE: { minDur: 18, maxDur: 24, archetype: "victory", theme: "green", accent: "check" },
    MENTOR_EXPLAIN_GESTURE: { minDur: 20, maxDur: 28, archetype: "wave_call", theme: "cyan", mouth: "smile" },
    CALENDAR_CHECK: { minDur: 16, maxDur: 22, archetype: "scan", theme: "gold" },
    NOTIFICATION_GLANCE: { minDur: 16, maxDur: 22, archetype: "scan", theme: "bright", eye: "up_right" },
    DM_CHUCKLE: { minDur: 16, maxDur: 24, archetype: "talk_nod", theme: "bright", mouth: "grin" },
    VOICE_NOTE_LISTEN: { minDur: 18, maxDur: 26, archetype: "hp_adjust", theme: "purple", led: PAL.hpLedPurple },
    WHITEBOARD_AIR_DRAW: { minDur: 20, maxDur: 28, archetype: "wave_call", theme: "gold", accent: "spark" },
    DEMO_PRESENTATION: { minDur: 20, maxDur: 28, archetype: "talk_nod", theme: "green", mouth: "grin" },
    CLIENT_FEEDBACK_SIGH: { minDur: 22, maxDur: 30, archetype: "slump", theme: "dim", accent: "puff" },
    TEAM_HIGH_FIVE_WAVE: { minDur: 18, maxDur: 24, archetype: "wave_call", theme: "green", mouth: "grin" },

    // Drinks, Snacks & Desk Props (22)
    TEA_BLOW_SIP: { minDur: 32, maxDur: 40, archetype: "tea_sip", theme: "cyan" },
    COFFEE_QUICK_SIP: { minDur: 26, maxDur: 32, archetype: "tea_sip", theme: "bright", intensity: 2 },
    MUG_REFILL_CHECK: { minDur: 16, maxDur: 22, archetype: "scan", theme: "dim", eye: "down_right" },
    WATER_HYDRATION_SIP: { minDur: 26, maxDur: 32, archetype: "tea_sip", theme: "cyan" },
    SNACK_MUNCH: { minDur: 20, maxDur: 26, archetype: "snack", theme: "cyan", mouth: "smile" },
    CHIPS_CRUNCH: { minDur: 20, maxDur: 26, archetype: "snack", theme: "gold", mouth: "grin" },
    CHECK_PHONE: { minDur: 26, maxDur: 34, archetype: "phone", theme: "dim" },
    PHONE_SCROLL_LAUGH: { minDur: 26, maxDur: 34, archetype: "phone", theme: "bright", mouth: "grin" },
    PHONE_SELFIE_POSE: { minDur: 20, maxDur: 26, archetype: "phone", theme: "gold", mouth: "grin" },
    PHONE_CHARGE_PLUG: { minDur: 24, maxDur: 30, archetype: "duck", theme: "dim" },
    READ_NOTEBOOK: { minDur: 28, maxDur: 36, archetype: "notebook", theme: "dim" },
    WRITE_NOTEBOOK_NOTES: { minDur: 26, maxDur: 34, archetype: "notebook", theme: "cyan" },
    SKETCH_DIAGRAM_BOOK: { minDur: 26, maxDur: 34, archetype: "notebook", theme: "gold", accent: "spark" },
    BOOK_PAGE_FLIP_FAST: { minDur: 24, maxDur: 30, archetype: "notebook", theme: "bright", intensity: 2 },
    ADMIRE_PLANT: { minDur: 20, maxDur: 26, archetype: "plant", theme: "green" },
    WATER_PLANT_MIST: { minDur: 20, maxDur: 28, archetype: "plant", theme: "green", accent: "mist" },
    TALK_TO_PLANT: { minDur: 18, maxDur: 24, archetype: "plant", theme: "cyan", mouth: "smile" },
    FIDGET_PEN_SPIN: { minDur: 22, maxDur: 28, archetype: "pen_spin", theme: "cyan" },
    STRESS_BALL_SQUEEZE: { minDur: 20, maxDur: 26, archetype: "stress_ball", theme: "gold" },
    GLASSES_ADJUST: { minDur: 16, maxDur: 22, archetype: "rub_eyes", theme: "bright" },
    CLEAN_LAPTOP_SCREEN: { minDur: 18, maxDur: 26, archetype: "wipe_screen", theme: "bright" },
    DESK_TIDY_CHECK: { minDur: 18, maxDur: 24, archetype: "scan", theme: "cyan", eye: "down" },

    // Posture, Breaks & Physicality (20)
    DEEP_RECLINE: { minDur: 26, maxDur: 34, archetype: "recline", theme: "dim" },
    OVERHEAD_STRETCH: { minDur: 22, maxDur: 28, archetype: "stretch", theme: "cyan" },
    NECK_ROLL_LEFT: { minDur: 18, maxDur: 24, archetype: "neck_roll", theme: "dim", tilt: "left" },
    NECK_ROLL_RIGHT: { minDur: 18, maxDur: 24, archetype: "neck_roll", theme: "dim", tilt: "right" },
    SHOULDER_SHRUG_RELAX: { minDur: 18, maxDur: 24, archetype: "wrist_shake", theme: "cyan" },
    WRIST_SHAKE_OUT: { minDur: 18, maxDur: 24, archetype: "wrist_shake", theme: "cyan" },
    FINGER_CRACK_READY: { minDur: 18, maxDur: 24, archetype: "wrist_shake", theme: "bright", mouth: "grin" },
    RUB_EYES: { minDur: 20, maxDur: 26, archetype: "rub_eyes", theme: "dim" },
    BLINK_EYE_REST: { minDur: 18, maxDur: 24, archetype: "recline", theme: "dim", eye: "closed" },
    DEEP_BREATH_IN_OUT: { minDur: 20, maxDur: 28, archetype: "recline", theme: "cyan", accent: "puff" },
    YAWN_BIG: { minDur: 20, maxDur: 26, archetype: "stretch", theme: "dim", mouth: "yawn" },
    SLOUCH_LAP_CHILL: { minDur: 24, maxDur: 32, archetype: "slouch", theme: "cyan" },
    SLUMP_BEHIND_SCREEN: { minDur: 24, maxDur: 32, archetype: "slump", theme: "dim", accent: "puff" },
    DUCK_UNDER_SCREEN: { minDur: 24, maxDur: 32, archetype: "duck", theme: "dim" },
    CABLE_TUG_UNDER_DESK: { minDur: 24, maxDur: 30, archetype: "duck", theme: "dim" },
    CHAIR_SWIVEL_WIGGLE: { minDur: 18, maxDur: 26, archetype: "swivel", theme: "cyan", mouth: "smile" },
    LEAN_IN_CLOSE: { minDur: 18, maxDur: 26, archetype: "lean_close", theme: "bright" },
    BACK_ARCH_STRETCH: { minDur: 20, maxDur: 26, archetype: "stretch", theme: "cyan" },
    MICRONAP_JOLT: { minDur: 28, maxDur: 36, archetype: "nap", theme: "dim" },
    DROWSE_HEAD_BOB: { minDur: 24, maxDur: 32, archetype: "nap", theme: "dim" },

    // Moods, Music & Micro-Moments (24)
    MUSIC_GROOVE: { minDur: 24, maxDur: 32, archetype: "groove", theme: "purple", led: PAL.hpLedPurple },
    HEADPHONE_ADJUST: { minDur: 16, maxDur: 22, archetype: "hp_adjust", theme: "cyan", led: PAL.hpLedBright },
    HEADPHONE_ONE_EAR_OFF: { minDur: 18, maxDur: 24, archetype: "hp_adjust", theme: "dim", led: PAL.hpLedAmber },
    AIR_DRUM_SOLO: { minDur: 20, maxDur: 26, archetype: "air_drum", theme: "purple", led: PAL.hpLedPurple },
    AIR_GUITAR_RIFF: { minDur: 20, maxDur: 26, archetype: "air_drum", theme: "gold", led: PAL.hpLedGreen },
    HEAD_NOD_BEAT: { minDur: 20, maxDur: 28, archetype: "groove", theme: "cyan", led: PAL.hpLedGreen },
    LOOK_AROUND: { minDur: 20, maxDur: 26, archetype: "scan", theme: "cyan" },
    LOOK_UP_THINK: { minDur: 20, maxDur: 26, archetype: "think_up", theme: "cyan" },
    LOOK_OUT_WINDOW: { minDur: 20, maxDur: 28, archetype: "scan", theme: "dim", tilt: "left" },
    DAYDREAM_STARE: { minDur: 22, maxDur: 28, archetype: "think_up", theme: "purple", mouth: "smile" },
    CHIN_REST_AHA: { minDur: 26, maxDur: 34, archetype: "chin_aha", theme: "gold" },
    EUREKA_FINGER_SNAP: { minDur: 20, maxDur: 26, archetype: "chin_aha", theme: "gold", accent: "spark" },
    VICTORY_FIST_PUMP: { minDur: 18, maxDur: 26, archetype: "victory", theme: "green", accent: "check" },
    DOUBLE_FIST_CELEBRATE: { minDur: 20, maxDur: 26, archetype: "victory", theme: "green", accent: "check", intensity: 2 },
    RELIEF_SIGH_SMILE: { minDur: 20, maxDur: 26, archetype: "recline", theme: "green", mouth: "smile", accent: "puff" },
    FACEPALM_BUG: { minDur: 20, maxDur: 28, archetype: "facepalm", theme: "alert" },
    HEAD_SHAKE_NOPE: { minDur: 18, maxDur: 24, archetype: "neck_roll", theme: "alert", mouth: "neutral" },
    CONFUSED_HEAD_TILT: { minDur: 18, maxDur: 24, archetype: "neck_roll", theme: "gold", eye: "squint" },
    SUSPICIOUS_SQUINT: { minDur: 18, maxDur: 24, archetype: "lean_close", theme: "gold", eye: "squint" },
    EVIL_GENIUS_GRIN: { minDur: 18, maxDur: 24, archetype: "chin_aha", theme: "purple", mouth: "grin" },
    WAITING_FOR_COMPILE: { minDur: 22, maxDur: 30, archetype: "wait_compile", theme: "dim" },
    PROGRESS_BAR_STARE: { minDur: 20, maxDur: 28, archetype: "wait_compile", theme: "cyan" },
    LATE_NIGHT_ZONE_OUT: { minDur: 22, maxDur: 30, archetype: "slouch", theme: "purple", eye: "sleepy" },
    SHIP_IT_SALUTE: { minDur: 18, maxDur: 24, archetype: "salute", theme: "green", accent: "check" },
};

const ALL_ACT_NAMES: readonly ActName[] = Object.keys(ACT_CATALOG) as ActName[];
const VARIETY_ACTS: readonly ActName[] = ALL_ACT_NAMES.filter((n) => n !== "CALM_TYPING");

function evaluateAct(act: ActiveAct, tick: number): Pose {
    const pose = createBasePose(tick);
    const cfg = ACT_CATALOG[act.name];
    const f = act.frame;
    const dur = Math.max(1, act.duration);
    const p = f / dur;
    const v = act.variant;

    if (cfg.theme) pose.screenTheme = cfg.theme;
    if (cfg.led) pose.hpLedColor = cfg.led;

    switch (cfg.archetype) {
        case "typing": {
            const paused = p > 0.44 && p < 0.64;
            if (!paused) {
                pose.typingPulseL = f % 4 === 0;
                pose.typingPulseR = f % 4 === 2;
                pose.screenTheme = f % 5 === 0 ? "bright" : cfg.theme ?? "cyan";
                pose.rimPulse = f % 4 < 2;
            }
            if (p < 0.25) pose.eyeMode = "center";
            else if (p < 0.45) pose.eyeMode = v === 0 ? "right" : "left";
            else if (p < 0.65) pose.eyeMode = "center";
            else if (p < 0.85) pose.eyeMode = v === 0 ? "left" : "right";
            else pose.eyeMode = "center";
            if (cfg.accent === "check" && p > 0.80) {
                pose.checkPhase = (f % 2) + 1;
                pose.mouthMode = "smile";
            }
            break;
        }

        case "sprint": {
            const ending = f >= dur - 4;
            if (!ending) {
                pose.typingPulseL = f % 2 === 0;
                pose.typingPulseR = f % 2 === 1;
                pose.screenTheme = f % 2 === 0 ? "bright" : cfg.theme ?? "cyan";
                pose.rimPulse = true;
                pose.eyeMode = f % 8 < 3 ? "left" : f % 8 < 6 ? "center" : "right";
                pose.headDy = f === dur - 5 ? 1 : 0;
            } else {
                pose.screenTheme = cfg.theme ?? "bright";
                pose.rimPulse = true;
                pose.mouthMode = "smile";
                pose.eyeMode = "center";
                if (cfg.accent === "check") pose.checkPhase = (f % 2) + 1;
            }
            break;
        }

        case "scan": {
            if (p < 0.16) {
                pose.eyeMode = "center";
            } else if (p < 0.38) {
                pose.headTilt = cfg.tilt ?? "left";
                pose.headDx = -1;
                pose.eyeMode = cfg.eye ?? "left";
            } else if (p < 0.58) {
                pose.headTilt = "up";
                pose.eyeMode = "up";
            } else if (p < 0.80) {
                pose.headTilt = "right";
                pose.headDx = 1;
                pose.eyeMode = "right";
            } else {
                pose.eyeMode = "center";
            }
            if (cfg.mouth && p > 0.30 && p < 0.80) pose.mouthMode = cfg.mouth;
            break;
        }

        case "groove": {
            const settle = p > 0.10 && p < 0.88;
            pose.recline = settle;
            pose.hpLedColor = f % 2 === 0 ? PAL.hpLedBright : cfg.led ?? PAL.hpLedPurple;
            if (settle) {
                pose.eyeMode = "happy";
                pose.mouthMode = "smile";
                const groove = f % 8;
                pose.headDx = groove < 2 ? -1 : groove >= 4 && groove < 6 ? 1 : 0;
                pose.headDy = groove % 4 === 1 ? 1 : 0;
                pose.typingPulseL = groove % 4 === 0;
                pose.typingPulseR = groove % 4 === 2;
                pose.musicPhase = (f % 4) + 1;
                pose.rimPulse = groove % 2 === 0;
            }
            break;
        }

        case "recline": {
            const enter = smootherstep(0.0, 0.22, p);
            const exit = 1 - smootherstep(0.78, 1.0, p);
            const hold = enter * exit;
            pose.recline = hold > 0.35;
            pose.torsoDy = hold > 0.55 ? 1 : 0;
            pose.headDy = hold > 0.55 ? 1 : 0;
            if (p > 0.16 && p < 0.84) {
                pose.leftArm = "behind_head";
                pose.rightArm = "behind_head";
                pose.headTilt = cfg.tilt ?? "up";
                pose.eyeMode = cfg.eye ?? (p > 0.28 && p < 0.74 ? "closed" : "up");
                pose.mouthMode = cfg.mouth ?? "smile";
                if (cfg.accent === "puff" && p > 0.42 && p < 0.64) {
                    pose.puffPhase = (Math.floor(f / 2) % 3) + 1;
                }
            }
            break;
        }

        case "nap": {
            pose.screenTheme = p < 0.76 ? "dim" : "bright";
            if (p < 0.18) {
                const u = smootherstep(0.0, 0.18, p);
                pose.recline = u > 0.4;
                pose.eyeMode = "sleepy";
                pose.headDy = Math.round(lerp(0, 1, u));
            } else if (p < 0.74) {
                pose.recline = true;
                pose.torsoDy = 1;
                pose.headDy = 2;
                pose.headDx = v === 0 ? -1 : 1;
                pose.headTilt = v === 0 ? "left" : "right";
                pose.eyeMode = "closed";
                pose.zzzPhase = (Math.floor(f / 2) % 4) + 1;
            } else if (p < 0.86) {
                pose.recline = false;
                pose.headDy = -1;
                pose.eyeMode = "wide";
                pose.mouthMode = "oh";
                pose.rimPulse = true;
            } else {
                pose.eyeMode = f % 2 === 0 ? "closed" : "center";
                pose.headDy = 0;
            }
            break;
        }

        case "duck": {
            // Smoothly ducks behind laptop lid (capped at headDy=6 so crown peeks cleanly)
            if (p < 0.22) {
                const u = smootherstep(0.05, 0.22, p);
                pose.headTilt = "down";
                pose.eyeMode = "down";
                pose.headDy = Math.round(lerp(0, 6, u));
                pose.torsoDy = Math.round(lerp(0, 4, u));
            } else if (p < 0.74) {
                const shift = Math.sin((p - 0.22) * Math.PI * 2.5);
                pose.headTilt = "down";
                pose.eyeMode = "down";
                pose.headDy = 6;
                pose.torsoDy = 4;
                pose.headDx = shift > 0.4 ? 1 : shift < -0.4 ? -1 : 0;
                pose.screenTheme = "dim";
            } else {
                const u = smootherstep(0.74, 0.94, p);
                pose.headDy = Math.round(lerp(6, 0, u));
                pose.torsoDy = Math.round(lerp(4, 0, u));
                pose.eyeMode = u > 0.7 ? "center" : "up";
                pose.mouthMode = u > 0.75 ? "smile" : "neutral";
            }
            break;
        }

        case "slump": {
            // Smoothly rests forehead low behind laptop top edge (cleanly clipped at laptop bezel)
            if (p < 0.22) {
                const u = smootherstep(0.0, 0.22, p);
                pose.eyeMode = "sleepy";
                pose.headTilt = "down";
                pose.headDy = Math.round(lerp(0, 4, u));
                pose.torsoDy = Math.round(lerp(0, 3, u));
            } else if (p < 0.72) {
                pose.headTilt = "down";
                pose.eyeMode = "closed";
                pose.headDy = 4;
                pose.torsoDy = 3;
                pose.screenTheme = "dim";
                if (p > 0.34 && p < 0.58) {
                    pose.puffPhase = (Math.floor((f - 6) / 2) % 3) + 1;
                }
            } else {
                const u = smootherstep(0.72, 0.95, p);
                pose.headDy = Math.round(lerp(4, 0, u));
                pose.torsoDy = Math.round(lerp(3, 0, u));
                pose.eyeMode = u < 0.5 ? "closed" : "center";
            }
            break;
        }

        case "think_up": {
            if (p < 0.18) {
                pose.headTilt = "up";
                pose.eyeMode = "up";
            } else if (p < 0.72) {
                pose.recline = true;
                pose.headTilt = "up";
                pose.headDy = -1;
                pose.eyeMode = p < 0.45 ? "up" : v === 0 ? "up_left" : "up_right";
                if (cfg.mouth) pose.mouthMode = cfg.mouth;
            } else if (p < 0.88) {
                pose.headTilt = "neutral";
                pose.headDy = p < 0.80 ? 1 : 0;
                pose.mouthMode = "smile";
                pose.eyeMode = "center";
            } else {
                pose.eyeMode = "center";
            }
            break;
        }

        case "chin_aha": {
            if (p < 0.14) {
                pose.eyeMode = "up_right";
            } else if (p < 0.62) {
                pose.rightArm = "chin_rest";
                pose.eyeMode = p < 0.42 ? "up_right" : "center";
                pose.headTilt = p < 0.42 ? "right" : "neutral";
            } else if (p < 0.86) {
                pose.screenTheme = cfg.theme ?? "gold";
                pose.rimPulse = true;
                pose.mouthMode = cfg.mouth ?? "grin";
                pose.eyeMode = "wide";
                pose.headDy = p > 0.68 && p < 0.76 ? 1 : 0;
                pose.sparkPhase = f % 2 === 0 ? 1 : 2;
                if (p < 0.74) pose.rightArm = "chin_rest";
            } else {
                pose.mouthMode = "smile";
                pose.screenTheme = "bright";
            }
            break;
        }

        case "tea_sip": {
            if (p < 0.10) {
                pose.eyeMode = "down_right";
            } else if (p < 0.24) {
                pose.eyeMode = "down_right";
                pose.rightArm = "reach_mug";
            } else if (p < 0.38) {
                const u = smootherstep(0.24, 0.38, p);
                pose.mugHeld = true;
                pose.mugPos = quadBezier(MUG_DESK, [27, 10], [18, 9], u);
                pose.eyeMode = u < 0.5 ? "down_right" : "down";
                pose.rightArm = u < 0.5 ? "lift_mug" : "hold_mug_sip";
            } else if (p < 0.52) {
                pose.mugHeld = true;
                pose.mugPos = [18, 9];
                pose.eyeMode = "down";
                pose.mouthMode = "blow";
                pose.steamBlowOffset = f % 2 === 0 ? 1 : 2;
                pose.puffPhase = (f % 2) + 1;
                pose.rightArm = "hold_mug_sip";
            } else if (p < 0.72) {
                pose.mugHeld = true;
                pose.mugTilted = true;
                pose.mugPos = [18, 9];
                pose.eyeMode = "happy";
                pose.mouthMode = "sip";
                pose.headDy = p > 0.58 && p < 0.68 ? -1 : 0;
                pose.rightArm = "hold_mug_sip";
            } else if (p < 0.88) {
                const u = smootherstep(0.72, 0.88, p);
                pose.mugHeld = true;
                pose.mugTilted = u < 0.25;
                pose.mugPos = quadBezier([18, 9], [27, 10], MUG_DESK, u);
                pose.eyeMode = u > 0.4 ? "down_right" : "center";
                pose.mouthMode = "smile";
                pose.rightArm = u < 0.5 ? "hold_mug_sip" : "lift_mug";
            } else {
                pose.mouthMode = "smile";
                if (p < 0.94) pose.rightArm = "reach_mug";
            }
            break;
        }

        case "phone": {
            const holdPt: Pt = [26, 9];
            if (p < 0.18) {
                const u = smootherstep(0.0, 0.18, p);
                pose.phonePos = quadBezier([27, 15], [28, 12], holdPt, u);
                pose.eyeMode = "down_right";
                pose.rightArm = "hold_phone_low";
            } else if (p < 0.80) {
                pose.phonePos = holdPt;
                pose.headTilt = "right";
                pose.eyeMode = "right";
                pose.mouthMode = p > 0.48 && p < 0.72 ? cfg.mouth ?? "smile" : "neutral";
                const scrolling = (p > 0.30 && p < 0.42) || (p > 0.56 && p < 0.66);
                pose.rightArm = scrolling ? "hold_phone_scroll" : "hold_phone_read";
            } else {
                const u = smootherstep(0.80, 1.0, p);
                if (u < 0.82) pose.phonePos = quadBezier(holdPt, [28, 12], [27, 16], u);
                pose.eyeMode = u < 0.5 ? "down_right" : "center";
                pose.mouthMode = "smile";
                if (u < 0.75) pose.rightArm = "hold_phone_low";
            }
            break;
        }

        case "notebook": {
            const holdPt: Pt = [4, 10];
            if (p < 0.18) {
                const u = smootherstep(0.0, 0.18, p);
                pose.bookPos = quadBezier([6, 15], [4, 13], holdPt, u);
                pose.bookOpen = u > 0.7;
                pose.eyeMode = "down_left";
                pose.leftArm = "hold_book_low";
            } else if (p < 0.80) {
                pose.recline = true;
                pose.bookPos = holdPt;
                pose.bookOpen = true;
                pose.headTilt = "left";
                pose.headDx = -1;
                pose.eyeMode = p < 0.48 ? "left" : "down_left";
                pose.leftArm = "hold_book_read";
                if (p > 0.44 && p < 0.60) {
                    pose.bookFlip = smootherstep(0.44, 0.60, p);
                }
                if (cfg.accent === "spark" && p > 0.62) pose.sparkPhase = (f % 2) + 1;
            } else {
                const u = smootherstep(0.80, 1.0, p);
                if (u < 0.82) pose.bookPos = quadBezier(holdPt, [4, 13], [6, 16], u);
                pose.bookOpen = u < 0.25;
                pose.eyeMode = u < 0.5 ? "down_left" : "center";
                if (u < 0.75) pose.leftArm = "hold_book_low";
            }
            break;
        }

        case "stretch": {
            // Smooth 3-stage anatomical stretch (zero detached antlers!)
            pose.recline = p > 0.15 && p < 0.85;
            pose.headDy = p > 0.25 && p < 0.75 ? -1 : 0;
            pose.headTilt = p > 0.25 && p < 0.75 ? "up" : "neutral";
            pose.eyeMode = p > 0.22 && p < 0.78 ? "happy" : "center";
            pose.mouthMode = p > 0.30 && p < 0.62 ? cfg.mouth ?? "yawn" : p >= 0.62 ? "smile" : "neutral";
            if (p > 0.10 && p < 0.24) {
                pose.leftArm = "stretch_mid";
                pose.rightArm = "stretch_mid";
            } else if (p >= 0.24 && p <= 0.76) {
                pose.leftArm = "stretch_high";
                pose.rightArm = "stretch_high";
            } else if (p > 0.76 && p < 0.90) {
                pose.leftArm = "stretch_mid";
                pose.rightArm = "stretch_mid";
            }
            break;
        }

        case "rub_eyes": {
            if (p < 0.20) {
                pose.eyeMode = "sleepy";
                pose.rightArm = "chin_rest";
            } else if (p < 0.70) {
                pose.eyeMode = "closed";
                pose.headDy = 1;
                pose.rightArm = f % 2 === 0 ? "rub_eye_a" : "rub_eye_b";
            } else if (p < 0.88) {
                pose.eyeMode = f % 2 === 0 ? "closed" : "center";
                pose.rightArm = "chin_rest";
            }
            break;
        }

        case "hp_adjust": {
            pose.hpLedColor = cfg.led ?? PAL.hpLedBright;
            pose.headDx = p > 0.30 && p < 0.70 ? -1 : 0;
            if (p > 0.18 && p < 0.82) {
                pose.rightArm = f % 2 === 0 ? "hp_tap_a" : "hp_tap_b";
            }
            break;
        }

        case "plant": {
            if (p < 0.20) {
                pose.headTilt = "left";
                pose.headDx = -1;
                pose.eyeMode = "down_left";
            } else if (p < 0.74) {
                pose.headTilt = "left";
                pose.headDx = -1;
                pose.eyeMode = "down_left";
                pose.mouthMode = cfg.mouth ?? "smile";
                if (p > 0.26 && p < 0.68) {
                    pose.leftArm = cfg.accent === "mist" ? "mist_plant" : "poke_plant";
                    pose.plantSway = f % 2 === 0 ? -1 : 1;
                    if (cfg.accent === "mist") pose.plantMistPhase = (f % 3) + 1;
                }
            } else {
                pose.mouthMode = "smile";
                pose.eyeMode = "center";
            }
            break;
        }

        case "victory": {
            pose.screenTheme = p > 0.12 && p < 0.88 ? "green" : "cyan";
            pose.rimPulse = true;
            pose.hpLedColor = p > 0.15 && p < 0.85 ? PAL.hpLedGreen : PAL.hpLedBright;
            pose.mouthMode = "grin";
            pose.eyeMode = p > 0.25 && p < 0.72 ? "happy" : "wide";
            if (p > 0.16 && p < 0.82) {
                const high = f % 4 < 2;
                pose.rightArm = high ? "fist_high" : "fist_low";
                if (cfg.intensity === 2) {
                    pose.leftArm = high ? "fist_low" : "fist_high";
                }
                pose.checkPhase = f % 2 === 0 ? 1 : 2;
            }
            break;
        }

        case "slouch": {
            const enter = smootherstep(0.0, 0.22, p);
            const exit = 1 - smootherstep(0.78, 1.0, p);
            const env = enter * exit;
            pose.recline = env > 0.35;
            pose.torsoDy = Math.round(env * 2);
            pose.headDy = Math.round(env * 2);
            pose.eyeMode = cfg.eye ?? (env > 0.5 ? "sleepy" : "center");
            pose.rimPulse = f % 6 < 2;
            break;
        }

        case "wave_call": {
            pose.mouthMode = cfg.mouth ?? "smile";
            pose.eyeMode = "center";
            if (p > 0.15 && p < 0.85) {
                pose.rightArm = f % 2 === 0 ? "wave_a" : "wave_b";
            }
            if (cfg.accent === "spark" && p > 0.40) pose.sparkPhase = (f % 2) + 1;
            break;
        }

        case "wipe_screen": {
            pose.eyeMode = "down";
            pose.mouthMode = "neutral";
            if (p > 0.15 && p < 0.85) {
                pose.rightArm = f % 2 === 0 ? "wipe_screen_a" : "wipe_screen_b";
            }
            break;
        }

        case "talk_nod": {
            pose.eyeMode = "center";
            pose.headDy = f % 6 === 0 || f % 6 === 1 ? 1 : 0;
            pose.mouthMode = f % 4 < 2 ? cfg.mouth ?? "smile" : "neutral";
            pose.rimPulse = f % 4 === 0;
            break;
        }

        case "panic_alert": {
            pose.screenTheme = "alert";
            pose.hpLedColor = PAL.alertRed;
            pose.eyeMode = cfg.eye ?? "wide";
            pose.mouthMode = p < 0.7 ? "oh" : "neutral";
            pose.typingPulseL = f % 2 === 0;
            pose.typingPulseR = f % 2 === 1;
            pose.headDy = 1;
            pose.alertPhase = (f % 2) + 1;
            break;
        }

        case "pen_spin": {
            pose.recline = p > 0.15 && p < 0.85;
            pose.eyeMode = "right";
            pose.headTilt = "right";
            if (p > 0.18 && p < 0.82) {
                pose.rightArm = "pen_spin";
                pose.penSpinPhase = (f % 4) + 1;
            }
            break;
        }

        case "stress_ball": {
            pose.eyeMode = "squint";
            if (p > 0.18 && p < 0.82) {
                pose.rightArm = f % 2 === 0 ? "stress_squeeze_a" : "stress_squeeze_b";
                pose.stressBallPhase = (f % 2) + 1;
            }
            break;
        }

        case "snack": {
            pose.eyeMode = "center";
            if (p > 0.15 && p < 0.30) {
                pose.rightArm = "snack_reach";
                pose.snackPhase = 1;
            } else if (p >= 0.30 && p < 0.48) {
                pose.rightArm = "snack_mouth";
                pose.snackPhase = 2;
                pose.mouthMode = "oh";
            } else if (p >= 0.48 && p < 0.82) {
                pose.mouthMode = f % 2 === 0 ? "oh" : "smile";
                pose.headDy = f % 2 === 0 ? 0 : 1;
            }
            break;
        }

        case "facepalm": {
            pose.screenTheme = "alert";
            pose.eyeMode = p > 0.22 && p < 0.78 ? "closed" : "squint";
            pose.headDy = p > 0.22 && p < 0.78 ? 1 : 0;
            if (p > 0.18 && p < 0.82) {
                pose.rightArm = "facepalm";
            }
            break;
        }

        case "salute": {
            pose.mouthMode = "grin";
            pose.eyeMode = "center";
            pose.checkPhase = p > 0.25 && p < 0.85 ? (f % 2) + 1 : 0;
            if (p > 0.18 && p < 0.82) {
                pose.rightArm = "salute";
            }
            break;
        }

        case "neck_roll": {
            const phase = Math.floor(p * 4);
            pose.headTilt = phase === 1 ? "left" : phase === 2 ? "down" : phase === 3 ? "right" : "neutral";
            pose.headDx = phase === 1 ? -1 : phase === 3 ? 1 : 0;
            pose.headDy = phase === 2 ? 1 : 0;
            pose.eyeMode = cfg.eye ?? (phase === 2 ? "closed" : "center");
            break;
        }

        case "wrist_shake": {
            pose.mouthMode = cfg.mouth ?? "neutral";
            if (p > 0.18 && p < 0.82) {
                pose.leftArm = f % 2 === 0 ? "wrist_shake_a" : "wrist_shake_b";
                pose.rightArm = f % 2 === 0 ? "wrist_shake_b" : "wrist_shake_a";
            }
            break;
        }

        case "air_drum": {
            pose.hpLedColor = f % 2 === 0 ? PAL.hpLedBright : cfg.led ?? PAL.hpLedPurple;
            pose.eyeMode = "happy";
            pose.mouthMode = "grin";
            pose.musicPhase = (f % 4) + 1;
            pose.leftArm = f % 2 === 0 ? "drum_up" : "drum_down";
            pose.rightArm = f % 2 === 0 ? "drum_down" : "drum_up";
            break;
        }

        case "lean_close": {
            const active = p > 0.18 && p < 0.82;
            pose.headDy = active ? 1 : 0;
            pose.torsoDy = active ? 1 : 0;
            pose.eyeMode = cfg.eye ?? "squint";
            pose.typingPulseL = f % 3 === 0;
            pose.typingPulseR = f % 3 === 1;
            break;
        }

        case "swivel": {
            const sw = Math.round(Math.sin(p * Math.PI * 3));
            pose.headDx = sw;
            pose.headTilt = sw < 0 ? "left" : sw > 0 ? "right" : "neutral";
            pose.mouthMode = "smile";
            pose.eyeMode = sw < 0 ? "left" : sw > 0 ? "right" : "center";
            break;
        }

        case "wait_compile": {
            pose.recline = p > 0.15 && p < 0.85;
            pose.eyeMode = f % 10 < 4 ? "left" : f % 10 < 7 ? "center" : "right";
            pose.rimPulse = f % 3 === 0;
            if (cfg.accent === "check" && p > 0.80) {
                pose.screenTheme = "green";
                pose.mouthMode = "smile";
                pose.checkPhase = (f % 2) + 1;
            }
            break;
        }
    }

    return pose;
}

// ---------------------------------------------------------------------------
// Randomized Story Director (110 Acts, Natural Calm Gaps & Cooldowns)
// ---------------------------------------------------------------------------

class StoryDirector {
    private readonly rng: () => number;
    private tick = 0;
    private current: ActiveAct;
    private cooldowns: Partial<Record<ActName, number>> = {};
    private blinkCountdown: number;
    private blinkFramesLeft = 0;
    private needsCalmGap = false;

    constructor(seed?: number) {
        this.rng = createRng(seed);
        this.blinkCountdown = randInt(this.rng, 10, 22);
        this.current = {
            name: "CALM_TYPING",
            frame: 0,
            duration: randInt(this.rng, 14, 22),
            variant: randInt(this.rng, 0, 1),
        };
    }

    private pickNextAct(): ActiveAct {
        if (this.needsCalmGap) {
            this.needsCalmGap = false;
            const cfg = ACT_CATALOG.CALM_TYPING;
            return {
                name: "CALM_TYPING",
                frame: 0,
                duration: randInt(this.rng, cfg.minDur, cfg.maxDur),
                variant: randInt(this.rng, 0, 1),
            };
        }

        const candidates = VARIETY_ACTS.filter((a) => (this.cooldowns[a] ?? 0) <= 0);
        const pool = candidates.length > 0 ? candidates : VARIETY_ACTS;
        const picked = pool[Math.floor(this.rng() * pool.length)];

        this.cooldowns[picked] = randInt(this.rng, 16, 26);
        for (const key of VARIETY_ACTS) {
            if (key !== picked && (this.cooldowns[key] ?? 0) > 0) {
                this.cooldowns[key] = (this.cooldowns[key] ?? 1) - 1;
            }
        }

        this.needsCalmGap = this.rng() < 0.74;
        const cfg = ACT_CATALOG[picked];
        return {
            name: picked,
            frame: 0,
            duration: randInt(this.rng, cfg.minDur, cfg.maxDur),
            variant: randInt(this.rng, 0, 1),
        };
    }

    step(): Pose {
        if (this.current.frame >= this.current.duration) {
            this.current = this.pickNextAct();
        }

        const pose = evaluateAct(this.current, this.tick);

        if (this.blinkFramesLeft > 0) {
            this.blinkFramesLeft--;
            if (pose.eyeMode !== "happy" && pose.eyeMode !== "wide") {
                pose.eyeMode = "closed";
            }
        } else {
            this.blinkCountdown--;
            if (this.blinkCountdown <= 0) {
                this.blinkFramesLeft = 1;
                this.blinkCountdown = randInt(this.rng, 11, 24);
            }
        }

        this.current.frame++;
        this.tick++;
        return pose;
    }

    forceCalmOutro(remainingFrames: number): void {
        this.current = {
            name: "CALM_TYPING",
            frame: 0,
            duration: Math.max(6, remainingFrames),
            variant: 0,
        };
    }
}

// ---------------------------------------------------------------------------
// Layered Half-Block Pixel Sprite Renderers (36x22, Zero Clipping/Artifacts)
// ---------------------------------------------------------------------------

function drawChairAndTorso(pb: PixelBuffer, pose: Pose): void {
    const topChairY = pose.recline ? 8 : 10;

    // Ergonomic chair side bolsters (x=7..8 and x=25..26, clear of plant & mug)
    pb.rect(7, topChairY + 1, 8, 19, PAL.chairDark);
    pb.set(8, topChairY, PAL.chairFrame);
    pb.rect(7, topChairY + 2, 7, 18, PAL.chairFrame);
    pb.set(7, topChairY + 1, PAL.chairHi);

    pb.rect(25, topChairY + 1, 26, 19, PAL.chairDark);
    pb.set(25, topChairY, PAL.chairFrame);
    pb.rect(26, topChairY + 2, 26, 18, PAL.chairFrame);
    pb.set(26, topChairY + 1, PAL.chairHi);

    // Reclined headrest cushion
    if (pose.recline) {
        pb.rect(10, 4, 10, 9, PAL.chairMesh);
        pb.rect(23, 4, 23, 9, PAL.chairMesh);
        pb.rect(11, 3, 22, 4, PAL.chairDark);
    }

    // Solid teal hoodie torso & steady anchored shoulders (no jagged vertical detachment)
    const ty = pose.torsoDy;
    const breathCol = pose.breathLift && ty === 0 ? PAL.hoodieHi : PAL.hoodie;

    if (11 + ty <= 19) {
        pb.rect(10, 11 + ty, 23, Math.min(19, 15 + ty), PAL.hoodie);
        pb.rect(12, 11 + ty, 13, 11 + ty, PAL.hoodieDark);
        pb.rect(20, 11 + ty, 21, 11 + ty, PAL.hoodieDark);

        const chestCol =
            pose.screenTheme === "green"
                ? PAL.hoodieGreen
                : pose.screenTheme === "alert"
                    ? PAL.hoodieAlert
                    : pose.screenTheme === "bright" || pose.screenTheme === "gold"
                        ? PAL.hoodieLit
                        : PAL.hoodieHi;
        pb.rect(13, 12 + ty, 20, 12 + ty, chestCol);
    }

    // Left shoulder & upper arm silhouette (x=9..10)
    if (12 + ty <= 19) {
        pb.rect(9, 12 + ty, 10, 19, PAL.hoodie);
        pb.rect(8, 13 + ty, 8, 19, PAL.hoodieDark);
        pb.set(9, 12 + ty, pose.typingPulseL ? PAL.hoodieLit : breathCol);
        pb.set(10, 12 + ty, pose.typingPulseL ? PAL.hoodieHi : PAL.hoodie);
    }

    // Right shoulder & upper arm silhouette (x=23..24)
    if (12 + ty <= 19) {
        pb.rect(23, 12 + ty, 24, 19, PAL.hoodie);
        pb.rect(25, 13 + ty, 25, 19, PAL.hoodieDark);
        pb.set(24, 12 + ty, pose.typingPulseR ? PAL.hoodieLit : breathCol);
        pb.set(23, 12 + ty, pose.typingPulseR ? PAL.hoodieHi : PAL.hoodie);
    }

    // Neck connecting torso to head
    if (10 + pose.headDy <= 18) {
        pb.rect(
            15 + pose.headDx,
            10 + pose.headDy,
            18 + pose.headDx,
            Math.min(18, 11 + ty),
            PAL.skinShade,
        );
    }
}

function drawHead(pb: PixelBuffer, pose: Pose): void {
    const ox = pose.headDx;
    const oy = pose.headDy;
    const tilt = pose.headTilt;
    const upShift = tilt === "up" ? -1 : 0;
    const downShift = tilt === "down" ? 1 : 0;

    // Warm subtle bounce light on chin (never glowing white)
    let chinCol: string = PAL.skinLit;
    if (pose.screenTheme === "green") chinCol = PAL.skinGreenLit;
    else if (pose.screenTheme === "alert") chinCol = PAL.skinAlertLit;
    else if (pose.screenTheme === "bright" || pose.screenTheme === "gold") chinCol = PAL.skinCoolLit;
    else if (pose.phonePos) chinCol = PAL.skinPhoneLit;

    // Over-Ear Headphone Band Arch
    pb.rect(14 + ox, 1 + oy, 19 + ox, 1 + oy, PAL.hpBand);
    pb.rect(15 + ox, 1 + oy, 18 + ox, 1 + oy, PAL.hpBandHi);
    pb.rect(12 + ox, 2 + oy, 13 + ox, 2 + oy, PAL.hpBand);
    pb.rect(20 + ox, 2 + oy, 21 + ox, 2 + oy, PAL.hpBand);
    pb.rect(11 + ox, 3 + oy, 11 + ox, 4 + oy, PAL.hpBand);
    pb.rect(22 + ox, 3 + oy, 22 + ox, 4 + oy, PAL.hpBand);

    // Rich neutral dark hair
    pb.rect(14 + ox, 2 + oy, 19 + ox, 2 + oy, PAL.hair);
    pb.rect(12 + ox, 3 + oy, 21 + ox, 4 + oy + downShift, PAL.hair);
    pb.rect(15 + ox, 2 + oy, 17 + ox, 2 + oy, PAL.hairHi);
    pb.rect(14 + ox, 3 + oy, 16 + ox, 3 + oy, PAL.hairHi);

    // Face Base (x=13+ox..20+ox)
    pb.rect(13 + ox, 5 + oy + upShift, 20 + ox, 8 + oy, PAL.skin);
    pb.rect(14 + ox, 9 + oy, 19 + ox, 9 + oy, PAL.skin);
    pb.rect(15 + ox, 10 + oy, 18 + ox, 10 + oy, chinCol);

    if (pose.phonePos) {
        pb.rect(19 + ox, 6 + oy, 20 + ox, 8 + oy, PAL.skinPhoneLit);
    }

    // Hair temples & bangs tufts
    pb.rect(12 + ox, 5 + oy, 12 + ox, 6 + oy, PAL.hair);
    pb.rect(21 + ox, 5 + oy, 21 + ox, 6 + oy, PAL.hair);
    pb.set(12 + ox, 7 + oy, PAL.skinShade);
    pb.set(21 + ox, 7 + oy, PAL.skinShade);

    if (tilt !== "up") {
        pb.set(13 + ox, 5 + oy + downShift, PAL.hair);
        pb.set(16 + ox, 5 + oy + downShift, PAL.hair);
        pb.set(20 + ox, 5 + oy + downShift, PAL.hair);
    }

    // Soft warm cheeks
    pb.set(13 + ox, 8 + oy + upShift, PAL.cheek);
    pb.set(20 + ox, 8 + oy + upShift, PAL.cheek);

    // Over-Ear Headphone Cups + Glowing LED Strips
    pb.rect(10 + ox, 5 + oy, 11 + ox, 8 + oy, PAL.hpCup);
    pb.rect(22 + ox, 5 + oy, 23 + ox, 8 + oy, PAL.hpCup);
    pb.set(11 + ox, 5 + oy, PAL.hpCupDark);
    pb.set(22 + ox, 5 + oy, PAL.hpCupDark);
    pb.set(11 + ox, 8 + oy, PAL.hpCupDark);
    pb.set(22 + ox, 8 + oy, PAL.hpCupDark);
    pb.rect(10 + ox, 6 + oy, 10 + ox, 7 + oy, pose.hpLedColor);
    pb.rect(23 + ox, 6 + oy, 23 + ox, 7 + oy, pose.hpLedColor);

    // Expressive 2x2 Eyes (strictly clamped inside face width [13+ox..20+ox] — zero overflow!)
    const eyeY = 6 + oy + upShift + downShift;
    const drawEye = (ex: number) => {
        const cx = clamp(ex, 13 + ox, 19 + ox);
        const mode = pose.eyeMode;
        if (mode === "closed" || mode === "happy") {
            pb.rect(cx, eyeY + 1, cx + 1, eyeY + 1, PAL.eyelid);
        } else if (mode === "sleepy") {
            pb.rect(cx, eyeY, cx + 1, eyeY, PAL.eyelid);
            pb.set(cx, eyeY + 1, PAL.eyeDark);
            pb.set(cx + 1, eyeY + 1, PAL.eyeDark);
        } else if (mode === "squint") {
            pb.rect(cx, eyeY + 1, cx + 1, eyeY + 1, PAL.eyeDark);
        } else if (mode === "wide") {
            pb.set(cx, eyeY, PAL.eyeWhite);
            pb.set(cx + 1, eyeY, PAL.eyeWhite);
            pb.set(cx, eyeY + 1, PAL.eyeWhite);
            pb.set(cx + 1, eyeY + 1, PAL.eyeDark);
        } else if (mode === "left" || mode === "far_left") {
            pb.set(cx, eyeY, PAL.eyeDark);
            pb.set(cx + 1, eyeY, PAL.eyeWhite);
            pb.set(cx, eyeY + 1, PAL.eyeDark);
            pb.set(cx + 1, eyeY + 1, PAL.eyeWhite);
        } else if (mode === "right") {
            pb.set(cx, eyeY, PAL.eyeWhite);
            pb.set(cx + 1, eyeY, PAL.eyeDark);
            pb.set(cx, eyeY + 1, PAL.eyeWhite);
            pb.set(cx + 1, eyeY + 1, PAL.eyeDark);
        } else if (mode === "up") {
            pb.set(cx, eyeY, PAL.eyeDark);
            pb.set(cx + 1, eyeY, PAL.eyeDark);
            pb.set(cx, eyeY + 1, PAL.eyeWhite);
            pb.set(cx + 1, eyeY + 1, PAL.eyeWhite);
        } else if (mode === "up_right") {
            pb.set(cx, eyeY, PAL.eyeWhite);
            pb.set(cx + 1, eyeY, PAL.eyeDark);
            pb.set(cx, eyeY + 1, PAL.eyeWhite);
            pb.set(cx + 1, eyeY + 1, PAL.eyeWhite);
        } else if (mode === "up_left") {
            pb.set(cx, eyeY, PAL.eyeDark);
            pb.set(cx + 1, eyeY, PAL.eyeWhite);
            pb.set(cx, eyeY + 1, PAL.eyeWhite);
            pb.set(cx + 1, eyeY + 1, PAL.eyeWhite);
        } else if (mode === "down") {
            pb.set(cx, eyeY, PAL.eyeWhite);
            pb.set(cx + 1, eyeY, PAL.eyeWhite);
            pb.set(cx, eyeY + 1, PAL.eyeDark);
            pb.set(cx + 1, eyeY + 1, PAL.eyeDark);
        } else if (mode === "down_right") {
            pb.set(cx, eyeY, PAL.eyeWhite);
            pb.set(cx + 1, eyeY, PAL.eyeWhite);
            pb.set(cx, eyeY + 1, PAL.eyeWhite);
            pb.set(cx + 1, eyeY + 1, PAL.eyeDark);
        } else if (mode === "down_left") {
            pb.set(cx, eyeY, PAL.eyeWhite);
            pb.set(cx + 1, eyeY, PAL.eyeWhite);
            pb.set(cx, eyeY + 1, PAL.eyeDark);
            pb.set(cx + 1, eyeY + 1, PAL.eyeWhite);
        } else {
            const glint =
                pose.screenTheme === "bright" || pose.screenTheme === "green"
                    ? PAL.eyeGlint
                    : PAL.eyeWhite;
            pb.set(cx, eyeY, glint);
            pb.set(cx + 1, eyeY, PAL.eyeDark);
            pb.set(cx, eyeY + 1, PAL.eyeDark);
            pb.set(cx + 1, eyeY + 1, PAL.eyeDark);
        }
    };
    drawEye(14 + ox);
    drawEye(18 + ox);

    // Mouth Expressions (strictly centered inside jaw)
    const my = 9 + oy + upShift;
    const mx = 16 + ox;
    switch (pose.mouthMode) {
        case "smile":
            pb.rect(mx, my, mx + 1, my, PAL.mouthSmile);
            pb.set(mx - 1, my - 1, PAL.cheek);
            pb.set(mx + 2, my - 1, PAL.cheek);
            break;
        case "grin":
            pb.rect(mx - 1, my, mx + 2, my, PAL.eyeWhite);
            pb.set(mx - 1, my - 1, PAL.cheek);
            pb.set(mx + 2, my - 1, PAL.cheek);
            break;
        case "yawn":
            pb.rect(mx, my - 1, mx + 1, my, PAL.mouthDark);
            break;
        case "oh":
        case "blow":
            pb.set(mx, my, PAL.mouthDark);
            pb.set(mx + 1, my, PAL.mouthSmile);
            break;
        case "sip":
            pb.rect(mx, my, mx + 1, my, PAL.mouthSmile);
            break;
        default:
            pb.rect(mx, my, mx + 1, my, PAL.mouth);
            break;
    }
}

function drawLeftArmPreset(pb: PixelBuffer, preset: ArmPreset, ty: number): void {
    switch (preset) {
        case "rest":
            return;

        case "behind_head":
            pb.rect(8, 9 + ty, 9, 13 + ty, PAL.hoodie);
            pb.rect(7, 8 + ty, 8, 10 + ty, PAL.hoodieHi);
            pb.rect(8, 7 + ty, 10, 7 + ty, PAL.hoodie);
            break;

        case "stretch_mid":
            pb.rect(8, 8 + ty, 9, 13 + ty, PAL.hoodie);
            pb.rect(7, 6 + ty, 8, 8 + ty, PAL.hoodieHi);
            pb.rect(7, 4 + ty, 8, 5 + ty, PAL.skin);
            break;

        case "stretch_high":
            pb.rect(8, 6 + ty, 9, 13 + ty, PAL.hoodie);
            pb.rect(8, 4 + ty, 9, 6 + ty, PAL.hoodieHi);
            pb.rect(8, 2 + ty, 9, 3 + ty, PAL.skin);
            pb.set(8, 2 + ty, PAL.skinLit);
            break;

        case "fist_low":
            pb.rect(7, 10 + ty, 8, 14 + ty, PAL.hoodie);
            pb.rect(7, 8 + ty, 8, 9 + ty, PAL.skin);
            pb.set(8, 9 + ty, PAL.skinShade);
            break;

        case "fist_high":
            pb.rect(7, 8 + ty, 8, 13 + ty, PAL.hoodie);
            pb.rect(7, 6 + ty, 8, 7 + ty, PAL.skin);
            pb.set(8, 7 + ty, PAL.skinShade);
            break;

        case "hold_book_low":
            pb.rect(7, 13 + ty, 9, 15 + ty, PAL.hoodie);
            pb.rect(6, 15 + ty, 7, 16 + ty, PAL.skin);
            break;

        case "hold_book_read":
            pb.rect(7, 12 + ty, 9, 14 + ty, PAL.hoodie);
            pb.rect(6, 12 + ty, 7, 13 + ty, PAL.skin);
            break;

        case "poke_plant":
            // Stops cleanly right beside succulent (x=6..7) so plant leaves stay crisp!
            pb.rect(7, 13 + ty, 9, 15 + ty, PAL.hoodie);
            pb.rect(6, 15 + ty, 7, 16 + ty, PAL.skin);
            pb.set(6, 16 + ty, PAL.skinLit);
            break;

        case "mist_plant":
            pb.rect(7, 12 + ty, 9, 14 + ty, PAL.hoodie);
            pb.rect(6, 13 + ty, 7, 14 + ty, PAL.skin);
            break;

        case "wrist_shake_a":
            pb.rect(7, 11 + ty, 9, 14 + ty, PAL.hoodie);
            pb.rect(6, 9 + ty, 7, 10 + ty, PAL.skin);
            break;

        case "wrist_shake_b":
            pb.rect(7, 11 + ty, 9, 14 + ty, PAL.hoodie);
            pb.rect(7, 9 + ty, 8, 10 + ty, PAL.skin);
            break;

        case "drum_up":
            pb.rect(7, 9 + ty, 9, 13 + ty, PAL.hoodie);
            pb.rect(7, 7 + ty, 8, 8 + ty, PAL.skin);
            break;

        case "drum_down":
            pb.rect(7, 11 + ty, 9, 14 + ty, PAL.hoodie);
            pb.rect(7, 10 + ty, 8, 11 + ty, PAL.skin);
            break;

        default:
            return;
    }
}

function drawRightArmPreset(pb: PixelBuffer, preset: ArmPreset, ty: number, pose: Pose): void {
    switch (preset) {
        case "rest":
            return;

        case "behind_head":
            pb.rect(24, 9 + ty, 25, 13 + ty, PAL.hoodie);
            pb.rect(25, 8 + ty, 26, 10 + ty, PAL.hoodieHi);
            pb.rect(23, 7 + ty, 25, 7 + ty, PAL.hoodie);
            break;

        case "stretch_mid":
            pb.rect(24, 8 + ty, 25, 13 + ty, PAL.hoodie);
            pb.rect(25, 6 + ty, 26, 8 + ty, PAL.hoodieHi);
            pb.rect(25, 4 + ty, 26, 5 + ty, PAL.skin);
            break;

        case "stretch_high":
            pb.rect(24, 6 + ty, 25, 13 + ty, PAL.hoodie);
            pb.rect(24, 4 + ty, 25, 6 + ty, PAL.hoodieHi);
            pb.rect(24, 2 + ty, 25, 3 + ty, PAL.skin);
            pb.set(25, 2 + ty, PAL.skinLit);
            break;

        case "chin_rest":
            pb.rect(23, 11 + ty, 25, 13 + ty, PAL.hoodie);
            pb.rect(20, 10 + ty, 23, 11 + ty, PAL.hoodieHi);
            pb.rect(18, 10 + ty, 20, 11 + ty, PAL.skin);
            pb.set(18, 10 + ty, PAL.skinLit);
            break;

        case "rub_eye_a":
            pb.rect(23, 9 + ty, 25, 13 + ty, PAL.hoodie);
            pb.rect(20, 8 + ty, 23, 9 + ty, PAL.hoodieHi);
            pb.rect(18, 7 + ty, 19, 8 + ty, PAL.skin);
            break;

        case "rub_eye_b":
            pb.rect(23, 9 + ty, 25, 13 + ty, PAL.hoodie);
            pb.rect(21, 8 + ty, 23, 9 + ty, PAL.hoodieHi);
            pb.rect(19, 7 + ty, 20, 8 + ty, PAL.skin);
            break;

        case "facepalm":
            pb.rect(23, 9 + ty, 25, 13 + ty, PAL.hoodie);
            pb.rect(20, 8 + ty, 23, 9 + ty, PAL.hoodieHi);
            pb.rect(17, 7 + ty, 19, 9 + ty, PAL.skin);
            pb.set(17, 7 + ty, PAL.skinShade);
            break;

        case "hp_tap_a":
            pb.rect(24, 9 + ty, 26, 13 + ty, PAL.hoodie);
            pb.rect(24, 7 + ty, 25, 8 + ty, PAL.skin);
            break;

        case "hp_tap_b":
            pb.rect(24, 8 + ty, 26, 13 + ty, PAL.hoodie);
            pb.rect(24, 6 + ty, 25, 7 + ty, PAL.skin);
            break;

        case "wave_a":
            pb.rect(25, 9 + ty, 26, 13 + ty, PAL.hoodie);
            pb.rect(25, 6 + ty, 26, 8 + ty, PAL.skin);
            break;

        case "wave_b":
            pb.rect(25, 9 + ty, 26, 13 + ty, PAL.hoodie);
            pb.rect(26, 6 + ty, 27, 8 + ty, PAL.skin);
            break;

        case "wipe_screen_a":
            pb.rect(24, 11 + ty, 26, 13 + ty, PAL.hoodie);
            pb.rect(21, 11 + ty, 23, 12 + ty, PAL.skin);
            pb.set(20, 12 + ty, PAL.eyeWhite);
            break;

        case "wipe_screen_b":
            pb.rect(24, 11 + ty, 26, 13 + ty, PAL.hoodie);
            pb.rect(22, 11 + ty, 24, 12 + ty, PAL.skin);
            pb.set(22, 12 + ty, PAL.eyeWhite);
            break;

        case "fist_low":
            pb.rect(25, 10 + ty, 26, 14 + ty, PAL.hoodie);
            pb.rect(25, 8 + ty, 26, 9 + ty, PAL.skin);
            pb.set(26, 9 + ty, PAL.skinShade);
            break;

        case "fist_high":
            pb.rect(25, 8 + ty, 26, 13 + ty, PAL.hoodie);
            pb.rect(25, 6 + ty, 26, 7 + ty, PAL.skin);
            pb.set(26, 7 + ty, PAL.skinShade);
            break;

        case "salute":
            pb.rect(24, 8 + ty, 26, 13 + ty, PAL.hoodie);
            pb.rect(22, 5 + ty, 24, 7 + ty, PAL.skin);
            break;

        case "reach_mug":
            pb.rect(24, 13 + ty, 26, 16 + ty, PAL.hoodie);
            pb.rect(26, 16 + ty, 27, 17 + ty, PAL.skin);
            break;

        case "lift_mug": {
            const hx = Math.round(pose.mugPos[0]) + 3;
            const hy = Math.round(pose.mugPos[1]) + 1;
            pb.rect(24, 12 + ty, 26, 15 + ty, PAL.hoodie);
            pb.rect(hx - 1, hy, hx, hy + 1, PAL.skin);
            break;
        }

        case "hold_mug_sip":
            pb.rect(24, 11 + ty, 26, 13 + ty, PAL.hoodie);
            pb.rect(21, 10 + ty, 23, 11 + ty, PAL.skin);
            break;

        case "hold_phone_low":
            pb.rect(24, 13 + ty, 26, 15 + ty, PAL.hoodie);
            pb.rect(26, 14 + ty, 27, 15 + ty, PAL.skin);
            break;

        case "hold_phone_read":
            pb.rect(24, 12 + ty, 26, 14 + ty, PAL.hoodie);
            pb.rect(26, 11 + ty, 27, 12 + ty, PAL.skin);
            break;

        case "hold_phone_scroll":
            pb.rect(24, 12 + ty, 26, 14 + ty, PAL.hoodie);
            pb.rect(26, 10 + ty, 27, 11 + ty, PAL.skin);
            break;

        case "pen_spin":
            pb.rect(24, 11 + ty, 26, 14 + ty, PAL.hoodie);
            pb.rect(25, 9 + ty, 26, 10 + ty, PAL.skin);
            break;

        case "stress_squeeze_a":
            pb.rect(24, 11 + ty, 26, 14 + ty, PAL.hoodie);
            pb.rect(25, 9 + ty, 26, 10 + ty, PAL.skin);
            break;

        case "stress_squeeze_b":
            pb.rect(24, 12 + ty, 26, 14 + ty, PAL.hoodie);
            pb.rect(25, 10 + ty, 26, 11 + ty, PAL.skin);
            break;

        case "snack_reach":
            pb.rect(24, 12 + ty, 26, 14 + ty, PAL.hoodie);
            pb.rect(24, 11 + ty, 25, 12 + ty, PAL.skin);
            break;

        case "snack_mouth":
            pb.rect(23, 11 + ty, 25, 13 + ty, PAL.hoodie);
            pb.rect(19, 10 + ty, 21, 11 + ty, PAL.skin);
            break;

        case "wrist_shake_a":
            pb.rect(24, 11 + ty, 26, 14 + ty, PAL.hoodie);
            pb.rect(25, 9 + ty, 26, 10 + ty, PAL.skin);
            break;

        case "wrist_shake_b":
            pb.rect(24, 11 + ty, 26, 14 + ty, PAL.hoodie);
            pb.rect(26, 9 + ty, 27, 10 + ty, PAL.skin);
            break;

        case "drum_up":
            pb.rect(24, 9 + ty, 26, 13 + ty, PAL.hoodie);
            pb.rect(25, 7 + ty, 26, 8 + ty, PAL.skin);
            break;

        case "drum_down":
            pb.rect(24, 11 + ty, 26, 14 + ty, PAL.hoodie);
            pb.rect(25, 10 + ty, 26, 11 + ty, PAL.skin);
            break;

        default:
            return;
    }
}

function drawDeskAndPlant(pb: PixelBuffer, pose: Pose): void {
    // Warm walnut desk tabletop (x=2..33, y=20)
    pb.rect(2, 20, 33, 20, PAL.deskWood);

    const bounce =
        pose.screenTheme === "green"
            ? PAL.deskGreen
            : pose.screenTheme === "alert"
                ? PAL.deskAlert
                : pose.screenTheme === "bright" || pose.screenTheme === "gold"
                    ? PAL.deskCool
                    : PAL.deskWood;
    pb.rect(10, 20, 23, 20, bounce);

    pb.rect(27, 20, 32, 20, PAL.deskWarm);
    pb.rect(3, 21, 32, 21, PAL.deskEdge);

    // Mini potted succulent cleanly separated at x=3..5 (1px gap from chair bolster at x=7!)
    pb.rect(3, 18, 5, 19, PAL.pot);
    pb.set(5, 19, PAL.potShade);
    const sw = pose.plantSway;
    pb.set(clamp(3 + sw, 2, 6), 17, PAL.plant);
    pb.set(4, 17, PAL.plantDark);
    pb.set(clamp(5 + sw, 2, 6), 17, PAL.plant);
    pb.set(clamp(4 + sw, 2, 6), 16, PAL.plantHi);

    if (pose.plantMistPhase > 0) {
        pb.set(2 + pose.plantMistPhase, 15, PAL.waterDrop);
        pb.set(3 + pose.plantMistPhase, 14, PAL.steamSoft);
    }
}

function drawLaptop(pb: PixelBuffer, pose: Pose): void {
    let rimGlow: string = pose.rimPulse ? PAL.laptopGlowBright : PAL.laptopGlow;

    if (pose.screenTheme === "bright") {
        rimGlow = PAL.laptopGlowBright;
    } else if (pose.screenTheme === "green") {
        rimGlow = PAL.laptopGlowGreen;
    } else if (pose.screenTheme === "gold") {
        rimGlow = PAL.laptopGlowGold;
    } else if (pose.screenTheme === "dim") {
        rimGlow = PAL.laptopGlowDim;
    } else if (pose.screenTheme === "alert") {
        rimGlow = PAL.laptopGlowAlert;
    } else if (pose.screenTheme === "purple") {
        rimGlow = PAL.laptopGlowPurple;
    }

    // Crisp outer aluminum bezel & top rim (full width x=10..23 so hoodie NEVER leaks at corners!)
    pb.rect(10, 13, 23, 13, PAL.laptopRim);
    pb.rect(12, 13, 21, 13, rimGlow);

    // Solid brushed aluminum laptop lid (clean original UI, NO logo)
    pb.rect(10, 14, 23, 18, PAL.laptopBody);
    // Subtle diagonal brushed-metal sheen so lid looks sleek and solid
    pb.rect(11, 15, 14, 15, PAL.laptopBodyHi);
    pb.rect(12, 16, 15, 16, PAL.laptopBodyHi);
    pb.rect(13, 17, 15, 17, PAL.laptopBodyHi);
    // Crisp beveled edges separating laptop cleanly from hoodie & chair
    pb.rect(10, 14, 10, 18, PAL.laptopBevel);
    pb.rect(11, 14, 22, 14, PAL.laptopBevel);
    pb.rect(23, 14, 23, 18, PAL.laptopShadow);

    // Laptop base & hinge resting flush on desk (x=9..24, y=19)
    pb.rect(9, 19, 24, 19, PAL.laptopBase);
    pb.rect(14, 19, 19, 19, PAL.laptopNotch);
}

function drawTeaMug(pb: PixelBuffer, pose: Pose): void {
    const mx = Math.round(pose.mugPos[0]);
    const my = Math.round(pose.mugPos[1]);

    // Solid terracotta mug (never writes null pixels)
    pb.rect(mx, my, mx + 2, my + 1, PAL.mugBody);
    if (!pose.mugTilted) {
        pb.rect(mx, my + 2, mx + 2, my + 2, PAL.mugBody);
        pb.set(mx + 2, my + 2, PAL.mugShade);
    } else {
        pb.rect(mx, my + 2, mx + 1, my + 2, PAL.mugBody);
        pb.set(mx - 1, my, PAL.mugRim);
    }
    pb.rect(mx, my, mx + 2, my, PAL.mugRim);
    pb.set(mx + 2, my + 1, PAL.mugShade);
    pb.set(mx + 3, my + 1, PAL.mugRim);

    // Soft staggered diagonal steam wisps (never forms a vertical stick/antenna!)
    const blow = pose.steamBlowOffset;
    const ph = pose.steamPhase;
    if (ph === 0) {
        pb.set(mx + blow, my - 1, PAL.steamSoft);
        pb.set(mx + 2 + blow, my - 2, PAL.steamFaint);
    } else if (ph === 1) {
        pb.set(mx + 1 + blow, my - 1, PAL.steamSoft);
    } else if (ph === 2) {
        pb.set(mx + 2 + blow, my - 1, PAL.steamSoft);
        pb.set(mx + blow, my - 2, PAL.steamFaint);
    } else if (ph === 3) {
        pb.set(mx + 1 + blow, my - 2, PAL.steamSoft);
    } else if (ph === 4) {
        pb.set(mx + blow, my - 1, PAL.steamFaint);
        pb.set(mx + 1 + blow, my - 3, PAL.steamFaint);
    } else {
        pb.set(mx + 2 + blow, my - 2, PAL.steamSoft);
    }
}

function drawPhone(pb: PixelBuffer, pos: Pt): void {
    const px = Math.round(pos[0]);
    const py = Math.round(pos[1]);
    pb.rect(px, py, px + 2, py + 3, PAL.phoneBody);
    pb.rect(px, py, px + 1, py + 2, PAL.phoneScreen);
    pb.set(px, py + 1, PAL.phoneGlow);
}

function drawNotebook(pb: PixelBuffer, pos: Pt, open: boolean, flip: number): void {
    const bx = Math.round(pos[0]);
    const by = Math.round(pos[1]);
    if (!open) {
        pb.rect(bx, by, bx + 2, by + 3, PAL.bookCover);
        pb.rect(bx, by, bx, by + 3, PAL.bookHi);
    } else {
        pb.rect(bx - 1, by, bx + 4, by + 3, PAL.bookCover);
        pb.rect(bx, by, bx + 1, by + 2, PAL.bookPage);
        pb.rect(bx + 2, by, bx + 3, by + 2, PAL.bookPageBright);
        if (flip > 0.05 && flip < 0.95) {
            const fx = Math.round(lerp(bx + 3, bx, flip));
            pb.set(fx, by - 1, PAL.bookPageBright);
        }
    }
}

function drawExtraProps(pb: PixelBuffer, pose: Pose): void {
    if (pose.penSpinPhase > 0) {
        const px = 26;
        const py = 8;
        if (pose.penSpinPhase === 1) {
            pb.rect(px - 1, py, px + 1, py, PAL.penBody);
            pb.set(px + 1, py, PAL.penTip);
        } else if (pose.penSpinPhase === 2) {
            pb.set(px - 1, py - 1, PAL.penBody);
            pb.set(px, py, PAL.penBody);
            pb.set(px + 1, py + 1, PAL.penTip);
        } else if (pose.penSpinPhase === 3) {
            pb.rect(px, py - 1, px, py + 1, PAL.penBody);
            pb.set(px, py - 1, PAL.penTip);
        } else {
            pb.set(px + 1, py - 1, PAL.penBody);
            pb.set(px, py, PAL.penBody);
            pb.set(px - 1, py + 1, PAL.penTip);
        }
    }

    if (pose.stressBallPhase > 0) {
        const sy = pose.stressBallPhase === 1 ? 8 : 9;
        pb.rect(25, sy, 26, sy, PAL.stressBall);
    }

    if (pose.snackPhase === 1) {
        pb.set(23, 10, PAL.snackBit);
    } else if (pose.snackPhase === 2) {
        pb.set(18, 9, PAL.snackBit);
    }
}

function drawStoryAccents(pb: PixelBuffer, pose: Pose): void {
    if (pose.sparkPhase === 1) {
        pb.set(27, 4, PAL.sparkGold);
        pb.set(26, 4, PAL.sparkWarm);
        pb.set(28, 4, PAL.sparkWarm);
        pb.set(27, 3, PAL.sparkWarm);
        pb.set(27, 5, PAL.sparkWarm);
    } else if (pose.sparkPhase === 2) {
        pb.set(27, 4, PAL.sparkGold);
        pb.set(26, 3, PAL.sparkWarm);
        pb.set(28, 3, PAL.sparkWarm);
        pb.set(26, 5, PAL.sparkWarm);
        pb.set(28, 5, PAL.sparkWarm);
    }

    if (pose.musicPhase === 1) {
        pb.set(27, 6, PAL.noteCyan);
        pb.set(27, 5, PAL.hpLedDim);
        pb.set(28, 5, PAL.noteCyan);
    } else if (pose.musicPhase === 2) {
        pb.set(28, 5, PAL.notePurple);
        pb.set(28, 4, PAL.noteCyan);
        pb.set(29, 4, PAL.notePurple);
    } else if (pose.musicPhase === 3) {
        pb.set(27, 4, PAL.noteCyan);
        pb.set(28, 3, PAL.notePurple);
        pb.set(29, 3, PAL.noteCyan);
    } else if (pose.musicPhase === 4) {
        pb.set(29, 2, PAL.noteCyan);
    }

    if (pose.zzzPhase > 0) {
        const zBaseY = 6 - pose.zzzPhase;
        const zCol = pose.zzzPhase < 3 ? PAL.zzzBright : PAL.zzzDim;
        pb.rect(26, zBaseY, 27, zBaseY, zCol);
        pb.set(26, zBaseY + 1, zCol);
        pb.rect(26, zBaseY + 2, 27, zBaseY + 2, zCol);
    }

    if (pose.puffPhase > 0) {
        const px = 21 + pose.puffPhase;
        const py = pose.mugHeld ? 9 : 11 - Math.floor(pose.puffPhase / 2);
        pb.set(px, py, PAL.puff);
        if (pose.puffPhase < 3) pb.set(px + 1, py, PAL.steamSoft);
    }

    if (pose.checkPhase === 1) {
        pb.set(29, 5, PAL.checkGreen);
        pb.set(30, 6, PAL.checkGreen);
        pb.set(31, 5, PAL.checkGreen);
        pb.set(32, 4, PAL.checkGreen);
    } else if (pose.checkPhase === 2) {
        pb.set(29, 4, PAL.checkGreen);
        pb.set(30, 5, PAL.checkGreen);
        pb.set(31, 4, PAL.checkGreen);
        pb.set(32, 3, PAL.checkGreenBright);
    }

    if (pose.alertPhase === 1) {
        pb.rect(28, 3, 28, 4, PAL.alertRed);
        pb.set(28, 6, PAL.alertRed);
    } else if (pose.alertPhase === 2) {
        pb.rect(28, 2, 28, 3, PAL.alertRed);
        pb.set(28, 5, PAL.alertRed);
    }
}

export function renderPose(pose: Pose): Frame {
    const pb = new PixelBuffer();

    // 1. Back layers: chair, hoodie torso & head
    drawChairAndTorso(pb, pose);
    drawHead(pb, pose);

    // 2. Desk, succulent plant & resting mug
    drawDeskAndPlant(pb, pose);
    if (!pose.mugHeld) {
        drawTeaMug(pb, pose);
    }

    // 3. Anatomical arms (cleanly above/beside desk & always behind laptop)
    drawLeftArmPreset(pb, pose.leftArm, pose.torsoDy);
    drawRightArmPreset(pb, pose.rightArm, pose.torsoDy, pose);

    // 4. Laptop drawn over torso, ducking head & arms so it NEVER clips or breaks
    drawLaptop(pb, pose);

    // 5. Held props (positioned cleanly outside or above the laptop lid)
    if (pose.mugHeld) {
        drawTeaMug(pb, pose);
    }
    if (pose.phonePos) {
        drawPhone(pb, pose.phonePos);
    }
    if (pose.bookPos) {
        drawNotebook(pb, pose.bookPos, pose.bookOpen, pose.bookFlip);
    }
    drawExtraProps(pb, pose);

    // 6. Floating story accents
    drawStoryAccents(pb, pose);

    return pb.toFrame();
}

// ---------------------------------------------------------------------------
// Public API: Randomized Prebuilt Loop + Infinite Live Frame Stream
// ---------------------------------------------------------------------------

export function generateFrames(frameCount = DEFAULT_STORY_FRAMES, seed?: number): Frame[] {
    const director = new StoryDirector(seed);
    const frames: Frame[] = [];
    const outroStart = Math.max(0, frameCount - 10);

    for (let i = 0; i < frameCount; i++) {
        if (i === outroStart) {
            director.forceCalmOutro(frameCount - i);
        }
        frames.push(renderPose(director.step()));
    }

    return frames;
}

export function createLiveStory(seed?: number): () => Frame {
    const director = new StoryDirector(seed);
    return () => renderPose(director.step());
}

export const FRAMES: Frame[] = generateFrames(DEFAULT_STORY_FRAMES);
export const CODER_LIFE_TOKEN_FRAMES: Frame[] = FRAMES;