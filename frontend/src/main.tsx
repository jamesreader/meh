import "./nav/idle"; // first: it sees every press before any screen does
import "./player/loading"; // next: the loading screen keeps its presses from the screen under it
import { init } from "@noriginmedia/norigin-spatial-navigation";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./styles.css";

init({ debug: false, visualDebug: false, throttle: 60 });

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
