/**
 * Physics, timing presets, and sub-cell octant animation engine for Julius terminal.
 * Ported from high-performance one-cell octant mechanics.
 */

// Masks use row-major bits in a 2x4 grid. Unicode reuses these older glyphs
// instead of duplicating them in the otherwise mask-ordered octant block (0x1cd00).
const OCTANTS = new Map<number, string>([
  [0x00, " "],
  [0x01, "\u{1cea8}"],
  [0x02, "\u{1ceab}"],
  [0x03, "\u{1fb82}"],
  [0x05, "\u2598"],
  [0x0a, "\u259d"],
  [0x0f, "\u2580"],
  [0x14, "\u{1fbe6}"],
  [0x28, "\u{1fbe7}"],
  [0x3f, "\u{1fb85}"],
  [0x40, "\u{1cea3}"],
  [0x50, "\u2596"],
  [0x55, "\u258c"],
  [0x5a, "\u259e"],
  [0x5f, "\u259b"],
  [0x80, "\u{1cea0}"],
  [0xa0, "\u2597"],
  [0xa5, "\u259a"],
  [0xaa, "\u2590"],
  [0xaf, "\u259c"],
  [0xc0, "\u2582"],
  [0xf0, "\u2584"],
  [0xf5, "\u2599"],
  [0xfa, "\u259f"],
  [0xfc, "\u2586"],
  [0xff, "\u2588"],
]);

export function octantGlyph(mask: number): string {
  return (
    OCTANTS.get(mask) ??
    String.fromCodePoint(0x1cd00 + mask - [...OCTANTS.keys()].filter((value) => value < mask).length)
  );
}

export interface MotionPace {
  initial: number;
  final: number;
  after: number;
  duration: number;
}

export interface OneCellMotion {
  frames: string[];
  interval: number;
  levels?: number[];
  intro?: Pick<OneCellMotion, "frames" | "interval" | "levels">;
  once?: boolean;
  pace?: MotionPace;
}

export function oneCellFrame(animation: OneCellMotion, rawElapsed: number): {
  glyph: string;
  level: number;
  complete: boolean;
} {
  const elapsed = Math.max(0, Number.isFinite(rawElapsed) ? rawElapsed : 0);
  const introDuration = animation.intro ? animation.intro.frames.length * animation.intro.interval : 0;
  const intro = Boolean(animation.intro && elapsed < introDuration);
  const clip = intro ? animation.intro! : animation;
  const pace = animation.pace;
  const progress = pace ? Math.max(0, Math.min(1, (elapsed - pace.after) / pace.duration)) : 0;

  // Integrate the changing rate so slowing down does not jump or restart the motion.
  const time = intro
    ? elapsed
    : !pace
      ? elapsed - introDuration
      : (elapsed - introDuration) * pace.initial +
        (pace.final - pace.initial) *
          (pace.duration * (progress ** 3 - (progress ** 4) / 2) + Math.max(0, elapsed - pace.after - pace.duration));

  const numFrames = clip.frames.length;
  if (numFrames === 0) {
    return { glyph: " ", level: 1, complete: true };
  }

  // Keep cycle boundaries exact when individual frame intervals are fractional.
  const frame = Math.floor((time * numFrames) / (clip.interval * numFrames));
  const rawIndex = !intro && animation.once
    ? Math.min(frame, numFrames - 1)
    : ((frame % numFrames) + numFrames) % numFrames;
  const index = Math.max(0, Math.min(numFrames - 1, rawIndex));

  return {
    glyph: clip.frames[index] ?? "⠋",
    level: clip.levels?.[index] ?? 1,
    complete: !intro && !!animation.once && frame >= numFrames - 1,
  };
}

export const WORK_PACE: MotionPace = { initial: 1.2, final: 0.96, after: 30000, duration: 30000 };

const lower = [2, 3, 5, 7, 6, 4];

export const BLOCK_LOW_COMET: OneCellMotion = {
  frames: lower.flatMap((point, index, path) => {
    const leading = (1 << point) | (1 << path[(index + 5) % 6]!);
    const full = leading | (1 << path[(index + 4) % 6]!);
    return [full, full, full, leading, leading].map(octantGlyph);
  }),
  interval: 40,
  pace: WORK_PACE,
};

export const BLOCK_SOFT_SWEEP: OneCellMotion = {
  frames: [0x14, 0x14, 0x14, 0x1c, 0x3c, 0x38, 0x28, 0x28, 0x28, 0x38, 0x3c, 0x1c].map(octantGlyph),
  interval: 100,
  pace: WORK_PACE,
};

export const BLOCK_SOFT_SLIDE: OneCellMotion = {
  frames: [0x14, 0x14, 0x14, 0x14, 0x14, 0x28, 0x28, 0x28, 0x28, 0x28].map(octantGlyph),
  interval: 100,
  levels: [0.55, 0.85, 1, 0.85, 0.55, 0.55, 0.85, 1, 0.85, 0.55],
};

export const MotionPresets = {
  ENTER_DURATION_MS: 220,    // 220 ms
  SETTLE_DURATION_MS: 160,   // 160 ms
  FADE_DURATION_MS: 120,     // 120 ms
  BREATHE_CYCLE_MS: 1400,    // 1400 ms loop
  BREATHE_MIN_OPACITY: 0.35,
  BREATHE_MAX_OPACITY: 1.0,
} as const;

export function isReducedMotion(): boolean {
  const envVal = (process.env.JULIUS_REDUCE_MOTION || '').toLowerCase().trim();
  return ['1', 'true', 'yes', 'on'].includes(envVal);
}
