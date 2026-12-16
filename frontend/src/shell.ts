/**
 * True inside the native shell (shell/, PLAN.md Phase 2), which loads the UI with ?shell=1. There
 * the video plays in the same window, under this page: the player screen goes see-through and the
 * remote's keys come here even while a movie plays.
 */
export const SHELL = new URLSearchParams(window.location.search).has("shell");
