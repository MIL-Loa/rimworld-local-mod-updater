"""Git batch picker. Selection is always keyed by repository, independent of display order."""
from collections import Counter
from dataclasses import dataclass
import tkinter as tk
from tkinter import font, ttk

from updater_catalog import direct_asset, entry_repos
from updater_core import repository_key
from updater_i18n import release_text, tr, tx


@dataclass(frozen=True)
class Row:
    key: str
    name: str
    package: str
    kind: str
    status: str
    installed: str
    latest: str


ORDER = ("update", "missing", "unknown", "current", "blocked")
COLORS = {
    "update": ("#ffedd0", "#914600"),
    "missing": ("#fce4e9", "#9e2843"),
    "unknown": ("#ede9fb", "#664492"),
    "current": ("#ddf4ea", "#166549"),
    "blocked": ("#e8edf3", "#546579"),
}


def version(key, label):
    if isinstance(key, str) and key.startswith("commit:"):
        return key[7:15] or "—"
    if isinstance(key, str) and key.startswith("zip:"):
        return tx("수동 설치", "Manual")
    if not isinstance(label, str) or not label:
        return "—"
    for prefix in ("정식 릴리스 ", "태그 "):
        if label.startswith(prefix):
            return label[len(prefix):]
    return release_text(label)


def is_eligible(entry, protected):
    return (not entry.pinned and not entry.browser_download and bool(entry.package_id)
            and entry.package_id not in protected)


def eligible(entries, visible, protected):
    return tuple(e.key for e in entries if e.key in visible and is_eligible(e, protected))


def rows_for(app, keys):
    packages = Counter(e.package_id for e in app.entries.values() if not e.browser_download)
    rows = []
    for k in keys:
        e = app.entries.get(k)
        if not e or not is_eligible(e, app.checks):
            continue
        local = app.local_by_package.get(e.package_id, ())
        single = local[0] if len(local) == 1 else None
        name = (single.name if single else "") or e.name or e.repo
        marker = single.marker if single else {}
        status = app.registry_status(e, local, bool(app.root_path))
        installed = version(marker.get("key"), marker.get("label"))
        latest = "—"
        asset = direct_asset(e, e.remote) if e.remote else None
        if asset and k not in app.lookup_errors and k not in app.pending_heads:
            latest = version(asset.key, e.remote.version or e.remote.label)
        kind = "unknown"
        if packages[e.package_id] > 1 or len(local) > 1:
            kind = "blocked"
            status = tr("설치본 중복") if len(local)>1 else tx("주소 중복", "Duplicate source")
        elif not app.root_path:
            kind, status = "blocked", tr("Mods 폴더 확인 필요")
        elif not local:
            kind, status = "missing", tx("미설치", "Not installed")
            if k in app.lookup_errors:
                latest = tx("조회 실패", "Failed")
            elif k in app.pending_heads:
                latest = tx("확인 중", "Checking")
        elif k in app.pending_heads:
            status = tx("확인 중", "Checking")
        elif k in app.lookup_errors:
            status = tx("조회 실패", "Check failed")
        elif status == tr("업데이트 가능"):
            kind = "update"
        elif status == tr("최신 배포 설치됨"):
            kind, status = "current", tx("최신 버전", "Up to date")
        elif not marker.get("key") or repository_key(str(marker.get("repo",""))) not in entry_repos(e):
            status = tx("버전 미확인", "Unverified")
        elif str(marker.get("key")).startswith("zip:"):
            status = tx("재연결 필요", "Relink needed")
        else:
            status = tx("확인 필요", "Check needed")
        rows.append(Row(k, name, e.package_id, kind, status, installed, latest))
    return sorted(rows, key=lambda row: (ORDER.index(row.kind), row.name.casefold(), row.key))


