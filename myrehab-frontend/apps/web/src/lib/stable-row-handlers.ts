/**
 * ONE SET OF HANDLERS PER EXERCISE ROW, THE SAME OBJECT EVERY RENDER (FE-4 / N9).
 *
 * ExerciseRow is memoized so a change elsewhere on the plan screen does not
 * re-render every row, but the workspace handed each row fresh inline arrows
 * (onDelete, onEditDose, onMove {up, down}, onRemoveVideo, onVideoConfirmed,
 * onConfirmDraft) and a fresh mediaScope object on every
 * render, so the memo never held: every keystroke in any editor re-rendered
 * every row. The handlers here are created once per row path and call the
 * workspace's LATEST actions through `latest()`, so they stay correct after an
 * edit without changing identity.
 */
import type { MediaConfirmed } from "@/lib/job-contract";

export type RowActions = {
  confirmDraft: (path: string) => unknown;
  remove: (phaseIndex: number, exerciseIndex: number) => unknown;
  editDose: (phaseIndex: number, exerciseIndex: number, patch: Record<string, unknown>) => Promise<boolean>;
  move: (phaseIndex: number, exerciseIndex: number, delta: -1 | 1) => unknown;
  removeVideo: (phaseIndex: number, exerciseIndex: number) => unknown;
  videoConfirmed: (phaseIndex: number, exerciseIndex: number, confirmed: MediaConfirmed) => void;
};

export type RowHandlers = {
  confirmDraft: () => void;
  remove: () => void;
  editDose: (patch: Record<string, unknown>) => Promise<boolean>;
  removeVideo: () => void;
  videoConfirmed: (confirmed: MediaConfirmed) => void;
  /** The move control for what this row can do: up, down, both, or nothing. */
  move: (canUp: boolean, canDown: boolean) => { up?: () => void; down?: () => void } | undefined;
};

export function createRowHandlerCache(latest: () => RowActions): (phaseIndex: number, exerciseIndex: number) => RowHandlers {
  const cache = new Map<string, RowHandlers>();
  return (phaseIndex, exerciseIndex) => {
    const path = `phases.${phaseIndex}.exercises.${exerciseIndex}`;
    const held = cache.get(path);
    if (held) return held;
    const up = () => void latest().move(phaseIndex, exerciseIndex, -1);
    const down = () => void latest().move(phaseIndex, exerciseIndex, 1);
    const moves = { both: { up, down }, up: { up }, down: { down } };
    const handlers: RowHandlers = {
      confirmDraft: () => void latest().confirmDraft(path),
      remove: () => void latest().remove(phaseIndex, exerciseIndex),
      editDose: (patch) => latest().editDose(phaseIndex, exerciseIndex, patch),
      removeVideo: () => void latest().removeVideo(phaseIndex, exerciseIndex),
      videoConfirmed: (confirmed) => latest().videoConfirmed(phaseIndex, exerciseIndex, confirmed),
      move: (canUp, canDown) => (canUp && canDown ? moves.both : canUp ? moves.up : canDown ? moves.down : undefined),
    };
    cache.set(path, handlers);
    return handlers;
  };
}
