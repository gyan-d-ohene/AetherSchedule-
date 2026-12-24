import { create } from "zustand";

type Theme = "light" | "dark";

interface UiState {
  theme: Theme;
  sidebarCollapsed: boolean;
  localeMenuOpen: boolean;
  setTheme: (t: Theme) => void;
  toggleSidebar: () => void;
}

function initialTheme(): Theme {
  const stored = localStorage.getItem("aether.theme") as Theme | null;
  if (stored === "light" || stored === "dark") return stored;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyTheme(theme: Theme) {
  document.documentElement.classList.toggle("dark", theme === "dark");
}

export const useUiStore = create<UiState>((set, get) => ({
  theme: initialTheme(),
  sidebarCollapsed: localStorage.getItem("aether.sidebar") === "collapsed",
  localeMenuOpen: false,
  setTheme: (theme) => {
    localStorage.setItem("aether.theme", theme);
    applyTheme(theme);
    set({ theme });
  },
  toggleSidebar: () => {
    const next = !get().sidebarCollapsed;
    localStorage.setItem("aether.sidebar", next ? "collapsed" : "open");
    set({ sidebarCollapsed: next });
  },
}));

applyTheme(useUiStore.getState().theme);
