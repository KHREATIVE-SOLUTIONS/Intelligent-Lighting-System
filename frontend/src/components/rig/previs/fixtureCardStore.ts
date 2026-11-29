/**
 * The fixture picked in the 3D view, for its fixture card. One small store,
 * written on a click and nothing else, so neither the page nor the scene
 * re-renders while the view runs: only the card reads it.
 */
import { create } from 'zustand';

export interface FixtureCardPick {
  fixtureId: number;
  /** Where the click was, in pixels from the top left of the view. */
  x: number;
  y: number;
}

interface FixtureCardState {
  pick: FixtureCardPick | null;
  open: (pick: FixtureCardPick) => void;
  close: () => void;
}

export const useFixtureCardStore = create<FixtureCardState>((set) => ({
  pick: null,
  open: (pick) => set({ pick }),
  close: () => set({ pick: null }),
}));
