import tkinter as tk
from typing import Callable, Optional
from src.core.reasoning.intent_classifier import Intent

BG_BASE    = "#0d0d14"
BG_MANTLE  = "#13131e"
BG_CRUST   = "#090910"
BG_SURFACE = "#1c1c2a"

FG_TEXT    = "#e8e8f0"
FG_SUBTEXT = "#8888a0"

COLOR_BLUE   = "#5b9cf6"
COLOR_PURPLE = "#9b6ef7"
COLOR_GREEN  = "#3ddc84"
COLOR_RED    = "#e8607a"
COLOR_YELLOW = "#f5c842"
COLOR_CYAN   = "#3dd6f5"

CHIP_INTENTS = [
    ("/diagnose", Intent.DIAGNOSE, COLOR_YELLOW),
    ("/solve", Intent.SOLVE, COLOR_PURPLE),
    ("/explain", Intent.EXPLAIN, COLOR_BLUE),
    ("/summarize", Intent.SUMMARIZE, COLOR_GREEN),
    ("/understand", Intent.UNDERSTAND, COLOR_CYAN),
]

class CommandBarWindow:
    """Spotlight-style floating Quick Command Bar for keyboard-initiated queries."""

    def __init__(self, master_root: tk.Tk, on_submit: Callable[[str, Optional[str]], None], on_cancel: Optional[Callable[[], None]] = None):
        self.master = master_root
        self.on_submit = on_submit
        self.on_cancel = on_cancel

        self.window = tk.Toplevel(self.master)
        self.window.title("Screen Aware Ai — Quick Command")
        self.window.overrideredirect(True)
        self.window.wm_attributes("-topmost", True)
        self.window.configure(bg=BG_BASE)
        self.window.config(
            highlightbackground=COLOR_BLUE,
            highlightcolor=COLOR_PURPLE,
            highlightthickness=1,
        )

        self.width = 580
        self.height = 92
        self._is_visible = False

        self._build_ui()
        self.window.withdraw()

    def _build_ui(self):
        # 1. Top container: Icon + Entry + Close
        top_frame = tk.Frame(self.window, bg=BG_BASE)
        top_frame.pack(fill=tk.X, padx=12, pady=(10, 4))

        # Icon
        self.icon_lbl = tk.Label(
            top_frame, text="⚡", bg=BG_BASE, fg=COLOR_YELLOW,
            font=("Segoe UI", 12, "bold")
        )
        self.icon_lbl.pack(side=tk.LEFT, padx=(0, 8))

        # Entry Field
        self.entry = tk.Entry(
            top_frame,
            bg=BG_MANTLE, fg=FG_TEXT,
            insertbackground=COLOR_BLUE,
            font=("Segoe UI", 11),
            relief=tk.FLAT,
            bd=0,
            highlightthickness=1,
            highlightbackground=BG_SURFACE,
            highlightcolor=COLOR_BLUE,
        )
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=4, padx=(0, 8))

        # Placeholder binding
        self._placeholder = "Ask screen context or type /intent (e.g., /diagnose)..."
        self._has_placeholder = True
        self._set_placeholder()

        self.entry.bind("<FocusIn>", self._on_entry_focus_in)
        self.entry.bind("<FocusOut>", self._on_entry_focus_out)
        self.entry.bind("<KeyPress>", self._on_entry_keypress)
        self.entry.bind("<Return>", self._on_return)
        self.entry.bind("<Tab>", self._on_tab_cycle)
        self.entry.bind("<Escape>", lambda e: self.hide(canceled=True))
        self.window.bind("<Escape>", lambda e: self.hide(canceled=True))
        self._chip_cycle_idx = -1

        # Close button
        close_btn = tk.Button(
            top_frame, text="✕", bg=BG_BASE, fg=FG_SUBTEXT,
            activebackground=COLOR_RED, activeforeground=BG_CRUST,
            bd=0, font=("Segoe UI", 9), cursor="hand2",
            padx=6, pady=0, command=lambda: self.hide(canceled=True)
        )
        close_btn.pack(side=tk.RIGHT)

        # 2. Chips container: Quick Intents
        chips_frame = tk.Frame(self.window, bg=BG_BASE)
        chips_frame.pack(fill=tk.X, padx=12, pady=(2, 8))

        lbl_hint = tk.Label(
            chips_frame, text="Quick:", bg=BG_BASE, fg=FG_SUBTEXT,
            font=("Segoe UI", 8)
        )
        lbl_hint.pack(side=tk.LEFT, padx=(0, 6))

        for chip_text, intent_val, chip_color in CHIP_INTENTS:
            btn = tk.Button(
                chips_frame, text=chip_text,
                bg=BG_SURFACE, fg=chip_color,
                activebackground=chip_color, activeforeground=BG_CRUST,
                bd=0, font=("Segoe UI", 8, "bold"),
                cursor="hand2", padx=6, pady=1,
                command=lambda ct=chip_text, iv=intent_val: self._on_chip_clicked(ct, iv)
            )
            btn.pack(side=tk.LEFT, padx=3)
            self._bind_chip_hover(btn, chip_color)

        # Esc hint on far right of chips frame
        esc_hint = tk.Label(
            chips_frame, text="[Esc] close", bg=BG_BASE, fg=FG_SUBTEXT,
            font=("Segoe UI", 8)
        )
        esc_hint.pack(side=tk.RIGHT, padx=4)

    def _bind_chip_hover(self, btn: tk.Button, hover_color: str):
        btn.bind("<Enter>", lambda e: btn.config(bg=hover_color, fg=BG_CRUST))
        btn.bind("<Leave>", lambda e: btn.config(bg=BG_SURFACE, fg=hover_color))

    def _set_placeholder(self):
        self._has_placeholder = True
        self.entry.delete(0, tk.END)
        self.entry.insert(0, self._placeholder)
        self.entry.config(fg=FG_SUBTEXT)

    def _on_entry_focus_in(self, event):
        if self._has_placeholder:
            self.entry.delete(0, tk.END)
            self.entry.config(fg=FG_TEXT)
            self._has_placeholder = False

    def _on_entry_keypress(self, event):
        # Safety net: if user starts typing before FocusIn fired, clear placeholder immediately
        if self._has_placeholder and event.keysym not in ("Escape", "Return", "Tab", "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R"):
            self.entry.delete(0, tk.END)
            self.entry.config(fg=FG_TEXT)
            self._has_placeholder = False

    def _on_tab_cycle(self, event):
        """Cycle through quick-intent slash prefixes on Tab."""
        self._chip_cycle_idx = (self._chip_cycle_idx + 1) % len(CHIP_INTENTS)
        prefix = CHIP_INTENTS[self._chip_cycle_idx][0] + " "
        self._has_placeholder = False
        self.entry.delete(0, tk.END)
        self.entry.insert(0, prefix)
        self.entry.config(fg=FG_TEXT)
        self.entry.icursor(tk.END)
        return "break"

    def _on_entry_focus_out(self, event):
        if not self.entry.get().strip():
            self._set_placeholder()

    def _on_chip_clicked(self, chip_text: str, intent_val: str):
        """Immediately submits the selected intent."""
        self.hide(canceled=False)
        if self.on_submit:
            self.on_submit(chip_text, intent_val)

    def _on_return(self, event):
        if self._has_placeholder:
            return
        query = self.entry.get().strip()
        if not query:
            return

        self.hide(canceled=False)

        # Parse command or chip prefix
        matched_intent = None
        cleaned_query = query
        for chip_text, intent_val, _ in CHIP_INTENTS:
            if query.lower().startswith(chip_text):
                matched_intent = intent_val
                cleaned_query = query[len(chip_text):].strip()
                if not cleaned_query:
                    cleaned_query = chip_text
                break

        if self.on_submit:
            self.on_submit(cleaned_query, matched_intent)

    def show(self):
        """Center the command bar horizontally and place in upper quadrant."""
        sw = self.master.winfo_screenwidth()
        sh = self.master.winfo_screenheight()
        x = (sw - self.width) // 2
        y = max(60, sh // 5)

        self.window.geometry(f"{self.width}x{self.height}+{x}+{y}")
        self._chip_cycle_idx = -1
        self._set_placeholder()

        self.window.deiconify()
        self.window.lift()
        self.window.attributes("-topmost", True)
        self.window.update_idletasks()

        # Force foreground placement & keyboard focus on Windows
        import os
        if os.name == 'nt':
            try:
                import ctypes
                user32 = ctypes.windll.user32
                hwnd = user32.GetParent(self.window.winfo_id())
                if not hwnd:
                    hwnd = self.window.winfo_id()
                user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
                user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

        self.entry.focus_force()
        self._is_visible = True

    def hide(self, canceled: bool = False):
        """Hide the command bar."""
        if not self._is_visible:
            return
        self._is_visible = False
        self.window.withdraw()
        if canceled and self.on_cancel:
            self.on_cancel()
