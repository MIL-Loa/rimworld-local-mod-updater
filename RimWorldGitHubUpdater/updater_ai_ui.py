"""Provider selection for the source discovery settings. All Tk changes stay on the UI thread."""
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox

import updater_ai as api
from updater_core import UpdateError
from updater_i18n import tx


class ModelPicker(ttk.Frame):
    def __init__(self, parent, options):
        super().__init__(parent)
        self.columnconfigure(1, weight=1)
        self.providers = ["", *api.SERVICES, *api.CUSTOM]
        self.names = [tx("자동 인식", "Detect from key")] + [p.name for p in api.SERVICES.values()]
        self.names += [tx("직접 연결 · ", "Custom · ")+label for label, _ in api.CUSTOM.values()]
        self.remembered = dict(options["model_choices"]) if isinstance(options.get("model_choices"),dict) else {}
        active = options.get("provider","openai" if options.get("model") or self.saved(api.DEFAULT) else "")
        if active not in self.providers:
            active=""
        self.bases = dict(options["provider_bases"]) if isinstance(options.get("provider_bases"),dict) else {}
        self.base = tk.StringVar(self,value=options.get("base",""))
        self.key = tk.StringVar(self)
        self.status = tk.StringVar(self)
        self.saved_hint = tk.StringVar(self)
        self.search = tk.StringVar(self)
        self.items = []
        self.serial = 0
        self.timer = self.poll_timer = None
        self.mail = queue.Queue()
        self.loading = self.manual = self.explicit = False
        self.ready = False
        self.loaded_saved = False
        self.previous = active

        self.provider = ttk.Combobox(self,values=self.names,state="readonly",width=27)
        self.provider.current(self.providers.index(active))
        self.provider.grid(row=0,column=1,columnspan=2,sticky="ew")
        self.base_input = ttk.Entry(self,textvariable=self.base)
        self.base_hint = ttk.Label(self,text="API Base URL")
        self.base_hint.grid(row=1,column=0,sticky="w",padx=(0,6))
        self.base_input.grid(row=1,column=1,columnspan=2,sticky="ew",pady=3)
        self.key_input = ttk.Entry(self,textvariable=self.key,show="*",width=29,exportselection=False)
        self.key_input.grid(row=2,column=1,sticky="ew",pady=4)
        self.refresh = ttk.Button(self,text=tx("모델 조회","List models"),command=self.fetch)
        self.refresh.grid(row=2,column=2,sticky="ew",padx=(6,0))
        ttk.Label(self,textvariable=self.saved_hint,wraplength=481).grid(row=3,column=0,columnspan=3,sticky="w")
        self.model = ttk.Combobox(self,width=33,state="readonly",height=12)
        self.model.grid(row=4,column=1,columnspan=2,sticky="ew",pady=(5,3))
        self.search_input = ttk.Entry(self,textvariable=self.search)
        self.search_input.grid(row=5,column=1,columnspan=2,sticky="ew")
        self.search_label = ttk.Label(self,text=tx("모델 검색","Filter"))
        self.search_label.grid(row=5,column=0,sticky="w")
        ttk.Label(self,textvariable=self.status,wraplength=475,justify="left",foreground="#275d80").grid(
            row=6,column=0,columnspan=3,sticky="w",pady=(5,0))
        for n,title in ((0,tx("제공사","Provider")),(2,"API key"),(4,tx("모델","Model"))):
            ttk.Label(self,text=title).grid(row=n,column=0,sticky="w",padx=(0,6))
        self.provider.bind("<<ComboboxSelected>>",self.switched)
        self.key_input.bind("<Return>",lambda _:self.fetch())
        self.base_input.bind("<Return>",lambda _:self.fetch())
        self.search_input.bind("<Escape>",lambda _:self.search.set(""))
        self.search_input.bind("<Return>",lambda _:self.model.event_generate("<Down>"))
        self.base.trace_add("write",lambda *_:self.reset())
        self.key.trace_add("write",self.key_changed)
        self.search.trace_add("write",self.filter)
        self.bind("<Destroy>",self.destroyed)
        try:
            svc=self.selected()
            if options.get("model"):
                self.remembered[svc.scope]=options["model"]
        except UpdateError:
            pass
        self.reset()

    @property
    def code(self):
        return self.providers[self.provider.current()]

    def selected(self):
        return api.service(self.code,self.base.get())

    def saved(self,svc):
        try:
            return api.key_file(svc).is_file()
        except (UpdateError,OSError):
            return False

    def invalidate(self):
        self.serial+=1
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer=None
        self.loading=False

    def destroyed(self,event):
        if event.widget is self:
            self.invalidate()
            if self.poll_timer is not None:
                self.after_cancel(self.poll_timer)
                self.poll_timer=None

    def reset(self):
        self.invalidate()
        self.ready=self.manual=False
        self.refresh.configure(state="normal")
        self.items=[]
        self.model.set("")
        self.model.configure(values=(),state="readonly")
        self.search.set("")
        self.search_input.grid_remove()
        self.search_label.grid_remove()
        for w in (self.base_input,self.base_hint):
            w.grid() if self.code in api.CUSTOM else w.grid_remove()
        self.saved_hint.set("")
        if not self.code:
            self.status.set(tx("키를 붙여넣으세요. 구분이 어려우면 제공사를 선택하세요.", "Paste a key. If ambiguous, select the provider."))
            return
        try:
            svc=self.selected()
        except UpdateError:
            self.status.set(tx("기본 주소 입력 예시  https://example.com/v1","Base URL example  https://example.com/v1"))
            return
        stored=self.saved(svc)
        host=api.urlsplit(svc.base).netloc
        hint = (tx("저장된 키 사용","Saved key") if stored and not self.key.get()
                else tx("키 선택 사항","Optional key") if svc.optional_key else tx("입력한 키 사용","Use entered key"))
        self.saved_hint.set(f"{host}  ·  {hint}")
        previous=self.remembered.get(svc.scope)
        if not self.key.get().strip() and previous and (stored or svc.optional_key):
            self.model.set(previous)
            self.model.configure(values=(previous,))
            self.status.set(tx("저장된 모델입니다. [모델 조회]로 목록을 갱신하세요.",
                               "Saved model. Use List models to refresh."))
        else:
            self.status.set(tx("키를 입력한 뒤 [모델 조회]를 누르세요." if not svc.optional_key else "서버를 실행한 뒤 [모델 조회]를 누르세요.",
                               "Enter a key and click List models." if not svc.optional_key else "Start the server and click List models."))

    def switched(self, event=None):
        old=self.previous
        self.previous=self.code
        self.explicit=bool(self.code)
        if old!=self.code and self.code in api.CUSTOM:
            self.base.set(self.bases.get(self.code,""))
        if old!=self.code and old and self.key.get():
            if not self.code or api.detect(self.key.get().strip()) == self.code:
                self.key_changed()
                return
            self.key.set("")
        self.reset()
        if self.code and self.code not in api.CUSTOM:
            svc=self.selected()
            if self.key.get().strip() or self.saved(svc) or svc.optional_key:
                self.timer=self.after(240,self.fetch)

    def key_changed(self,*_):
        key=self.key.get().strip()
        match=api.detect(key)
        if self.code not in api.CUSTOM:
            if match and not self.explicit:
                self.provider.current(self.providers.index(match))
                self.previous=match
            elif not match and key and not self.explicit:
                self.provider.current(0)
                self.previous=""
        self.reset()
        if not key:
            return
        if not self.code:
            self.status.set(tx("키를 아직 보내지 않았습니다. 제공사를 선택하세요.",
                               "Key not sent. Select the provider."))
        elif self.code not in api.CUSTOM and match and match!=self.code:
            self.status.set(tx("키 형식이 다릅니다. 제공사를 확인하세요.","Key prefix differs. Check the provider."))
        elif self.code not in api.CUSTOM and len(key)>=20 and (match or self.explicit):
            self.timer=self.after(700,self.fetch)

    def on_open(self):
        if self.loaded_saved:
            return
        self.loaded_saved=True
        if self.code in api.SERVICES and self.saved(self.selected()) and not self.key.get():
            self.fetch()

    def filter(self,*_):
        if not self.items:
            return
        term=self.search.get().casefold()
        visible=[name for name in self.items if term in name.casefold()]
        self.model.configure(values=visible)
        if self.model.get() not in visible:
            self.model.set(visible[0] if len(visible)==1 else "")
        self.status.set(tx("텍스트 모델 {0}/{1}개 · 목록에서 선택하세요.",
                           "{0}/{1} text models · choose from the list.",len(visible),len(self.items)))

    def fetch(self):
        self.invalidate()
        try:
            svc=self.selected()
            key=self.key.get().strip() or (api.load_key(svc) if self.saved(svc) else "")
            api.valid_key(key,svc)
            if self.code not in api.CUSTOM and api.detect(key) not in ("",self.code):
                raise UpdateError(tx("키와 제공사가 맞지 않습니다. 제공사를 다시 선택하세요.",
                                     "Key prefix differs. Select its provider."))
        except (UpdateError,OSError) as exc:
            self.status.set(str(exc))
            return
        generation=self.serial
        self.loading=True
        self.refresh.configure(state="disabled")
        self.status.set(tx("{0} 모델 목록 조회 중…","Listing models from {0}…",svc.name))
        out=self.mail
        def worker():
            try:
                result=api.models(svc,key)
            except UpdateError as exc:
                result=exc.with_traceback(None)
            except Exception:
                result=UpdateError(tx("모델 목록 조회 실패","Model lookup failed"))
            out.put((generation,result))
        threading.Thread(target=worker,daemon=True).start()
        if self.poll_timer is None:
            self.poll_timer=self.after(60,self.receive)

    def receive(self):
        self.poll_timer=None
        while not self.mail.empty():
            generation,result=self.mail.get_nowait()
            if generation!=self.serial:
                continue
            self.loading=False
            self.refresh.configure(state="normal")
            if isinstance(result,UpdateError):
                self.status.set(str(result))
                self.manual=isinstance(result,api.NoCatalog)
                self.ready=False
                if self.manual:
                    self.model.configure(state="normal")
                return
            svc=self.selected()
            previous=self.model.get() or self.remembered.get(svc.scope)
            self.ready=True
            self.manual=False
            self.model.configure(state="readonly")
            self.items=result
            self.model.set(previous if previous in result else "")
            if len(result)>7:
                self.search_label.grid()
                self.search_input.grid()
            else:
                self.search_label.grid_remove()
                self.search_input.grid_remove()
            self.search.set("")
            return
        if self.loading:
            self.poll_timer=self.after(60,self.receive)

    def apply_to(self,options,enabled):
        if not enabled and not self.key.get().strip() and (not self.code or self.code in api.CUSTOM and not self.base.get().strip()):
            options.update(ai=False)
            return
        svc=self.selected()
        secret=self.key.get().strip()
        model=self.model.get().strip()
        if self.loading and (enabled or secret):
            raise UpdateError(tx("모델 조회가 끝나면 적용하세요.","Wait for model lookup."))
        if api.detect(model) or (secret and len(secret)>5 and (secret in model or secret in svc.base)):
            raise UpdateError(tx("모델이나 주소에 API 키를 입력하지 마세요.","Keep API keys out of models and URLs."))
        if enabled or secret:
            if not (secret or self.saved(svc) or svc.optional_key):
                raise UpdateError(tx("API 키를 입력하세요.","Enter an API key."))
            if secret and not (self.ready or self.manual):
                raise UpdateError(tx("먼저 [모델 조회]로 키를 확인하세요.","Click List models before saving this key."))
            if (not api.valid_model(model) or api.detect(model) or (self.ready and model not in self.items)
                    or (secret and secret in model)):
                raise UpdateError(tx("사용할 모델을 선택하세요.","Choose a model."))
            if secret:
                api.save_key(secret,svc)
        if model:
            self.remembered[svc.scope]=model
        if self.code in api.CUSTOM:
            self.bases[self.code]=svc.base
        options.update(provider=self.code,provider_bases=dict(self.bases),base=svc.base if self.code in api.CUSTOM else "",
                       model=model,model_choices=dict(self.remembered),ai=enabled)
        if secret:
            selected = list(self.items)
            self.key.set("")
            if selected:
                self.items=selected
                self.ready=True
                if len(selected)>7:
                    self.search_label.grid()
                    self.search_input.grid()
                self.filter()
        self.status.set(tx("적용했습니다.","Applied.") if enabled else tx("설정 저장됨 · AI 사용 꺼짐","Saved · AI is off"))

    def forget(self):
        svc=self.selected()
        if self.saved(svc):
            if not messagebox.askyesno(tx("API 키 삭제","Remove API key"),
                    tx("{0}에 저장한 키를 삭제할까요?","Remove the key for {0}?",api.urlsplit(svc.base).netloc),
                    parent=self.winfo_toplevel()):
                return False
            api.key_file(svc).unlink(missing_ok=True)
        self.remembered.pop(svc.scope,None)
        self.key.set("")
        self.reset()
        return True
