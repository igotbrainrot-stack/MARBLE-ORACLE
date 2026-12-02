"""EIDOLITH: local-first video player + archival converter tab for Marble Oracle.

This is a self-contained Tk panel that matches the other suite tabs closely.
Playback renders FFmpeg-decoded video inside the application, with an
explicit fullscreen option. Probing and conversion use ffprobe/ffmpeg locally.
The queue itself lives in oracle_eidolith_jobs.QueueRunner (serial,
fail-and-continue, cancellable, persisted, per-job logs) and keeps original
files intact.
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import time
import tkinter as tk
from tkinter import messagebox
from oracle_native_files import choose_directory, choose_video_files

from marble_uberata import FAMILY
from oracle_ogg_texture import frame as ogl_frame, label as ogl_label, install as ogl_install
from oggcultist_design_system import COLOR as C
import oracle_shell as shell
from oracle_version import SUITE_VERSION
from oracle_widgets import SlimScrollbar, empty_hint, flow, scroll_with_wheel, style_dropdown, wrap_to_parent
from oracle_assets import load_json, save_json, state_dir
from oracle_eidolith_core import (PROFILES, PROFILE_ORDER, DEFAULT_PROFILE, LEGACY_PROFILE_NAMES, NAME_MODES, RESOLUTIONS, RESOLUTION_ORDER, output_name,
                                  detect_encoders, profile_support, seconds_label)
from oracle_eidolith_jobs import (QueueRunner, new_job, diagnostics_report, probe_profile, svt_av1_version,
                                  ACTIVE, RETRYABLE)
from oracle_eidolith_core import HARDWARE_ORDER, is_hardware

APP_NAME = "EIDOLITH"
APP_VERSION = "0.4.7"
QUEUE_STATE = 'eidolith_queue.json'
STALL_NOTICE_SECONDS = 30
# Below this much free height the QUEUE page puts the job list and the log side by side.
QUEUE_STACK_MIN_HEIGHT = 440

NAV_ITEMS = ("PLAYER", "CONVERT", "QUEUE", "ABOUT")


def which(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    # The suite installer puts Windows binaries in Oggcultist's private
    # per-user tools folder; standalone entrypoints may not have updated PATH.
    try:
        import sys
        from pathlib import Path
        ogg_root = Path(__file__).resolve().parent / 'Oggcultist'
        if str(ogg_root) not in sys.path:
            sys.path.insert(0, str(ogg_root))
        from oggcultist.paths import configure_tool_path
        configure_tool_path()
    except (ImportError, OSError, ValueError, RuntimeError):
        pass
    return shutil.which(name) or ''


class EidolithPanel(tk.Frame):
    def __init__(self, master, on_home):
        super().__init__(master, bg=C['sidebar'], highlightthickness=0)
        ogl_install(self)
        self.on_home = on_home
        self.ffmpeg = which('ffmpeg')
        self.ffprobe = which('ffprobe')
        self.ffplay = which('ffplay') or which('mpv')
        self.encoders = detect_encoders(self.ffmpeg)
        self.state = load_json('eidolith_state.json', {})
        if not isinstance(self.state, dict):
            self.state = {}
        self.files = list(self.state.get('files', []))
        self.output_dir = self.state.get('output_dir') or ''
        saved_profile = LEGACY_PROFILE_NAMES.get(self.state.get('profile'), self.state.get('profile'))
        self.profile = tk.StringVar(value=saved_profile if saved_profile in PROFILES else DEFAULT_PROFILE)
        self.rename_mode = tk.StringVar(value=self.state.get('rename_mode') if self.state.get('rename_mode') in NAME_MODES else NAME_MODES[0])
        self.title_override = tk.StringVar(value=self.state.get('title_override') or '')
        self.season_override = tk.StringVar(value=self.state.get('season_override') or '')
        self.episode_override = tk.StringVar(value=self.state.get('episode_override') or '')
        self.audio_mode = tk.StringVar(value=self.state.get('audio_mode') or 'copy')
        saved_res = self.state.get('resolution')
        # Short names by default: 'Mr. Robot (2015) - S01E01.mkv'.
        self.name_episode_title = tk.BooleanVar(value=bool(self.state.get('name_episode_title', False)))
        self.name_format_tag = tk.BooleanVar(value=bool(self.state.get('name_format_tag', False)))
        self.slim_output = tk.BooleanVar(value=bool(self.state.get('slim_output', True)))
        self.slim_subs = tk.BooleanVar(value=bool(self.state.get('slim_subs', False)))
        self.slim_eng_audio = tk.BooleanVar(value=bool(self.state.get('slim_eng_audio', False)))
        self.skip_converted = tk.BooleanVar(value=bool(self.state.get('skip_converted', True)))
        self.smart_copy = tk.BooleanVar(value=bool(self.state.get('smart_copy', True)))
        self.resolution = tk.StringVar(value=saved_res if saved_res in RESOLUTIONS else 'Original')
        self.active_nav = tk.StringVar(value='PLAYER')
        self.status_var = tk.StringVar(value='Ready. Import a local video file to inspect or convert.')
        self.play_proc = None
        self.uiq = queue.Queue()
        self._after_id = None
        self._profile_desc_text = None
        self._anim_phase = 0
        self.log_dir = os.path.join(state_dir(), 'eidolith_logs')
        self.runner = QueueRunner(self.ffmpeg, self.ffprobe, self.encoders, self.uiq,
                                  log_dir=self.log_dir, persist=self._persist_queue)
        saved_queue = load_json(QUEUE_STATE, {})
        restore_messages = self.runner.restore(saved_queue.get('jobs', []) if isinstance(saved_queue, dict) else [])
        self.queue_seq = self.runner.next_id()
        self._build_ui()
        self._load_files()
        self._refresh_queue()
        for message in restore_messages:
            self._append_log('RESTORE: ' + message)
        if self.runner.jobs:
            waiting = len(self.runner.pending())
            retry = sum(j['status'] in RETRYABLE for j in self.runner.jobs)
            self._append_log(f'Restored queue: {waiting} queued, {retry} failed/cancelled/interrupted. '
                             'Nothing starts until you press START QUEUE.')
        self._schedule_ui_queue()
        for var in (self.profile, self.rename_mode, self.title_override, self.season_override, self.episode_override,
                    self.resolution, self.name_episode_title, self.name_format_tag):
            var.trace_add('write', lambda *_: self._update_name_preview())
        self.profile.trace_add('write', lambda *_: self._update_profile_desc())
        self.after_idle(self._probe_selected)

    # ---------- queue engine bridge (names kept from 0.3 for compatibility) ----------
    @property
    def queue_items(self):
        return self.runner.jobs

    @property
    def worker_thread(self):
        return self.runner.thread

    @property
    def active_proc(self):
        return self.runner.active_proc

    def _persist_queue(self, jobs):
        save_json(QUEUE_STATE, {'version': 1, 'jobs': jobs})

    # ---------- styling helpers ----------
    def _label(self, parent, txt, size=12, colour='text', bold=False, **kwargs):
        return ogl_label(parent, text=txt, fg=C[colour],
                         font=(FAMILY, size, 'bold' if bold else 'normal'), **kwargs)

    def _button(self, parent, text, cmd, *, primary=False, width=None):
        # The suite button (oracle_shell): same size and padding in every workspace.
        return shell.button(parent, text, cmd, primary=primary, width=width)

    def _entry(self, parent, textvariable=None):
        return tk.Entry(parent, textvariable=textvariable, relief='flat', bd=0,
                        font=shell.font('body'), insertbackground=C['text'],
                        bg=C['canvas'], fg=C['text'],
                        highlightthickness=1, highlightbackground=C['control_line'])

    def _text(self, parent, height=8):
        t = tk.Text(parent, relief='flat', bd=0, height=height, width=38, wrap='word',
                    bg=C['canvas'], fg=C['text'], insertbackground=C['text'],
                    highlightthickness=1, highlightbackground=C['control_line'],
                    font=shell.font('body'))
        return t

    # ---------- layout ----------
    def _build_ui(self):
        # The suite page shell (oracle_shell): same rail, title and status
        # positions as every other workspace.
        self.shell = shell.Shell(self)
        self.rail = self.shell.rail
        self.main = self.shell.main
        self._build_rail()
        self._build_main()
        self._refresh_nav()

    def _build_rail(self):
        # HOME and the version are fixed to the foot of the rail first, so a
        # short window can never push them out.
        self.shell.home(self.on_home, f'Marble Oracle {SUITE_VERSION} · local')
        self.shell.brand(APP_NAME, 'VIDEO · ARCHIVE', logo=self._draw_logo)

        self.shell.group('WORKSPACE')
        group = self.shell.nav_group()
        self.nav_buttons = {}
        for name in NAV_ITEMS:
            self.nav_buttons[name] = shell.nav_button(group, name, lambda n=name: self._set_nav(n))

        self.shell.group('TOOLS')
        env = ogl_frame(self.rail, bg=C['sidebar'])
        env.pack(fill='x', padx=shell.RAIL_PADX)
        self.env_labels = {}
        for label, path in (('FFMPEG', self.ffmpeg), ('FFPROBE', self.ffprobe), ('FFPLAY', self.ffplay)):
            row = ogl_frame(env, bg=C['sidebar'])
            row.pack(fill='x', pady=1)
            shell.label(row, label, 'body_bold', 'text_2').pack(side='left')
            ok = 'FOUND' if path else 'MISSING'
            colour = 'done' if path else 'failed'
            self.env_labels[label] = shell.label(row, ok, 'small', colour)
            self.env_labels[label].pack(side='right')

    def _draw_logo(self, canvas):
        # The mark at the rail's 40 px brand height; the name in the suite's brand type.
        fg = C['text_bright']
        accent = C['accent']
        line = C['line_strong']
        canvas.create_polygon(6, 2, 32, 2, 38, 8, 38, 32, 32, 38, 6, 38, 0, 32, 0, 8,
                              outline=fg, fill='', width=2)
        canvas.create_rectangle(10, 9, 28, 31, outline=accent, width=2)
        canvas.create_line(16, 9, 16, 31, fill=fg, width=2)
        canvas.create_line(16, 20, 28, 20, fill=fg, width=2)
        canvas.create_line(10, 31, 28, 9, fill=line, width=2)
        canvas.create_text(48, 20, text=APP_NAME, anchor='w', fill=fg,
                           font=shell.brand_font(int(canvas.cget('width'))))

    def _build_main(self):
        self.page_title, self.page_subtitle, self.header_right = self.shell.header(
            'PLAYER', 'Play video in the EIDOLITH viewer.')

        # The status line claims its row first, from the bottom: a tall page
        # (CONVERT at 580 px) used to push it half out of the window.
        self.status_label = self.shell.status()
        body = ogl_frame(self.main, bg=C['canvas'])
        body.pack(fill='both', expand=True, padx=shell.MAIN_PADX, pady=(0, 8))
        self.pages = {}
        for name in NAV_ITEMS:
            self.pages[name] = ogl_frame(body, bg=C['canvas'])

        # PLAYER: file browser/probe on left; native video viewer and transport
        # controls on right. Other workspaces are genuinely separate pages.
        page = self.pages['PLAYER']
        page.grid_columnconfigure(0, weight=2)
        page.grid_columnconfigure(1, weight=3)
        page.grid_rowconfigure(0, weight=1)
        left = ogl_frame(page, bg=C['canvas'])
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
        right = ogl_frame(page, bg=C['canvas'])
        right.grid(row=0, column=1, sticky='nsew', padx=(6, 0))
        self._section_files(left)
        self._section_probe(left)
        from oracle_eidolith_player import InTabVideoPlayer
        self.video = InTabVideoPlayer(right, ffmpeg=self.ffmpeg, ffplay=self.ffplay,
                                     colors=C, font=FAMILY)

        # CONVERTER: source selection left, archival profile/output controls right.
        page = self.pages['CONVERT']
        # Equal halves whatever each side asks for: sized by request, the
        # source column shrank until its own heading was cut.
        page.grid_columnconfigure(0, weight=1, uniform='convert')
        page.grid_columnconfigure(1, weight=1, uniform='convert')
        page.grid_rowconfigure(0, weight=1)
        conv_left = ogl_frame(page, bg=C['canvas'])
        conv_left.grid(row=0, column=0, sticky='nsew', padx=(0, 8))
        # Filename fields extend the settings area. Keep the entire right
        # column scrollable on compact CRT apertures instead of clipping the
        # QUEUE/START actions below the window.
        conv_shell = ogl_frame(page, bg=C['canvas'])
        conv_shell.grid(row=0, column=1, sticky='nsew', padx=(8, 0))
        conv_canvas = tk.Canvas(conv_shell, bg=C['canvas'], highlightthickness=0, bd=0)
        conv_scroll = SlimScrollbar(conv_shell, orient='vertical', command=conv_canvas.yview)
        conv_canvas.configure(yscrollcommand=conv_scroll.set)
        conv_canvas.pack(side='left', fill='both', expand=True)
        conv_scroll.pack(side='right', fill='y')
        conv_right = ogl_frame(conv_canvas, bg=C['canvas'])
        self._convert_canvas = conv_canvas
        conv_window = conv_canvas.create_window((0, 0), window=conv_right, anchor='nw')
        conv_right.bind('<Configure>', lambda _e: conv_canvas.configure(scrollregion=conv_canvas.bbox('all')), add='+')
        conv_canvas.bind('<Configure>', lambda e: conv_canvas.itemconfigure(conv_window, width=max(1, e.width)), add='+')
        scroll_with_wheel(conv_shell, conv_canvas)
        self._section_convert_sources(conv_left)
        self._section_convert(conv_right)

        # QUEUE: large, readable job list and independent run controls/logs.
        self._section_queue(self.pages['QUEUE'])
        self._section_about(self.pages['ABOUT'])

        self._sync_status()
        self._show_page('PLAYER')

    def _show_page(self, name):
        if not hasattr(self, 'pages'):
            return
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill='both', expand=True)
        if name != 'PLAYER' and hasattr(self, 'video'):
            self.video.suspend()

    def _section_frame(self, parent, title, subtitle=''):
        outer = ogl_frame(parent, bg=C['canvas'])
        outer.pack(fill='both', expand=False, pady=(0, 10))
        head = ogl_frame(outer, bg=C['canvas'])
        head.pack(fill='x', pady=(0, 6))
        shell.label(head, title, 'section', 'text_bright').pack(anchor='w')
        outer.subtitle = None
        if subtitle:
            outer.subtitle = wrap_to_parent(shell.label(head, subtitle, 'small', 'text_2'))
            outer.subtitle.pack(anchor='w')
        box = ogl_frame(outer, bg=C['raised'])
        box.pack(fill='both', expand=True)
        return outer, box

    def _section_files(self, parent):
        outer, box = self._section_frame(parent, 'SOURCE FILES', 'Choose the video to preview or inspect.')
        outer.pack(fill='both', expand=True)
        self._files_outer = outer
        # 0.5.1: the five file tools in one wrapping row, never squeezed at small sizes.
        tools = tk.Frame(box, bg=C['raised'])
        tools.pack(fill='x', padx=8, pady=8)
        tight = dict(padx=9, pady=5)     # compact, so the five usually take two rows and the media probe keeps room
        flow(tools, [shell.button(tools, 'OPEN', self.open_files, primary=True, **tight),
                     shell.button(tools, 'FOLDER', self.add_folder, **tight),
                     shell.button(tools, 'SELECT ALL', self.select_all, **tight),
                     shell.button(tools, 'REMOVE', self.remove_selected, **tight),
                     shell.button(tools, 'CLEAR LIST', self.clear_files, **tight)], gap_x=5, gap_y=4)

        list_frame = ogl_frame(box, bg=C['raised'])
        list_frame.pack(fill='both', expand=True, padx=8, pady=(0, 8))
        self.file_list = tk.Listbox(list_frame, selectmode='extended', exportselection=False,
                                    activestyle='none', bg=C['canvas'], fg=C['text'], bd=0,
                                    highlightthickness=1, highlightbackground=C['control_line'],
                                    selectbackground=C['hover'], selectforeground=C['text_bright'],
                                    font=shell.font('body'), height=2)   # grows with the window; asks little so MEDIA PROBE keeps room
        ys = SlimScrollbar(list_frame, orient='vertical', command=self.file_list.yview)
        self.file_list.config(yscrollcommand=ys.set)
        self.file_list.pack(side='left', fill='both', expand=True)
        ys.pack(side='right', fill='y')
        empty_hint(self.file_list, 'No videos yet. Choose Open or Folder to add some.')
        self.file_list.bind('<<ListboxSelect>>', lambda e: self._probe_selected())
        self.file_list.bind('<Control-a>', lambda e: (self.select_all(), 'break')[-1])
        act = ogl_frame(box, bg=C['raised'])
        act.pack(fill='x', padx=8, pady=(0, 9))
        self._button(act, 'PLAY IN VIEWER', self.play_selected, primary=True).pack(side='left')
        self._button(act, 'PROBE', self._probe_selected).pack(side='left', padx=(6, 0))

    def _section_convert_sources(self, parent):
        outer, box = self._section_frame(parent, 'CONVERSION SOURCES',
                                         'Select files for batch encoding.')
        outer.pack(fill='both', expand=True)
        tools = ogl_frame(box, bg=C['raised'])
        tools.pack(fill='x', padx=10, pady=10)
        # One primary per page: on CONVERT that is QUEUE SELECTED, in the title row.
        self._button(tools, 'ADD FILES', self.open_files).pack(side='left')
        self._button(tools, 'SELECT ALL', self.select_all).pack(side='left', padx=(6, 0))
        clear_controls = ogl_frame(box, bg=C['raised'])
        clear_controls.pack(fill='x', padx=10, pady=(0, 8))
        self._button(clear_controls, 'CLEAR SELECTION', self.clear_selection).pack(side='left')
        wrap_to_parent(self._label(box, 'Files are not deleted, modified or replaced by conversion.', 10, 'text_3'),
                       margin=20).pack(side='bottom', anchor='w', padx=10, pady=(0, 10))
        f = ogl_frame(box, bg=C['raised'])
        f.pack(fill='both', expand=True, padx=10, pady=(0, 10))
        self.convert_list = tk.Listbox(f, selectmode='extended', exportselection=False,
                                       activestyle='none', bg=C['canvas'], fg=C['text'], bd=0,
                                       highlightthickness=1, highlightbackground=C['control_line'],
                                       selectbackground=C['hover'], selectforeground=C['text_bright'],
                                       font=shell.font('body'))
        ys = SlimScrollbar(f, orient='vertical', command=self.convert_list.yview)
        self.convert_list.config(yscrollcommand=ys.set)
        self.convert_list.pack(side='left', fill='both', expand=True)
        ys.pack(side='right', fill='y')
        empty_hint(self.convert_list, 'No files to convert yet. Choose Add files.')
        self.convert_list.bind('<Control-a>', lambda e: (self.select_all(), 'break')[-1])
        self.convert_list.bind('<<ListboxSelect>>', lambda e: self._update_name_preview())

    def _current_listbox(self):
        return self.convert_list if self.active_nav.get() == 'CONVERT' else self.file_list

    def select_all(self):
        lb = self._current_listbox()
        if lb.size():
            lb.selection_set(0, 'end')
            self._set_status(f'Selected all {lb.size()} source files.')

    def clear_selection(self):
        self._current_listbox().selection_clear(0, 'end')
        self._set_status('Selection cleared.')

    def _section_probe(self, parent):
        outer, box = self._section_frame(parent, 'MEDIA PROBE', 'Streams and metadata.')
        # Packed ahead of SOURCE FILES (whose list can shrink), so in a short window the probe keeps its lines
        # even when the file tools take three rows (wider fonts, Windows).
        files = getattr(self, '_files_outer', None)
        outer.pack(fill='both', expand=True, side='bottom', **({'before': files} if files is not None else {}))
        body = ogl_frame(box, bg=C['raised'])
        body.pack(fill='both', expand=True, padx=10, pady=10)
        self.probe_text = self._text(body, height=2)
        scroll = SlimScrollbar(body, command=self.probe_text.yview)
        self.probe_text.configure(yscrollcommand=scroll.set)
        self.probe_text.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')

    def _section_convert(self, parent):
        outer, box = self._section_frame(parent, 'CONVERSION', 'Build archival outputs while preserving originals.')
        outer.pack(fill='both', expand=False)
        pad = 12
        row1 = ogl_frame(box, bg=C['raised'])
        row1.pack(fill='x', padx=pad, pady=(12, 8))
        profile_heading = ogl_frame(row1, bg=C['raised'])
        profile_heading.pack(fill='x')
        self._label(profile_heading, 'PROFILE', 10, 'text_3', bold=True).pack(side='left')
        self._button(profile_heading, 'USE FAST PROFILE', self.select_fast_profile).pack(side='right')
        self.profile_menu = tk.OptionMenu(row1, self.profile, *PROFILE_ORDER, command=lambda *_: self._save_state())
        style_dropdown(self.profile_menu, font=shell.font('body'))
        self.profile_menu.pack(fill='x', pady=(4, 0))
        self.profile_desc = wrap_to_parent(self._label(row1, '', 10, 'text_3'))
        self.profile_desc.pack(anchor='w', pady=(6, 0))

        row2 = ogl_frame(box, bg=C['raised'])
        row2.pack(fill='x', padx=pad, pady=(0, 8))
        self._label(row2, 'AUDIO', 10, 'text_3', bold=True).pack(anchor='w')
        audio_menu = tk.OptionMenu(row2, self.audio_mode, 'copy', 'opus', command=lambda *_: self._save_state())
        style_dropdown(audio_menu, font=shell.font('body'))
        audio_menu.pack(fill='x', pady=(4, 0))
        wrap_to_parent(self._label(row2, 'Copy audio by default; optional Opus transcode.', 10, 'text_3')).pack(anchor='w', pady=(4, 0))
        self._label(row2, 'RESOLUTION', 10, 'text_3', bold=True).pack(anchor='w', pady=(8, 0))
        res_menu = tk.OptionMenu(row2, self.resolution, *RESOLUTION_ORDER, command=lambda *_: self._save_state())
        style_dropdown(res_menu, font=shell.font('body'))
        res_menu.pack(fill='x', pady=(4, 0))
        wrap_to_parent(self._label(row2, 'Scale down only, keeping aspect ratio. From 1080p, 720p encodes about 2–3× faster (more for grainy video).',
                                   10, 'text_3', wraplength=430, justify='left')).pack(anchor='w', pady=(4, 0))
        wrap_to_parent(tk.Checkbutton(row2, text='SLIM OUTPUT: video + main audio track only', variable=self.slim_output,
                       command=self._save_state, anchor='w', font=(FAMILY, 10, 'bold'), bg=C['raised'],
                       fg=C['text_2'], selectcolor=C['control'], activebackground=C['raised'],
                       activeforeground=C['text'], highlightthickness=0, bd=0), margin=28).pack(anchor='w', fill='x', pady=(8, 0))
        wrap_to_parent(self._label(row2, 'Drops extra audio tracks, subtitles, cover art, fonts, chapters and metadata. '
                                         'Every drop is listed in the job log.', 10, 'text_3',
                                   wraplength=430, justify='left')).pack(anchor='w', pady=(2, 0))
        for text, variable in (('Slim: keep English subtitles', self.slim_subs),
                               ('Slim: prefer English audio over the default track', self.slim_eng_audio),
                               ('Skip files already converted to this folder', self.skip_converted),
                               ("Don't re-encode video that is already compact AV1/HEVC", self.smart_copy)):
            wrap_to_parent(tk.Checkbutton(row2, text=text, variable=variable, command=self._save_state, anchor='w',
                           font=shell.font('body'), bg=C['raised'], fg=C['text_2'], selectcolor=C['control'],
                           activebackground=C['raised'], activeforeground=C['text'],
                           highlightthickness=0, bd=0), margin=28).pack(anchor='w', fill='x')

        # 0.4.9.6: the output folder is required, so it comes first, above
        # the profile, instead of below a page of options.
        row3 = ogl_frame(box, bg=C['raised'])
        row3.pack(fill='x', padx=pad, pady=(12, 8), before=row1)
        row1.pack_configure(pady=(0, 8))
        self._label(row3, 'OUTPUT FOLDER', 10, 'text_3', bold=True).pack(anchor='w')
        line = ogl_frame(row3, bg=C['raised'])
        line.pack(fill='x', pady=(4, 0))
        self.output_var = tk.StringVar(value=self.output_dir)
        ent = self._entry(line, self.output_var)
        ent.pack(side='left', fill='x', expand=True)
        self._button(line, 'CHOOSE', self.choose_output).pack(side='left', padx=(8, 0))

        naming = ogl_frame(box, bg=C['raised'])
        naming.pack(fill='x', padx=pad, pady=(0, 8))
        self._label(naming, 'ORGANISE OUTPUT FILENAME', 10, 'text_3', bold=True).pack(anchor='w')
        mode_menu = tk.OptionMenu(naming, self.rename_mode, *NAME_MODES, command=lambda *_: self._save_state())
        style_dropdown(mode_menu, font=shell.font('body'))
        mode_menu.pack(fill='x', pady=(3, 3))
        self._label(naming, 'TITLE OVERRIDE (OPTIONAL)', 10, 'text_3').pack(anchor='w')
        title_input = self._entry(naming, self.title_override)
        title_input.pack(fill='x', pady=(3, 5))
        ep_row = ogl_frame(naming, bg=C['raised'])
        ep_row.pack(fill='x')
        for label, variable in (('SEASON', self.season_override), ('EPISODE', self.episode_override)):
            item = ogl_frame(ep_row, bg=C['raised'])
            item.pack(side='left', fill='x', expand=True, padx=(0, 10))
            self._label(item, label, 10, 'text_3').pack(anchor='w')
            self._entry(item, variable).pack(fill='x', pady=(2, 0))
        wrap_to_parent(self._label(naming, 'Season/episode overrides apply to one selected file only.', 10, 'text_3')).pack(anchor='w', pady=(3, 2))
        for text, variable in (('Add episode title', self.name_episode_title),
                               ('Add format tag, e.g. [AV1 720p]', self.name_format_tag)):
            wrap_to_parent(tk.Checkbutton(naming, text=text, variable=variable, command=self._save_state, anchor='w',
                           font=shell.font('body'), bg=C['raised'], fg=C['text_2'], selectcolor=C['control'],
                           activebackground=C['raised'], activeforeground=C['text'],
                           highlightthickness=0, bd=0), margin=28).pack(anchor='w', fill='x')
        self.name_preview = wrap_to_parent(self._label(naming, 'OUTPUT: Select a source file to preview its name.', 10, 'text_3'))
        self.name_preview.pack(anchor='w', fill='x', pady=(0, 2))
        self._update_name_preview()

        # 0.4.9.6: the actions that start the work sit in the page's title
        # row, visible at every window size, instead of after the last
        # option of a scrolling form. Cancelling lives on QUEUE.
        self.convert_actions = ogl_frame(self.header_right, bg=C['canvas'])
        self._button(self.convert_actions, 'START QUEUE', self.start_queue).pack(side='right', padx=(8, 0))
        self._button(self.convert_actions, 'QUEUE SELECTED', self.queue_selected, primary=True).pack(side='right')
        self._update_profile_desc()

    def _section_queue(self, parent):
        tools = ogl_frame(parent, bg=C['canvas'])
        tools.pack(fill='x', pady=(0, 8))
        # Wrapping rows: at 900 px the last two buttons used to be cut off.
        flow(tools, [self._button(tools, 'START QUEUE', self.start_queue, primary=True),
                     self._button(tools, 'STOP QUEUE', self.stop_queue),
                     self._button(tools, 'CANCEL CURRENT', self.cancel_current),
                     self._button(tools, 'RETRY FAILED', self.retry_failed),
                     self._button(tools, 'CLEAR FINISHED', self.clear_finished),
                     self._button(tools, 'CLEAR ALL', self.clear_all)])

        # Current job: index/total, state, a real progress bar (or an
        # indeterminate sweep when duration is unknown), timings and the
        # last time FFmpeg reported anything.
        now = ogl_frame(parent, bg=C['raised'])
        now.pack(fill='x', pady=(0, 8))
        self.job_headline = self._label(now, 'NO ACTIVE JOB', 12, 'text_bright', bold=True, bg=C['raised'])
        self.job_headline.pack(anchor='w', padx=12, pady=(9, 3))
        self.progress_canvas = tk.Canvas(now, height=12, bg=C['sunken'], highlightthickness=1,
                                         highlightbackground=C['control_line'], bd=0)
        self.progress_canvas.pack(fill='x', padx=12)
        self.job_detail = self._label(now, 'Queue a file from CONVERT, then press START QUEUE.', 10, 'text_2',
                                      bg=C['raised'])
        self.job_detail.pack(anchor='w', fill='x', padx=12, pady=(4, 9))

        # The job list and the log share whatever height is left. In a tall
        # window they stack; in a short one (900x580, 1000x650) they sit side
        # by side, because stacked the log was pushed off the bottom edge.
        lower = ogl_frame(parent, bg=C['canvas'])
        lower.pack(fill='both', expand=True)
        outer, box = self._section_frame(lower, 'ENCODE JOBS',
                                         'Queued / probing / converting / validating / completed / failed / cancelled.')
        # Buttons first, from the bottom: when height is short the list gives way, never the buttons.
        logtools = ogl_frame(box, bg=C['raised'])
        logtools.pack(side='bottom', fill='x', padx=12, pady=(0, 10))
        self.queue_list = tk.Listbox(box, activestyle='none', bg=C['canvas'], fg=C['text'], bd=0,
                                     highlightthickness=1, highlightbackground=C['control_line'],
                                     selectbackground=C['hover'], selectforeground=C['text_bright'],
                                     exportselection=False, selectmode='extended', font=(FAMILY, 11), height=3)
        self.queue_list.pack(fill='both', expand=True, padx=12, pady=(12, 6))
        empty_hint(self.queue_list, 'No jobs. Queue files from Convert.')
        self.queue_list.bind('<<ListboxSelect>>', lambda e: self._update_progress_panel())
        self.queue_list.bind('<Delete>', lambda e: self.remove_selected_jobs())
        self.queue_list.bind('<BackSpace>', lambda e: self.remove_selected_jobs())
        # Job actions stay with the job list; log actions sit with the log.
        flow(logtools, [self._button(logtools, 'REMOVE SELECTED', self.remove_selected_jobs),
                        self._button(logtools, 'RETRY SELECTED', self.retry_selected)])

        outer2, logbox = self._section_frame(lower, 'CONVERSION LOG',
                                             'Recent events. Full FFmpeg output is kept in one log file per job.')
        log_actions = ogl_frame(logbox, bg=C['raised'])
        log_actions.pack(side='bottom', fill='x', padx=12, pady=(0, 10))
        flow(log_actions, [self._button(log_actions, 'OPEN LOG', self.open_job_log),
                           self._button(log_actions, 'LOG FOLDER', self.open_log_folder),
                           self._button(log_actions, 'COPY DIAGNOSTICS', self.copy_diagnostics)])
        self.log_text = self._text(logbox, height=3)
        self.log_text.configure(width=18)          # asks for little; the grid gives it its share
        self.log_text.pack(fill='both', expand=True, padx=12, pady=(12, 6))

        outer.pack_forget()
        outer2.pack_forget()
        arrangement = {'side_by_side': None}

        def arrange(_event=None):
            try:
                height = lower.winfo_height()
            except tk.TclError:                     # the workspace is closing
                return
            side_by_side = 1 < height < QUEUE_STACK_MIN_HEIGHT
            if side_by_side == arrangement['side_by_side']:
                return
            arrangement['side_by_side'] = side_by_side
            outer.grid_forget()
            outer2.grid_forget()
            for section in (outer, outer2):         # a short window has no room for the explanations
                if side_by_side:
                    section.subtitle.pack_forget()
                else:
                    section.subtitle.pack(anchor='w')
            if side_by_side:
                lower.grid_rowconfigure(0, weight=1)
                lower.grid_rowconfigure(1, weight=0)
                lower.grid_columnconfigure(0, weight=1, uniform='queue')
                lower.grid_columnconfigure(1, weight=1, uniform='queue')
                outer.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
                outer2.grid(row=0, column=1, sticky='nsew', padx=(6, 0))
            else:
                lower.grid_rowconfigure(0, weight=3)
                lower.grid_rowconfigure(1, weight=2)
                lower.grid_columnconfigure(0, weight=1, uniform='')
                lower.grid_columnconfigure(1, weight=0, uniform='')
                outer.grid(row=0, column=0, sticky='nsew', pady=(0, 10))
                outer2.grid(row=1, column=0, sticky='nsew')

        lower.bind('<Configure>', arrange, add='+')
        arrange()

    def _selected_job(self):
        sel = self.queue_list.curselection() if hasattr(self, 'queue_list') else ()
        if sel and sel[0] < len(self.queue_items):
            return self.queue_items[sel[0]]
        if self.runner.current is not None:
            return self.runner.current
        finished = [j for j in self.queue_items if j.get('finished_at')]
        return max(finished, key=lambda j: j['finished_at']) if finished else None

    def _open_path(self, path):
        try:
            if os.name == 'nt':
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                opener = 'open' if sys.platform == 'darwin' else 'xdg-open'
                subprocess.Popen([opener, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            return True
        except (OSError, AttributeError) as exc:
            self._set_status(f'Could not open {path}: {exc}')
            return False

    def open_job_log(self):
        job = self._selected_job()
        path = job.get('log_path') if job else ''
        if not path or not os.path.isfile(path):
            self._set_status('No log yet for this job; logs are written once a job starts. Folder: ' + self.log_dir)
            return
        if self._open_path(path):
            self._set_status('Opened log: ' + path)

    def open_log_folder(self):
        os.makedirs(self.log_dir, exist_ok=True)
        if self._open_path(self.log_dir):
            self._set_status('Log folder: ' + self.log_dir)

    def copy_diagnostics(self):
        job = self._selected_job()
        if not job:
            self._set_status('Select a job to copy its diagnostics.')
            return
        report = diagnostics_report(job)
        try:
            self.clipboard_clear()
            self.clipboard_append(report)
        except tk.TclError:
            pass
        self._append_log(f'Diagnostics for job {job["id"]} copied to clipboard (folders replaced by placeholders).')
        self._set_status('Diagnostics copied. Local folder names are replaced; the full log stays on this computer.')

    def retry_failed(self):
        count = self.runner.retry()
        self._set_status(f'{count} failed/cancelled/interrupted job(s) returned to queue. Press START QUEUE to run them.'
                         if count else 'No failed, cancelled or interrupted jobs to retry.')

    def _selected_jobs(self):
        jobs = list(self.queue_items)
        return [jobs[i] for i in self.queue_list.curselection() if i < len(jobs)]

    def retry_selected(self):
        ids = {j['id'] for j in self._selected_jobs() if j['status'] in RETRYABLE}
        if not ids:
            self._set_status('Select failed, cancelled or interrupted jobs to retry them.')
            return
        self.runner.retry(ids=ids)
        self._set_status(f'{len(ids)} job(s) returned to queue. Press START QUEUE to run them.')

    def _removal_status(self, removed, kept_active):
        note = ' The job converting now stays; use CANCEL CURRENT or STOP QUEUE to end it.' if kept_active else ''
        self._set_status(f'Removed {removed} job(s) from the queue. Source files and finished outputs are untouched.' + note)

    def remove_selected_jobs(self):
        selected = self._selected_jobs()
        if not selected:
            self._set_status('Select one or more jobs to remove (Ctrl/Shift-click selects several).')
            return
        removed, kept_active = self.runner.remove({j['id'] for j in selected})
        self.queue_list.selection_clear(0, 'end')
        self._refresh_queue()
        self._removal_status(removed, kept_active)

    def clear_all(self):
        if not self.queue_items:
            self._set_status('The queue is already empty.')
            return
        removed, kept_active = self.runner.remove(None)
        self.queue_list.selection_clear(0, 'end')
        self._refresh_queue()
        self._removal_status(removed, kept_active)

    def clear_finished(self):
        removed = self.runner.clear_finished()
        self._set_status(f'Cleared {removed} finished job(s); queued and active jobs preserved.')

    def _section_about(self, parent):
        outer, box = self._section_frame(parent, 'ABOUT EIDOLITH',
                                        'Local-first video playback and archival conversion.')
        outer.pack(fill='both', expand=True)
        about = self._text(box, height=16)
        about.pack(fill='both', expand=True, padx=14, pady=14)
        # 0.5.5: headings set as headings (bold, spaced) rather than lines of capitals, and in Dark/Light the
        # button names the text refers to are written as the buttons now show them.
        sections = (
            (f'EIDOLITH {APP_VERSION} — LOCAL VIDEO WORKSPACE', ()),
            ('PLAYER', ('Play video inside the Marble Oracle EIDOLITH tab.',
                        'Play / Pause / Stop, seek, ±10 seconds, audio volume.',
                        'FULLSCREEN is optional and only opens when requested.',
                        'FFmpeg decodes frames into Tk; FFplay supplies audio without a video window.',
                        'This basic preview backend is not frame-accurate and does not guarantee HDR or A/V sync.')),
            ('CONVERTER', ('AV1/SVT-AV1, NVIDIA NVENC (when supported), fast CPU AVC, HEVC and remux profiles.',
                           'Standard file naming: Show - S01E02 - Episode [AV1].mkv or Film (2024) [AV1].mkv.',
                           'Keep original source files; no automatic deletion.',
                           'All conversion uses your local FFmpeg tools.')),
            ('QUEUE', ('Serial jobs in order; a failed job is marked FAILED and the queue continues.',
                       'CANCEL CURRENT skips one job; STOP QUEUE leaves the remaining jobs queued.',
                       'Job N of M, progress bar, elapsed time, speed, ETA and last FFmpeg activity.',
                       'One full log per job (command, FFmpeg output, exit code, checks); OPEN LOG / COPY DIAGNOSTICS.',
                       'Convert to temporary files; verify tracks, codec, bit depth and duration, then publish '
                       'without overwriting.',
                       'Cover art, subtitles and attachments are carried or reported; nothing is dropped silently.',
                       'The queue is saved: after a restart, interrupted jobs are marked and their own partial files '
                       'removed.',
                       'HDR / Dolby Vision re-encoding and resuming a half-finished encode remain future work.')),
            ('PRIVACY', ('No cloud, accounts or telemetry.',
                         'FFmpeg/FFprobe/FFplay must be installed and are not bundled here.',
                         'Full conversion tests on physical Windows/Linux Mint machines are still needed.')),
        )
        family, size = shell.font('body')[0], shell.font('body')[1]
        about.tag_configure('heading', font=(family, size + 1, 'bold'), foreground=C['text_bright'],
                            spacing1=10, spacing3=4)
        about.tag_configure('title', font=(family, size + 3, 'bold'), foreground=C['text_bright'], spacing3=2)
        about.tag_configure('item', lmargin1=4, lmargin2=18, spacing1=2)
        names = ('FULLSCREEN', 'CANCEL CURRENT', 'STOP QUEUE', 'OPEN LOG', 'COPY DIAGNOSTICS', 'FAILED')

        def words(text):
            for name in names:
                text = text.replace(name, shell.shown(name))
            return text
        for number, (heading, items) in enumerate(sections):
            about.insert('end', shell.shown(heading) + '\n', 'title' if number == 0 else 'heading')
            for item in items:
                about.insert('end', '•  ' + words(item) + '\n', 'item')
        about.delete('end-1c', 'end')
        about.config(state='disabled')

    # ---------- navigation ----------
    def _set_nav(self, name):
        if name not in NAV_ITEMS:
            return
        self.active_nav.set(name)
        self._show_page(name)
        self._refresh_nav()

    def _refresh_nav(self):
        subtitles = {
            'PLAYER': 'Inspect, play, queue and convert local video files.',
            'CONVERT': 'Pick files, an output folder and a profile. Your originals are never changed.',
            'QUEUE': 'Review jobs, logs and output status.',
            'ABOUT': 'Read the design intent, tool availability and scope.'
        }
        for name, btn in self.nav_buttons.items():
            shell.set_nav_current(btn, name == self.active_nav.get())
        if hasattr(self, 'convert_actions'):
            if self.active_nav.get() == 'CONVERT':
                self.convert_actions.pack(side='right')
            else:
                self.convert_actions.pack_forget()
        self.page_title.configure(text=self.active_nav.get())
        self.page_subtitle.configure(text=subtitles.get(self.active_nav.get(), ''))

    # ---------- source files ----------
    def _load_files(self):
        self.file_list.delete(0, 'end')
        if hasattr(self, 'convert_list'):
            self.convert_list.delete(0, 'end')
        clean = []
        for p in self.files:
            if p and os.path.exists(p):
                clean.append(p)
                self.file_list.insert('end', p)
                if hasattr(self, 'convert_list'):
                    self.convert_list.insert('end', p)
        self.files = clean
        if clean:
            # A newly imported file is immediately ready for PLAY / PROBE;
            # SELECT ALL remains available for batch jobs.
            self.file_list.selection_set(0)
            if hasattr(self, 'convert_list'):
                self.convert_list.selection_set(0)
        self._save_state()
        self._update_name_preview()

    def _save_state(self):
        self.output_dir = self.output_var.get().strip() if hasattr(self, 'output_var') else self.output_dir
        save_json('eidolith_state.json', {
            'files': self.files,
            'output_dir': self.output_dir,
            'profile': self.profile.get(),
            'audio_mode': self.audio_mode.get(),
            'resolution': self.resolution.get(),
            'name_episode_title': bool(self.name_episode_title.get()),
            'name_format_tag': bool(self.name_format_tag.get()),
            'slim_output': bool(self.slim_output.get()),
            'slim_subs': bool(self.slim_subs.get()),
            'slim_eng_audio': bool(self.slim_eng_audio.get()),
            'skip_converted': bool(self.skip_converted.get()),
            'smart_copy': bool(self.smart_copy.get()),
            'rename_mode': self.rename_mode.get(),
            'title_override': self.title_override.get(),
            'season_override': self.season_override.get(),
            'episode_override': self.episode_override.get(),
        })

    def open_files(self):
        paths = choose_video_files(parent=self, title='Open video files')
        if not paths:
            return
        for p in paths:
            if p not in self.files:
                self.files.append(p)
        self._load_files()
        self._set_status(f'Added {len(paths)} file(s).')

    def add_folder(self):
        folder = choose_directory(parent=self, title='Add folder')
        if not folder:
            return
        count = 0
        exts = {'.mp4', '.mkv', '.mov', '.avi', '.webm', '.m4v', '.ts', '.mts', '.flv'}
        for base, _, files in os.walk(folder):
            for name in files:
                if os.path.splitext(name)[1].lower() in exts:
                    path = os.path.join(base, name)
                    if path not in self.files:
                        self.files.append(path)
                        count += 1
        self._load_files()
        self._set_status(f'Indexed {count} file(s) from folder.')

    def remove_selected(self):
        sel = list(self._current_listbox().curselection())
        if not sel:
            return
        for idx in reversed(sel):
            try:
                self.files.pop(idx)
            except Exception:
                pass
        self._load_files()
        self._set_status('Removed selected file(s).')

    def clear_files(self):
        self.files = []
        self._load_files()
        self.probe_text.delete('1.0', 'end')
        self._set_status('Cleared source list.')

    def selected_files(self):
        lb = self._current_listbox()
        return [self.files[i] for i in lb.curselection() if 0 <= i < len(self.files)]

    # ---------- probe / player ----------
    def _probe_selected(self):
        chosen = self.selected_files()
        if not chosen:
            self._set_probe('No media file selected.')
            return
        path = chosen[0]
        if getattr(self, 'video', None) is not None and self.video.path != path:
            self.video.load(path)
        if not self.ffprobe:
            self._set_probe('ffprobe is not available. Install FFmpeg to inspect media properties.')
            return
        try:
            cmd = [self.ffprobe, '-v', 'error', '-show_format', '-show_streams', '-print_format', 'json', path]
            out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True,
                                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            data = json.loads(out)
            if getattr(self, 'video', None) is not None and self.video.path == path:
                self.video.duration = float(data.get('format', {}).get('duration', 0) or 0)
                self.video._update_time()
            lines = []
            fmt = data.get('format', {})
            lines.append(f'File: {os.path.basename(path)}')
            lines.append(f'Path: {path}')
            if fmt:
                dur = float(fmt.get('duration', 0) or 0)
                size = int(fmt.get('size', 0) or 0)
                br = fmt.get('bit_rate', 'n/a')
                lines.append(f'Duration: {dur/60:.2f} min')
                lines.append(f'Size: {size/1048576:.2f} MiB')
                lines.append(f'Container: {fmt.get("format_long_name", fmt.get("format_name", "n/a"))}')
                lines.append(f'Bitrate: {br}')
            lines.append('')
            for i, s in enumerate(data.get('streams', [])):
                typ = s.get('codec_type', 'stream').upper()
                codec = s.get('codec_name', 'unknown')
                lines.append(f'{typ} {i}: {codec}')
                if s.get('codec_type') == 'video':
                    wh = f"{s.get('width','?')}x{s.get('height','?')}"
                    lines.append(f'  Resolution: {wh} · pix_fmt {s.get("pix_fmt", "n/a")} · {s.get("r_frame_rate", "n/a")} fps')
                    if s.get('color_primaries'):
                        lines.append(f'  Colour: {s.get("color_primaries")} / {s.get("color_transfer", "n/a")} / {s.get("color_space", "n/a")}')
                elif s.get('codec_type') == 'audio':
                    lines.append(f'  Channels: {s.get("channels", "?")} · sample_rate {s.get("sample_rate", "n/a")}')
                elif s.get('codec_type') == 'subtitle':
                    lines.append(f'  Language: {s.get("tags", {}).get("language", "und")}')
                if s.get('tags', {}).get('title'):
                    lines.append(f'  Title: {s.get("tags", {}).get("title")}')
                lines.append('')
            self._set_probe('\n'.join(lines).strip())
            self._set_status('Probe complete.')
        except Exception as e:
            self._set_probe(f'Probe failed:\n{e}')
            self._set_status('Probe failed.')

    def _set_probe(self, text):
        self.probe_text.delete('1.0', 'end')
        self.probe_text.insert('1.0', text)

    def play_selected(self):
        chosen = self.selected_files()
        if not chosen:
            self._set_status('Choose a file to play in the viewer, or use SELECT ALL for batch conversion.')
            return
        path = chosen[0]
        if self.video.path != path:
            self.video.load(path)
            self._probe_selected()
        self._set_nav('PLAYER')
        self.video.play()
        self._set_status(f'Playing {os.path.basename(path)} inside EIDOLITH. FULLSCREEN is optional.')

    def stop_playback(self):
        if getattr(self, 'video', None) is not None:
            self.video.stop()

    # ---------- conversion ----------
    def choose_output(self):
        folder = choose_directory(parent=self, title='Choose output folder', initialdir=self.output_dir)
        if folder:
            self.output_var.set(folder)
            self.output_dir = folder
            self._save_state()
            self._set_status('Updated output folder.')

    def select_fast_profile(self):
        # Pick the fastest profile that really works here: each hardware
        # encoder FFmpeg lists gets a one-second test encode, because being
        # compiled into FFmpeg does not mean the GPU and driver are present.
        self._set_status('Testing hardware encoders on this computer…')
        self.update_idletasks()
        choice, notes = None, []
        for name in HARDWARE_ORDER:
            if PROFILES[name]['codec'] not in self.encoders:
                continue
            works, why, _ = probe_profile(self.ffmpeg, name)
            if works:
                choice = name
                break
            notes.append(f'{name}: {why[:120]}')
        for note in notes:
            self._append_log('Hardware test failed — ' + note)
        if choice is None:
            if 'libx264' in self.encoders:
                choice = 'Fast CPU H.264'
            elif 'libsvtav1' in self.encoders:
                choice = 'Turbo AV1 (preset 12)'
            else:
                self._set_status('No fast encoder found in FFmpeg. Check codec support.')
                return
        version = svt_av1_version(self.ffmpeg) if 'libsvtav1' in self.encoders else ''
        try:
            old = version and tuple(int(x) for x in version.split('.')[:2]) < (2, 3)
        except ValueError:
            old = False
        if old:
            self._append_log(f'This FFmpeg contains SVT-AV1 {version}. Its developers report versions 2.3 and later '
                             'are noticeably faster at the same quality, so a newer FFmpeg speeds up the CPU AV1 profiles.')
        self.profile.set(choice)
        self._update_profile_desc()
        self._update_name_preview()
        kind = 'hardware encoder, passed a test encode' if is_hardware(choice) else 'no working hardware encoder found; fastest CPU profile'
        self._set_status(f'Fast profile selected: {choice} ({kind}). For fast AV1 on CPU choose Turbo AV1 (preset 12).')

    def _update_profile_desc(self):
        prof = PROFILES.get(self.profile.get(), {})
        supported, note = profile_support(self.profile.get(), self.encoders)
        description = prof.get('desc', '')
        if not supported:
            description += '  · UNAVAILABLE: ' + note
        elif note:
            description += '  · ' + note
        if description != self._profile_desc_text:
            self._profile_desc_text = description
            self.profile_desc.configure(text=description, wraplength=450)

    def _update_name_preview(self):
        if not hasattr(self, 'name_preview') or not hasattr(self, 'convert_list'):
            return
        selected = list(self.convert_list.curselection())
        if not selected:
            self.name_preview.configure(text='Output: Select a source file to preview its name.')
            return
        src = self.files[selected[0]]
        single = len(selected) == 1
        try:
            name = output_name(src, self.profile.get(), self.rename_mode.get(),
                               self.title_override.get(),
                               self.season_override.get() if single else '',
                               self.episode_override.get() if single else '',
                               self.resolution.get(), self.name_episode_title.get(), self.name_format_tag.get())
        except (ValueError, KeyError):
            name = '(invalid profile/name)'
        self.name_preview.configure(text='Output: ' + name, wraplength=440)
        self.name_preview._marble_keep_case = True

    def _make_output_path(self, src, profile_name, *, name_mode=None, title='', season='', episode=''):
        dest_dir = self.output_var.get().strip() or self.output_dir or os.path.join(os.path.dirname(src), 'Eidolith Outputs')
        os.makedirs(dest_dir, exist_ok=True)
        self.output_dir = dest_dir
        name = output_name(src, profile_name, name_mode or self.rename_mode.get(), title, season, episode,
                           self.resolution.get(), self.name_episode_title.get(), self.name_format_tag.get())
        original_base, ext = os.path.splitext(name)
        path = os.path.join(dest_dir, name)
        n = 2
        if self.skip_converted.get():
            # Already converted (output exists) or already in the queue from this same source.
            first = os.path.normcase(os.path.abspath(path))
            same_source = os.path.normcase(os.path.abspath(src))
            if os.path.isfile(path) and first != same_source:
                return None
            if any(os.path.normcase(os.path.abspath(j['dst'])) == first
                   and os.path.normcase(os.path.abspath(j['src'])) == same_source
                   and j['status'] in ('queued',) + ACTIVE for j in self.queue_items):
                return None
        taken = {os.path.normcase(os.path.abspath(j['dst'])) for j in self.queue_items}
        taken.add(os.path.normcase(os.path.abspath(src)))
        while os.path.exists(path) or os.path.normcase(os.path.abspath(path)) in taken:
            path = os.path.join(dest_dir, f'{original_base} ({n}){ext}')
            n += 1
        return path

    def queue_selected(self):
        files = self.selected_files()
        if not files:
            self._set_status('Select one or more source files to queue.')
            return
        profile_name = self.profile.get()
        supported, reason = profile_support(profile_name, self.encoders)
        if not supported:
            self._set_status('Encoder unavailable: ' + reason)
            messagebox.showerror('EIDOLITH: Encoder missing', reason, parent=self)
            return
        if is_hardware(profile_name):
            # A real one-second test encode: listing in FFmpeg is not proof the hardware works.
            self._set_status(f'Testing {profile_name} on this computer…')
            self.update_idletasks()
            works, why, _ = probe_profile(self.ffmpeg, profile_name)
            if not works:
                self._append_log(f'{profile_name} failed its test encode: {why}')
                self._set_status(f'{profile_name} does not work on this computer ({why[:90]}). '
                                 'Press USE FAST PROFILE to pick the fastest one that does.')
                return
        if PROFILES[profile_name]['codec'] == 'copy' and RESOLUTIONS.get(self.resolution.get()):
            self._set_status(f'Lossless remux copies video unchanged and cannot resize to {self.resolution.get()}. '
                             'Choose an encoding profile, or set RESOLUTION to Original.')
            return
        single = len(files) == 1
        queued, skipped = 0, []
        for src in files:
            dst = self._make_output_path(src, profile_name,
                                         name_mode=self.rename_mode.get(),
                                         title=self.title_override.get(),
                                         season=self.season_override.get() if single else '',
                                         episode=self.episode_override.get() if single else '')
            if dst is None:
                skipped.append(os.path.basename(src))
                continue
            self.queue_seq = max(self.queue_seq, self.runner.next_id())
            self.runner.add(new_job(self.queue_seq, src, dst, profile_name, self.audio_mode.get(),
                                    self.resolution.get(), self.slim_output.get(),
                                    self.slim_subs.get(), self.slim_eng_audio.get(), self.smart_copy.get()))
            self.queue_seq += 1
            queued += 1
        self._refresh_queue()
        note = ''
        if skipped:
            note = f' Skipped {len(skipped)} already converted or already queued.'
            self._append_log(f'Skipped {len(skipped)} file(s) already converted or queued: ' + ', '.join(skipped[:8])
                             + (' …' if len(skipped) > 8 else '')
                             + '. Untick "Skip files already converted" to convert them again.')
        if not queued:
            self._set_status('Nothing queued.' + note + ' Untick "Skip files already converted" to convert again.')
            self._save_state()
            return
        self._set_nav('QUEUE')
        running = self.runner.running()
        self._set_status(f'Queued {queued} file(s) with standard names.' + note + ' '
                         + ('They will run after the current jobs.' if running else 'Press START QUEUE to begin.'))
        self._save_state()

    def _refresh_queue(self):
        if not hasattr(self, 'queue_list'):
            return
        selected = self.queue_list.curselection()
        top = self.queue_list.yview()[0] if self.queue_list.size() else 0.0
        self.queue_list.delete(0, 'end')
        total = len(self.queue_items)
        colours = {'completed': C['done'], 'failed': C['failed'], 'cancelled': C['skipped'],
                   'interrupted': C['review'], 'converting': C['accent'], 'probing': C['accent'],
                   'validating': C['accent']}
        for n, job in enumerate(list(self.queue_items), 1):
            line = (f"[{job['status'].upper():11}] {n}/{total}  {os.path.basename(job['src'])} "
                    f"→ {os.path.basename(job['dst'])}")
            if job.get('progress'):
                line += f" · {job['progress']}"
            self.queue_list.insert('end', line)
            if job['status'] in colours:
                self.queue_list.itemconfigure('end', foreground=colours[job['status']])
        for index in selected:
            if index < self.queue_list.size():
                self.queue_list.selection_set(index)
        self.queue_list.yview_moveto(top)
        self._update_progress_panel()

    def _update_progress_panel(self):
        if not hasattr(self, 'progress_canvas'):
            return
        job = self.runner.current
        if job is None:
            sel = self.queue_list.curselection()
            job = self.queue_items[sel[0]] if sel and sel[0] < len(self.queue_items) else self._selected_job()
        canvas = self.progress_canvas
        canvas.delete('all')
        width = max(10, canvas.winfo_width() - 2)
        height = max(6, int(canvas.cget('height')))
        if job is None:
            self.job_headline.configure(text='NO ACTIVE JOB')
            pending = len(self.runner.pending())
            self.job_detail.configure(text=(f'{pending} job(s) queued. Press START QUEUE.' if pending else
                                            'Queue a file from CONVERT, then press START QUEUE.'))
            return
        index, total = self.runner.position(job)
        status = job['status']
        self.job_headline.configure(
            text=f'JOB {index} OF {total} · {status.upper()} · {os.path.basename(job["src"])}')
        now = time.time()
        bits = []
        percent = job.get('percent')
        if status in ACTIVE:
            if percent is not None and status == 'converting':
                canvas.create_rectangle(1, 1, 1 + width * percent, height, fill=C['accent'], width=0)
                bits.append(f'{percent:.1%}')
            else:
                # Indeterminate: progress cannot be calculated, so show motion, not a number.
                seg = max(40, width // 6)
                x = (self._anim_phase * 9) % (width + seg) - seg
                canvas.create_rectangle(max(1, x), 1, min(width, x + seg), height, fill=C['accent_deep'], width=0)
                bits.append({'probing': 'probing tracks', 'validating': 'verifying output'}.get(status, 'progress unknown'))
            if status == 'converting' and job.get('duration'):
                bits.append(f'{seconds_label(job.get("out_seconds", 0))} / {seconds_label(job["duration"])} encoded')
            elif status == 'converting':
                bits.append(f'{seconds_label(job.get("out_seconds", 0))} encoded (duration unknown)')
            if job.get('started_at'):
                bits.append(f'elapsed {seconds_label(now - job["started_at"])}')
            if job.get('speed'):
                bits.append(f'speed {job["speed"]:.2f}x')
            if status == 'converting':
                bits.append(f'ETA {seconds_label(job["eta"])}' if job.get('eta') is not None else 'ETA estimating')
            last = job.get('last_activity')
            if last:
                quiet = now - last
                bits.append(f'last FFmpeg activity {seconds_label(quiet)} ago at {time.strftime("%H:%M:%S", time.localtime(last))}')
                advance = job.get('last_advance')
                if status == 'converting' and quiet > STALL_NOTICE_SECONDS:
                    bits.append(f'NO PROGRESS REPORT FOR {int(quiet)}s — FFmpeg (pid {job.get("pid")}) is still '
                                'running; check OPEN LOG before cancelling')
                elif status == 'converting' and advance and now - advance > STALL_NOTICE_SECONDS:
                    bits.append(f'FFmpeg alive but no new output for {int(now - advance)}s (slow encoder warming up?)')
        else:
            colour = {'completed': C['done'], 'failed': C['failed'], 'interrupted': C['review']}.get(status, C['skipped'])
            fill = 1.0 if status in ('completed', 'failed') else (percent or 0)
            if status != 'queued':
                canvas.create_rectangle(1, 1, 1 + width * fill, height, fill=colour, width=0)
            bits.append(job.get('error') or job.get('progress') or status)
            if job.get('started_at') and job.get('finished_at'):
                bits.append(f'took {seconds_label(job["finished_at"] - job["started_at"])}')
        self.job_detail.configure(text='  ·  '.join(str(b) for b in bits if b), wraplength=max(300, width))

    def _append_log(self, text):
        stamp = time.strftime('%H:%M:%S')
        self.log_text.insert('end', f'[{stamp}] {text}\n')
        if int(self.log_text.index('end-1c').split('.')[0]) > 400:
            self.log_text.delete('1.0', '101.0')
        self.log_text.see('end')

    def start_queue(self):
        self._update_profile_desc()
        message = self.runner.start()
        self._set_status(message)
        self._refresh_queue()

    def cancel_current(self):
        self._set_status(self.runner.cancel_current())

    def stop_queue(self):
        self._set_status(self.runner.stop_queue())

    # ---------- UI queue ----------
    def _schedule_ui_queue(self):
        try:
            while True:
                kind, payload = self.uiq.get_nowait()
                if kind == 'refresh':
                    self._refresh_queue()
                elif kind == 'log':
                    self._append_log(payload)
                elif kind in ('status', 'done'):
                    self._set_status(payload)
                    if kind == 'done':
                        self._refresh_queue()
        except queue.Empty:
            pass
        self._anim_phase += 1
        if self.runner.current is not None:
            self._update_progress_panel()
        self._after_id = self.after(180, self._schedule_ui_queue)

    def _set_status(self, text):
        self.status_var.set(text)
        self._sync_status()

    def _sync_status(self):
        self.status_label.configure(text=self.status_var.get())

    # ---------- lifecycle ----------
    def resume_panel(self):
        # Keyboard focus goes to the workspace, not the file list: a focused, empty list showed the accent
        # focus ring as if something needed attention (0.5.4). Tab reaches the list; clicking it focuses it.
        self.after_idle(self._focus_workspace)

    def _focus_workspace(self):
        try:
            self.focus_set()
        except tk.TclError:
            pass

    def suspend(self):
        self.video.suspend()

    def shutdown(self):
        # Return False while a conversion is active and the user chooses to
        # keep it: the host uses this to protect in-progress work. 0.3 refused
        # silently, which looked like the window ignoring the close button.
        if self.runner.running():
            current = self.runner.current
            name = os.path.basename(current['src']) if current else 'a job'
            try:
                stop = messagebox.askyesno(
                    'EIDOLITH: conversion running',
                    f'EIDOLITH is converting {name} ({len(self.runner.pending())} more queued).\n\n'
                    'Stop the queue and close? The partial output is removed, the original is '
                    'unchanged, and queued jobs are kept for next time.', parent=self)
            except tk.TclError:
                stop = False
            if not stop:
                self._set_status('Close cancelled: conversion continues.')
                return False
            self.runner.stop_queue()
            deadline = time.monotonic() + 30
            while self.runner.running() and time.monotonic() < deadline:
                try:
                    self.update()
                except tk.TclError:
                    break
                time.sleep(0.05)
            if self.runner.running():
                self._set_status('FFmpeg is still stopping; try closing again in a moment.')
                return False
        self.stop_playback()
        self.video.destroy()
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        self._save_state()
        return True


class EmbeddedEidolith:
    def __init__(self, canvas, on_home):
        self.canvas = canvas
        self.frame = EidolithPanel(canvas, on_home=on_home)
        self.window = canvas.create_window(0, 0, anchor='nw', window=self.frame,
                                           tags=('eidowin', 'eidolith-tab'))
        self._box = None

    def layout(self, box):
        self._box = box
        x0, y0, x1, y1 = box
        if not self.canvas.type(self.window):
            self.window = self.canvas.create_window(0, 0, anchor='nw', window=self.frame,
                                                    tags=('eidowin', 'eidolith-tab'))
        self.canvas.coords(self.window, x0, y0)
        self.canvas.itemconfigure(self.window, width=max(100, x1-x0), height=max(100, y1-y0), state='normal')
        self.canvas.tag_raise(self.window)
        self.frame.resume_panel()

    def clear(self):
        self.frame.suspend()
        if self.canvas.type(self.window):
            self.canvas.itemconfigure(self.window, state='hidden')

    def shutdown(self):
        return self.frame.shutdown()

    def key(self, keysym, char=''):
        key = keysym.lower()
        if key in ('escape', 'esc'):
            if self.frame.video._fullscreen is not None:
                self.frame.video.close_fullscreen()
                return None
            return 'close'
        try:
            focus = self.frame.focus_get()
        except tk.TclError:
            focus = None
        if isinstance(focus, (tk.Entry, tk.Text)):
            return None
        if key == 'space':
            self.frame.video.toggle_pause()
        elif key == 'left':
            self.frame.video.seek(self.frame.video.position - 10)
        elif key == 'right':
            self.frame.video.seek(self.frame.video.position + 10)
        elif key == 'f' and self.frame.active_nav.get() == 'PLAYER':
            self.frame.video.open_fullscreen()
        return None
