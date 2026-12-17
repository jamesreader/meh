import "./nav/idle"; // first: it sees every press before any screen does
import "./player/loading"; // next: the loading screen keeps its presses from the screen under it
import "./nav/frames"; // how smooth the slides are on the TV (mehd logs it)
import { init } from "@noriginmedia/norigin-spatial-navigation";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./styles.css";

// Rows and pages move by transform (nav/slide.ts): measure where things are on screen, so Down
// lands on the card under the one you're on, wherever each row has slid to.
init({ debug: false, visualDebug: false, throttle: 60, useGetBoundingClientRect: true });

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
