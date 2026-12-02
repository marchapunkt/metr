import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/jetbrains-mono";
import "@fontsource-variable/inter-tight";
import "./theme/tokens.css";
import "./theme/mqtt-themes.css";
import "./styles.css";
import "./theme/stil-offen.css";
import "./theme/stil-kacheln.css";
import "./theme/tiefe-werte.css";   // Wirkung: Werte aus dem Designsystem (data-wirkung), Regeln in tiefe.css
import "./tiefe.css";
import { App } from "./App";
import { eigenesThemeStarten } from "./darstellung";

// Darstellung: das Theme setzt das Skript in index.html vor dem ersten Rendern (Schlüssel metr.theme); hier nur die Grundgröße
try {
  const g = localStorage.getItem("shell.groesse"); if (g) document.documentElement.setAttribute("data-groesse", g);
} catch { /* Standard */ }
eigenesThemeStarten();   // gewähltes eigenes Theme mit der aktuellen Ableitung (das Skript in index.html nutzt den Zwischenstand)
createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
