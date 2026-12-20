"""Windows desktop interface for the RimWorld mod updater."""
import os
import json
import queue
import stat
import threading
import tkinter as tk
import webbrowser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

if __name__ == "__main__" and (Path(__file__).resolve().parent / "runtime").is_dir():
    try:
        from verify_release import verify
        verify(Path(__file__).resolve().parent)
    except (OSError, ValueError, ImportError) as error:
        messagebox.showerror("RimWorld Local Mod Updater",
                             f"배포 파일이 없거나 변경되었습니다. 새 폴더에 압축을 풀어 주세요.\n"
                             f"Missing or changed file. Extract the release to a new folder.\n\n{error}")
        raise SystemExit(1)

from updater_catalog import (
    CONFIG, LEGACY_CONFIG, Registration, batch_install, direct_asset, is_current, latest_date, link_status, load_settings,
    local_index, migrate_settings, needs_browser_archive, package_options, restore_entries, restore_links,
    row_action_state, save_settings, scan_local,
)
from updater_core import (
    ARCHIVE_SUFFIXES, BACKUPS, COMMUNITY_HOSTS, COMMUNITY_ORIGINAL_HOSTS, DC_ORIGINAL_HOST, DRIVE_FILE_PREFIX,
    IMAGE_ARCHIVE_SUFFIXES, MEGA_FILE_PREFIX, PackageMismatch, Remote, UpdateError, community_original_page, community_page,
    delete_backup, delete_installed, display_date, drive_page,
    guess_mods_dirs, inspect_asset, install_local_archives, list_backups, lookup, loverslab_page, mega_page, mods_root,
    prepare_local_archive, recover_updates, repair_mod_permissions, repairable_mod_folders, repo_slug, repository_key,
    repository_url, restore_backup, update, update_lock,
)
from updater_loverslab import lookup_loverslab
from updater_loverslab_browser import BrowserInteractionRequired, account_folder, download_with_account, tidy_account_download
from updater_browser_pages import (
    connect_loverslab_account, lookup_loverslab_session,
    loverslab_account_status,
)
from updater_accounts import connect_mega_account, disconnect_download_account, drive_download_account_status, mega_account_status
from updater_community import CloudFile, community_file_key, download_original, find_browser_originals, find_originals
from updater_drive import connect_drive_account, download_drive
from updater_discovery import discover_sources
from updater_mega import (
    connect_mega_cli_account, disconnect_mega_cli_account, download_mega, mega_cli_account_status, mega_client,
)
from updater_share_status import AVAILABLE, UNAVAILABLE, share_status
from updater_cloud_backup import (
    MOD_BACKUP_FOLDER, connect_account as connect_cloud_account, download_backup as download_cloud_backup, forget_account,
    list_backups as list_cloud_backups, load_account, read_settings_file, save_account, upload_backup, upload_mod_archive,
    write_atomic,
)
from updater_i18n import LANGUAGES, PREFERENCE, get_language, read_language, release_text, share_text, tr, use_language
from updater_download_progress import DownloadProgress
import updater_auto as auto
import updater_ai as ai_api
from updater_ai_ui import ModelPicker
from updater_selection import BatchPicker, eligible as batch_keys
import updater_tools as tools
from updater_i18n import tx
from updater_core import integrity, Cancelled

BG = "#edf2f6"
PANEL = "#ffffff"
INK = "#172b40"
SUBTLE = "#49647c"
ACCENT = "#1d5b92"
ERROR = "#a02532"
SUCCESS = "#1c6450"
COLUMNS = ((210, 2), (135, 0), (135, 0), (144, 1), (48, 0), (155, 0))
ACCOUNT_DOWNLOAD = object()
LOVERSLAB_LOGIN = object()
COMMUNITY_ORIGINAL = object()


def short_date(value):
    if not value:
        return "—"
    try:
        return display_date(value)
    except (ValueError, TypeError):
        return "—"


def lookup_entry(entry):
    if not entry.is_loverslab:
        return lookup(entry.url)
    try:
        return lookup_loverslab(entry.url)
    except UpdateError:
        if os.name != "nt":
            raise
    return lookup_loverslab_session(entry.url)


def browser_zip_url(value):
    repo = repo_slug(value)
    if repo.startswith(DRIVE_FILE_PREFIX):
        return drive_page(value)[1]
    if repo.startswith(MEGA_FILE_PREFIX):
        return mega_page(value)[1]
    if repo.partition("/")[0] in COMMUNITY_ORIGINAL_HOSTS:
        return community_original_page(value)[1]
    if repo.partition("/")[0] in COMMUNITY_HOSTS:
        return community_page(value)[1]
    return loverslab_page(value)[1] if repo.startswith("loverslab.com/files/file/") else repository_url(repo)


def open_browser(parent, url):
    try:
        if webbrowser.open(url, new=2):
            return
    except (OSError, webbrowser.Error):
        pass
    messagebox.showerror(tr("브라우저 열기"), tr('기본 브라우저에서 이 주소를 직접 열어 주세요.\n{0}', url), parent=parent)


def archive_source_signature(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def delete_applied_archive(path, original):
    try:
        if original is None or archive_source_signature(path) != original:
            return tr('선택한 압축 파일의 원본을 확인할 수 없어 삭제를 건너뛰었습니다. {0}', path.name)
        path.unlink()
        tidy_account_download(path.parent)
    except FileNotFoundError:
        pass
    except OSError as exc:
        return tr('압축 파일을 삭제하지 못했습니다. {0}', exc)
    return ""


def apply_mod_archive(path, entry, asset, progress, *, local_zip=None, install_new=False, prepared=None,
                      source_signature=None, account=None):
    remote = entry.remote or Remote(entry.repo, "브라우저 다운로드", "", ())
    cleanup_archive = local_zip is not None and entry.browser_download
    backup_original = account and account.auto_mod_backup and cleanup_archive
    original = source_signature
    if cleanup_archive and prepared is None:
        try:
            original = archive_source_signature(local_zip)
        except OSError:
            pass
    cloud_message = cloud_warning = ""

    def backup_archive(snapshot, filename, digest):
        nonlocal cloud_message, cloud_warning
        try:
            _, created = upload_mod_archive(account, snapshot, filename, digest, progress)
            cloud_message = (tr("Google Drive에 모드 원본을 백업했습니다.") if created
                             else tr("같은 모드 원본이 Google Drive에 있습니다."))
        except (OSError, UpdateError, ValueError, KeyError) as error:
            cloud_warning = tr('모드 원본 백업 실패 · {0} 내려받은 원본은 보관했습니다.', error)

    try:
        name, backup = update(path, remote, asset, progress, expected_package_id=entry.package_id,
                              local_zip=local_zip, install_new=install_new,
                              archive_applied=backup_archive if backup_original else None, prepared=prepared)
        cleanup_warning = ""
        if cleanup_archive and (install_new or backup) and not cloud_warning:
            cleanup_warning = delete_applied_archive(local_zip, original)
        return name, backup, cloud_warning or cleanup_warning, cloud_message
    finally:
        if prepared is not None:
            prepared.close()


class HoverTip:
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.timer = None
        self.popup = None
        widget.bind("<Enter>", self.schedule, add="+")
        for event in ("<Leave>", "<ButtonPress>", "<Unmap>", "<Destroy>"):
            widget.bind(event, self.hide, add="+")

    def schedule(self, event):
        self.hide()
        self.timer = self.widget.after(450, self.show)

    def show(self):
        self.timer = None
        popup = tk.Toplevel(self.widget)
        popup.overrideredirect(True)
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        popup.geometry(f"{x:+d}{y:+d}")
        tk.Label(popup, text=self.text, font=("Malgun Gothic", 10), fg=INK,
                 bg="#ffffe5", padx=6, pady=3, relief="solid", borderwidth=1).pack()
        self.popup = popup

    def hide(self, event=None):
        if self.timer is not None:
            self.widget.after_cancel(self.timer)
            self.timer = None
        if self.popup is not None:
            if self.popup.winfo_exists():
                self.popup.destroy()
            self.popup = None


class CloudSetupHelp(simpledialog.Dialog):
    def __init__(self, parent):
        super().__init__(parent, tr("Google Drive 첫 연결 도움말"))

    def body(self, frame):
        steps = (
            (tr("1. Google Cloud 프로젝트 만들기"),
             tr("Google Cloud에 로그인하고 새 프로젝트를 만드세요. 이후 단계에서도 같은 프로젝트를 선택하세요."),
             tr("프로젝트 만들기"), "https://console.cloud.google.com/projectcreate"),
            (tr("2. Google Drive API 켜기"),
             tr("Google Drive API 페이지에서 방금 만든 프로젝트를 선택하고 [사용]을 누르세요."),
             tr("Drive API 열기"), "https://console.cloud.google.com/apis/library/drive.googleapis.com"),
            (tr("3. Google 로그인 동의 화면 설정"),
             tr("Google Auth Platform에서 [시작하기]를 누르고 앱 이름과 이메일을 입력하세요. 개인 Google 계정은 "
             "대상에서 [외부]를 선택하세요. 게시 상태가 테스트 중이면 [대상] → [테스트 사용자]에 백업에 쓸 계정을 추가하세요."),
             tr("Google Auth Platform 열기"), "https://console.cloud.google.com/auth/overview"),
            (tr("4. 데스크톱 앱 OAuth JSON 받기"),
             tr("[클라이언트] → [클라이언트 만들기]에서 앱 유형을 [데스크톱 앱]으로 선택하세요. "
             "만든 클라이언트의 JSON 파일을 내려받으세요."),
             tr("OAuth 클라이언트 열기"), "https://console.cloud.google.com/auth/clients"),
            (tr("5. 업데이터에서 Google 계정 연결"),
             tr("이 창을 닫고 [Google 계정 연결]을 눌러 내려받은 JSON을 선택하세요. "
             "브라우저에서 백업에 쓸 Google 계정으로 로그인하고 접근을 허용하세요."),
             None, None),
        )
        for title, description, link, url in steps:
            step = ttk.Frame(frame, padding=(10, 4))
            step.pack(fill="x")
            heading = ttk.Frame(step)
            heading.pack(fill="x")
            ttk.Label(heading, text=title, font=("Malgun Gothic", 10, "bold")).pack(side="left")
            if url:
                ttk.Button(heading, text=link, command=lambda url=url: open_browser(self, url)).pack(side="right")
            ttk.Label(step, text=description, justify="left", wraplength=550).pack(anchor="w")

        ttk.Label(frame, justify="left", wraplength=550,
                  text=tr("다른 PC에서 복원할 때도 같은 OAuth JSON과 Google 계정을 사용하세요. "
                       "테스트 상태의 연결은 7일 뒤 다시 로그인해야 할 수 있습니다.")).pack(anchor="w", padx=10, pady=(8, 0))

    def buttonbox(self):
        close = ttk.Button(self, text=tr("닫기"), command=self.cancel)
        close.pack(pady=(0, 8))
        self.initial_focus = close
        self.bind("<Escape>", self.cancel)


class ChoiceDialog(simpledialog.Dialog):
    def __init__(self, parent, title, prompt, labels, *, width=58):
        self.prompt = prompt
        self.labels = labels
        self.width = width
        super().__init__(parent, title)

    def body(self, frame):
        ttk.Label(frame, text=self.prompt).pack(anchor="w", padx=12, pady=(10, 6))
        self.choices = tk.Listbox(frame, width=self.width, height=min(len(self.labels), 9), exportselection=False)
        self.choices.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        for label in self.labels:
            self.choices.insert("end", label)
        self.choices.selection_set(0)
        self.choices.bind("<Double-Button-1>", self.ok)
        return self.choices

    def apply(self):
        selected = self.choices.curselection()
        if selected:
            self.result = selected[0]

    def buttonbox(self):
        buttons = ttk.Frame(self)
        ttk.Button(buttons, text=tr("확인"), width=10, command=self.ok, default="active").pack(side="left", padx=5, pady=5)
        ttk.Button(buttons, text=tr("취소"), width=10, command=self.cancel).pack(side="left", padx=5, pady=5)
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)
        buttons.pack()


class MultiChoiceDialog(ChoiceDialog):
    def __init__(self, parent, title, prompt, labels, action, *, all_action=None):
        self.action = action
        self.all_action = all_action
        super().__init__(parent, title, prompt, labels, width=72)

    def body(self, frame):
        ttk.Label(frame, text=self.prompt).pack(anchor="w", padx=12, pady=(10, 6))
        files = ttk.Frame(frame)
        files.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.choices = tk.Listbox(files, width=self.width, height=min(len(self.labels), 12),
                                  selectmode="multiple", exportselection=False)
        self.choices.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(files, command=self.choices.yview)
        scroll.pack(side="right", fill="y")
        self.choices.configure(yscrollcommand=scroll.set)
        self.choices.insert("end", *self.labels)
        return self.choices

    def buttonbox(self):
        buttons = ttk.Frame(self, padding=(12, 0, 12, 10))
        buttons.pack(fill="x")
        def select(all_items):
            if all_items:
                self.choices.selection_set(0,"end")
            else:
                self.choices.selection_clear(0,"end")
            self.choices.event_generate("<<ListboxSelect>>")
        if not self.all_action:
            ttk.Button(buttons,text=tx("전체 선택","Select all"),command=lambda:select(True)).pack(side="left")
            ttk.Button(buttons,text=tx("전체 해제","Clear all"),command=lambda:select(False)).pack(side="left")
        if self.all_action:
            ttk.Button(buttons, text=self.all_action, command=self.choose_all).pack(side="left", padx=(0, 6))
        confirm = ttk.Button(buttons, text=self.action, command=self.ok, style="Primary.TButton", state="disabled")
        confirm.pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text=tr("취소"), command=self.cancel).pack(side="right")
        self.choices.bind("<<ListboxSelect>>", lambda _: confirm.configure(
            state="normal" if self.choices.curselection() else "disabled"
        ))
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def choose_all(self):
        self.choices.selection_set(0, "end")
        self.ok()

    def validate(self):
        return bool(self.choices.curselection())

    def apply(self):
        self.result = self.choices.curselection()


class CommunityFilesDialog(MultiChoiceDialog):
    def __init__(self, parent, labels):
        super().__init__(parent, tr("게시글 파일 선택"),
                         tr("설치할 파일을 하나 이상 고르거나 [전체 설치]를 누르세요."), labels,
                         tr("선택 파일 설치"), all_action=tr("전체 설치"))


class BrowserZipDialog(simpledialog.Dialog):
    def __init__(self, parent, url):
        self.url = browser_zip_url(url)
        self.drive = self.url.startswith("https://" + DRIVE_FILE_PREFIX)
        self.mega = self.url.startswith("https://" + MEGA_FILE_PREFIX)
        self.loverslab = self.url.startswith("https://www.loverslab.com/files/file/")
        host = self.url.split("/")[2]
        self.community_original = host in COMMUNITY_ORIGINAL_HOSTS
        self.community = host in COMMUNITY_HOSTS or self.community_original
        if self.drive:
            title = tr("구글 드라이브 파일 적용")
        elif self.mega:
            title = tr("MEGA 파일 적용")
        elif self.loverslab:
            title = tr("LoversLab 파일 적용")
        elif self.community_original:
            site = tr("디시인사이드") if host == DC_ORIGINAL_HOST else tr("아카라이브")
            title = tr('{0} 원본 이미지 적용', site)
        elif self.community:
            title = tr("커뮤니티 게시글 파일 적용")
        else:
            title = tr("브라우저로 받은 파일 적용")
        super().__init__(parent, title)

    def body(self, frame):
        prompt = tr("브라우저에서 받은 모드 압축 파일(ZIP, RAR, 7z)을 선택하세요.")
        if self.url.startswith("https://gitgud.io/"):
            prompt = tr("브라우저에서 master 브랜치(없으면 기본 브랜치)의 ZIP을 받거나 모드 배포 파일을 선택하세요.")
        elif self.loverslab:
            prompt = (tr("처음에는 [LoversLab 로그인]을 눌러 사이트에서 로그인한 뒤 창을 닫으세요.\n"
                      "[계정으로 다운로드]는 같은 로그인으로 등록한 모드 페이지를 엽니다.\n"
                      "설치나 업데이트가 완료되면 받은 파일을 자동으로 삭제합니다."))
        elif self.drive:
            prompt = (tr("[다운로드 및 적용]을 누르면 공유된 모드 파일을 받습니다.\n"
                      "로그인이나 다운로드 확인이 필요하면 구글 드라이브 창에서 진행할 수 있습니다."))
        elif self.mega:
            prompt = (tr("[다운로드 및 적용]을 누르면 MEGA 공유 파일을 받습니다.\n"
                      "MEGAcmd가 없으면 전용 MEGA 창의 다운로드 버튼을 눌러 적용할 수 있습니다."))
        elif self.community_original:
            prompt = (tr("[다운로드 및 적용]으로 등록한 원본 이미지의 압축 데이터를 검사하고 설치합니다.\n"
                      "주소가 만료되면 게시글에서 이미지를 원본으로 다시 열고 새 주소를 등록하세요."))
        elif self.community:
            prompt = (tr("[게시글 파일 찾기]는 게시글에 있는 원본 이미지와 MEGA·Google Drive 개별 파일 링크를 찾습니다.\n"
                      "게시글을 읽지 못하면 브라우저에서 이미지를 원본으로 열고 그 주소를 붙여 넣을 수 있습니다."))
        prompt += tr("\nJPG, PNG 등 이미지 확장자로 저장된 압축 파일도 바로 선택할 수 있습니다.")
        ttk.Label(frame, text=prompt,
                  wraplength=370, justify="left").pack(anchor="w", padx=12, pady=12)
        if self.loverslab:
            ttk.Button(frame, text=tr("LoversLab 로그인"), command=self.choose_loverslab_login).pack(
                anchor="w", padx=12, pady=(0, 8))
        if self.community and not self.community_original:
            ttk.Button(frame, text=tr("원본 주소 붙여넣기"), command=self.choose_community_original).pack(
                anchor="w", padx=12, pady=(0, 8))

    def buttonbox(self):
        buttons = ttk.Frame(self, padding=(12, 0, 12, 10))
        buttons.pack(fill="x")
        supported_source = self.loverslab or self.drive or self.mega or self.community
        if supported_source:
            if self.community and not self.community_original:
                label = tr("게시글 파일 찾기")
            else:
                label = tr("계정으로 다운로드") if self.loverslab else tr("다운로드 및 적용")
            ttk.Button(buttons, text=label, style="Primary.TButton",
                       command=self.choose_account_download).pack(side="left", padx=(0, 5))
        ttk.Button(buttons, text=tr("브라우저에서 열기"), command=self.open_page).pack(side="left", padx=(0, 5))
        ttk.Button(buttons, text=tr("받은 파일 선택"), style="TButton" if supported_source else "Primary.TButton",
                   command=self.choose_zip).pack(side="left", padx=5)
        ttk.Button(buttons, text=tr("닫기"), command=self.cancel).pack(side="right", padx=(5, 0))
        self.bind("<Escape>", self.cancel)

    def open_page(self):
        open_browser(self, self.url)

    def choose_account_download(self):
        self.result = ACCOUNT_DOWNLOAD
        self.cancel()

    def choose_community_original(self):
        self.result = COMMUNITY_ORIGINAL
        self.cancel()

    def choose_loverslab_login(self):
        self.result = LOVERSLAB_LOGIN
        self.cancel()

    def choose_zip(self):
        downloads = Path.home() / "Downloads"
        supported = tuple(f"*{suffix}" for suffix in (*ARCHIVE_SUFFIXES, *IMAGE_ARCHIVE_SUFFIXES))
        chosen = filedialog.askopenfilename(
            parent=self, title=tr("다운로드한 모드 파일 선택"),
            initialdir=str(downloads if downloads.is_dir() else Path.home()),
            filetypes=[(tr("모드 압축 파일 및 이미지"), supported), (tr("모든 파일"), "*")],
        )
        if chosen:
            self.result = Path(chosen)
            self.cancel()


