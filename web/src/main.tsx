import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/jetbrains-mono";
import "@fontsource-variable/inter-tight";
import "./theme/tokens.css";
import "./theme/mqtt-themes.css";
import "./styles.css";
import "./theme/style-open.css";
import "./theme/style-tiles.css";
import "./theme/depth-values.css";   // finish: values from the design system (data-finish), rules in depth.css
import "./depth.css";
import { App } from "./App";
import { startCustomTheme } from "./appearance";

// Appearance: the script in index.html sets the theme before the first render (key metr.theme); here only the base size
try {
  const g = localStorage.getItem("shell.size"); if (g) document.documentElement.setAttribute("data-size", g);
} catch { /* default */ }
startCustomTheme();   // start the selected custom theme with the current derivation (the script in index.html uses the cached state)
createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
