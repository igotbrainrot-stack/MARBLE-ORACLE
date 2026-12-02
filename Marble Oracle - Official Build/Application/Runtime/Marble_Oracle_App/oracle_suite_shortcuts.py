"""Suite-wide keyboard shortcuts and the accessible shortcut-reference window.

The overlay's own Control+K palette is deliberately left alone. Shortcuts
never take control away from a text-entry widget.
"""
from __future__ import annotations

import tkinter as tk

TABS = ('tab_home', 'tab_oggcultist', 'tab_eidolith', 'tab_augurspex',
        'tab_overcast', 'tab_passphrase', 'tab_touch_type')
WORKSPACE_NAMES = ('Home', 'Oggcultist', 'Eidolith', 'Augurspex', 'Overcast', 'Passphrase', 'Touch Type')
ROWS = (
    ('Across Marble Oracle', ('Ctrl+1…7', 'Switch workspace'), ('Ctrl+,', 'Appearance'),
     ('Ctrl+/', 'Keyboard shortcut guide'), ('F1', 'Welcome guide')),
    ('Home', ('Tab / Shift+Tab', 'Navigate dashboard controls'), ('Enter / Space', 'Activate focused control'),
     ('N', 'Next Latin word'), ('T', 'Deal again'), ('E', 'Change Latin reading'),
     ('V', 'Change colour grade'), ('F', 'Full screen'), ('M', 'Change housing')),
    ('Eidolith', ('Escape', 'Return to Home'), ('Space', 'Player play/pause when focused')),
    ('Overcast', ('Ctrl+K', 'Overcast command palette'), ('F5', 'Refresh feeds'),
     ('Esc', 'Cancel active work or return Home')),
    ('Others', ('Tab / Shift+Tab', 'Navigate controls'), ('Enter / Space', 'Activate focused control'),
     ('Escape', 'Close a dialog or return Home')),
)


def editing(widget):
    try:
        return widget is not None and widget.winfo_class() in (
            'Entry', 'TEntry', 'Text', 'TCombobox', 'Combobox', 'Spinbox', 'TSpinbox')
    except tk.TclError:
        return False


def shortcut(app, action):
    """Execute a suite shortcut, or ignore it while a text field is focused."""
    if editing(app.root.focus_get()):
        return None
    if action == 'appearance':
        app.scene.act('appearance')
    elif action == 'shortcuts':
        show(app.root)
    elif action in TABS:
        app.scene.act(action)
    return 'break'


def install(app):
    root = app.root
    for index, action in enumerate(TABS, start=1):
        root.bind(f'<Control-Key-{index}>', lambda _e, tab=action: shortcut(app, tab), add='+')
    root.bind('<Control-comma>', lambda _e: shortcut(app, 'appearance'), add='+')
    root.bind('<Control-slash>', lambda _e: shortcut(app, 'shortcuts'), add='+')


def show(root):
    old = getattr(root, '_marble_shortcut_window', None)
    if old is not None:
        try:
            if old.winfo_exists():
                old.deiconify()
                old.lift()
                old.focus_set()
                return old
        except tk.TclError:
            pass
    import oracle_appearance as appearance
    from oggcultist_design_system import COLOR as c
    win = tk.Toplevel(root, bg=c['canvas'])
    root._marble_shortcut_window = win
    win.title('Keyboard shortcuts — Marble Oracle')
    win.transient(root)
    win.geometry('560x510')
    win.minsize(420, 360)
    pane = tk.Canvas(win, bg=c['canvas'], highlightthickness=0)
    scrollbar = tk.Scrollbar(win, orient='vertical', command=pane.yview)
    pane.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side='right', fill='y')
    pane.pack(side='left', fill='both', expand=True)
    body = tk.Frame(pane, bg=c['canvas'])
    body_id = pane.create_window(0, 0, anchor='nw', window=body)
    body.bind('<Configure>', lambda _e: pane.configure(scrollregion=pane.bbox('all')))
    pane.bind('<Configure>', lambda e: pane.itemconfigure(body_id, width=e.width))
    tk.Label(body, text='Keyboard shortcuts', bg=c['canvas'], fg=c['text'],
             font=(appearance.family(), 20, 'bold'), anchor='w').pack(fill='x', padx=20, pady=(18, 4))
    tk.Label(body, text='Shortcuts are disabled while you type in an input field.',
             bg=c['canvas'], fg=c['text_2'], font=(appearance.family(), 10),
             anchor='w').pack(fill='x', padx=20, pady=(0, 12))
    for group, *bindings in ROWS:
        tk.Label(body, text=group, bg=c['canvas'], fg=c['accent'], anchor='w',
                 font=(appearance.family(), 12, 'bold')).pack(fill='x', padx=20, pady=(15, 5))
        for key, meaning in bindings:
            line = tk.Frame(body, bg=c['raised'])
            line.pack(fill='x', padx=20, pady=2)
            tk.Label(line, text=key, bg=c['raised'], fg=c['text'], width=18, anchor='w',
                     font=(appearance.family(), 10, 'bold')).pack(side='left', padx=9, pady=7)
            tk.Label(line, text=meaning, bg=c['raised'], fg=c['text_2'], anchor='w',
                     font=(appearance.family(), 10)).pack(side='left', padx=5)
    def close(_e=None):
        root._marble_shortcut_window = None
        win.destroy()
    win.bind('<Escape>', close)
    win.protocol('WM_DELETE_WINDOW', close)
    win.bind('<MouseWheel>', lambda e: pane.yview_scroll(-1 if e.delta>0 else 1, 'units'))
    win.update_idletasks()
    try:
        win.geometry(f'+{max(0,root.winfo_rootx() + 30)}+{max(0,root.winfo_rooty() + 30)}')
    except tk.TclError:
        pass
    win.focus_set()
    return win