class BatchReportDialog(simpledialog.Dialog):
    def __init__(self, parent, summary, issues, *, title=None):
        self.summary = summary
        self.issues = issues
        super().__init__(parent, title or tr("일괄 설치·업데이트 결과"))

    def body(self, frame):
        ttk.Label(frame, text=self.summary).pack(anchor="w", padx=12, pady=8)
        report = ScrolledText(frame, width=68, height=min(14, max(5, 2 * len(self.issues))), wrap="word",
                              font=("Malgun Gothic", 10))
        report.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        report.insert("1.0", "\n\n".join(self.issues))
        report.configure(state="disabled")
        return report

    def buttonbox(self):
        ttk.Button(self, text=tr("닫기"), command=self.cancel).pack(pady=(0, 8))
        self.bind("<Escape>", self.cancel)


class BackupDialog(simpledialog.Dialog):
    def __init__(self, parent, backups, *, delete=False):
        self.backups = backups
        self.action_label = tr("선택한 백업 삭제") if delete else tr("선택한 백업 복원")
        super().__init__(parent, tr("백업된 버전 삭제") if delete else tr("백업된 모드 불러오기"))

    def body(self, frame):
        frame.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(frame, columns=("name", "saved", "version", "package"), show="headings",
                                 selectmode="browse", height=min(len(self.backups), 12))
        for column, label, width in (
            ("name", tr("모드"), 208), ("saved", tr("백업 시각"), 156),
            ("version", tr("배포 기록"), 150), ("package", "packageId", 190),
        ):
            self.tree.heading(column, text=label, anchor="w")
            self.tree.column(column, width=width, minwidth=85)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=(10, 4))
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns", padx=(0, 10), pady=(10, 4))
        self.tree.configure(yscrollcommand=scroll.set)
        for index, backup in enumerate(self.backups):
            self.tree.insert("", "end", iid=str(index), values=(
                backup.info.name, backup.saved_at.strftime("%Y-%m-%d %H:%M:%S"),
                release_text(backup.version) or "—", backup.info.package_id,
            ))
        return self.tree

    def buttonbox(self):
        buttons = ttk.Frame(self, padding=(10, 0, 10, 8))
        buttons.pack(fill="x")
        self.restore_button = ttk.Button(buttons, text=self.action_label, style="Primary.TButton",
                                         command=self.ok, state="disabled")
        self.restore_button.pack(side="right")
        ttk.Button(buttons, text=tr("취소"), command=self.cancel).pack(side="right", padx=(0, 6))
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.restore_button.configure(
            state="normal" if self.tree.selection() else "disabled"
        ))
        self.bind("<Escape>", self.cancel)

    def validate(self):
        return bool(self.tree.selection())

    def apply(self):
        self.result = self.backups[int(self.tree.selection()[0])]


class RegistryRow:
    def __init__(self, app, key):
        frame = app.rows
        identity = ttk.Frame(frame, padding=(8, 7), style="Panel.TFrame")
        wrap = COLUMNS[0][0] - 15
        self.name = ttk.Label(identity, style="Panel.TLabel", wraplength=wrap)
        self.name.pack(anchor="w")
        self.address = ttk.Label(identity, style="Address.TLabel", wraplength=wrap, cursor="hand2", takefocus=True)
        self.address.pack(anchor="w")
        for gesture in ("<ButtonRelease-1>", "<ButtonRelease-3>", "<Return>", "<space>"):
            self.address.bind(gesture, lambda event: app.show_address_menu(event, key))
        self.labels = tuple(ttk.Label(frame, padding=(8, 7), wraplength=width - 15) for width, _ in COLUMNS[1:4])
        self.remove = ttk.Button(frame, text=tr("삭제"), width=0, command=lambda: app.remove(key))
        self.action = ttk.Button(frame, style="Primary.TButton", command=lambda: app.row_action(key))
        self.cells = (identity, *self.labels, self.remove, self.action)
        self.separator = ttk.Separator(frame)
        self.index = None
        self.contents = None
        self.states = None

    def configure(self, index, contents, states):
        if index != self.index:
            row = 2 * index
            for column, widget in enumerate(self.cells):
                options = {"padx": 7} if column == 5 else {}
                widget.grid(row=row, column=column, sticky="ew", **options)
            self.separator.grid(row=row + 1, column=0, columnspan=len(COLUMNS), sticky="ew")
            self.index = index
        if contents != self.contents:
            name, address, labels, action = contents
            self.name.configure(text=name)
            self.address.configure(text=address)
            for widget, (text, style) in zip(self.labels, labels):
                widget.configure(text=text, style=style)
            self.action.configure(text=action)
            self.contents = contents
        if states != self.states:
            self.remove.configure(state=states[0])
            self.action.configure(state=states[1])
            self.states = states

    def destroy(self):
        for widget in (*self.cells, self.separator):
            widget.destroy()

    def hide(self):
        if self.index is not None:
            for widget in (*self.cells, self.separator):
                widget.grid_remove()
            self.index = None