class BatchPicker(tk.Toplevel):
    def __init__(self, app, keys):
        super().__init__(app.root, bg="white")
        self.withdraw()
        self.app, self.repo_keys = app, tuple(keys)
        self.result = None
        self.marked = set()
        self.rows = []
        self.visible = []
        self.only = tk.BooleanVar(self)
        self.focus_key = None
        self.timer = None
        self.viewport = None
        self.region = None
        self.title(tx("선택 설치·업데이트", "Select mods to install or update"))
        self.transient(app.root)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)
        self.normal = font.Font(self, family="Malgun Gothic", size=10)
        self.bold = font.Font(self, family="Malgun Gothic", size=10, weight="bold")
        self.small = font.Font(self, family="Malgun Gothic", size=9)
        self.accent = font.Font(self, family="Malgun Gothic", size=9, weight="bold")
        self.h = max(54, self.normal.metrics("linespace") + self.small.metrics("linespace") + 16)
        self.pad = max(12, self.h//4)
        self.box = max(17, self.h//3)
        self.badge = max(122, self.accent.measure(tx("업데이트 가능","Update available"))+28)
        self.ver = max(103, self.normal.measure("88888888")+24)
        self.build()
        self.sync()
        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(sw-40, max(830, self.winfo_reqwidth(), self.badge + self.ver*2 + 420))
        height = min(sh-95, max(420, self.winfo_reqheight()))
        self.minsize(min(width, max(710, self.toolbar.winfo_reqwidth()+36)), min(350,height))
        x = app.root.winfo_rootx() + (app.root.winfo_width()-width)//2
        y = app.root.winfo_rooty() + (app.root.winfo_height()-height)//2
        self.geometry(f"{width}x{height}+{max(0,min(x,sw-width))}+{max(0,min(y,sh-height-50))}")
        self.deiconify()
        self.wait_visibility()
        self.grab_set()
        self.table.focus_set()
        self.watch()

    def build(self):
        header = tk.Frame(self,bg="white")
        header.grid(row=0,column=0,columnspan=2,sticky="ew",padx=16,pady=(13,5))
        self.summary = tk.Label(header,anchor="w",font=self.bold,bg="white",fg="#162f49")
        self.summary.pack(side="left")
        self.refresh = ttk.Button(header,text=tx("상태 새로고침","Refresh status"),command=self.refresh_status)
        self.refresh.pack(side="right")
        self.toolbar = bar = tk.Frame(self,bg="white")
        bar.grid(row=1,column=0,columnspan=2,sticky="ew",padx=16,pady=(3,11))
        self.buttons = {}
        for mode,label in (("update",tx("업데이트만 선택","Updates only")),
                           ("missing",tx("미설치만 선택","Missing only")),
                           ("all",tx("전체 선택","Select all")),("none",tx("전체 해제","Clear all"))):
            btn = ttk.Button(bar,text=label,command=lambda m=mode:self.select_group(m))
            btn.pack(side="left",padx=(0,5))
            self.buttons[mode]=btn
        self.only_button = tk.Checkbutton(bar,text=tx("선택한 모드만 보기","Show selected only"),
                command=self.filter_changed,variable=self.only,bg="white",fg="#1d466d",font=self.normal,
                activebackground="white",cursor="hand2",selectcolor="white",highlightthickness=0)
        self.only_button.pack(side="right")
        self.head = tk.Canvas(self,height=self.normal.metrics("linespace")+13,background="#eaf0f6",
                              highlightthickness=0)
        self.head.grid(row=2,column=0,columnspan=2,sticky="ew")
        self.table = tk.Canvas(self,bg="white",highlightthickness=0,takefocus=True,width=300,
                               height=self.h*min(8,max(4,len(self.repo_keys))),yscrollincrement=self.h)
        self.table.grid(row=3,column=0,sticky="nsew")
        scroll=ttk.Scrollbar(self,command=self.table.yview)
        scroll.grid(row=3,column=1,sticky="ns")
        self.scroll = scroll
        self.table.configure(yscrollcommand=self.scrolled)
        self.table.bind("<Configure>",lambda _:self.draw())
        self.table.bind("<Button-1>",self.click)
        self.table.bind("<MouseWheel>",lambda e:self.table.yview_scroll(-1 if e.delta>0 else 1,"units"))
        for n, step in ((4,-1),(5,1)):
            self.table.bind(f"<Button-{n}>",lambda _,s=step:self.table.yview_scroll(s,"units"))
        for key in ("Up","Down","Home","End","Next","Prior"):
            self.table.bind("<"+key+">",self.move)
        self.table.bind("<space>",self.toggle_focus)
        self.table.bind("<Return>",self.toggle_focus)
        self.bind("<Control-a>",lambda _:self.select_group("all"))
        self.bind("<Escape>",lambda _:self.destroy())
        self.table.bind("<FocusOut>",lambda _:self.draw())
        self.table.bind("<FocusIn>",lambda _:self.draw())
        footer = tk.Frame(self,bg="#f2f6fa",padx=16,pady=12)
        footer.grid(row=4,column=0,columnspan=2,sticky="ew")
        footer.columnconfigure(0,weight=1)
        self.count = tk.Label(footer,anchor="w",font=self.bold,fg="#10568e",bg="#f2f6fa")
        self.count.grid(row=0,column=0,sticky="w")
        self.hint = tk.Label(footer,anchor="w",font=self.small,fg="#50657a",bg="#f2f6fa")
        self.hint.grid(row=1,column=0,sticky="w")
        ttk.Button(footer,text=tr("취소"),command=self.destroy).grid(row=0,column=1,rowspan=2,padx=(8,6))
        self.run = ttk.Button(footer,style="Primary.TButton",command=self.confirm)
        self.run.grid(row=0,column=2,rowspan=2,sticky="ns")

    def scrolled(self, first, last):
        self.scroll.set(first, last)
        if self.viewport != self.table.canvasy(0):
            self.draw()

    def signature(self):
        return (self.app.busy, frozenset(self.app.pending_heads.intersection(self.repo_keys)),
                frozenset(self.app.lookup_errors.intersection(self.repo_keys)))

    def watch(self):
        if self.signature()!=self.last:
            self.sync()
        self.timer=self.after(250,self.watch)

    def destroy(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer=None
        super().destroy()

    def refresh_status(self):
        if not self.app.busy:
            self.app.refresh_dates(set(self.repo_keys))
            self.sync()

    def sync(self):
        self.last=self.signature()
        if not self.app.busy or not self.rows:
            previous = {row.key: i for i, row in enumerate(self.rows)}
            self.rows = rows_for(self.app, self.repo_keys)
            # Avoid moving rows under the pointer as individual checks finish.
            if previous and self.last[1]:
                self.rows.sort(key=lambda row: previous.get(row.key, len(previous)))
        self.marked.intersection_update(r.key for r in self.rows if r.kind!="blocked")
        counts=Counter(r.kind for r in self.rows)
        self.summary.configure(text=tx("Git 모드 {0}개    ·    업데이트 가능 {1}    ·    미설치 {2}",
                                       "{0} Git mods    ·    {1} updates    ·    {2} missing",
                                       len(self.rows),counts["update"],counts["missing"]))
        self.refresh.configure(state="disabled" if self.app.busy else "normal",
                               text=tx("확인 중…","Checking…") if self.app.busy else tx("상태 새로고침","Refresh status"))
        for kind in ("update","missing"):
            self.buttons[kind].configure(state="normal" if counts[kind] and not self.app.busy else "disabled")
        self.update_view()

    def select_group(self,mode):
        self.marked={r.key for r in self.rows if r.kind!="blocked" and mode in ("all",r.kind)}
        self.focus_key=None
        self.update_view()
        self.table.yview_moveto(0)

    def filter_changed(self):
        self.focus_key=None
        self.update_view()
        self.table.yview_moveto(0)

    def update_view(self):
        if not self.marked:
            self.only.set(False)
        self.visible=[r for r in self.rows if not self.only.get() or r.key in self.marked]
        selected=Counter(r.kind for r in self.rows if r.key in self.marked)
        number=len(self.marked)
        self.buttons["none"].configure(state="normal" if number else "disabled")
        self.only_button.configure(state="normal" if number else "disabled")
        self.run.configure(text=tx("선택 실행 ({0})","Run selected ({0})",number),
                           state="normal" if number and not self.app.busy else "disabled")
        self.count.configure(text=tx("{0} / {1}개 선택", "{0} of {1} selected",number,len(self.rows)))
        if self.app.busy or self.last[1]:
            note=tx("배포 상태를 확인하고 있습니다…","Checking versions…")
        elif number:
            note=tx("업데이트 {0}  ·  미설치 {1}  ·  최신 {2}  ·  확인 필요 {3}",
                    "Updates {0}  ·  Missing {1}  ·  Current {2}  ·  Check {3}",
                    selected["update"],selected["missing"],selected["current"],selected["unknown"])
        else:
            note=tx("최근 조회 기준입니다. 실행할 때 다시 확인합니다.",
                    "Last known status. Rechecked when you run.")
        self.hint.configure(text=note)
        self.draw()

    def toggle(self,index):
        if not (0<=index<len(self.visible)):
            return
        row=self.visible[index]
        if row.kind=="blocked":
            return
        self.marked.symmetric_difference_update({row.key})
        self.focus_key=row.key
        self.update_view()
        if self.only.get() and self.focus_key not in self.marked:
            self.focus_key=self.visible[min(index,len(self.visible)-1)].key
            self.draw()

    def click(self,event):
        self.table.focus_set()
        self.toggle(int(self.table.canvasy(event.y)//self.h))
        return "break"

    def position(self):
        return next((i for i,r in enumerate(self.visible) if r.key==self.focus_key),-1)

    def toggle_focus(self,event):
        self.toggle(max(0,self.position()))
        return "break"

    def move(self,event):
        n=len(self.visible)
        if n:
            i=self.position()
            page=max(1,self.table.winfo_height()//self.h)
            dest={"Up":i-1,"Down":i+1,"Home":0,"End":n-1,"Next":i+page,"Prior":i-page}
            i=max(0,min(n-1,dest[event.keysym]))
            self.focus_key=self.visible[i].key
            first=int(self.table.canvasy(0)//self.h)
            if not first<=i<first+page:
                self.table.yview_moveto((i if i<first else i-page+1)*self.h / self.region[3])
            self.draw()
        return "break"

    def confirm(self):
        if self.marked and not self.app.busy:
            self.result=set(self.marked)
            self.destroy()

    @staticmethod
    def clipped(value, face, width):
        value=" ".join(str(value).split())
        if face.measure(value)<=width:
            return value
        lo,hi=0,len(value)
        while lo<hi:
            mid=(lo+hi+1)//2
            if face.measure(value[:mid]+"…")<=width:
                lo=mid
            else:
                hi=mid-1
        return value[:lo]+"…"

    def draw(self):
        cv=self.table
        width=cv.winfo_width()
        if width<50:
            return
        p,h,side=self.pad,self.h,self.box
        xname=2*p+side
        xstatus=width-self.ver*2-self.badge//2-p
        xold=width-3*self.ver//2
        xnew=width-self.ver//2
        namewidth=max(40,xstatus-self.badge//2-p-xname)
        self.head.delete("all")
        for x,title in ((xname,tx("모드 / 식별자","Mod / package ID")),(xstatus,tx("상태","Status")),
                        (xold,tx("설치 버전","Installed")),(xnew,tx("최신 버전","Latest"))):
            self.head.create_text(x,(self.normal.metrics("linespace")+13)//2,text=title,font=self.accent,
                                  fill="#40566c",anchor="w" if x==xname else "center")
        cv.delete("all")
        height = cv.winfo_height()
        total = len(self.visible)*h
        # Allow the final row to scroll fully into view even at fractional row heights.
        region = (0, 0, width, total + (height % h if total > height else 0))
        if self.region != region:
            self.region = region
            cv.configure(scrollregion=region)
        self.viewport = cv.canvasy(0)
        focused=cv.focus_get()==cv
        first = max(0, int(self.viewport // h))
        for i in range(first, min(len(self.visible), first + height//h + 2)):
            row = self.visible[i]
            y=i*h
            cy=y+h//2
            chosen=row.key in self.marked
            disabled=row.kind=="blocked"
            fill="#deeeff" if chosen else ("#f7f9fc" if i%2 else "#ffffff")
            cv.create_rectangle(0,y,width,y+h,fill=fill,outline="")
            if chosen:
                cv.create_rectangle(0,y,4,y+h,fill="#1263aa",outline="")
            top=cy-side//2
            cv.create_rectangle(p,top,p+side,top+side,fill="#1263aa" if chosen else "#fff",
                                outline="#1263aa" if chosen else ("#d8dde4" if disabled else "#738ba2"))
            if chosen:
                cv.create_line(p+3,cy,p+side*.4,top+side*.74,p+side-3,top+side*.25,
                               width=max(2,side//7),fill="white",joinstyle="round")
            label="#104979" if chosen else ("#75869a" if disabled else "#172c42")
            cv.create_text(xname,cy-1,anchor="sw",text=self.clipped(row.name,self.bold,namewidth),
                           fill=label,font=self.bold)
            cv.create_text(xname,cy+1,anchor="nw",text=self.clipped(row.package,self.small,namewidth),
                           fill="#52677c",font=self.small)
            bg,fg=COLORS[row.kind]
            radius=(self.accent.metrics("linespace")+7)//2
            half=min(self.badge//2,self.accent.measure(row.status)//2+15)
            cv.create_line(xstatus-half+radius,cy,xstatus+half-radius,cy,width=2*radius,
                           fill=bg,capstyle="round")
            cv.create_text(xstatus,cy,text=self.clipped(row.status,self.accent,self.badge-10),fill=fg,font=self.accent)
            for x,version_text in ((xold,row.installed),(xnew,row.latest)):
                cv.create_text(x,cy,text=self.clipped(version_text,self.small,self.ver-10),
                               fill=label,font=self.small)
            cv.create_line(0,y+h-1,width,y+h-1,fill="#dce5ee")
            if focused and self.focus_key==row.key:
                cv.create_rectangle(1,y+1,width-2,y+h-2,outline="#5182ad",dash=(3,3))
