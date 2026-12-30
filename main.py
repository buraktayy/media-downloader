import customtkinter as ctk
import ctypes
import math
import os
import queue
import sys
import threading

import bridge
import capture
import downloader

class MedyaIndiriciApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Medya İndirici")
        self.geometry("740x480")
        self.eval('tk::PlaceWindow . center')
        
        # Set icon
        icon_path = self.resource_path("icon3.ico")
        if os.path.exists(icon_path):
            self.iconbitmap(icon_path)

        # Remove default title bar
        self.overrideredirect(True)
        self.after(10, self.show_in_taskbar)
        
        # Transparent window for custom rounded corners effect
        self.configure(fg_color="#0a0a0a") # Deep dark for shadow effect
        
        # Main background frame (Warm Dark)
        self.bg_frame = ctk.CTkFrame(self, fg_color="#181715", corner_radius=0, border_width=1, border_color="#2b2823")
        self.bg_frame.pack(fill="both", expand=True)

        # Create a Canvas for elegant background animations
        # We put it first so it stays in the background
        self.canvas = ctk.CTkCanvas(self.bg_frame, width=740, height=480, bg="#181715", highlightthickness=0)
        self.canvas.place(x=0, y=0)

        # Title Bar (Elegant)
        self.title_bar = ctk.CTkFrame(self.bg_frame, fg_color="transparent", height=40)
        self.title_bar.pack(fill="x", padx=10, pady=(5, 0))
        self.title_bar.bind("<ButtonPress-1>", self.start_move)
        self.title_bar.bind("<ButtonRelease-1>", self.stop_move)
        self.title_bar.bind("<B1-Motion>", self.do_move)

        self.title_label = ctk.CTkLabel(self.title_bar, text="MEDYA ATÖLYESİ", font=ctk.CTkFont(family="Georgia", size=14, weight="bold"), text_color="#C89B66")
        self.title_label.pack(side="left", padx=10)
        
        self.btn_frame = ctk.CTkFrame(self.title_bar, fg_color="transparent")
        self.btn_frame.pack(side="right")
        
        self.min_btn = ctk.CTkButton(self.btn_frame, text="—", width=35, height=35, fg_color="transparent", hover_color="#2b2823", text_color="#EAE6D5", font=ctk.CTkFont(size=14), command=self.minimize_app)
        self.min_btn.pack(side="left")

        self.close_btn = ctk.CTkButton(self.btn_frame, text="✕", width=35, height=35, fg_color="transparent", hover_color="#8c3a3a", text_color="#EAE6D5", font=ctk.CTkFont(size=14), command=self.close_app)
        self.close_btn.pack(side="left")
        
        # Content Frame
        self.content_frame = ctk.CTkFrame(self.bg_frame, fg_color="transparent")
        self.content_frame.pack(fill="both", expand=True, padx=60, pady=30)

        # Description
        self.desc_label = ctk.CTkLabel(self.content_frame, text="Medyayı çalışma masasına bırakın.", 
                                       font=ctk.CTkFont(family="Segoe UI", size=26, weight="bold"), text_color="#EAE6D5")
        self.desc_label.pack(pady=(20, 5), anchor="w")
        
        self.sub_desc = ctk.CTkLabel(self.content_frame, text="İstediğiniz videonun veya müziğin bağlantısını yapıştırın,\nbiz sizin için onu en temiz formatında hazırlayalım.", 
                                       font=ctk.CTkFont(size=13), text_color="#8A8679", justify="left")
        self.sub_desc.pack(pady=(0, 30), anchor="w")

        # URL Input
        self.url_entry = ctk.CTkEntry(self.content_frame, placeholder_text="Bağlantıyı buraya yapıştırın...", 
                                      height=50, font=ctk.CTkFont(size=14), corner_radius=6, 
                                      fg_color="#1E1C1A", border_color="#3A362D", border_width=1, text_color="#EAE6D5")
        self.url_entry.pack(fill="x", pady=(0, 20))
        
        # Enter starts the download from anywhere in the window
        self.bind("<Return>", lambda event: self.start_download())
        
        # Options Frame
        self.options_frame = ctk.CTkFrame(self.content_frame, fg_color="transparent")
        self.options_frame.pack(fill="x", pady=(0, 20))

        menu_style = dict(height=36, corner_radius=6, font=ctk.CTkFont(size=13), dropdown_font=ctk.CTkFont(size=13),
                          fg_color="#1E1C1A", button_color="#3A362D", button_hover_color="#5A554A", text_color="#EAE6D5",
                          dropdown_fg_color="#1E1C1A", dropdown_hover_color="#3A362D", dropdown_text_color="#EAE6D5")
        self.format_var = ctk.StringVar(value="MP4")
        self.quality_var = ctk.StringVar(value="En iyi")
        self.format_menu = self.add_menu("Format", self.format_var, downloader.VIDEO_FORMATS + downloader.AUDIO_FORMATS,
                                         menu_style, command=self.on_format_change)
        self.quality_menu = self.add_menu("Kalite", self.quality_var, list(downloader.QUALITIES), menu_style)

        # Buttons
        self.buttons_frame = ctk.CTkFrame(self.content_frame, fg_color="transparent")
        self.buttons_frame.pack(fill="x", pady=(5, 10))
        self.download_btn = ctk.CTkButton(self.buttons_frame, text="İNDİRMEYİ BAŞLAT", height=45, width=180, font=ctk.CTkFont(size=13, weight="bold"),
                                          fg_color="#C89B66", text_color="#181715", hover_color="#B58B5C", corner_radius=6, command=self.start_download)
        self.download_btn.pack(side="left")
        self.browser_btn = ctk.CTkButton(self.buttons_frame, text="TARAYICIDA AÇ", height=45, width=150, font=ctk.CTkFont(size=13, weight="bold"),
                                         fg_color="transparent", border_width=1, border_color="#5A554A", text_color="#D1CDBF",
                                         hover_color="#2b2823", corner_radius=6, command=self.open_browser)
        self.browser_btn.pack(side="left", padx=(12, 0))

        # Progress elements
        self.progress_bar = ctk.CTkProgressBar(self.content_frame, height=4, corner_radius=0, fg_color="#2b2823", progress_color="#C89B66")
        self.progress_bar.set(0)  # packed when a download starts

        self.status_label = ctk.CTkLabel(self.content_frame, text="", font=ctk.CTkFont(size=12), text_color="#8A8679", justify="left", wraplength=600)
        self.status_label.pack(anchor="w", pady=5)

        # Variables
        self._drag_start_x = 0
        self._drag_start_y = 0
        
        self.bind("<Map>", self.on_map)
        self.downloading = False
        self.cancel_event = threading.Event()
        self.worker = None
        self.browser = None
        self.media_seen = False
        self.ui_queue = queue.SimpleQueue()  # Tk is only safe to touch from the main thread
        self.angle = 0
        
        # Start animations
        self.attributes('-alpha', 0.0)
        self.fade_in()
        self.animate_canvas()
        self.poll()
        try:
            bridge.Bridge(self.on_extension_page)
        except OSError:
            self.set_status("Tarayıcı eklentisi bağlanamıyor: uygulama zaten açık olabilir.", "#A85A5A")

    def add_menu(self, label, variable, values, style, command=None):
        ctk.CTkLabel(self.options_frame, text=label, font=ctk.CTkFont(size=13), text_color="#8A8679").pack(side="left", padx=(0, 8))
        menu = ctk.CTkOptionMenu(self.options_frame, variable=variable, values=values, width=110, command=command, **style)
        menu.pack(side="left", padx=(0, 24))
        return menu

    def on_format_change(self, fmt):
        self.quality_menu.configure(state="disabled" if fmt in downloader.AUDIO_FORMATS else "normal")

    def show_in_taskbar(self):
        # Windows hides borderless windows from the taskbar and Alt+Tab unless asked not to
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(self.winfo_id())
        style = user32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
        if not style & 0x40000:  # WS_EX_APPWINDOW
            user32.SetWindowLongW(hwnd, -20, (style & ~0x80) | 0x40000)
            self.withdraw()
            self.after(10, self.deiconify)

    def resource_path(self, relative_path):
        try:
            base_path = sys._MEIPASS
        except Exception:
            base_path = os.path.abspath(".")
        return os.path.join(base_path, relative_path)

    def animate_canvas(self):
        self.canvas.delete("all")
        # Draw a beautiful rotating elegant pattern on the right side
        cx, cy = 600, 200
        r1, r2, r3 = 130, 155, 180
        
        self.angle += 0.005
        
        # Inner dashed circle
        for i in range(12):
            a = self.angle + (i * math.pi / 6)
            x1 = cx + math.cos(a) * r1
            y1 = cy + math.sin(a) * r1
            x2 = cx + math.cos(a + 0.2) * r1
            y2 = cy + math.sin(a + 0.2) * r1
            self.canvas.create_line(x1, y1, x2, y2, fill="#3A362D", width=1)
            
        # Outer dashed circle (counter rotating)
        for i in range(8):
            a = -self.angle * 1.5 + (i * math.pi / 4)
            x1 = cx + math.cos(a) * r2
            y1 = cy + math.sin(a) * r2
            x2 = cx + math.cos(a + 0.3) * r2
            y2 = cy + math.sin(a + 0.3) * r2
            self.canvas.create_line(x1, y1, x2, y2, fill="#4A453A", width=1)

        # Subtle glowing accent dot
        x_g = cx + math.cos(self.angle * 0.8) * r3
        y_g = cy + math.sin(self.angle * 0.8) * r3
        self.canvas.create_oval(x_g-2, y_g-2, x_g+2, y_g+2, fill="#C89B66", outline="")
        
        # A thin geometric shape mimicking a paper/canvas in the background
        self.canvas.create_rectangle(cx-60, cy-80, cx+60, cy+80, outline="#2b2823", width=1)
        self.canvas.create_line(cx+40, cy-80, cx+60, cy-60, fill="#2b2823", width=1)

        self.after(30, self.animate_canvas)
        
    def start_move(self, event):
        self._drag_start_x = event.x_root
        self._drag_start_y = event.y_root

    def stop_move(self, event):
        pass

    def do_move(self, event):
        x = self.winfo_x() + (event.x_root - self._drag_start_x)
        y = self.winfo_y() + (event.y_root - self._drag_start_y)
        self.geometry(f"+{x}+{y}")
        self._drag_start_x = event.x_root
        self._drag_start_y = event.y_root

    def minimize_app(self):
        self.overrideredirect(False)
        self.iconify()

    def on_map(self, event):
        if self.state() == 'normal' and not self.overrideredirect():
            self.overrideredirect(True)
            self.after(10, self.show_in_taskbar)

    def fade_in(self):
        alpha = self.attributes('-alpha')
        if alpha < 1.0:
            self.attributes('-alpha', alpha + 0.05)
            self.after(20, self.fade_in)

    def fade_out_and_close(self):
        alpha = self.attributes('-alpha')
        if alpha > 0.0:
            self.attributes('-alpha', alpha - 0.05)
            self.after(15, self.fade_out_and_close)
        else:
            self.destroy()

    def close_app(self):
        self.cancel_event.set()
        if self.browser:
            self.browser.close()
        self.fade_out_and_close()

    def poll(self):
        while not self.ui_queue.empty():
            self.ui_queue.get()()
        if self.browser and not self.downloading:
            if not self.browser.is_open:
                self.browser = None
                self.attributes("-topmost", False)
                self.reset_buttons()
                self.set_status("")
            elif self.browser.has_media() != self.media_seen:
                self.media_seen = not self.media_seen
                if self.media_seen:
                    self.set_status("Video yakalandı. Sekmesi öndeyken 'Sayfadakini İndir'e basın.", "#87A878")
        self.after(100, self.poll)

    def on_extension_page(self, page):
        """Called from the bridge thread when the browser extension sends a page."""
        if self.downloading:
            return False
        self.ui_queue.put(lambda: self.start_download(lambda: page))
        return True

    def set_status(self, text, color="#8A8679"):
        self.status_label.configure(text=text, text_color=color)

    def show_progress(self, d):
        if d["status"] == "downloading" and "downloaded_bytes" in d:
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            parts = [f"{d['downloaded_bytes'] / 1048576:.1f} MB"]
            if total:
                fraction = min(d["downloaded_bytes"] / total, 1)
                self.progress_bar.set(fraction)
                parts[0] = f"%{fraction * 100:.0f} ({total / 1048576:.1f} MB)"
            if d.get("speed"):
                parts.append(f"Hız: {d['speed'] / 1048576:.1f} MB/sn")
            if d.get("eta"):
                parts.append(f"Kalan: {int(d['eta']) // 60}:{int(d['eta']) % 60:02d}")
            info = d.get("info_dict", {})
            if (info.get("n_entries") or 1) > 1:
                parts.insert(0, f"{info['playlist_autonumber']}/{info['n_entries']}")
            self.set_status("İndiriliyor: " + " | ".join(parts), "#C89B66")
        elif d["status"] == "started":
            self.set_status("İndirme tamamlandı, dosya hazırlanıyor...", "#C89B66")

    def start_download(self, get_page=None):
        """Download the link in the box, or the browser page that get_page returns."""
        if self.downloading:
            return
        url = self.url_entry.get().strip()
        if not get_page and not url:
            self.set_status("Lütfen geçerli bir bağlantı girin.", "#A85A5A")
            return

        self.downloading = True
        self.cancel_event = cancel = threading.Event()
        self.download_btn.configure(text="İPTAL", fg_color="#5A554A", text_color="#EAE6D5", command=self.cancel_download)
        self.browser_btn.configure(state="disabled")
        self.progress_bar.pack(fill="x", pady=(5, 5), before=self.status_label)
        self.progress_bar.set(0)
        self.set_status("Bağlantı kuruluyor...")

        options = dict(fmt=self.format_var.get(), quality=self.quality_var.get(), cancelled=cancel.is_set,
                       folder=os.path.join(os.path.expanduser("~"), "Desktop"),
                       on_progress=lambda d: self.ui_queue.put(lambda: self.show_progress(d)))
        self.worker = threading.Thread(target=self.download_thread, args=(url, get_page, options), daemon=True)
        self.worker.start()

    def cancel_download(self):
        self.cancel_event.set()
        self.set_status("İptal ediliyor...")

    def download_thread(self, url, get_page, options):
        try:
            if get_page:
                files = downloader.download_captured(get_page(), **options)
            else:
                files = downloader.download(url, **options)
            name = os.path.basename(files[0])
            result = (f"Masaüstüne kaydedildi: {name}" if len(files) == 1 else f"{len(files)} dosya masaüstüne kaydedildi.", "#87A878")
        except downloader.DownloadCancelled:
            result = ("İndirme iptal edildi.", "#8A8679")
        except Exception as e:
            text = downloader.friendly_error(e)
            if get_page and "Tarayıcıda Aç" in text:  # already there
                text = "Video alınamadı. Sayfada giriş yapıp videoyu oynatın, sonra tekrar deneyin."
            result = (text, "#A85A5A")
        self.ui_queue.put(lambda: self.finish_download(*result))

    def finish_download(self, text, color):
        self.downloading = False
        self.progress_bar.pack_forget()
        self.reset_buttons()
        self.set_status(text, color)

    def reset_buttons(self):
        self.download_btn.configure(state="normal", text="İNDİRMEYİ BAŞLAT", fg_color="#C89B66", text_color="#181715", command=self.start_download)
        if self.browser:
            self.browser_btn.configure(state="normal", text="SAYFADAKİNİ İNDİR", border_color="#C89B66", text_color="#C89B66",
                                       command=lambda: self.start_download(self.browser.current_page))
        else:
            self.browser_btn.configure(state="normal", text="TARAYICIDA AÇ", border_color="#5A554A", text_color="#D1CDBF",
                                       command=self.open_browser)

    def open_browser(self):
        url = self.url_entry.get().strip() or "https://www.google.com"
        if "://" not in url:
            url = "https://" + url
        self.browser_btn.configure(state="disabled")
        self.download_btn.configure(state="disabled")
        self.set_status("Tarayıcı açılıyor...")

        def work():
            try:
                browser = capture.Browser(url)
                self.ui_queue.put(lambda: self.enter_browser_mode(browser))
            except Exception as e:
                message = str(e)
                self.ui_queue.put(lambda: (self.reset_buttons(), self.set_status(message, "#A85A5A")))
        threading.Thread(target=work, daemon=True).start()

    def enter_browser_mode(self, browser):
        self.browser, self.media_seen = browser, False
        self.attributes("-topmost", True)  # stay reachable next to the browser window
        self.reset_buttons()
        self.set_status("Açılan pencerede gerekiyorsa giriş yapın, videoyu oynatın, sonra 'Sayfadakini İndir'e basın.")


if __name__ == "__main__":
    ctk.set_appearance_mode("dark")
    app = MedyaIndiriciApp()
    app.mainloop()
    if app.worker:
        app.worker.join(10)  # let a cancelled download remove its temporary files