class UpdaterApp:
    def __init__(self, root):
        self.root = root
        self.reopen_for_language = False
        self.root.tk.call("package", "require", "msgcat")
        self.root.tk.call("::msgcat::mclocale", get_language())
        self.root.title(tr("림월드 로컬 모드 업데이터"))
        self.root.configure(background=BG)
        self.root.minsize(930, 570)
        self.root.geometry("1060x680")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(2, weight=1)

        saved_mods, self.entries = load_settings(CONFIG)
        self.mods = tk.StringVar(value=saved_mods or str(next(guess_mods_dirs(), "")))
        self.url = tk.StringVar()
        self.filter_missing = tk.BooleanVar()
        self.local = []
        self.local_by_package = {}
        self.table_mods = {}
        self.lookup_errors = set()
        self.pending_heads = set()
        self.head_cancel = threading.Event()
        self.browser_archive_required = set()
        self.root_path = None
        self.busy = False
        self.events = queue.Queue()
        self.last_backup = None
        self.cloud_window = None
        self.cloud_pending = False
        self.cloud_error = ""
        self.cloud_account = None
        try:
            self.cloud_account = load_account()
        except (OSError, UpdateError) as error:
            self.cloud_error = str(error)

        self.init_extras()
        self.configure_styles()
        self.build()
        self.begin_head_checks()
        self.reload_local(show_status=False)
        self.poll_timer = self.root.after(70, self.poll)

    def init_extras(self):
        self.checks = {}
        self.recent_accounts = {}
        self.retry_keys = set()
        self.failure_details = {}
        self.filter_mode = tk.StringVar(value="all")
        self.cancel_action = None
        self.options_path = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "RimWorldGitHubUpdater" / "Discovery"
        self.options = tools.read_json(self.options_path / "options.json")
        self.activity = []
        self.discovery = None
        self.discovery_result = None
        self.scheduled = True
        self.visible_keys = set()

    def extra_controls(self, search, footer):
        self.retry_checks_button = ttk.Button(search, command=self.retry_checks, style="Retry.TButton")
        self.retry_batch_button = ttk.Button(search, command=self.retry_batch, style="Retry.TButton")
        self.retry_checks_button.grid(row=0, column=4, padx=(8, 5))
        self.retry_batch_button.grid(row=0, column=5)
        self.filters = ttk.Frame(self.reg_tab, style="Panel.TFrame")
        self.filters.grid(row=0, column=0, sticky="ew", padx=7, pady=3)
        self.filter_items = {}
        for key, title in (("all",tx("전체","All")), ("updates",tx("업데이트","Updates")),
                           ("missing",tx("미설치","Missing")), ("errors",tx("확인 필요","Check")),
                           ("issues",tx("파일 변경","Changes")), ("pinned",tx("고정","Pinned"))):
            item = ttk.Radiobutton(self.filters, variable=self.filter_mode, value=key,
                                   command=self.search_registry, style="Toolbutton")
            item.pack(side="left", padx=1)
            self.filter_items[key] = item, title
        self.unlinked_button = ttk.Button(self.filters, command=self.unlinked)
        self.unlinked_button.pack(side="right")
        self.stop = ttk.Button(footer, text=tr("취소"), command=self.stop_task)
        self.overall = ttk.Label(footer, style="Muted.TLabel")
        self.root.bind("<Control-f>", self.focus_search)
        self.root.bind("<F5>", lambda _: self.refresh_dates())

    def focus_search(self, event=None):
        if self.cloud_window and self.cloud_window.winfo_exists():
            return
        self.tabs.select(self.reg_tab)
        self.registry_search.focus_set()
        self.registry_search.selection_range(0, "end")

    def unlinked(self):
        self.filter_missing.set(True)
        self.tabs.select(self.local_tab)
        self.render_local()

    def reset_search(self):
        self.filter_mode.set("all")
        self.registry_query.set("")

    def filter_rows(self, registry, unregistered):
        def keys(row):
            entry, installed, _, status = row
            yield "all"
            if entry.pinned:
                yield "pinned"
            if any(pkg in self.checks for pkg in entry.package_ids):
                yield "issues"
            if status == tr("업데이트 가능"):
                yield "updates"
            if status == tr("설치본 없음"):
                yield "missing"
            if (entry.key in self.lookup_errors or entry.key in self.retry_keys or not entry.package_id or
                    len(installed) > 1 or (entry.share_status and entry.share_status != AVAILABLE)
                    or (installed and not entry.browser_download and not str(installed[0].marker.get("key","")).startswith(("commit:","asset:","tag:"))
                        and status != tr("최신 배포 설치됨"))):
                yield "errors"
        rows = [(r,set(keys(r))) for r in registry]
        counts = Counter(k for _, ks in rows for k in ks)
        for k, (widget, label) in self.filter_items.items():
            widget.configure(text=f"{label} {counts[k]}")
        self.unlinked_button.configure(text=tx("주소 없음 {0} ›", "Unlinked {0} ›", unregistered))
        mode = self.filter_mode.get()
        return [r for r, ks in rows if mode in ks]

    def stop_task(self):
        if self.cancel_action:
            self.cancel_action.set()
            self.stop.configure(state="disabled")
            self.set_status(tx("안전하게 중지하는 중…", "Stopping at a safe point…"))

    def allow_cancel(self, total=0):
        self.cancel_action = threading.Event()
        self.stop.configure(state="normal")
        self.stop.grid(row=3, column=3, sticky="e")
        if total:
            self.batch_count(0, total)
        return self.cancel_action

    def batch_count(self, n, total):
        self.overall.configure(text=tx("전체 {0}/{1}건 · {2}%", "Overall {0}/{1} · {2}%",n,total,round(100*n/total)))
        self.overall.grid(row=3, column=0, sticky="w")

    def select_batch(self):
        if self.busy:
            return
        error = self.read_local()
        self.render()
        if error or not self.root_path:
            self.set_status(error or tr("Mods 폴더를 먼저 선택하세요."),ERROR)
            return
        keys = batch_keys(self.entries.values(),self.visible_keys,self.checks)
        if not keys:
            self.set_status(tx("목록에 선택 가능한 Git 모드가 없습니다.", "No selectable Git mods in this view."))
            return
        picker = BatchPicker(self, keys)
        self.root.wait_window(picker)
        if picker.result:
            self.install_batch(picker.result)

    def retry_batch(self):
        if not self.retry_keys & self.entries.keys():
            self.set_status(tx("실패한 일괄 설치가 없습니다.", "No failed batch installs."))
            return
        self.install_batch(self.retry_keys)

    def failed_checks(self):
        return {e.key for e in self.entries.values()
                if e.key in self.lookup_errors or e.share_status == UNAVAILABLE}

    def retry_checks(self):
        keys = self.failed_checks()
        if keys:
            self.refresh_dates(keys)
        else:
            self.set_status(tx("재시도할 조회가 없습니다.", "No failed checks to retry."))

    def record(self, line):
        self.activity.insert(0, datetime.now().strftime("%H:%M:%S  ") + str(line)[:350])
        del self.activity[200:]

    def show_activity(self):
        errors = [f"{self.entries[k].name or self.entries[k].repo} · {v}" for k,v in self.failure_details.items()
                  if k in self.entries and k in self.lookup_errors]
        BatchReportDialog(self.root,tx("이번 실행 · 최근 작업 200건","This session · last 200 actions"),
                          errors+self.activity or ["—"], title=tx("작업 기록", "Activity"))

    def toggle_pin(self):
        entry = self.entries.get(self.address_menu_key)
        if not self.busy and entry and self.store_entry(replace(entry,pinned=not entry.pinned)):
            self.set_status(tx("일괄 작업에서 제외했습니다. 직접 업데이트는 가능합니다.",
                               "Excluded from batch. Manual updates are available.") if not entry.pinned
                            else tx("고정을 해제했습니다.", "Unpinned."))

    def view_history(self):
        entry = self.entries[self.address_menu_key]
        copies = self.local_by_package.get(entry.package_id, [])
        local = copies[0] if len(copies)==1 else None
        def work(progress):
            remote = lookup_entry(entry)
            return remote, tools.history(entry, local, remote)
        def received(result):
            remote, lines = result
            self.pending_heads.discard(entry.key)
            self.lookup_errors.discard(entry.key)
            self.store_entry(replace(entry, remote=remote, checked_at=tools.now()))
            BatchReportDialog(self.root, entry.name or entry.repo, lines, title=tx("업데이트 내역", "Changes"))
        self.run_task(tx("커밋과 변경 파일 확인 중…", "Comparing commits and files…"), work, received)

    def audit(self, mods=None):
        if self.busy or not self.root_path:
            return
        mods = tuple(self.local if mods is None else mods)
        cancel = self.allow_cancel()
        def work(progress):
            checked, notes = {}, []
            for i, mod in enumerate(mods,1):
                if cancel.is_set():
                    break
                progress(tx("파일 검사 {0}/{1} · {2}", "Checking {0}/{1} · {2}", i,len(mods),mod.name))
                try:
                    diff = integrity(mod.folder)
                    if diff is None:
                        notes.append(mod.name+" · "+tx("검사 기록 없음 · 원본 비교 가능", "No baseline · compare to source"))
                    elif any(diff):
                        checked[mod.package_id] = (mod.folder, mod.marker)
                        notes.append(mod.name+"\n"+tools.change_text(diff))
                except (UpdateError, ValueError, OSError) as exc:
                    notes.append(f"{mod.name} · {exc}")
            return checked, notes
        def show(result):
            checked, notes = result
            if not cancel.is_set():
                for m in mods:
                    self.checks.pop(m.package_id, None)
            self.checks.update(checked)
            self.render_registry()
            title = tx("파일 검사", "File check")
            summary = tx("변경 {0}개 · 주소 메뉴에서 원본과 비교 및 복구", "{0} changed · compare or repair from address menu",len(checked))
            self.set_status(tr("취소") if cancel.is_set() else summary)
            BatchReportDialog(self.root, summary, notes or [tr("취소") if cancel.is_set() else tx("모두 일치","All matched")],title=title)
        self.run_task(tx("설치 파일 검사", "Checking installed files"), work, show)

    def compare_install(self, mod=None):
        if self.busy or not self.root_path:
            return
        if mod is None:
            entry = self.entries[self.address_menu_key]
        else:
            # A manual repair must keep an existing registration associated with its source.
            entry = next((replace(e,package_id=mod.package_id) for e in self.entries.values()
                          if mod.package_id in e.package_ids and e.key == repository_key(str(mod.marker.get("repo","")))),
                         Registration("",mod.package_id,mod.name))
        manual = mod is not None or entry.browser_download
        source = None
        if manual:
            chosen = filedialog.askopenfilename(parent=self.root, title=tx("비교할 원본 선택","Select source archive"),
                         filetypes=[(tx("원본 파일","Source"),"*.zip *.rar *.7z *.png *.jpg *.jpeg *.webp *.gif *.bmp")])
            if not chosen:
                return
            source = Path(chosen)
        root = str(self.root_path)
        snapshot = []
        def work(progress):
            remote = Remote(entry.repo,"","",()) if manual else lookup_entry(entry)
            asset = None if manual else direct_asset(entry,remote)
            if not manual and asset is None:
                raise UpdateError(tx("먼저 모드 연결 다시 확인에서 배포 파일을 선택하세요.", "Relink the release asset first."))
            signature = archive_source_signature(source) if manual else None
            diff = update(root,remote,asset,progress,expected_package_id=entry.package_id,local_zip=source,preview=True,snapshot=snapshot)
            return remote,asset,diff,signature
        def received(result):
            remote,asset,diff,signature = result
            if not manual:
                self.pending_heads.discard(entry.key)
                self.lookup_errors.discard(entry.key)
                self.store_entry(replace(entry,remote=remote,checked_at=tools.now()))
            title = tx("원본 비교 · 재설치", "Compare and reinstall")
            summary = tx("적용 시 기존 설치본 전체를 백업한 뒤 원본으로 교체합니다.",
                         "Applying replaces the whole mod after a full backup.")
            if any(diff):
                BatchReportDialog(self.root,summary,[tools.change_text(diff)],title=title)
            prompt = tx("로컬 수정도 원본으로 돌아갑니다. 백업 후 재설치할까요?",
                        "Local edits will be reset. Back up and reinstall?") if any(diff) else tx(
                        "파일이 일치합니다. 백업 후 같은 버전을 재설치하고 검사 기준과 버전 기록을 갱신할까요?",
                        "Files match. Back up and reinstall to refresh the file and version records?")
            if not messagebox.askyesno(title,prompt,parent=self.root,default="no"):
                if snapshot:
                    snapshot[0][0].close()
                self.set_status(tx("설치본을 유지했습니다.", "Kept installed files."))
                return
            def apply(progress):
                if source and (not signature or archive_source_signature(source)!=signature):
                    raise UpdateError(tx("원본 파일이 변경되었습니다.", "Source archive changed."))
                try:
                    return update(root,remote,asset,progress,expected_package_id=entry.package_id,local_zip=source,force=True,snapshot=snapshot)
                finally:
                    if snapshot:
                        snapshot[0][0].close()
            def done(value):
                self.checks.pop(entry.package_id,None)
                self.reload_local(False)
                self.set_status(tx("{0} 백업 및 재설치 완료","Backed up and reinstalled {0}",value[0]), SUCCESS)
            self.run_download(title,apply,done)
        self.run_download(tx("원본과 비교 중…","Comparing original…"),work,received)

    def compatibility(self):
        if self.busy or not self.root_path:
            return
        root = self.root_path
        version = self.options.get("version","auto")
        if version not in ("1.5","1.6","1.7","1.8"):
            version = tools.game_version(root)
        title = tx("호환성·중복 검사","Compatibility")
        def show(lines):
            summary = tx("RimWorld {0} · 설치된 모드 기준 {1}건 · 활성화 여부 미반영",
                         "RimWorld {0} · {1} findings across installed mods, including inactive ones",version,len(lines))
            self.set_status(summary)
            BatchReportDialog(self.root,summary,lines or [tx("선언된 문제 없음","No declared issues")],title=title)
        self.run_task(title, lambda p: tools.compatibility(root,version,p), show)

    def retention(self):
        try:
            return max(1,int(self.options.get("keep",3))), max(1,int(self.options.get("days",30)))
        except (ValueError,TypeError):
            return 3,30

    def cleanup(self, automatic=False):
        if self.busy or not self.root_path:
            return
        path = str(self.root_path)
        keep,days = self.retention()
        title = tx("백업 정리","Backup cleanup")
        def execute(approved):
            self.run_task(title, lambda p:tools.prune(path,keep,days,approved),
                          lambda count:self.set_status(tx("로컬 백업 {0}개 정리 완료","Removed {0} local backups",count)))
        def ready(result):
            n,size,old,saved = result
            prompt = tx("전체 {0}개 · {1:.1f} MiB\n최근 {2}개 및 {3}일 이내 백업 보존\n정리 가능 {4}개 · {5:.1f} MiB",
                        "Total {0} · {1:.1f} MiB\nKeep newest {2} and last {3} days\nEligible {4} · {5:.1f} MiB",
                        n,size/1048576,keep,days,len(old),saved/1048576)
            self.set_status(prompt.splitlines()[0])
            if not old:
                messagebox.showinfo(title,prompt,parent=self.root)
            elif messagebox.askyesno(title,prompt+"\n\n"+"\n".join(b.directory.name for b in old[:6])+
                   ("\n…" if len(old)>6 else "")+tx("\n\n대상 전체를 영구 삭제할까요?","\n\nPermanently delete eligible backups?"),
                   parent=self.root,default="no"):
                execute(old)
        if automatic:
            execute(None)
        else:
            self.run_task(title, lambda p:tools.backup_stats(path,keep,days),ready)

    def extra_settings(self,tabs):
        manage = ttk.Frame(tabs,padding=15)
        ai = ttk.Frame(tabs,padding=(14,9))
        tabs.add(manage,text=tx("로컬 관리","Maintenance"))
        tabs.add(ai,text=tx("주소 자동 탐색","Find sources"))
        clean = tk.BooleanVar(value=self.options.get("cleanup") is True)
        startup = tk.BooleanVar(value=self.options.get("startup") is True)
        use_ai = tk.BooleanVar(value=self.options.get("ai") is True)
        ttk.Label(manage,text=tx("로컬 모드 백업","Local mod backups")).pack(anchor="w")
        line = ttk.Frame(manage)
        line.pack(anchor="w",pady=9)
        keep, days = self.retention()
        inputs = []
        for caption, value in ((tx("모드별 최근 개수","Keep per mod"),keep),(tx("보관 일수","Days"),days)):
            ttk.Label(line,text=caption).pack(side="left")
            var = tk.StringVar(value=str(value))
            inputs.append(var)
            spin = ttk.Spinbox(line,from_=1,to=3650,width=6,textvariable=var)
            spin.pack(side="left",padx=(6,16))
        ttk.Checkbutton(manage,text=tx("시작할 때 오래된 백업 자동 정리","Clean old backups at startup"),
                        variable=clean).pack(anchor="w")
        ttk.Label(manage,wraplength=460,text=tx("두 조건을 모두 초과한 로컬 백업만 영구 삭제합니다. 모드별 최신 백업과 Google Drive 백업은 유지합니다.",
                  "Permanently delete local backups only beyond both limits. Always keep the latest and all Drive backups.")).pack(anchor="w",pady=8)
        ttk.Separator(manage).pack(fill="x",pady=8)
        ttk.Label(manage,text=tx("호환성 검사 버전 · 자동 감지 실패 시 1.7","Compatibility target · auto defaults to 1.7")).pack(anchor="w")
        version = ttk.Combobox(manage,width=16,values=("auto","1.5","1.6","1.7","1.8"),state="readonly")
        version.set(self.options.get("version","auto"))
        version.pack(anchor="w",pady=8)
        ttk.Checkbutton(ai,text=tx("시작 시 주소 없는 모드 자동 탐색·등록","Find and register unlinked mods on startup"),
                        variable=startup).pack(anchor="w")
        ttk.Label(ai,wraplength=490,text=tx("GitHub·GitLab·GitGud에서 packageId가 일치하는 단일 후보만 등록합니다.",
                 "Register a single verified packageId match from GitHub, GitLab or GitGud.")).pack(anchor="w",pady=(3,6))
        ttk.Checkbutton(ai,text=tx("검색 실패 시 AI 사용 (요금 발생 가능)","Use AI for unresolved mods (charges may apply)"),
                        variable=use_ai).pack(anchor="w")
        ttk.Label(ai,wraplength=490,text=tx("키 형식을 인식하면 해당 제공사에 모델 목록만 요청합니다. 선택한 모델에는 탐색당 이름·ID 최대 10건을 한 번만 전송합니다.",
                  "Recognized keys request a model list from that provider. One AI call per scan sends up to 10 titles and IDs.")).pack(anchor="w",pady=(4,6))
        picker = self.model_picker = ModelPicker(ai,self.options)
        picker.pack(fill="x")
        def opened(_):
            if tabs.select()==str(ai):
                picker.on_open()
        tabs.bind("<<NotebookTabChanged>>",opened,add="+")
        def save(group):
            if self.busy:
                return
            options = self.options.copy()
            try:
                if group == "manage":
                    a,b = (int(v.get()) for v in inputs)
                    if not (1<=a<=3650 and 1<=b<=3650):
                        raise ValueError()
                    options.update(cleanup=clean.get(),keep=a,days=b,version=version.get())
                else:
                    options["startup"]=startup.get()
                    picker.apply_to(options,use_ai.get())
                write_atomic(self.options_path / "options.json",json.dumps(options).encode())
                self.options = options
                if group == "ai" and self.discovery:
                    self.discovery.set()
            except (OSError,UpdateError,ValueError) as error:
                messagebox.showerror(tr("설정"),str(error) or tx("1~3650 사이로 입력하세요.","Enter 1–3650."),parent=self.cloud_window)
                return
            self.set_status(tx("설정을 저장했습니다.","Settings saved."),SUCCESS)
            return True
        def forget():
            if self.busy:
                return
            try:
                if picker.forget():
                    if self.discovery:
                        self.discovery.set()
                    if self.options.get("provider","openai")==picker.code and self.options.get("base","")==(
                            picker.selected().base if picker.code in ai_api.CUSTOM else ""):
                        use_ai.set(False)
                        save("ai")
                    picker.status.set(tx("이 연결의 키를 삭제했습니다.","Key removed for this connection."))
            except (OSError, UpdateError) as error:
                messagebox.showerror(tr("설정"),str(error),parent=self.cloud_window)
        def run(group):
            if save(group):
                self.cloud_window.destroy()
                if group=="ai":
                    self.auto_link()
                else:
                    self.cleanup()
        for frame,group,action in ((manage,"manage",tx("용량 확인·정리","Review backups")),(ai,"ai",tx("지금 탐색","Find now"))):
            bar = ttk.Frame(frame)
            bar.pack(anchor="w",pady=(7,0))
            ttk.Button(bar,text=tr("적용"),command=lambda g=group:save(g)).pack(side="left")
            ttk.Button(bar,text=action,command=lambda g=group:run(g)).pack(side="left",padx=5)
            if group=="ai":
                ttk.Button(bar,text=tx("키 삭제","Remove key"),command=forget).pack(side="left")

    def auto_link(self, startup=False):
        if self.discovery:
            self.discovery.set()
            self.set_status(tx("자동 탐색을 중지하는 중…","Stopping discovery…"))
            return
        if self.busy or not self.root_path:
            self.set_status(tr("Mods 폴더를 먼저 선택하세요."),ERROR)
            return
        if self.read_local():
            self.render()
            return
        origin = self.root_path
        mods,entries = tuple(self.local), tuple(self.entries.values())
        if startup:
            ignored = self.options.get("excluded", [])
            if isinstance(ignored,list):
                mods = tuple(m for m in mods if auto.package_hash(m.package_id) not in ignored)
        linked = {pid for e in entries for pid in e.package_ids}
        if not any(m.package_id not in linked for m in mods):
            self.set_status(tx("주소가 없는 모드가 없습니다.", "No unlinked mods."))
            return
        enabled = self.options.get("ai") is True
        try:
            svc=ai_api.from_settings(self.options) if enabled else None
        except UpdateError as error:
            self.set_status(str(error),ERROR)
            return
        if not startup:
            text = tx("주소가 없는 모드를 공개 저장소에서 이름·식별자로 검색하고 일치하는 주소를 등록합니다.",
                      "Search public repositories by name and ID, then register matching sources.")
            if enabled:
                text += tx("\n{0} · {1} · 최대 10개, 한 번만 요청 (요금 발생 가능)",
                           "\n{0} · {1} · up to 10 unresolved mods in one call (charges may apply)",
                           svc.name,self.options.get("model",auto.DEFAULT_MODEL))
            if not messagebox.askokcancel(tx("주소 자동 탐색","Find sources"),text,parent=self.root):
                return
        cancel = threading.Event() if startup else self.allow_cancel()
        model = self.options.get("model",auto.DEFAULT_MODEL)
        def work(progress):
            key = ai_api.load_key(svc) if enabled else ""
            if enabled and not key and not svc.optional_key:
                raise UpdateError(tx("설정에서 API 키를 확인하세요.", "Check your API key in settings."))
            return auto.discover_all(mods,entries,progress,cancel,self.options_path/"terms.json",
                                     model=model,key=key,startup=startup,svc=svc)
        def received(result):
            if isinstance(result,Exception):
                self.set_status(str(result),ERROR)
                return
            found,total,used,notes = result
            if cancel.is_set() or self.root_path != origin:
                self.set_status(tr("취소"))
                return
            occupied = {p for e in self.entries.values() for p in e.package_ids}
            found = [e for e in found if e.key not in self.entries and e.package_id not in occupied
                     and len(self.local_by_package.get(e.package_id,()))==1]
            if found:
                updated = self.entries | {e.key:e for e in found}
                if not self.persist(updated):
                    return
                self.entries = updated
                if self.cloud_account and self.cloud_account.auto_backup:
                    self.cloud_pending = True
                self.begin_head_checks(found)
                self.render()
            summary = tx("미등록 {0}개 · 신규 등록 {1}개 · AI {2}토큰",
                         "Unlinked {0} · registered {1} · AI tokens {2}",total,len(found),used)
            self.set_status(summary,ERROR if notes else SUCCESS)
            for note in notes[:30]:
                self.record(note)
            if not startup:
                BatchReportDialog(self.root,summary,[f"{e.name} → {e.repo}" for e in found]+notes or
                                  [tx("일치하는 단일 주소가 없습니다.","No unique match found.")],title=tx("주소 자동 탐색","Find sources"))
        if startup:
            self.discovery = cancel
            self.find_all.configure(text=tx("탐색 중지","Stop search"))
            def background():
                try:
                    result = work(lambda _: None)
                except Exception as exc:
                    result = exc
                self.events.put(("discovery",received,result))
            threading.Thread(target=background,daemon=True).start()
        else:
            self.run_task(tx("미등록 모드 탐색 중…","Finding unlinked mods…"),work,received)

    def on_start_tasks(self):
        if not self.scheduled and not getattr(self,"search_scheduled",False):
            return
        if (self.cloud_window and self.cloud_window.winfo_exists()) or self.busy or self.cloud_pending or not self.root_path:
            return
        if self.scheduled:
            self.scheduled = False
            self.search_scheduled = self.options.get("startup") is True
            if self.options.get("cleanup") is True:
                self.cleanup(True)
                return
        if getattr(self,"search_scheduled",False):
            self.search_scheduled = False
            self.auto_link(True)

    def configure_styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=("Malgun Gothic", 10))
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("Panel.TLabel", foreground=INK, background=PANEL)
        style.configure("Address.TLabel", foreground=ACCENT, background=PANEL,
                        font=("Malgun Gothic", 10, "underline"))
        style.configure("Muted.TLabel", foreground=SUBTLE, background=PANEL)
        style.configure("Warning.TLabel", foreground=ERROR, background=PANEL)
        style.configure("Success.TLabel", foreground=SUCCESS, background=PANEL)
        style.configure("Head.TLabel", foreground=INK, background="#e6edf4", font=("Malgun Gothic", 10, "bold"))
        style.configure("TEntry", padding=(6, 4))
        style.configure("TButton", padding=(8, 5))
        style.configure("TNotebook.Tab", padding=(13, 6))
        style.configure("Treeview", rowheight=28)
        style.configure("Primary.TButton", background=ACCENT, foreground="white")
        style.map("Primary.TButton", background=[("disabled", "#d6dfe8"), ("active", "#164775")],
                  foreground=[("disabled", "#53677b")])

        style.configure("Header.TButton", width=0, padding=(10, 6), background="#27445f",
                        foreground="white", bordercolor="#47647e", lightcolor="#27445f", darkcolor="#27445f")
        style.map("Header.TButton", background=[("disabled", "#22394e"), ("active", "#38618a")],
                  foreground=[("disabled", "#a8bccc")])
        style.configure("Select.Primary.TButton", font=("Malgun Gothic", 10, "bold"), padding=(12, 4))
        style.configure("Batch.TButton", background="#edf5fd", foreground=ACCENT, padding=(10, 4))
        style.map("Batch.TButton", background=[("disabled", "#e6eaed"), ("active", "#d5e9fb")],
                  foreground=[("disabled", "#607184")])
        style.configure("Retry.TButton", width=0, padding=(9, 5), background="#fff0d8", foreground="#854407")
        style.map("Retry.TButton", background=[("disabled", "#f4f6f8"), ("active", "#ffe1af")],
                  foreground=[("disabled", "#647688")])

    def build_header(self):
        header = tk.Frame(self.root, background=INK, padx=18, pady=12)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        title = tk.Label(header, text=tr("림월드 로컬 모드 업데이터"), font=("Malgun Gothic", 18, "bold"),
                         background=INK, foreground="white", anchor="w")
        title.grid(row=0, column=0, sticky="w")
        bar = tk.Frame(header, background=INK)
        bar.grid(row=0, column=1, sticky="e")
        self.tools = {}
        for key, label, command in (
                ("audit", tx("설치 파일 검사", "Verify files"), self.audit),
                ("compatibility", tx("호환성·중복 검사", "Compatibility"), self.compatibility),
                ("cleanup", tx("백업 용량·정리", "Backup cleanup"), self.cleanup),
                ("activity", tx("작업 기록", "Activity"), self.show_activity)):
            button = ttk.Button(bar, text=label, command=command, style="Header.TButton")
            button.pack(side="left", padx=(6, 0))
            self.tools[key] = button

        def fit_header(event):
            stacked = event.width < title.winfo_reqwidth() + bar.winfo_reqwidth() + 52
            if stacked != bool(int(bar.grid_info()["row"])):
                bar.grid_configure(row=int(stacked), column=int(not stacked),
                                   columnspan=2 if stacked else 1, pady=(6 if stacked else 0, 0))
        header.bind("<Configure>", fit_header)

    def build(self):
        self.build_header()
        form = ttk.Frame(self.root, style="Panel.TFrame", padding=(12, 9))
        form.grid(row=1, column=0, sticky="ew", padx=18, pady=(13, 10))
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text=tr("림월드 Mods 폴더"), style="Panel.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 9))
        ttk.Entry(form, textvariable=self.mods, state="readonly").grid(row=0, column=1, sticky="ew")
        self.browse_button = ttk.Button(form, text=tr("폴더 선택"), command=self.choose_mods)
        self.browse_button.grid(row=0, column=2, sticky="ew", padx=(8, 0))
        self.scan_button = ttk.Button(form, text=tr("로컬 목록 새로고침"), command=self.reload_local)
        self.scan_button.grid(row=0, column=3, sticky="ew", padx=(7, 0))

        ttk.Label(form, text=tr("모드 주소"), style="Panel.TLabel").grid(row=1, column=0, sticky="w", pady=(7, 0))
        self.url_input = ttk.Entry(form, textvariable=self.url)
        self.url_input.grid(row=1, column=1, sticky="ew", pady=(7, 0))
        self.url_input.bind("<Return>", lambda _: self.register())
        self.register_button = ttk.Button(form, text=tr("주소 등록"), command=self.register, style="Primary.TButton")
        self.register_button.grid(row=1, column=2, sticky="ew", padx=(8, 0), pady=(7, 0))
        self.refresh_button = ttk.Button(form, text=tr("최신 날짜 확인"), command=self.refresh_dates)
        self.refresh_button.grid(row=1, column=3, sticky="ew", padx=(7, 0), pady=(7, 0))

        tabs = ttk.Notebook(self.root)
        tabs.grid(row=2, column=0, sticky="nsew", padx=18)
        self.reg_tab = ttk.Frame(tabs, style="Panel.TFrame")
        self.local_tab = ttk.Frame(tabs, style="Panel.TFrame")
        self.tabs = tabs
        tabs.add(self.reg_tab, text=tr("등록한 주소"))
        tabs.add(self.local_tab, text=tr("로컬 모드 비교"))
        self.build_registry_tab()
        self.build_local_tab()
        self.batch_bar = ttk.Frame(tabs)
        self.select_button = ttk.Button(self.batch_bar, text=tx("선택 설치·업데이트", "Select & update"),
                                        command=self.select_batch, style="Select.Primary.TButton")
        self.select_button.pack(side="left", padx=(0, 6))
        self.batch_button = ttk.Button(self.batch_bar, text=tr("일괄 설치·업데이트"),
                                       command=self.install_batch, style="Batch.TButton")
        self.batch_button.pack(side="left")
        tabs.bind("<<NotebookTabChanged>>", self.place_batch_button)
        self.place_batch_button()

        footer = tk.Frame(self.root, background=BG)
        footer.grid(row=3, column=0, sticky="ew", padx=18, pady=(7, 9))
        footer.columnconfigure(0, weight=1)
        self.status = tk.Label(footer, anchor="w", justify="left", background=BG, foreground=SUBTLE,
                               font=("Malgun Gothic", 10), wraplength=720)
        self.status.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        footer.bind("<Configure>", lambda event: self.status.configure(wraplength=max(290, event.width - 435)))
        self.settings_button = ttk.Button(footer, text=tr("설정"), command=self.open_cloud_settings)
        self.settings_button.grid(row=0, column=1, sticky="e", padx=(0, 6))
        self.backup_button = ttk.Button(footer, text=tr("백업 폴더 열기"), command=self.open_backups)
        self.backup_button.grid(row=0, column=2, sticky="e", padx=(0, 6))
        self.restore_button = ttk.Button(footer, text=tr("백업된 모드 불러오기"), command=self.choose_backup)
        self.restore_button.grid(row=0, column=3, sticky="e")
        self.progress = ttk.Progressbar(footer, mode="indeterminate")
        self.download_status = ttk.Label(footer, style="Muted.TLabel")
        self.download_status.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(5, 0))
        self.download_status.grid_remove()
        self.progress.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(5, 0))
        self.progress.grid_remove()
        self.download_bar = tk.Canvas(footer, height=10, background="#dbe5e0", highlightthickness=0)
        self.download_fill = self.download_bar.create_rectangle(0, 0, 0, 0, fill="#23854b", width=0)
        self.download_bar.bind("<Configure>", self.draw_download_bar)
        self.download_percent = None
        self.extra_controls(self.search_bar,footer)
        self.set_status(tr("모드 주소를 등록하거나 로컬 모드 비교에서 설치본을 확인하세요."))

    def place_batch_button(self, event=None):
        if self.tabs.select() == str(self.reg_tab):
            self.batch_bar.place(relx=1, x=-2, y=1, anchor="ne")
        else:
            self.batch_bar.place_forget()

    def build_registry_tab(self):
        tab = self.reg_tab
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(3, weight=1)
        search = ttk.Frame(tab, style="Panel.TFrame", padding=(10, 0, 10, 7))
        self.search_bar = search
        search.grid(row=1, column=0, columnspan=2, sticky="ew")
        search.columnconfigure(1, weight=1)
        self.compact_search = False
        self.search_label = ttk.Label(search, text=tr("등록 모드 검색"), style="Panel.TLabel")
        self.search_label.grid(row=0, column=0, padx=(0, 8))
        self.registry_query = tk.StringVar(master=tab)
        self.registry_search = ttk.Entry(search, textvariable=self.registry_query, width=29)
        self.registry_search.grid(row=0, column=1, sticky="ew")
        self.registry_search.bind("<Escape>", lambda _: self.registry_query.set(""))
        self.registry_clear = ttk.Button(search, text=tr("검색 초기화"), command=self.reset_search)
        self.registry_clear.grid(row=0, column=2, padx=7)
        self.registry_search_count = ttk.Label(search, style="Muted.TLabel")
        self.registry_search_count.grid(row=0, column=3)
        search.bind("<Configure>", self.fit_registry_search)
        header = tk.Frame(tab, bg="#e6edf4")
        header.grid(row=2, column=0, sticky="ew")
        for col, ((width, weight), label) in enumerate(zip(COLUMNS, (
            tr("모드 / 주소"), tr("마지막 다운로드"), tr("최근 업데이트"), tr("로컬 상태"), "", tr("작업"),
        ))):
            header.columnconfigure(col, minsize=width, weight=weight)
            ttk.Label(header, text=label, style="Head.TLabel", padding=(8, 6)).grid(row=0, column=col, sticky="ew")
        self.canvas = tk.Canvas(tab, background=PANEL, highlightthickness=0)
        self.canvas.grid(row=3, column=0, sticky="nsew")
        self.scroll = ttk.Scrollbar(tab, orient="vertical", command=self.canvas.yview)
        self.scroll.grid(row=2, column=1, rowspan=2, sticky="ns")
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.rows = ttk.Frame(self.canvas, style="Panel.TFrame")
        self.registry_widgets = {}
        self.empty_registry = ttk.Label(self.rows, text=tr("등록할 모드 주소를 위에 입력하세요."),
                                        style="Muted.TLabel", padding=12)
        for column, (width, weight) in enumerate(COLUMNS):
            self.rows.columnconfigure(column, minsize=width, weight=weight)
        self.rows_window = self.canvas.create_window(0, 0, window=self.rows, anchor="nw")
        self.rows.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(self.rows_window, width=event.width))
        self.root.bind("<MouseWheel>", self.scroll_registry, add="+")
        self.address_menu_key = ""
        self.address_menu = tk.Menu(self.root, tearoff=False)
        self.address_menu.add_command(label=tr("브라우저로 이동하기"), command=self.open_registered_address)
        self.address_menu.add_command(label=tr("모드 연결 다시 확인"), command=self.recheck_registered_address)
        self.address_menu.add_command(label=tr("브라우저 / 파일 적용"), command=self.open_loverslab_file_options)
        self.address_menu.add_separator()
        self.address_menu.add_command(label=tx("버전 고정","Pin version"),command=self.toggle_pin)
        self.address_menu.add_command(label=tx("이 주소만 새로고침","Refresh this source"),
                                      command=lambda:self.refresh_dates({self.address_menu_key}))
        self.address_menu.add_command(label=tx("업데이트 내역","View changes"),command=self.view_history)
        self.address_menu.add_command(label=tx("설치 파일 검사","Verify files"),
                                      command=lambda:self.audit(self.local_by_package.get(self.entries[self.address_menu_key].package_id,[])))
        self.address_menu.add_command(label=tx("원본 비교·재설치","Compare and reinstall"),command=self.compare_install)
        self.registry_query.trace_add("write", self.search_registry)

    def fit_registry_search(self, event):
        # Keep the entry usable when Windows scales text on a narrow display.
        compact = event.width < self.root.winfo_fpixels("7.65i")
        if compact != self.compact_search:
            self.compact_search = compact
            self.search_label.configure(text=tx("모드 검색", "Search") if compact else tr("등록 모드 검색"))
            self.registry_clear.configure(text=tx("초기화", "Clear") if compact else tr("검색 초기화"),
                                          width=0 if compact else -9)
            self.show_search_count()

    def show_search_count(self):
        count, total = len(self.visible_keys), len(self.entries)
        label = f"{count}/{total}" if self.compact_search else tr("검색 결과 {0}/{1}개", count, total)
        self.registry_search_count.configure(text=label if self.registry_query.get().strip() else "")

    def search_registry(self, *_):
        self.render_registry()
        self.canvas.yview_moveto(0)

    def scroll_registry(self, event):
        if str(event.widget).startswith(str(self.canvas)) and event.delta:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def show_address_menu(self, event, key):
        self.address_menu_key = key
        entry = self.entries[key]
        self.address_menu.entryconfigure(1, state="disabled" if self.busy or entry.browser_download else "normal")
        self.address_menu.entryconfigure(2, state="normal" if (entry.is_loverslab or not entry.browser_download) and not self.busy else "disabled")
        copies = self.local_by_package.get(entry.package_id,[])
        self.address_menu.entryconfigure(4,label=tx("고정 해제","Unpin") if entry.pinned else tx("버전 고정","Pin version"))
        for i,allowed in enumerate((not entry.browser_download, not entry.is_community_original, not entry.browser_download,
                                    len(copies)==1,len(copies)==1),4):
            self.address_menu.entryconfigure(i,state="normal" if allowed and not self.busy else "disabled")
        label = event.widget
        try:
            self.address_menu.tk_popup(label.winfo_rootx(), label.winfo_rooty() + label.winfo_height())
        finally:
            self.address_menu.grab_release()

    def open_registered_address(self):
        entry = self.entries.get(self.address_menu_key)
        if entry:
            open_browser(self.root, entry.url)

    def recheck_registered_address(self):
        entry = self.entries.get(self.address_menu_key)
        if entry and not self.busy and not entry.browser_download:
            self.fetch_entry(entry, install=False, recheck=True)

    def open_loverslab_file_options(self):
        entry = self.entries.get(self.address_menu_key)
        if entry and (entry.is_loverslab or not entry.browser_download) and not self.busy:
            self.choose_browser_zip(entry)

    def build_local_tab(self):
        tab = self.local_tab
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        tools = ttk.Frame(tab, style="Panel.TFrame", padding=(9, 5))
        tools.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.filter_checkbox = ttk.Checkbutton(tools, text=tx("주소 없는 모드만", "Unlinked only"),
                                               variable=self.filter_missing, command=self.render_local)
        self.filter_checkbox.pack(side="left")
        self.link_button = ttk.Button(tools, text=tx("선택 모드 주소 등록","Link selected"), command=self.register_selected)
        self.link_button.pack(side="right")
        self.discover_button = ttk.Button(tools, text=tr("주소 탐색"), command=self.discover_selected)
        self.discover_button.pack(side="right", padx=(0, 6))
        self.local_archive_button = ttk.Button(tools, text=tr("압축파일 설치"), command=self.choose_local_archives,
                                               style="Primary.TButton")
        self.local_archive_button.pack(side="right", padx=(0, 6))
        self.repair_permissions_button = ttk.Button(tools, text=tx("폴더 권한 복구","Fix access"),
                                                    command=self.choose_permission_repairs)
        if os.name == "nt":
            self.repair_permissions_button.pack(side="right", padx=(0, 6))
        self.find_all = ttk.Button(tools,text=tx("자동 탐색","Find all"),command=self.auto_link)
        self.find_all.pack(side="right",padx=(0,6))
        self.local_menu = tk.Menu(tab,tearoff=False)
        self.local_menu.add_command(label=tx("설치 파일 검사","Verify files"),
                                    command=lambda:self.audit([self.local_context]))
        self.local_menu.add_command(label=tx("압축파일 비교·재설치","Compare and reinstall archive"),
                                    command=lambda:self.compare_install(self.local_context))
        self.local_menu.add_command(label=tx("호환성·중복 검사","Check compatibility"),command=self.compatibility)
        columns = ("name", "package", "registry", "folder")
        self.tree = ttk.Treeview(tab, columns=columns, show="headings", selectmode="browse")
        for column, label, width in zip(columns, (tr("모드"), "packageId", tr("등록된 저장소 주소"), tr("폴더")),
                                        (200, 195, 265, 205)):
            self.tree.heading(column, text=label, anchor="w")
            self.tree.column(column, width=width, minwidth=90)
        self.tree.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(tab, orient="vertical", command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.tag_configure("missing", foreground=ERROR)
        def context(event):
            row = self.tree.identify_row(event.y)
            if row in self.table_mods and not self.busy:
                self.tree.selection_set(row)
                self.local_context = self.table_mods[row][0]
                self.local_menu.tk_popup(event.x_root,event.y_root)
        self.tree.bind("<Button-3>",context)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.sync_local_button())

    def close(self):
        if self.busy or self.cloud_pending:
            self.set_status(tr("진행 중인 작업이 끝나면 창을 닫을 수 있습니다."))
            return
        if self.discovery:
            self.discovery.set()
        self.head_cancel.set()
        self.root.after_cancel(self.poll_timer)
        self.root.destroy()

    def current_root(self):
        try:
            return mods_root(self.mods.get())
        except (UpdateError, OSError, ValueError):
            return None

    def persist(self, entries=None):
        try:
            save_settings(CONFIG, self.mods.get(), self.entries if entries is None else entries)
        except OSError as exc:
            self.set_status(tr('등록 목록을 저장하지 못했습니다. {0}', exc), ERROR)
            return False
        return True

    def store_entry(self, entry):
        entries = self.entries | {entry.key: entry}
        if not self.persist(entries):
            return False
        self.entries = entries
        self.render()
        return True

    def choose_mods(self):
        current = self.root_path or Path.home()
        chosen = filedialog.askdirectory(parent=self.root, title=tr("림월드의 로컬 Mods 폴더 선택"),
                                         initialdir=str(current), mustexist=True)
        if not chosen:
            return
        try:
            path = mods_root(chosen)
        except (OSError, ValueError, UpdateError) as exc:
            self.set_status(str(exc), ERROR)
            return
        if self.discovery:
            self.discovery.set()
        self.mods.set(str(path))
        self.last_backup = None
        self.reload_local()

    def read_local(self):
        self.root_path = self.current_root()
        scan_error = ""
        if self.root_path:
            try:
                recover_updates(self.root_path)
            except (OSError, UpdateError, ValueError, KeyError) as exc:
                scan_error = tr('이전 업데이트의 복구를 확인하세요. {0}', exc)
        try:
            self.local = scan_local(self.root_path) if self.root_path else []
        except OSError as exc:
            self.root_path = None
            self.local = []
            scan_error = tr('로컬 Mods 폴더를 읽지 못했습니다. {0}', exc)
        self.local_by_package = local_index(self.local)
        self.checks = {m.package_id:(m.folder,m.marker) for m in self.local
                       if self.checks.get(m.package_id)==(m.folder,m.marker)}
        linked = dict(restore_entries(self.entries.values(), self.local))
        if linked != self.entries:
            self.entries = linked
            self.persist()
        return scan_error

    def reload_local(self, show_status=True):
        scan_error = self.read_local()
        self.render()
        if scan_error:
            self.set_status(scan_error, ERROR)
        elif show_status:
            if not self.root_path:
                self.set_status(tr("RimWorld 설치 폴더 안의 로컬 Mods 폴더를 선택하세요."), ERROR)
            elif self.persist():
                self.set_status(tr('로컬 Mods 폴더에서 모드 {0}개를 읽었습니다.', len(self.local)), SUCCESS)

    def choose_local_archives(self):
        if self.busy:
            return
        path = self.current_root()
        if not path:
            self.set_status(tr("Mods 폴더를 먼저 선택하세요."), ERROR)
            return
        downloads = Path.home() / "Downloads"
        supported = tuple(f"*{suffix}" for suffix in ARCHIVE_SUFFIXES)
        selected = filedialog.askopenfilenames(parent=self.root, title=tr("설치할 압축파일 선택"),
                                               filetypes=[(tr("압축파일 (ZIP, RAR, 7Z)"), supported)],
                                               initialdir=str(downloads if downloads.is_dir() else Path.home()))
        if not selected:
            return
        files = tuple(Path(item) for item in selected)

        def ready(result):
            installed, skipped, failed, issues = result
            scan_error = self.read_local()
            self.render()
            if scan_error:
                issues.append(scan_error)
            summary = tr("압축파일 설치 완료 · 설치 {0} · 건너뜀 {1} · 실패 {2}", installed, skipped, failed)
            self.set_status(summary, ERROR if failed or scan_error else SUCCESS)
            if issues:
                BatchReportDialog(self.root, summary, issues)

        self.run_task(tr("선택한 압축파일을 설치하는 중…"),
                      lambda progress: install_local_archives(str(path), files, progress), ready)

    def choose_permission_repairs(self):
        if self.busy:
            return
        path = self.current_root()
        if not path:
            self.set_status(tr("Mods 폴더를 먼저 선택하세요."), ERROR)
            return
        try:
            names = repairable_mod_folders(path)
        except OSError as error:
            self.set_status(tr("로컬 Mods 폴더를 읽지 못했습니다. {0}", error), ERROR)
            return
        title = tr("폴더 권한 복구")
        if not names:
            self.set_status(tr("선택할 모드 폴더가 없습니다."))
            return
        selection = MultiChoiceDialog(self.root, title,
                                     tr("열리지 않는 폴더를 선택하세요. 현재 Windows 계정에 읽기·실행 권한을 추가합니다."),
                                     names, tr("선택 폴더 복구")).result
        if not selection:
            return

        def ready(result):
            repaired, issues = result
            scan_error = self.read_local()
            self.render()
            summary = tr("폴더 권한 복구 완료 · 성공 {0} · 실패 {1}", repaired, len(issues))
            self.set_status(summary, ERROR if issues or scan_error else SUCCESS)
            if issues:
                issues.append(tr("액세스가 거부된 폴더는 업데이터를 관리자 권한으로 실행한 뒤 다시 선택하세요."))
            if scan_error:
                issues.append(scan_error)
            if issues:
                BatchReportDialog(self.root, summary, issues, title=title)

        self.run_task(tr("모드 폴더 권한을 확인하는 중…"),
                      lambda progress: repair_mod_permissions(str(path), (names[i] for i in selection), progress), ready)

    def backup_store(self):
        if self.root_path:
            return self.root_path.parent / BACKUPS
        if self.last_backup:
            return self.last_backup.parent.parent
        return None

    def open_backups(self):
        store = self.backup_store()
        if store and hasattr(os, "startfile"):
            try:
                os.startfile(store)
            except OSError as exc:
                self.set_status(tr('백업 폴더를 열 수 없습니다. {0}', exc), ERROR)

    def choose_backup(self):
        if self.busy or not self.root_path:
            return
        path = str(self.root_path)

        def received(backups):
            if not backups:
                self.set_status(tr("선택한 Mods 폴더에 복원할 수 있는 백업이 없습니다."))
                return
            selected = BackupDialog(self.root, backups).result
            if selected is None:
                return
            saved_at = selected.saved_at.strftime("%Y-%m-%d %H:%M:%S")
            if messagebox.askyesno(tr("모드 백업 복원"), tr('{0}\n{1} 백업을 복원할까요?\n\n현재 설치본이 있으면 먼저 별도로 백업합니다.', selected.info.name, saved_at), parent=self.root):
                self.apply_backup(path, selected)

        self.run_task(tr("모드 백업 목록을 읽는 중…"), lambda _: list_backups(path), received)

    def apply_backup(self, path, selected):
        def received(result):
            name, backup = result
            if backup:
                self.last_backup = backup
            self.read_local()
            self.render()
            message = tr('{0} 복원 완료.', name)
            if backup:
                message += tr(" 복원 전 설치본을 별도로 백업했습니다.")
            self.set_status(message, SUCCESS)

        self.run_task(tr("백업 복원을 준비하는 중…"), lambda progress: restore_backup(path, selected, progress), received)

    def open_settings(self):
        if hasattr(os, "startfile"):
            try:
                os.startfile(CONFIG.parent)
            except OSError as exc:
                self.set_status(tr('설정 폴더를 열 수 없습니다. {0}', exc), ERROR)

    def open_cloud_settings(self):
        if self.cloud_window and self.cloud_window.winfo_exists():
            self.cloud_window.lift()
            return
        window = tk.Toplevel(self.root)
        self.cloud_window = window
        window.title(tr("림월드 로컬 모드 업데이터 설정"))
        window.transient(self.root)
        language_row = ttk.Frame(window, padding=(16, 10, 16, 8))
        language_row.pack(fill="x")
        ttk.Label(language_row, text=tr("언어 / Language")).pack(side="left", padx=(0, 8))
        self.language_choice = ttk.Combobox(language_row, values=[label for _, label in LANGUAGES],
                                          width=13, state="readonly")
        self.language_choice.current(next(index for index, (code, _) in enumerate(LANGUAGES) if code == get_language()))
        self.language_choice.pack(side="left", padx=(0, 6))
        self.language_apply = ttk.Button(language_row, text=tr("적용"), command=self.apply_language)
        self.language_apply.pack(side="left")
        tabs = ttk.Notebook(window)
        tabs.pack(fill="both", expand=True)
        accounts = ttk.Frame(tabs, padding=16)
        frame = ttk.Frame(tabs, padding=16)
        tabs.add(accounts, text=tr("다운로드 계정"))
        tabs.add(frame, text=tr("Google Drive 백업"))
        self.extra_settings(tabs)
        self.build_download_accounts(accounts)
        self.cloud_label = ttk.Label(frame, wraplength=510, justify="left")
        self.cloud_label.pack(anchor="w", pady=(0, 8))
        account_row = ttk.Frame(frame)
        account_row.pack(fill="x", pady=(0, 8))
        self.cloud_connect = ttk.Button(account_row, text=tr("Google 계정 연결"), command=self.choose_cloud_client)
        self.cloud_connect.pack(side="left", padx=(0, 6))
        help_button = ttk.Button(account_row, text="?", width=3, command=self.open_cloud_help)
        help_button.pack(side="left", padx=(0, 6))
        self.cloud_help_tip = HoverTip(help_button, tr("도움말"))
        self.cloud_disconnect = ttk.Button(account_row, text=tr("연결 해제"), command=self.disconnect_cloud)
        self.cloud_disconnect.pack(side="left")

        userdata = ttk.LabelFrame(frame, text=tr("UserData 백업"), padding=8)
        userdata.pack(fill="x", pady=(0, 8))
        ttk.Label(userdata, text=tr("Git 주소를 포함한 등록 주소, Mods 폴더 경로, 모드 연결 정보를 설정 ZIP으로 백업합니다."),
                  wraplength=490, justify="left").pack(anchor="w")
        self.cloud_auto = tk.BooleanVar(master=window)
        self.cloud_toggle = ttk.Checkbutton(userdata, text=tr("새 주소를 등록할 때 UserData 자동 백업"),
                                            variable=self.cloud_auto, command=self.toggle_cloud_backup)
        self.cloud_toggle.pack(anchor="w", pady=(4, 6))
        actions = ttk.Frame(userdata)
        actions.pack(fill="x")
        self.cloud_upload = ttk.Button(actions, text=tr("지금 UserData 백업"), command=self.backup_cloud)
        self.cloud_upload.pack(side="left", padx=(0, 6))
        self.cloud_download = ttk.Button(actions, text=tr("UserData 백업 ZIP 내려받기"), command=self.choose_cloud_backup)
        self.cloud_download.pack(side="left", padx=(0, 6))
        self.cloud_restore = ttk.Button(actions, text=tr("UserData 복원"), command=lambda: self.choose_cloud_backup(restore=True))
        self.cloud_restore.pack(side="left")

        mod_files = ttk.LabelFrame(frame, text=tr("모드 원본 파일 백업"), padding=8)
        mod_files.pack(fill="x", pady=(0, 8))
        self.cloud_mod_auto = tk.BooleanVar(master=window)
        self.cloud_mod_toggle = ttk.Checkbutton(mod_files, text=tr("Git 출처가 아닌 모드의 원본 파일 자동 백업"),
                                                variable=self.cloud_mod_auto, command=self.toggle_cloud_mod_backup)
        self.cloud_mod_toggle.pack(anchor="w")
        ttk.Label(mod_files, text=tr("LoversLab, Google Drive, MEGA, 커뮤니티 게시글(전통 이미지 포함)의 모드 원본만 "
                                   "설치·업데이트 후 {0} 폴더에 저장합니다. Git 저장소 출처는 제외합니다.",
                                   MOD_BACKUP_FOLDER), wraplength=490, justify="left").pack(anchor="w", pady=(4, 0))

        ttk.Label(frame, wraplength=510, justify="left",
                  text=tr("처음 연결할 때 Google Cloud의 데스크톱 앱 OAuth JSON이 필요합니다. "
                       "설정 방법은 [?]에서 확인하세요. "
                       "다른 PC에서도 같은 JSON과 같은 Google 계정을 사용하세요.")).pack(anchor="w", pady=(0, 7))
        ttk.Button(frame, text=tr("설정 폴더 열기"), command=self.open_settings).pack(anchor="w")
        self.refresh_cloud_controls()

    def apply_language(self):
        if self.busy or self.cloud_pending:
            return
        index = self.language_choice.current()
        if index < 0:
            return
        language = LANGUAGES[index][0]
        if language == get_language():
            return
        try:
            write_atomic(CONFIG.parent / PREFERENCE, (language + "\n").encode("ascii"))
        except OSError as error:
            messagebox.showerror(tr("설정"), tr("언어 설정을 저장하지 못했습니다. {0}", error), parent=self.cloud_window)
            return
        self.language_input = self.mods.get(), self.url.get()
        self.reopen_for_language = True
        self.close()

    def build_download_accounts(self, frame):
        self.download_account_widgets = {}
        accounts = (
            ("LoversLab", "LoversLab", connect_loverslab_account, loverslab_account_status),
            ("GoogleDrive", tr("Google Drive 모드 다운로드"), connect_drive_account, drive_download_account_status),
            ("MEGA", tr("MEGA 브라우저"), connect_mega_account, mega_account_status),
        )
        if mega_client():
            accounts += (("MEGAcmd", tr("MEGAcmd 계정"), connect_mega_cli_account, mega_cli_account_status),)
        for provider, title, connect, check in accounts:
            row = ttk.LabelFrame(frame, text=title, padding=9)
            row.pack(fill="x", pady=(0, 8))
            label = ttk.Label(row, text=self.recent_accounts.get(provider) or self.local_download_account_status(provider), wraplength=450)
            label.pack(anchor="w", pady=(0, 5))
            actions = ttk.Frame(row)
            actions.pack(fill="x")
            commands = (
                (tr("로그인 / 계정 열기"), lambda provider=provider, connect=connect, check=check: self.manage_download_account(
                    provider, check, connect)),
                (tr("상태 확인"), lambda provider=provider, check=check: self.manage_download_account(provider, check)),
                (tr("로그아웃"), lambda provider=provider, title=title: self.logout_download_account(provider, title)),
            )
            buttons = []
            for button_text, command in commands:
                button = ttk.Button(actions, text=button_text, command=command)
                button.pack(side="left", padx=(0, 5))
                buttons.append(button)
            self.download_account_widgets[provider] = label, buttons
        ttk.Label(frame, text=tr("백업용 Google 계정은 [Google Drive 백업] 탭에서 관리합니다.")).pack(anchor="w")

    @staticmethod
    def local_download_account_status(provider):
        if provider == "MEGAcmd":
            return tr("MEGAcmd 설치됨 · [상태 확인]을 눌러 주세요.")
        try:
            base = account_folder(provider)
            saved = any((base / name / "Default").is_dir() for name in ("Edge", "Chrome",
                                                                         "Edge-Recovery", "Chrome-Recovery"))
        except (UpdateError, OSError):
            return tr("계정 상태를 확인할 수 없습니다.")
        return tr("전용 프로필 있음 · [상태 확인]을 눌러 주세요.") if saved else tr("로그인 필요")

    def set_download_account_status(self, provider, status):
        self.recent_accounts.pop(provider,None)
        if self.cloud_window and self.cloud_window.winfo_exists():
            self.download_account_widgets[provider][0].configure(text=status)

    def manage_download_account(self, provider, check, connect=None):
        if self.busy:
            return

        def work(progress):
            if connect:
                connect(progress)
            return check(progress) if provider == "LoversLab" else check()

        def ready(result):
            last = f"{result}  ·  {datetime.now():%H:%M}"
            self.set_download_account_status(provider, last)
            self.recent_accounts[provider] = last
            self.set_status(tr("계정 상태 확인 완료 · {0}", provider))

        def failed(error):
            self.set_download_account_status(provider, str(error))
            self.set_status(str(error), ERROR)

        self.set_download_account_status(provider, tr("로그인 창을 여는 중…") if connect else tr("계정 상태 확인 중…"))
        self.run_task(tr("다운로드 계정을 확인하는 중…"), work, ready, failed)

    def logout_download_account(self, provider, title):
        is_cli = provider == "MEGAcmd"
        prompt = (tr("이 PC의 MEGAcmd 계정에서 로그아웃할까요? 다른 MEGAcmd 작업에도 적용됩니다.") if is_cli
                  else tr('{0}에 사용한 업데이터 전용 브라우저 세션을 지울까요?', title))
        if self.busy or not messagebox.askyesno(tr("다운로드 계정 로그아웃"),
                                               prompt, parent=self.cloud_window):
            return

        def failed(error):
            self.set_download_account_status(provider, str(error))
            self.set_status(str(error), ERROR)

        self.run_task(tr('{0} 로그아웃 중…', title),
                      lambda _: disconnect_mega_cli_account() if is_cli else disconnect_download_account(provider),
                      lambda _: self.set_download_account_status(provider, tr("로그인 필요")), failed)

    def open_cloud_help(self):
        self.cloud_help_tip.hide()
        CloudSetupHelp(self.cloud_window)

    def refresh_cloud_controls(self):
        if not self.cloud_window or not self.cloud_window.winfo_exists():
            return
        account = self.cloud_account
        status = tr('연결한 Google 계정  {0}', account.label) if account else tr("연결한 Google 계정이 없습니다.")
        self.cloud_label.configure(text=f"{status}\n{self.cloud_error}" if self.cloud_error else status)
        self.cloud_auto.set(bool(account and account.auto_backup))
        self.cloud_mod_auto.set(bool(account and account.auto_mod_backup))
        ready = "normal" if account and not self.busy else "disabled"
        self.cloud_connect.configure(state="disabled" if self.busy else "normal")
        self.language_apply.configure(state="disabled" if self.busy else "normal")
        for _, buttons in getattr(self, "download_account_widgets", {}).values():
            for button in buttons:
                button.configure(state="disabled" if self.busy else "normal")
        for button in (self.cloud_disconnect, self.cloud_toggle, self.cloud_mod_toggle,
                       self.cloud_upload, self.cloud_download, self.cloud_restore):
            button.configure(state=ready)

    def choose_cloud_client(self):
        if self.busy:
            return
        chosen = filedialog.askopenfilename(parent=self.cloud_window, title=tr("Google 데스크톱 앱 OAuth JSON 선택"),
                                            filetypes=[(tr("JSON 파일"), "*.json")])
        if not chosen:
            return

        def received(account):
            self.cloud_account = account
            self.cloud_pending = False
            self.cloud_error = ""
            self.refresh_cloud_controls()
            self.set_status(tr("Google Drive 백업 계정을 연결했습니다."), SUCCESS)

        self.run_task(tr("Google 계정을 연결하는 중…"), lambda progress: connect_cloud_account(Path(chosen), progress),
                      received, self.cloud_failed)

    def disconnect_cloud(self):
        if self.busy:
            return
        try:
            forget_account()
        except (OSError, UpdateError) as error:
            self.cloud_failed(error)
            return
        self.cloud_account = None
        self.cloud_pending = False
        self.cloud_error = ""
        self.refresh_cloud_controls()
        self.set_status(tr("이 PC에서 Google Drive 백업 계정 연결을 해제했습니다."), SUCCESS)

    def toggle_cloud_backup(self):
        self.change_cloud_backup_options(auto_backup=self.cloud_auto.get())

    def toggle_cloud_mod_backup(self):
        self.change_cloud_backup_options(auto_mod_backup=self.cloud_mod_auto.get())

    def change_cloud_backup_options(self, **options):
        if not self.cloud_account or self.busy:
            return
        try:
            account = load_account()
            if account is None:
                raise UpdateError(tr("Google 계정을 다시 연결하세요."))
            account = replace(account, **options)
            save_account(account)
        except (OSError, UpdateError) as error:
            self.cloud_failed(error)
            return
        self.cloud_account = account
        if not account.auto_backup:
            self.cloud_pending = False
        self.cloud_error = ""
        self.refresh_cloud_controls()

    def cloud_failed(self, error):
        self.cloud_error = str(error)
        self.refresh_cloud_controls()
        self.set_status(tr('Google Drive 작업 실패 · {0}', error), ERROR)

    def backup_cloud(self, *, automatic=False):
        account = self.cloud_account
        if not account or self.busy or not self.persist():
            return

        def received(result):
            name, created = result
            self.cloud_error = ""
            self.refresh_cloud_controls()
            status = tr("Google Drive 백업 완료") if created else tr("같은 UserData 백업이 이미 Drive에 있습니다")
            self.set_status(f"{status} · {name}", SUCCESS)

        def failed(error):
            self.cloud_failed(error)
            if automatic:
                self.set_status(tr('주소는 저장됐지만 Google Drive 자동 백업에 실패했습니다. {0}', error), ERROR)

        self.run_task(tr("Google Drive UserData를 백업하는 중…"), lambda progress: upload_backup(account, CONFIG, progress),
                      received, failed)

    def choose_cloud_backup(self, *, restore=False):
        account = self.cloud_account
        if not account or self.busy:
            return

        def received(backups):
            if not backups:
                self.set_status(tr("이 Google 계정에 UserData 백업이 없습니다."))
                return
            dialog = ChoiceDialog(self.root, tr("Google Drive UserData 백업"),
                                  tr("복원할 백업을 고르세요.") if restore else tr("저장할 백업 ZIP을 고르세요."),
                                  [f"{short_date(item.created)} · {item.name}" for item in backups], width=85)
            if dialog.result is None:
                return
            backup = backups[dialog.result]
            if restore:
                if messagebox.askyesno(
                    tr("UserData 복원"),
                    tr("현재 설정은 이 PC에 별도로 저장됩니다. 선택한 백업의 등록 주소와 설정을 적용할까요?"),
                    default=messagebox.NO, parent=self.root,
                ):
                    self.run_task(tr("Google Drive 백업을 확인하는 중…"), lambda _: download_cloud_backup(account, backup),
                                  self.restore_cloud_settings, self.cloud_failed)
                return
            chosen = filedialog.asksaveasfilename(parent=self.root, title=tr("UserData 백업 ZIP 저장"),
                                                  initialfile="UserData.zip", defaultextension=".zip",
                                                  filetypes=[(tr("ZIP 파일"), "*.zip")])
            if chosen:
                def save_download(_):
                    data, _ = download_cloud_backup(account, backup)
                    write_atomic(Path(chosen), data)
                self.run_task(tr("Google Drive 백업을 내려받는 중…"), save_download,
                              lambda _: self.set_status(tr("UserData 백업 ZIP을 저장했습니다."), SUCCESS), self.cloud_failed)

        self.run_task(tr("Google Drive의 UserData 백업 목록을 읽는 중…"), lambda _: list_cloud_backups(account),
                      received, self.cloud_failed)

    def restore_cloud_settings(self, result):
        _, (saved_mods, entries) = result
        root = self.current_root()
        if root is None:
            try:
                root = mods_root(saved_mods)
            except (OSError, ValueError, UpdateError):
                root = next(guess_mods_dirs(), "")
        local_path = str(root)
        try:
            if CONFIG.exists():
                timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
                snapshot = CONFIG.parent / "RestoreBackups" / f"settings-before-restore-{timestamp}.json"
                write_atomic(snapshot, read_settings_file(CONFIG))
            save_settings(CONFIG, local_path, entries)
        except (OSError, UpdateError) as error:
            self.cloud_failed(error)
            return

        if self.discovery:
            self.discovery.set()
        self.retry_keys.clear()
        self.failure_details.clear()
        self.entries = entries
        self.mods.set(local_path)
        self.lookup_errors.clear()
        self.begin_head_checks()
        self.browser_archive_required.clear()
        self.last_backup = None
        self.reload_local(show_status=False)
        self.set_status(tr('UserData를 복원했습니다. 등록 주소 {0}개를 불러왔습니다.', len(entries)), SUCCESS)

    def set_status(self, message, color=SUBTLE):
        self.status.configure(text=message, foreground=color)

    def render(self):
        self.render_registry()
        self.render_local()
        state = "disabled" if self.busy else "normal"
        for control in (self.browse_button, self.scan_button, self.register_button, self.url_input,
                        self.local_archive_button):
            control.configure(state=state)
        for key, button in self.tools.items():
            button.configure(state=state if self.root_path or key == "activity" else "disabled")
        self.find_all.configure(state=state if self.root_path else "disabled")
        self.repair_permissions_button.configure(state=state if self.root_path else "disabled")
        self.settings_button.configure(state=state)
        self.refresh_cloud_controls()
        self.refresh_button.configure(state=state if self.entries else "disabled")
        batch_available = self.root_path and any(not entry.browser_download and not entry.pinned for entry in self.entries.values())
        self.batch_button.configure(state=state if batch_available else "disabled")
        store = self.backup_store()
        self.backup_button.configure(state="normal" if store and store.is_dir() else "disabled")
        self.restore_button.configure(state="normal" if self.root_path and not self.busy else "disabled")

    def update_registry_actions(self):
        selectable = (not self.busy and self.root_path
                      and batch_keys(self.entries.values(), self.visible_keys, self.checks))
        self.select_button.configure(state="normal" if selectable else "disabled")
        checks = len(self.failed_checks())
        installs = len(self.retry_keys & self.entries.keys())
        self.retry_checks_button.configure(
            text=tx("조회 실패 재확인 ({0})", "Retry checks ({0})", checks),
            state="normal" if checks and not self.busy else "disabled")
        self.retry_batch_button.configure(
            text=tx("설치 실패 재시도 ({0})", "Retry installs ({0})", installs),
            state="normal" if installs and self.root_path and not self.busy else "disabled")

    def render_registry(self):
        for key in self.registry_widgets.keys() - self.entries.keys():
            self.registry_widgets.pop(key).destroy()
        root_read = bool(self.root_path)
        query = self.registry_query.get()
        terms = query.casefold().split()
        registry = []
        for entry in self.entries.values():
            installed = self.local_by_package.get(entry.package_id, [])
            name = installed[0].name if len(installed) == 1 else entry.name or entry.repo
            status = self.registry_status(entry, installed, root_read)
            if root_read and len(entry.package_ids) > 1:
                count = sum(bool(self.local_by_package.get(package)) for package in entry.package_ids)
                status = tr("설치됨 {0}/{1}", count, len(entry.package_ids)) if count else tr("설치본 없음")
            registry.append((entry, installed, name, status))

        linked_ids = {package for entry in self.entries.values() for package in entry.package_ids}
        unregistered = sum(1 for mod in self.local if mod.package_id not in linked_ids)
        tab_labels = tr('로컬 모드 비교 ({0})', len(self.local)) if self.root_path else tr("로컬 모드 비교")
        self.tabs.tab(self.local_tab, text=tab_labels)

        filtered = self.filter_rows(registry, unregistered)
        if terms:
            visible = []
            for item in filtered:
                entry, _, name, _ = item
                searchable = " ".join((name, entry.name, entry.url, *entry.package_ids)).casefold()
                if all(term in searchable for term in terms):
                    visible.append(item)
        else:
            visible = filtered
        self.visible_keys = visible_keys = {entry.key for entry, _, _, _ in visible}
        self.update_registry_actions()
        for key in self.registry_widgets.keys() - visible_keys:
            self.registry_widgets[key].hide()
        self.registry_clear.configure(state="normal" if query or self.filter_mode.get()!="all" else "disabled")
        self.show_search_count()
        if not visible:
            self.empty_registry.configure(text=tr("검색어와 일치하는 등록 모드가 없습니다.") if terms or registry
                                          else tr("등록할 모드 주소를 위에 입력하세요."))
            self.empty_registry.grid(row=0, column=0, columnspan=len(COLUMNS), sticky="w")
            return
        self.empty_registry.grid_remove()
        priority = {tr("업데이트 가능"): 0, tr("최신 배포 설치됨"): 2}

        def sort_key(item):
            entry, _, name, status = item
            return priority.get(status, 1), name.casefold(), entry.key

        for index, (entry, installed, name, status) in enumerate(sorted(visible, key=sort_key)):
            latest = share_text(entry.share_status) or short_date(latest_date(entry))
            if entry.remote:
                if entry.remote.version:
                    latest += tr('\n버전 {0}', entry.remote.version)
                elif not entry.browser_download:
                    latest += "\n" + release_text(entry.remote.label)
            browser_fallback = not entry.browser_download and self.requires_browser(entry)
            if entry.key in self.lookup_errors:
                latest = (tr("조회 실패 · 이전 기록") + "\n" + latest) if entry.remote else tr("최신 여부 확인 불가")
            elif entry.key in self.pending_heads:
                latest = tr("최신 커밋 확인 중…")
            latest_style = ("Warning.TLabel" if entry.key in self.lookup_errors
                            or (entry.share_status and entry.share_status != AVAILABLE) else "Panel.TLabel")
            local_style = "Panel.TLabel"
            if status in {tr("업데이트 가능"), tr("설치본 없음"), tr("설치본 중복"), tr("연결 확인 필요"),
                          tr("최신 여부 확인 불가")}:
                local_style = "Warning.TLabel"
            elif status == tr("최신 배포 설치됨"):
                local_style = "Success.TLabel"
            if entry.checked_at:
                stamp = short_date(entry.checked_at)
                if stamp.startswith(str(datetime.now().year)+"-"):
                    stamp = stamp[5:]
                latest += "\n" + tx("확인 {0}","Checked {0}",stamp)
            if status == tr("최신 배포 설치됨") and installed and installed[0].package_id not in self.checks:
                status = tx("배포 버전 일치","Version matches")
            if entry.pinned:
                name = tx("[고정] ","[Pinned] ") + name
            altered = any(p in self.checks for p in entry.package_ids)
            if altered:
                status = tx("파일 변경","Files changed") + (" · " + status if status==tr("업데이트 가능") else "")
                local_style = "Warning.TLabel"
            labels = ((short_date(entry.downloaded_at), "Panel.TLabel"), (latest, latest_style),
                      (status + (tr("\n브라우저 다운로드") if browser_fallback else ""), local_style))
            action_text, actionable = row_action_state(entry, installed, root_read,
                                                       browser_fallback=browser_fallback)
            if altered and not entry.browser_download and len(installed)==1:
                action_text = tx("비교·복구","Compare / repair")
            row = self.registry_widgets.get(entry.key)
            if row is None:
                row = self.registry_widgets[entry.key] = RegistryRow(self, entry.key)
            state = "disabled" if self.busy else "normal"
            row.configure(index, (name, entry.url.removeprefix("https://"), labels, action_text),
                          (state, state if actionable else "disabled"))

    def render_local(self):
        previous = self.table_mods
        registered = {}
        for entry in self.entries.values():
            for package in entry.package_ids:
                registered.setdefault(package, []).append(entry.url.removeprefix("https://"))
        rows = {}
        filter_missing = self.filter_missing.get()
        for mod in self.local:
            urls = registered.get(mod.package_id)
            if filter_missing and urls:
                continue
            row = str(mod.folder)
            rows[row] = (mod, urls)
            if rows[row] != previous.get(row):
                values = (mod.name, mod.package_id, " / ".join(urls) if urls else tr("등록 주소 없음"), mod.folder.name)
                tags = () if urls else ("missing",)
                if row in previous:
                    self.tree.item(row, values=values, tags=tags)
                else:
                    self.tree.insert("", "end", iid=row, values=values, tags=tags)
        removed = previous.keys() - rows.keys()
        if removed:
            self.tree.delete(*removed)
        if tuple(rows) != tuple(previous):
            self.tree.set_children("", *rows)
        self.table_mods = rows
        self.sync_local_button()

    def selected_unlinked_mod(self):
        selection = self.tree.selection()
        row = self.table_mods.get(selection[0]) if selection else None
        return row[0] if row and not row[1] and not self.busy else None

    def sync_local_button(self):
        state = "normal" if self.selected_unlinked_mod() else "disabled"
        self.link_button.configure(state=state)
        self.discover_button.configure(state=state)

    def register_selected(self):
        mod = self.selected_unlinked_mod()
        if mod is None:
            return
        value = simpledialog.askstring(tr("로컬 모드에 주소 등록"),
                                       tr('{0}\nGit 저장소, LoversLab, 구글 드라이브 또는 MEGA 파일 주소를 입력하세요.', mod.name),
                                       parent=self.root)
        if value:
            self.register(value, mod.package_id)

    def discover_selected(self, *, search_public=False):
        mod = self.selected_unlinked_mod()
        if mod is None:
            return
        blocked = {entry.key for entry in self.entries.values()
                   if entry.package_id and entry.package_id != mod.package_id}

        def received(result):
            candidates, failed = result
            failed_notice = tr('검색하지 못한 사이트 {0}', ', '.join(failed)) if failed else ""
            if not candidates:
                message = tr("등록할 수 있는 후보 주소를 찾지 못했습니다.")
                self.set_status(f"{message} {failed_notice}".strip(), ERROR if failed else SUBTLE)
                return
            labels = [f"{found.evidence} · {found.url}" for found in candidates]
            has_local = any(found.evidence in {tr("업데이터 설치 기록"), tr("모드 About.xml")} for found in candidates)
            if has_local and not search_public:
                labels.append(tr("GitHub·GitLab·GitGud에서도 검색"))
            prompt = tr('{0}에 연결할 주소를 선택하세요.', mod.name)
            if failed_notice:
                prompt += f"\n{failed_notice}"
            dialog = ChoiceDialog(self.root, tr("모드 주소 탐색"), prompt, labels, width=90)
            if dialog.result == len(candidates):
                self.discover_selected(search_public=True)
            elif dialog.result is not None:
                self.register(candidates[dialog.result].url, preferred=mod.package_id)

        self.run_task(tr('{0}의 주소를 찾는 중…', mod.name),
                      lambda progress: discover_sources(mod, blocked, progress, search_public=search_public),
                      received)

    def register(self, value=None, preferred=""):
        if self.busy:
            return
        value = self.url.get() if value is None else value
        try:
            repo = repo_slug(value)
            if repo.startswith(DRIVE_FILE_PREFIX):
                source_url = drive_page(value)[1]
            elif repo.startswith(MEGA_FILE_PREFIX):
                source_url = mega_page(value)[1]
            elif repo.partition("/")[0] in COMMUNITY_ORIGINAL_HOSTS:
                source_url = community_original_page(value)[1]
            elif repo.partition("/")[0] in COMMUNITY_HOSTS:
                source_url = community_page(value)[1]
            else:
                source_url = loverslab_page(value)[1] if repo.startswith("loverslab.com/files/file/") else ""
        except (ValueError, UpdateError) as exc:
            self.set_status(str(exc), ERROR)
            return
        new_entry = Registration(repo)
        entry = self.entries.get(new_entry.key)
        if entry and (not preferred or entry.package_id):
            self.tabs.select(self.reg_tab)
            keeps_resource_key = not entry.is_drive or "?resourcekey=" not in entry.url or "?resourcekey=" in source_url
            if source_url and source_url != entry.source_url and keeps_resource_key:
                if self.store_entry(replace(entry, source_url=source_url, share_status="")):
                    message = (tr("등록된 이미지 원본 주소를 갱신했습니다.") if entry.is_community_original
                               else tr("등록된 파일 페이지 주소를 갱신했습니다."))
                    self.set_status(message, SUCCESS)
                return
            if not entry.package_id and not entry.browser_download:
                self.url.set("")
                self.fetch_entry(entry, install=False)
                return
            self.set_status(tr('이미 등록된 저장소입니다. {0}', entry.repo))
            return
        entry = entry or new_entry
        added = entry.key not in self.entries
        entry = restore_links(replace(entry, preferred_package_id=preferred, source_url=source_url), self.local)
        if not self.store_entry(entry):
            return
        if added and self.cloud_account and self.cloud_account.auto_backup:
            self.cloud_pending = True
        self.url.set("")
        self.tabs.select(self.reg_tab)
        if hasattr(self,"filter_mode"):
            self.reset_search()
        if entry.is_file_share:
            if entry.is_community_original:
                self.set_status(tr("원본 이미지 주소를 등록했습니다. 오른쪽 버튼에서 다운로드 및 적용할 수 있습니다."), SUCCESS)
            elif entry.is_community:
                self.set_status(tr("커뮤니티 게시글을 등록했습니다. 오른쪽 버튼에서 게시글 파일을 찾을 수 있습니다."), SUCCESS)
            else:
                provider = tr("구글 드라이브") if entry.is_drive else "MEGA"
                self.set_status(tr('{0} 파일을 등록했습니다. 오른쪽 버튼에서 다운로드 및 적용할 수 있습니다.', provider), SUCCESS)
        else:
            self.fetch_entry(entry, install=False)

    def remove(self, key):
        entry = self.entries[key]
        dialog = ChoiceDialog(self.root, tr("삭제 대상"), entry.name or entry.repo,
                              (tr("주소 삭제"), tr("백업된 버전 삭제"), tr("현재 버전 삭제")))
        if dialog.result == 0:
            self.remove_address(entry)
        elif dialog.result == 1:
            self.choose_backup_to_delete(entry)
        elif dialog.result == 2:
            self.choose_installed_to_delete(entry)

    def remove_address(self, entry):
        if not messagebox.askyesno(tr("주소 삭제"), tr('등록 목록에서 {0} 주소를 삭제할까요?', entry.repo), parent=self.root):
            return
        entries = self.entries.copy()
        del entries[entry.key]
        if self.persist(entries):
            self.entries = entries
            if self.discovery:
                self.discovery.set()
            if entry.package_id and self.options.get("startup") is True:
                try:
                    ignored = self.options.get("excluded",[])
                    ignored = ignored if isinstance(ignored,list) else []
                    self.options["excluded"] = (ignored+[auto.package_hash(entry.package_id)])[-2000:]
                    write_atomic(self.options_path/"options.json",json.dumps(self.options).encode())
                except OSError as exc:
                    self.record(str(exc))
            self.retry_keys.discard(entry.key)
            self.failure_details.pop(entry.key,None)
            self.lookup_errors.discard(entry.key)
            self.pending_heads.discard(entry.key)
            self.browser_archive_required.discard(entry.key)
            self.render()
            self.set_status(tr("등록 목록에서 주소를 삭제했습니다."), SUCCESS)

    def choose_backup_to_delete(self, entry):
        if not self.root_path or not entry.package_id:
            self.set_status(tr("Mods 폴더와 등록 주소의 모드 연결을 확인하세요."), ERROR)
            return
        path = str(self.root_path)

        def backups_for_mod(_):
            return [backup for backup in list_backups(path) if backup.info.package_id in entry.package_ids]

        def received(backups):
            if not backups:
                self.set_status(tr("이 모드의 백업이 없습니다."))
                return
            selected = BackupDialog(self.root, backups, delete=True).result
            if selected is None:
                return
            date = selected.saved_at.strftime("%Y-%m-%d %H:%M:%S")
            if messagebox.askyesno(tr("백업 삭제"), tr('{0}\n{1} 백업을 영구 삭제할까요?', selected.info.name, date),
                                    default=messagebox.NO, parent=self.root):
                self.run_task(tr("백업된 버전을 삭제하는 중…"), lambda _: delete_backup(path, selected),
                              lambda _: self.removal_done(tr("선택한 백업을 삭제했습니다.")),
                              failed=lambda exc: self.removal_done(str(exc), ERROR))

        self.run_task(tr("이 모드의 백업을 찾는 중…"), backups_for_mod, received)

    def choose_installed_to_delete(self, entry):
        scan_error = self.read_local()
        self.render()
        if scan_error or not self.root_path or not entry.package_id:
            self.set_status(scan_error or tr("Mods 폴더와 등록 주소의 모드 연결을 확인하세요."), ERROR)
            return
        installed = [mod for package in entry.package_ids for mod in self.local_by_package.get(package, ())]
        if not installed:
            self.set_status(tr("삭제할 설치본이 없습니다."))
            return
        if len(installed) == 1:
            selected = installed[0]
        else:
            dialog = ChoiceDialog(self.root, tr("삭제할 설치 폴더"), tr("삭제할 설치본을 선택하세요."),
                                  [str(mod.folder) for mod in installed])
            if dialog.result is None:
                return
            selected = installed[dialog.result]
        if messagebox.askyesno(tr("현재 버전 삭제"), tr('{0} 설치본을 영구 삭제할까요?\n{1}', selected.name, selected.folder),
                               default=messagebox.NO, parent=self.root):
            path = str(self.root_path)
            self.run_task(tr("현재 설치본을 삭제하는 중…"),
                          lambda _: delete_installed(path, selected.folder, selected.package_id),
                          lambda _: self.removal_done(tr("현재 설치본을 삭제했습니다.")),
                          failed=lambda exc: self.removal_done(str(exc), ERROR))

    def removal_done(self, status, color=SUCCESS):
        if self.last_backup and not self.last_backup.is_dir():
            self.last_backup = None
        self.read_local()
        self.render()
        self.set_status(status, color)

    def run_task(self, status, action, complete, failed=None):
        if self.busy:
            return
        self.busy = True
        self.render()
        self.progress.grid()
        self.progress.start(12)
        self.set_status(status)

        def worker():
            try:
                self.events.put(("result", complete, action(self.progress_message)))
            except Exception as exc:
                self.events.put(("error", failed, exc))

        threading.Thread(target=worker, daemon=True).start()

    def run_download(self, status, action, complete, failed=None):
        if not hasattr(self, "stop"):
            return self.run_task(status,action,complete,failed)
        if self.busy:
            return
        cancel = self.allow_cancel()
        def run(progress):
            def check():
                if cancel.is_set():
                    raise Cancelled(tr("취소"))
            def send(item):
                check()
                progress(item)
            send.check_cancel = check
            return action(send)
        def fail(exc):
            if isinstance(exc,Cancelled):
                self.set_status(tx("다운로드를 취소했습니다.","Download cancelled."))
            elif failed:
                failed(exc)
            else:
                self.set_status(str(exc),ERROR)
        self.run_task(status,run,complete,fail)

    def progress_message(self, status):
        self.events.put(("progress", None, status))

    def draw_download_bar(self, event=None):
        width = event.width if event else self.download_bar.winfo_width()
        height = event.height if event else self.download_bar.winfo_height()
        self.download_bar.coords(self.download_fill, 0, 0, width * (self.download_percent or 0) / 100, height)

    def show_download_progress(self, transfer):
        if transfer.received is None:
            self.reset_task_progress()
            self.progress.grid()
            self.progress.start(12)
            return
        if self.download_percent != transfer.percent:
            if transfer.percent is None:
                self.download_bar.grid_remove()
                self.progress.grid()
                self.progress.start(12)
            elif self.download_percent is None:
                self.progress.stop()
                self.progress.grid_remove()
                self.download_bar.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(5, 0))
            self.download_percent = transfer.percent
            self.draw_download_bar()
        self.download_status.configure(text=transfer.display())
        self.download_status.grid()

    def reset_task_progress(self):
        self.progress.stop()
        self.progress.grid_remove()
        self.download_status.grid_remove()
        self.download_bar.grid_remove()
        self.download_percent = None

    def registry_status(self, entry, installed, root_read):
        if root_read and len(installed) == 1 and entry.package_id:
            if entry.key in self.lookup_errors:
                return tr("최신 여부 확인 불가")
            if entry.key in self.pending_heads:
                return tr("최신 커밋 확인 중…")
        return link_status(entry, installed, root_read)

    def begin_head_checks(self, additions=None):
        # Only start public GitGud checks. Keep existing workers for newly discovered sources.
        if additions is None:
            self.head_cancel.set()
            self.pending_heads.clear()
            additions = self.entries.values()
        if self.head_cancel.is_set():
            self.head_cancel = threading.Event()
        cancel = self.head_cancel
        jobs = queue.Queue()
        for entry in additions:
            if entry.is_gitgud and entry.key not in self.pending_heads:
                self.pending_heads.add(entry.key)
                jobs.put(entry)

        def worker():
            while not cancel.is_set():
                try:
                    entry = jobs.get_nowait()
                except queue.Empty:
                    return
                try:
                    result = lookup_entry(entry)
                except Exception as exc:
                    result = exc
                self.events.put(("head", cancel, (entry.key, result)))

        for _ in range(min(3, jobs.qsize())):
            threading.Thread(target=worker, daemon=True).start()

    def accept_head(self, cancel, result):
        key, remote = result
        if cancel.is_set() or key not in self.pending_heads or key not in self.entries:
            return False
        self.pending_heads.remove(key)
        if remote is None or isinstance(remote,Exception):
            self.failure_details[key] = str(remote)[:240]
            self.lookup_errors.add(key)
        else:
            self.lookup_errors.discard(key)
            self.entries[key] = replace(self.entries[key], remote=remote, checked_at=tools.now())
        return True

    def poll(self):
        heads_changed = False
        latest_progress = None
        latest_transfer = None
        try:
            while True:
                kind, callback, value = self.events.get_nowait()
                if kind == "discovery":
                    self.discovery_result = callback,value
                    continue
                if kind == "count":
                    self.batch_count(*value)
                    continue
                if kind == "head":
                    heads_changed |= self.accept_head(callback, value)
                    continue
                if kind == "progress":
                    if isinstance(value, DownloadProgress):
                        latest_transfer = value
                    else:
                        latest_progress = value
                    continue
                latest_progress = None
                latest_transfer = None
                self.busy = False
                self.cancel_action = None
                self.stop.grid_remove()
                self.overall.grid_remove()
                self.reset_task_progress()
                self.render()
                if kind == "error":
                    if callback:
                        callback(value)
                    else:
                        self.set_status(str(value) or type(value).__name__, ERROR)
                else:
                    callback(value)
                if not self.busy:
                    self.record(self.status.cget("text"))
        except queue.Empty:
            pass
        if heads_changed:
            if not self.pending_heads and not self.head_cancel.is_set():
                self.persist()
            self.render_registry()
        if latest_progress is not None:
            self.set_status(latest_progress)
        if latest_transfer is not None:
            self.show_download_progress(latest_transfer)
        if self.discovery_result and not self.busy:
            callback, value = self.discovery_result
            self.discovery_result = self.discovery = None
            self.find_all.configure(text=tx("자동 탐색","Find all"))
            callback(value)
            self.record(self.status.cget("text"))
        if self.cloud_pending and not self.busy:
            self.cloud_pending = False
            self.backup_cloud(automatic=True)
        self.on_start_tasks()
        self.poll_timer = self.root.after(70, self.poll)

    def refresh_dates(self, keys=None):
        if self.busy or not self.entries:
            return
        entries = tuple(e for e in self.entries.values() if not e.is_community_original and (keys is None or e.key in keys))
        if keys is None:
            self.head_cancel.set()
        self.pending_heads.difference_update(e.key for e in entries)
        if not entries:
            self.set_status(tr("파일 공유 링크에서 다시 내려받으면 설치본과 파일 내용을 비교합니다."))
            return

        def load(progress):
            completed = 0
            progress_lock = threading.Lock()

            def check(entry):
                nonlocal completed
                try:
                    if entry.is_file_share:
                        return entry.key, ("share", share_status(entry))
                    return entry.key, ("remote", lookup_entry(entry))
                except (UpdateError, OSError, ValueError, KeyError) as error:
                    failure = ("share", UNAVAILABLE) if entry.is_file_share else ("error", str(error))
                    return entry.key, failure
                finally:
                    with progress_lock:
                        completed += 1
                        progress(tr('최신 날짜와 공유 링크 확인 중 ({0}/{1}) · {2}', completed, len(entries), entry.repo))

            # Private LoversLab lookups use the same isolated browser profile and run in order.
            loverslab = [entry for entry in entries if entry.is_loverslab]
            public = [entry for entry in entries if not entry.is_loverslab]
            with ThreadPoolExecutor(max_workers=4) as pool:
                signed_in = pool.submit(lambda: [check(entry) for entry in loverslab]) if loverslab else None
                checked = dict(pool.map(check, public))
                if signed_in:
                    checked.update(signed_in.result())

            results = {}
            errors = {}
            shares = {}
            destinations = {"remote": results, "error": errors, "share": shares}
            for entry in entries:
                kind, value = checked[entry.key]
                destinations[kind][entry.key] = value
            return results, errors, shares

        def received(report):
            remotes, errors, shares = report
            self.lookup_errors.difference_update(e.key for e in entries)
            self.lookup_errors.update(errors)
            self.failure_details.update(errors)
            self.browser_archive_required.difference_update(remotes)
            changed = self.entries | {key: replace(self.entries[key], remote=remote, checked_at=tools.now()) for key, remote in remotes.items()}
            changed.update({key: replace(changed[key], share_status=status, checked_at=tools.now()) for key, status in shares.items()})
            self.entries = changed
            if self.persist(changed):
                share_summary = (tr('날짜 {0}개 · 공유 링크 {1}개 확인 · 만료·삭제 {2}개', len(remotes), sum((bool(value) for value in shares.values())), sum(('만료' in value for value in shares.values()))))
                if errors:
                    first = next(iter(errors.values()))
                    hint = tr(" GitGud는 브라우저에서 받은 압축 파일으로 진행할 수 있습니다.") if any(
                        self.entries[key].is_gitgud for key in errors
                    ) else ""
                    self.set_status(tr('{0} · {1}개 조회 실패. {2}{3}', share_summary, len(errors), first, hint), ERROR)
                else:
                    self.set_status(share_summary, SUCCESS)
            self.render()

        def failed(exc):
            self.lookup_errors.update(e.key for e in entries)
            self.render()
            self.set_status(str(exc),ERROR)
        self.run_task(tr("최신 업데이트 날짜와 공유 링크를 확인하는 중…"), load, received,failed)

    def install_batch(self, keys=None):
        if self.busy:
            return
        scan_error = self.read_local()
        if scan_error or not self.root_path:
            self.render()
            self.set_status(scan_error or tr("Mods 폴더를 먼저 선택하세요."), ERROR)
            return
        root = self.root_path
        all_entries = tuple(self.entries.values())
        eligible = [e for e in all_entries if not e.browser_download and not e.pinned and (keys is None or e.key in keys)]
        entries = tuple(e for e in eligible if e.package_id not in self.checks)
        protected = len(eligible)-len(entries)
        if not entries:
            self.set_status(tx("파일 변경 항목은 [비교·복구]를 이용하세요.", "Use Compare / repair for changed files.")
                            if protected else tx("일괄 작업 대상이 없습니다.", "No eligible batch items."))
            return
        local = tuple(self.local)
        cancel = self.allow_cancel(len(entries))
        def report(n,total):
            self.events.put(("count",None,(n,total)))
        self.run_task(tr("일괄 설치·업데이트를 준비하는 중…"),
                      lambda progress: batch_install(root,entries,progress,local=local,all_entries=all_entries,
                                                     cancel=cancel,report=report),
                      lambda results:self.finish_batch(results,cancel.is_set(),protected))

    def finish_batch(self, results, cancelled=False, protected=0):
        scan_error = self.read_local()
        changed = self.entries | dict(restore_entries((r.entry for r in results if r.lookup_ok), self.local))
        issues = []
        for result in results:
            entry = result.entry
            if result.lookup_ok is not None:
                self.pending_heads.discard(entry.key)
            if result.outcome==tr("실패"):
                self.retry_keys.add(entry.key)
                self.record(f"{entry.name or entry.repo} · {result.detail}")
            elif result.outcome!=tr("취소"):
                self.retry_keys.discard(entry.key)
            if result.lookup_ok is False:
                self.failure_details[entry.key] = result.detail
                self.lookup_errors.add(entry.key)
            elif result.lookup_ok:
                self.lookup_errors.discard(entry.key)
                self.browser_archive_required.discard(entry.key)
            if result.browser_required:
                self.browser_archive_required.add(entry.key)
            if result.backup:
                self.last_backup = result.backup
            if result.detail:
                issues.append(f"{result.outcome} · {entry.name or entry.repo}\n{result.detail}")

        saved = self.persist(changed)
        if saved:
            self.entries = changed
        else:
            issues.append(tr("작업 결과를 등록 목록에 저장하지 못했습니다."))
        if scan_error:
            issues.append(scan_error)
        self.render()
        counts = Counter(result.outcome for result in results)
        summary = "  ·  ".join(f"{label} {counts[label]}" for label in (tr("설치"), tr("업데이트"), tr("최신"), tr("건너뜀"), tr("실패")))
        if protected:
            summary += tx("  ·  로컬 변경 보호 {0}", "  ·  kept {0} modified",protected)
        if cancelled:
            summary = tx("중지됨 · ","Stopped · ") + summary
        self.set_status(summary if cancelled else tr('일괄 작업 완료 · {0}', summary), ERROR if counts[tr("실패")] or scan_error or not saved else SUCCESS)
        if issues:
            BatchReportDialog(self.root, summary, issues)

    def requires_browser(self, entry):
        return entry.browser_download or entry.key in self.browser_archive_required

    def row_action(self, key):
        if not self.busy:
            entry = self.entries[key]
            if not entry.browser_download and entry.package_id in getattr(self,"checks",{}):
                self.address_menu_key = key
                self.compare_install()
            elif entry.is_loverslab and self.root_path:
                self.fetch_loverslab_archive(entry)
            elif self.requires_browser(entry):
                self.choose_browser_zip(entry)
            else:
                self.fetch_entry(entry, install=bool(entry.package_id))

    def choose_browser_zip(self, entry):
        chosen = BrowserZipDialog(self.root, entry.url).result
        if chosen is LOVERSLAB_LOGIN:
            self.login_loverslab()
        elif chosen is COMMUNITY_ORIGINAL:
            original = simpledialog.askstring(tr("원본 이미지 주소"), tr("브라우저에서 원본으로 연 이미지의 주소를 붙여 넣으세요."),
                                              parent=self.root)
            if original and original.strip():
                self.fetch_community_original(entry, original.strip())
        elif chosen is ACCOUNT_DOWNLOAD:
            if entry.is_drive:
                self.fetch_drive_archive(entry)
            elif entry.is_mega:
                self.fetch_mega_archive(entry)
            elif entry.is_community_original:
                self.fetch_community_original(entry, entry.url)
            elif entry.is_community:
                self.find_community_originals(entry)
            else:
                self.fetch_loverslab_archive(entry)
        elif chosen is not None:
            self.apply_browser_archive(entry, chosen)

    def apply_browser_archive(self, entry, chosen):
        if entry.package_id:
            self.install(entry, None, local_zip=chosen)
        else:
            self.identify(entry, None, local_zip=chosen)

    def find_community_originals(self, entry):
        if not self.root_path:
            self.set_status(tr("Mods 폴더를 먼저 선택하세요."), ERROR)
            return

        def ready(candidates):
            if candidates is None:
                self.set_status(tr("게시글 창을 닫았습니다."))
                return
            if not candidates:
                self.set_status(tr("이 게시글에서 내려받을 파일을 찾지 못했습니다."))
                return
            if len(candidates) == 1 and getattr(candidates[0], "kind", None) != "unknown":
                if entry.community_packages:
                    self.apply_community_files(entry, candidates)
                else:
                    self.fetch_community_file(entry, candidates[0])
                return
            labels = []
            for item in candidates:
                if isinstance(item, CloudFile):
                    labels.append(f"{item.name} · {item.provider}")
                elif item.kind == "unknown":
                    labels.append(tr("{0} · 압축 여부 미확인", item.name))
                else:
                    labels.append(tr('{0} · {1} 압축 흔적', item.name, item.kind))
            indices = CommunityFilesDialog(self.root, labels).result
            if not indices:
                return
            prompt = (tr("찾은 파일 {0}개를 모두 다운로드하고 설치할까요?", len(indices))
                      if len(indices) == len(candidates) else
                      tr("선택한 파일 {0}개를 다운로드하고 설치할까요?", len(indices)))
            shown = "\n".join(labels[index] for index in indices[:10])
            if len(indices) > 10:
                shown += "\n" + tr("외 {0}개", len(indices) - 10)
            if messagebox.askyesno(tr("게시글 파일 설치 확인"), f"{prompt}\n\n{shown}",
                                   default=messagebox.NO, parent=self.root):
                self.apply_community_files(entry, tuple(candidates[index] for index in indices))

        def failed(error):
            message = (tr('{0}\nMEGA·Google Drive 파일 링크를 직접 등록하거나 [원본 주소 붙여넣기]에서 원본 이미지 주소를 넣을 수 있습니다.', error))
            self.set_status(str(error), ERROR)
            messagebox.showwarning(tr("게시글 파일 찾기"), message, parent=self.root)

        def retry_in_browser(error):
            self.set_status(str(error), ERROR)
            if messagebox.askyesno(tr("게시글 브라우저에서 열기"),
                    tr('{0}\n\n전용 창에서 게시글을 열어 다운로드 링크를 찾을까요?', error), parent=self.root):
                self.run_task(tr("게시글 브라우저를 여는 중…"),
                              lambda progress: find_browser_originals(entry.url, progress), ready, failed)

        self.run_task(tr("게시글에서 다운로드 링크를 찾는 중…"),
                      lambda progress: find_originals(entry.url, progress), ready, retry_in_browser)

    def fetch_community_file(self, entry, item, **callbacks):
        if isinstance(item, CloudFile):
            fetch = self.fetch_drive_archive if item.provider == "Google Drive" else self.fetch_mega_archive
            fetch(entry, source_url=item.url, **callbacks)
        else:
            self.fetch_community_original(entry, item.url, **callbacks)

    def apply_community_files(self, entry, candidates):
        scan_error = self.read_local()
        if scan_error or not self.root_path:
            self.set_status(scan_error or tr("Mods 폴더를 먼저 선택하세요."), ERROR)
            return
        path = str(self.root_path)
        source_repo = entry.remote.repo if entry.remote else entry.repo
        account = getattr(self, "cloud_account", None)
        pending = iter(candidates)
        completed_packages = set()
        issues = []
        applied = 0

        def report():
            summary = tr("게시글 파일 {0}/{1}개 적용 완료", applied, len(candidates))
            self.set_status(summary, ERROR if issues else SUCCESS)
            if issues:
                BatchReportDialog(self.root, summary, issues)

        def advance():
            item = next(pending, None)
            if item is None:
                report()
                return
            if not self.root_path:
                issues.append(tr("Mods 폴더를 먼저 선택하세요."))
                report()
                return

            def rejected(error):
                issues.append(f"{item.name}\n{error}")
                advance()

            def got_archive(archive):
                def inspect(_):
                    signature = archive_source_signature(archive)
                    prepared = prepare_local_archive(archive, source_repo=source_repo,
                                                     file_identity=community_file_key(item))
                    return prepared, signature

                def identified(result):
                    prepared, signature = result
                    scheduled = False
                    try:
                        options = prepared.candidates
                        if len(options) > 1:
                            selected = ChoiceDialog(self.root, tr("등록할 모드 선택"), item.name,
                                                    [f"{info.name} ({info.package_id})" for info in options]).result
                            if selected is None:
                                rejected(tr("모드를 선택하지 않아 건너뛰었습니다."))
                                return
                            info = options[selected]
                        else:
                            info = options[0]
                        package = info.package_id
                        # Reuse an identical older install made before image and file IDs were tracked.
                        if info.generated_about and not self.local_by_package.get(package):
                            previous = [mod for mod in self.local
                                        if mod.marker.get("generated_about") is True
                                        and mod.marker.get("key") == f"zip:{prepared.digest}"
                                        and repository_key(str(mod.marker.get("repo", ""))) == repository_key(source_repo)]
                            if len(previous) == 1:
                                known_mod = previous[0]
                                if known_mod.package_id in completed_packages:
                                    rejected(tr("이 게시글에서 같은 packageId를 이미 적용했습니다. {0}", known_mod.package_id))
                                else:
                                    complete(known_mod.package_id, archive.name, (known_mod.name, None, "", ""))
                                return
                        if package in completed_packages:
                            rejected(tr("이 게시글에서 같은 packageId를 이미 적용했습니다. {0}", package))
                            return
                        installed = self.local_by_package.get(package, ())
                        if len(installed) > 1:
                            rejected(tr("같은 packageId의 설치본이 여러 개라 적용할 수 없습니다."))
                            return
                        target = replace(entry, package_id=package)

                        def apply(progress):
                            return apply_mod_archive(path, target, None, progress, local_zip=archive,
                                                     install_new=not installed, prepared=prepared,
                                                     source_signature=signature, account=account)

                        def finished(result):
                            complete(package, archive.name, result)

                        scheduled = True
                        self.run_task(tr("설치를 준비하는 중…"), apply, finished, rejected)
                    finally:
                        if not scheduled:
                            prepared.close()

                def complete(package, filename, result):
                    nonlocal applied
                    name, backup, warning, _ = result
                    completed_packages.add(package)
                    applied += 1
                    if backup:
                        self.last_backup = backup
                    if warning:
                        issues.append(f"{item.name}\n{warning}")
                    scan_issue = self.read_local()
                    if scan_issue:
                        issues.append(scan_issue)
                    current = self.entries.get(entry.key, entry)
                    primary = current.package_id or package
                    linked = replace(current, package_id=primary, name=current.name or name,
                                     community_packages=tuple(dict.fromkeys((*current.package_ids, package))),
                                     asset_name=filename if package == primary else current.asset_name,
                                     downloaded_at=datetime.now(timezone.utc).isoformat())
                    if not self.store_entry(linked):
                        issues.append(tr("작업 결과를 등록 목록에 저장하지 못했습니다."))
                    advance()

                self.run_task(tr("압축 파일에서 림월드 모드 구조를 확인하는 중…"), inspect, identified, rejected)

            self.fetch_community_file(entry, item, receive=got_archive, reject=rejected)

        advance()

    def fetch_community_original(self, entry, url, *, receive=None, reject=None):
        if not self.root_path:
            self.set_status(tr("Mods 폴더를 먼저 선택하세요."), ERROR)
            return
        self.run_download(tr("원본 이미지 다운로드를 준비하는 중…"),
                      lambda progress: download_original(entry.url, url, progress),
                      receive or (lambda archive: self.apply_browser_archive(entry, archive)), reject)

    def fetch_drive_archive(self, entry, *, visible=False, signed_in=False, source_url=None, receive=None, reject=None):
        if not self.root_path:
            self.set_status(tr("Mods 폴더를 먼저 선택하세요."), ERROR)
            return

        def failed(error):
            self.set_status(str(error), ERROR)
            if visible or not isinstance(error, BrowserInteractionRequired):
                if reject:
                    reject(error)
                else:
                    messagebox.showwarning(tr("구글 드라이브 다운로드"), tr('{0}\n[받은 파일 선택]으로도 적용할 수 있습니다.', error),
                                           parent=self.root)
                return
            dialog = ChoiceDialog(self.root, tr("구글 드라이브 다운로드"), str(error),
                                  [tr("전용 브라우저에서 다운로드 확인하기"), tr("Google 계정 연결 후 다시 받기")])
            if dialog.result == 0:
                self.fetch_drive_archive(entry, visible=True, source_url=source_url, receive=receive, reject=reject)
            elif dialog.result == 1:
                self.run_task(tr("Google 계정을 연결하는 중…"), connect_drive_account,
                              lambda _: self.fetch_drive_archive(entry, signed_in=True, source_url=source_url,
                                                                 receive=receive, reject=reject),
                              reject or self.drive_login_failed)
            elif reject:
                reject(error)

        self.run_download(tr("구글 드라이브 다운로드를 준비하는 중…"),
                      lambda progress: download_drive(source_url or entry.url, progress, visible=visible, signed_in=signed_in),
                      receive or (lambda archive: self.apply_browser_archive(entry, archive)), failed)

    def drive_login_failed(self, error):
        self.set_status(str(error), ERROR)
        messagebox.showwarning(tr("Google 계정 연결"), str(error), parent=self.root)

    def fetch_mega_archive(self, entry, *, visible=False, source_url=None, receive=None, reject=None):
        if not self.root_path:
            self.set_status(tr("Mods 폴더를 먼저 선택하세요."), ERROR)
            return

        def failed(error):
            self.set_status(str(error), ERROR)
            if not visible and isinstance(error, BrowserInteractionRequired):
                if messagebox.askokcancel(
                    tr("MEGA 다운로드"),
                    tr('{0}\n\n전용 MEGA 창을 열까요? 그 창에서 브라우저 다운로드를 누르면 받은 파일을 적용합니다.', error),
                    parent=self.root,
                ):
                    self.fetch_mega_archive(entry, visible=True, source_url=source_url, receive=receive, reject=reject)
                elif reject:
                    reject(error)
            elif reject:
                reject(error)
            else:
                messagebox.showwarning(tr("MEGA 다운로드"), tr('{0}\n[받은 파일 선택]으로도 적용할 수 있습니다.', error),
                                       parent=self.root)

        self.run_download(tr("MEGA 다운로드를 준비하는 중…"),
                      lambda progress: download_mega(source_url or entry.url, progress, visible=visible),
                      receive or (lambda archive: self.apply_browser_archive(entry, archive)), failed)

    def fetch_loverslab_archive(self, entry, *, visible=False):
        if not self.root_path:
            self.set_status(tr("Mods 폴더를 먼저 선택하세요."), ERROR)
            return

        def failed(error):
            self.set_status(str(error), ERROR)
            if not visible and isinstance(error, BrowserInteractionRequired):
                if messagebox.askokcancel(
                    tr("LoversLab 전용 브라우저"),
                    tr('{0}\n\n열리는 창에서 로그인하거나 다운로드할 파일을 선택하세요. 파일을 받으면 업데이터에서 바로 적용합니다.\n계정 세션은 이 PC의 Windows 사용자 폴더에 저장됩니다.', error),
                    parent=self.root,
                ):
                    self.fetch_loverslab_archive(entry, visible=True)
            else:
                messagebox.showwarning(tr("LoversLab 다운로드"), tr('{0}\n[받은 파일 선택]으로도 설치할 수 있습니다.', error),
                                       parent=self.root)

        def download(progress):
            return download_with_account(entry.url, entry.asset_name, progress, visible=visible)

        def received(archive):
            if archive is None:
                self.set_status(tr("LoversLab 다운로드 창을 닫았습니다."))
            else:
                self.apply_browser_archive(entry, archive)

        self.run_download(tr("LoversLab 다운로드를 준비하는 중…"), download, received, failed)

    def login_loverslab(self):
        def failed(error):
            self.set_status(str(error), ERROR)
            messagebox.showwarning(tr("LoversLab 로그인"), str(error), parent=self.root)

        def login(progress):
            connect_loverslab_account(progress)
            return loverslab_account_status(progress)

        self.run_task(tr("LoversLab 로그인 창을 여는 중…"), login,
                      lambda result: self.set_status(f"LoversLab · {result}"), failed)

    def fetch_entry(self, entry, install, *, recheck=False):
        self.pending_heads.discard(entry.key)

        def failed(error):
            self.lookup_errors.add(entry.key)
            self.render()
            if entry.is_gitgud:
                self.set_status(tx("{0} · 주소 메뉴에서 [브라우저 / 파일 적용]을 선택할 수 있습니다.","{0} · Browser / file is available from the address menu.",error),ERROR)
                self.failure_details[entry.key] = str(error)
            else:
                self.set_status(str(error), ERROR)

        def received(remote):
            self.lookup_errors.discard(entry.key)
            updated = replace(entry, remote=remote, checked_at=tools.now())
            if entry.key in self.entries:
                self.entries[entry.key] = replace(self.entries[entry.key], remote=remote, checked_at=tools.now())
            if not recheck:
                updated = restore_links(updated, self.local)
            if updated.browser_download:
                if self.store_entry(replace(updated, name=updated.name or remote.label)):
                    self.set_status(tr("LoversLab 주소를 등록했습니다. 오른쪽 버튼에서 받은 파일을 연결하거나 적용하세요."), SUCCESS)
                return
            if not recheck and not self.store_entry(updated):
                return
            if updated.package_id and not (install or recheck):
                self.set_status(tr('{0}의 주소와 로컬 연결을 확인했습니다.', updated.name), SUCCESS)
                return
            asset = direct_asset(updated, remote)
            if not asset:
                dialog = ChoiceDialog(self.root, tr("배포 파일 선택"), tr("사용할 배포 파일을 선택하세요."),
                                      [release_text(item.name) if item.key.startswith(("commit:", "tag:")) else item.name
                                       for item in remote.assets])
                if dialog.result is None:
                    self.set_status(tr("이 주소의 배포 파일을 선택하면 계속할 수 있습니다."))
                    return
                asset = remote.assets[dialog.result]
            if install:
                self.install(updated, asset)
            else:
                if recheck:
                    updated = replace(updated, preferred_package_id="")
                self.identify(updated, asset)

        self.run_task(tr('최신 배포 확인 중 · {0}', entry.repo), lambda _: lookup_entry(entry), received, failed)

    def zip_failed(self, entry, error, open_dialog=False):
        if needs_browser_archive(entry, error):
            self.browser_archive_required.add(entry.key)
            self.render()
            self.set_status(tx("{0} · 주소 메뉴에서 [브라우저 / 파일 적용]을 선택할 수 있습니다.","{0} · Browser / file is available from the address menu.",error),ERROR)
            if open_dialog:
                self.choose_browser_zip(entry)
        elif isinstance(error, PackageMismatch) and not entry.browser_download:
            self.set_status(tr('{0} 주소를 눌러 [모드 연결 다시 확인]을 선택하세요.', error), ERROR)
        else:
            self.set_status(str(error), ERROR)

    def identify(self, entry, asset, *, local_zip=None):
        def choose(candidates, prepared=None, source_signature=None):
            try:
                installed = set(self.local_by_package)
                preferred = entry.preferred_package_id
                if not preferred and any(info.package_id == entry.package_id for info in candidates):
                    preferred = entry.package_id
                options = package_options(candidates, preferred, installed)
            except UpdateError as exc:
                self.set_status(str(exc), ERROR)
                return
            selected = 0
            if len(options) > 1:
                dialog = ChoiceDialog(self.root, tr("등록할 모드 선택"), tr("압축 파일에 모드가 여러 개 있습니다."),
                                      [tr('{0} (About.xml 자동 생성)', item.name) if item.generated_about
                                       else f"{item.name} ({item.package_id})" for item in options])
                if dialog.result is None:
                    self.set_status(tr("연결할 모드를 선택하면 등록 주소와 설치본을 비교할 수 있습니다."))
                    return
                selected = dialog.result
            info = options[selected]
            changed_package = bool(entry.package_id and entry.package_id != info.package_id)
            linked = replace(entry, package_id=info.package_id, name=info.name,
                             asset_name=local_zip.name if local_zip is not None else asset.name,
                             downloaded_at="" if changed_package else entry.downloaded_at)
            if changed_package:
                if not messagebox.askyesno(tr("모드 연결 변경"),
                                           tr('{0}\n{1} → {2}\n\n이 모드로 연결할까요?', entry.repo, entry.package_id, info.package_id),
                                           parent=self.root):
                    return
                linked = restore_links(linked, self.local)
            if self.store_entry(linked):
                present = self.local_by_package.get(info.package_id, [])
                if local_zip is not None and self.root_path and len(present) <= 1:
                    return self.install(linked, None, local_zip=local_zip,
                                        prepared=prepared, source_signature=source_signature)
                else:
                    self.set_status(f"{info.name} · {link_status(linked, present, bool(self.root_path))}", SUCCESS)

        def received(result):
            if local_zip is None:
                choose(result)
                return
            prepared, signature = result
            scheduled = False
            try:
                scheduled = choose(prepared.candidates, prepared, signature)
            finally:
                if scheduled is not True:
                    prepared.close()

        def inspect(progress):
            if local_zip is None:
                return inspect_asset(asset, progress)
            try:
                signature = archive_source_signature(local_zip)
            except OSError:
                signature = None
            source_repo = entry.remote.repo if entry.remote else entry.repo
            return prepare_local_archive(local_zip, source_repo=source_repo), signature

        task = self.run_download if local_zip is None else self.run_task
        task(tr("압축 파일에서 림월드 모드 구조를 확인하는 중…"), inspect, received,
                      failed=lambda error: self.zip_failed(entry, error))

    def install(self, entry, asset, *, local_zip=None, prepared=None, source_signature=None):
        scan_error = self.read_local()
        current = self.local_by_package.get(entry.package_id, [])
        if scan_error or not self.root_path or not entry.package_id or len(current) > 1:
            self.render()
            self.set_status(scan_error or link_status(entry, current, bool(self.root_path)), ERROR)
            return
        install_new = not current
        entry = replace(entry, asset_name=local_zip.name if local_zip is not None else asset.name)
        if not self.store_entry(entry):
            return
        if current and is_current(entry, current[0], asset):
            self.set_status(tr('{0}의 최신 배포가 이미 설치되어 있습니다.', current[0].name), SUCCESS)
            return
        path = str(self.root_path)
        account = getattr(self, "cloud_account", None)

        def apply(progress):
            return apply_mod_archive(path, entry, asset, progress, local_zip=local_zip, install_new=install_new,
                                     prepared=prepared, source_signature=source_signature, account=account)

        def received(result):
            name, backup, warning, cloud_message = result
            self.read_local()
            if backup:
                self.last_backup = backup
            if backup or install_new:
                refreshed = restore_links(self.entries[entry.key], self.local)
                refreshed = replace(refreshed, downloaded_at=refreshed.downloaded_at or datetime.now(timezone.utc).isoformat())
                if self.store_entry(refreshed):
                    message = (tr('{0} 설치 완료.', name) if install_new else
                               tr('{0} 업데이트 완료. 기존 모드를 백업했습니다.', name))
                    if any(mod.marker.get("generated_about") is True
                           for mod in self.local_by_package.get(entry.package_id, ())):
                        message += tr(" About.xml을 자동 생성했습니다.")
                else:
                    self.render()
                    return
            elif local_zip is not None:
                message = tr('{0}에 같은 파일이 이미 적용되어 있습니다.', name)
            else:
                message = tr('{0}의 최신 배포가 이미 설치되어 있습니다.', name)
            self.set_status(" ".join(part for part in (message, cloud_message, warning) if part), ERROR if warning else SUCCESS)
            self.render()

        def failed(error):
            self.read_local()
            self.render()
            self.zip_failed(entry, error, open_dialog=True)

        task = self.run_download if local_zip is None else self.run_task
        task(tr("설치를 준비하는 중…") if install_new else tr("업데이트를 준비하는 중…"), apply, received, failed)
        return True


def main():
    use_language(read_language(CONFIG.parent))
    root = tk.Tk()
    try:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        with update_lock(CONFIG.parent):
            migrate_settings(CONFIG, LEGACY_CONFIG)
            pending_input = None
            while True:
                app = UpdaterApp(root)
                if pending_input is not None:
                    app.mods.set(pending_input[0])
                    app.url.set(pending_input[1])
                    root.after_idle(app.open_cloud_settings)
                root.mainloop()
                if not app.reopen_for_language:
                    break
                pending_input = app.language_input
                use_language(read_language(CONFIG.parent))
                root = tk.Tk()
    except (OSError, UpdateError) as exc:
        messagebox.showerror(tr("림월드 로컬 모드 업데이터"), tr('업데이터 창 또는 설정 폴더를 확인하세요.\n{0}', exc), parent=root)
        root.destroy()


if __name__ == "__main__":
    main()
